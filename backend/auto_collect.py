# -*- coding: utf-8 -*-
"""自动采集模块

每次自动采集：
  - 读取「系统管理 → 登陆账号配置」里所有启用的账号套（按 id 顺序逐套执行）
  - 每套账号依次完成 1-5 步：
      1 打开 9222 两个登录页（清旧 cookie）
      2 模拟登录赛狐 / 店小秘（图形验证码 OCR）
      3 同步并保存登录态
      4 按登录态采集（每日最新采集 + browser_toolkit 每日自动同步，见 collect_tasks）
      5 直接调接口退出两站
  - 每次采集批次、每套账号的登陆/采集/退出情况逐条落库
"""
from __future__ import annotations

import threading
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional

from fastapi import APIRouter, HTTPException, Query

from backend import login_accounts as la

router = APIRouter(prefix="/api/auto-collect")

_STATE: Dict[str, Any] = {
    "running": False,
    "run_id": 0,
    "trigger_source": "",
    "started_at": "",
    "finished_at": "",
    "total": 0,
    "done": 0,
    "success_sets": 0,
    "failed_sets": 0,
    "current": "",
    "message": "",
    "results": [],
}
_LOCK = threading.Lock()


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _login_msg(info: Dict[str, Any]) -> str:
    if info.get("ok"):
        how = "已登录" if info.get("already") else f"第 {info.get('attempts') or 1} 次登录成功"
        return f"{how} · {info.get('url') or ''}".strip(" ·")[:300]
    return str(info.get("error") or "登录失败")[:300]


def _fmt_sync(sync: Dict[str, Any]) -> str:
    if not sync.get("saved"):
        return str(sync.get("error") or "未保存登录态")[:300]
    parts: List[str] = []
    for s in sync.get("sites") or []:
        label = s.get("label") or s.get("key") or ""
        if s.get("saved"):
            acc = s.get("account") or {}
            parts.append(f"{label}: {acc.get('label') or '-'} {s.get('count') or 0} 项")
        else:
            parts.append(f"{label}: 未保存（{s.get('error') or '无登录态'}）")
    return "；".join(parts)[:400]


def _collect_info(collect: Dict[str, Any]) -> tuple:
    raw = str(collect.get("status") or "")
    if raw == "done":
        detail = str(collect.get("detail") or "采集完成")
        if detail == "采集完成":
            r = collect.get("result")
            if isinstance(r, dict) and r.get("detail"):
                detail = str(r.get("detail"))
        return "success", detail[:300]
    if raw == "reserved":
        return "reserved", str(collect.get("detail") or "采集内容待定，步骤已预留")[:300]
    if raw == "skipped":
        return "skipped", str(collect.get("detail") or "登录未成功，跳过采集")[:300]
    if raw == "failed":
        return "failed", str(collect.get("detail") or collect.get("error")
                              or "采集失败")[:300]
    return "failed", str(collect.get("error") or collect.get("detail") or "采集失败")[:300]


def _summarize_result(result: Dict[str, Any]) -> Dict[str, Any]:
    steps = result.get("steps") or {}
    login = steps.get("login") or {}
    sf = login.get("sellfox") or {}
    dxm = login.get("dianxiaomi") or {}
    sf_ok = bool(sf.get("ok"))
    dxm_ok = bool(dxm.get("ok"))
    sync = steps.get("sync") or {}
    sync_ok = bool(sync.get("saved")) if sync else None
    collect_status, collect_msg = _collect_info(steps.get("collect") or {})
    logout = steps.get("logout") or {}
    sf_out = logout.get("sellfox") or {}
    dxm_out = logout.get("dianxiaomi") or {}
    sf_out_ok = bool(sf_out.get("ok")) if sf_ok else False
    dxm_out_ok = bool(dxm_out.get("ok")) if dxm_ok else False

    if not steps:
        err = str(result.get("error") or "自动采集执行异常")[:300]
        sf_msg = dxm_msg = f"未执行：{err}"
        sync_msg = f"未执行：{err}"
        sf_out_msg = dxm_out_msg = "未执行"
        status = "failed"
        sync_ok = False
    else:
        sf_msg = _login_msg(sf)
        dxm_msg = _login_msg(dxm)
        sync_msg = _fmt_sync(sync)
        sf_out_msg = (
            str(sf_out.get("message") or sf_out.get("error") or
                ("已退出" if sf_out_ok else "未执行"))[:300]
            if sf_ok else "未登录，未执行退出")
        dxm_out_msg = (
            str(dxm_out.get("message") or dxm_out.get("error") or
                ("已退出" if dxm_out_ok else "未执行"))[:300]
            if dxm_ok else "未登录，未执行退出")
        logout_ok = (not sf_ok or sf_out_ok) and (not dxm_ok or dxm_out_ok)
        if (sf_ok and dxm_ok and bool(sync_ok) and logout_ok
                and collect_status in ("success", "reserved")):
            status = "success"
        elif sf_ok or dxm_ok:
            status = "partial"
        else:
            status = "failed"
    return {
        "status": status,
        "login_sellfox_ok": sf_ok,
        "login_sellfox_msg": sf_msg,
        "login_dxm_ok": dxm_ok,
        "login_dxm_msg": dxm_msg,
        "sync_ok": bool(sync_ok) if sync_ok is not None else False,
        "sync_msg": sync_msg,
        "collect_status": collect_status,
        "collect_msg": collect_msg,
        "logout_sellfox_ok": bool(sf_out_ok),
        "logout_sellfox_msg": sf_out_msg,
        "logout_dxm_ok": bool(dxm_out_ok),
        "logout_dxm_msg": dxm_out_msg,
    }


def _run_auto_collect(run_id: int, configs: List[Dict[str, Any]],
                      trigger_source: str,
                      collector: Optional[Callable[[Dict[str, Any]], Any]]) -> None:
    from backend import auth_flow
    total = len(configs)
    success = 0
    failed = 0
    results: List[Dict[str, Any]] = []
    status = "failed"
    message = ""

    def log(msg: str, set_name: str = "") -> None:
        """写入自动采集实时详细日志 (详情弹窗滚动展示)"""
        try:
            la.add_auto_log(run_id, str(msg or "").strip(), set_name)
        except Exception:               # noqa: BLE001
            pass

    try:
        log(f"===== 自动采集批次 #{run_id} 开始：共 {total} 套账号"
            f"（触发方式：{trigger_source}） =====")
        for idx, cfg in enumerate(configs, 1):
            cfg_name = cfg.get("name") or f"账号套{cfg.get('id') or idx}"
            with _LOCK:
                _STATE["current"] = (
                    f"{cfg_name}（赛狐 {cfg.get('sellfox_user') or ''} / "
                    f"店小秘 {cfg.get('dxm_user') or ''}）")
            log(f"===== [{idx}/{total}] 账号套「{cfg_name}」开始"
                f"（赛狐 {cfg.get('sellfox_user') or '-'} / "
                f"店小秘 {cfg.get('dxm_user') or '-'}） =====", cfg_name)
            started = _now()
            try:
                result = auth_flow.run_flow(
                    str(cfg.get("sellfox_user") or ""),
                    str(cfg.get("sellfox_pass") or ""),
                    str(cfg.get("dxm_user") or ""),
                    str(cfg.get("dxm_pass") or ""),
                    collector=collector,
                    progress=lambda m, _n=cfg_name: log(m, _n))
            except Exception as exc:        # noqa: BLE001
                result = {"ok": False, "error": f"{type(exc).__name__}: {exc}",
                          "steps": {}}
                log(f"账号套「{cfg_name}」执行异常：{type(exc).__name__}: {exc}",
                    cfg_name)
            finished = _now()
            summary = _summarize_result(result)
            log(f"----- [{idx}/{total}] 账号套「{cfg_name}」结束：{summary.get('status')} · "
                f"赛狐登录 {'成功' if summary.get('login_sellfox_ok') else '失败'} · "
                f"店小秘登录 {'成功' if summary.get('login_dxm_ok') else '失败'} · "
                f"同步登录态 {'成功' if summary.get('sync_ok') else '失败'} · "
                f"采集 {summary.get('collect_status') or '-'} · "
                f"退出 赛狐{'成功' if summary.get('logout_sellfox_ok') else '失败'}"
                f"/店小秘{'成功' if summary.get('logout_dxm_ok') else '失败'}"
                f"（{started} ~ {finished}） -----", cfg_name)
            try:
                la.record_auto_set_run(run_id, cfg, started, finished,
                                       summary, result)
            except Exception:               # noqa: BLE001
                pass
            if summary.get("status") == "success":
                success += 1
            else:
                failed += 1
            results.append({
                "set_id": cfg.get("id"),
                "set_name": cfg_name,
                "status": summary.get("status"),
                "login_sellfox_ok": summary.get("login_sellfox_ok"),
                "login_dxm_ok": summary.get("login_dxm_ok"),
                "collect_status": summary.get("collect_status"),
                "logout_sellfox_ok": summary.get("logout_sellfox_ok"),
                "logout_dxm_ok": summary.get("logout_dxm_ok"),
            })
            with _LOCK:
                _STATE["done"] = idx
                _STATE["success_sets"] = success
                _STATE["failed_sets"] = failed
                _STATE["results"] = list(results)
        if total and success == total:
            status = "success"
        elif success:
            status = "partial"
        else:
            status = "failed"
        message = f"共 {total} 套：成功 {success}，失败 {failed}"
    except Exception as exc:            # noqa: BLE001
        status = "failed"
        message = f"自动采集异常：{type(exc).__name__}: {str(exc)[:200]}"
        log(f"自动采集异常：{type(exc).__name__}: {str(exc)[:300]}")
    finally:
        finished = _now()
        try:
            la.update_auto_run(run_id, finished_at=finished, status=status,
                               total_sets=total, success_sets=success,
                               failed_sets=failed, message=message)
        except Exception:               # noqa: BLE001
            pass
        log(f"===== 自动采集批次 #{run_id} 结束：状态 {status} · 共 {total} 套，"
            f"成功 {success}，失败 {failed} · {message} =====")
        with _LOCK:
            _STATE.update({
                "running": False,
                "finished_at": finished,
                "total": total,
                "done": total,
                "success_sets": success,
                "failed_sets": failed,
                "current": "",
                "message": message,
                "results": list(results),
            })


def start_auto_collect(trigger: str = "schedule",
                       collector: Optional[Callable[[Dict[str, Any]], Any]] = None
                       ) -> Dict[str, Any]:
    """启动一次自动采集（后台线程）：按启用账号套逐套执行 1-5 步"""
    try:
        from backend.quick_login import quick_login_status
        if quick_login_status().get("running"):
            return {"ok": False, "running": True,
                    "error": "9222 自动登录正在运行，请稍后再试"}
    except Exception:               # noqa: BLE001
        pass
    configs = la.list_login_accounts(enabled_only=True)
    with _LOCK:
        if _STATE.get("running"):
            return {"ok": False, "running": True,
                    "error": "自动采集正在运行，请稍后再试"}
        run_id = la.create_auto_run(trigger)
        started = _now()
        if not configs:
            msg = "没有启用的登陆账号配置"
            la.update_auto_run(run_id, finished_at=started, status="failed",
                               total_sets=0, success_sets=0, failed_sets=0,
                               message=msg)
            _STATE.update({
                "running": False, "run_id": run_id,
                "trigger_source": trigger, "started_at": started,
                "finished_at": started, "total": 0, "done": 0,
                "success_sets": 0, "failed_sets": 0, "current": "",
                "message": msg, "results": [],
            })
            return {"ok": False, "run_id": run_id, "total_sets": 0,
                    "error": msg}
        _STATE.update({
            "running": True, "run_id": run_id, "trigger_source": trigger,
            "started_at": started, "finished_at": "", "total": len(configs),
            "done": 0, "success_sets": 0, "failed_sets": 0,
            "current": "准备中…", "message": "", "results": [],
        })
    thread = threading.Thread(
        target=_run_auto_collect,
        args=(run_id, configs, trigger, collector),
        name="auto-collect", daemon=True)
    thread.start()
    return {"ok": True, "run_id": run_id, "total_sets": len(configs),
            "started_at": started}


def auto_collect_status() -> Dict[str, Any]:
    with _LOCK:
        out = dict(_STATE)
        out["results"] = list(_STATE.get("results") or [])
    return out


# ───────────────────────── HTTP API ─────────────────────────

@router.post("/run")
def api_run() -> Dict[str, Any]:
    res = start_auto_collect(trigger="manual")
    if res.get("ok"):
        return res
    if res.get("running"):
        raise HTTPException(409, res.get("error") or "自动采集正在运行")
    raise HTTPException(400, res.get("error") or "自动采集启动失败")


@router.get("/status")
def api_status() -> Dict[str, Any]:
    return auto_collect_status()


@router.get("/records")
def api_records(limit: int = Query(20, ge=1, le=100)) -> Dict[str, Any]:
    return {"runs": la.list_auto_runs(limit)}


@router.get("/logs")
def api_logs(run_id: int = Query(0, ge=0),
             after_id: int = Query(0, ge=0),
             limit: int = Query(500, ge=1, le=1000)) -> Dict[str, Any]:
    """自动采集详细日志 (按批次; after_id 增量拉取, 用于滚动实时展示)"""
    with _LOCK:
        cur_rid = int(_STATE.get("run_id") or 0)
        cur_running = bool(_STATE.get("running"))
    rid = int(run_id or cur_rid)
    res = la.list_auto_logs(rid, after_id=after_id, limit=limit)
    res["running"] = bool(cur_running and cur_rid == rid)
    res["current_run_id"] = cur_rid
    return res
