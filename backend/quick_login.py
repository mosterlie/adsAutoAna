# -*- coding: utf-8 -*-
"""9222 快速登录：选择登陆账号配置中的一套账号 → 自动登录并同步登录态

流程（后台线程，不退出登录、不采集数据）：
  1. 打开 9222 调试 Chrome 登录页（fresh=True：清旧 Cookie/缓存/站点存储并重开标签）
  2. 用所选账号套模拟登录赛狐 / 店小秘（图形验证码 OCR 自动识别重试）
  3. 同步登录态（落盘两站当前登录 Cookie），并把本次登录账号设为默认账号
  4. 浏览器保持登录态，供后续「采集最新 / 数据查询」直接使用

接口：
  POST /api/login-accounts/quick-login        {"id": 账号套id}  启动
  GET  /api/login-accounts/quick-login/status 登录进度与结果
"""
from __future__ import annotations

import threading
from datetime import datetime
from typing import Any, Dict, List

from fastapi import APIRouter, Body, HTTPException

router = APIRouter(prefix="/api/login-accounts", tags=["登陆账号配置"])

SITES = ("sellfox", "dianxiaomi")
SITE_LABELS = {"sellfox": "赛狐", "dianxiaomi": "店小秘"}

_STATE_LOCK = threading.Lock()
_STATE: Dict[str, Any] = {
    "running": False,
    "account_id": 0,
    "account_name": "",
    "stage": "",
    "message": "",
    "started_at": "",
    "finished_at": "",
    "ok": False,
    "status": "",
    "result": {},
}


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _set_state(**fields: Any) -> None:
    with _STATE_LOCK:
        _STATE.update(fields)


def quick_login_status() -> Dict[str, Any]:
    with _STATE_LOCK:
        out = dict(_STATE)
        out["result"] = dict(_STATE.get("result") or {})
    return out


def _login_msg(info: Dict[str, Any]) -> str:
    if info.get("ok"):
        if info.get("already"):
            return "页面已是登录态"
        return f"第 {info.get('attempts') or 1} 次登录成功"
    return str(info.get("error") or "登录失败")


def _sync_site_info(site: str, sync_res: Dict[str, Any]) -> tuple:
    for item in sync_res.get("sites") or []:
        if str(item.get("key") or "") == site:
            if item.get("saved"):
                acc = item.get("account") or {}
                return True, f"{acc.get('label') or '-'} {item.get('count') or 0} 项"
            return False, str(item.get("error") or "未保存登录态")
    return False, str(sync_res.get("error") or "未执行同步登录态")


def _run_quick_login(cfg: Dict[str, Any]) -> None:
    from backend import auth_flow
    from backend.cookies import set_default_account

    creds = {
        "sellfox": (str(cfg.get("sellfox_user") or ""), str(cfg.get("sellfox_pass") or "")),
        "dianxiaomi": (str(cfg.get("dxm_user") or ""), str(cfg.get("dxm_pass") or "")),
    }
    result: Dict[str, Any] = {"ok": False, "status": "failed", "open": {},
                              "login": {}, "sync": {}, "sites": {}}
    ok = False
    status = "failed"
    message = ""
    try:
        def progress(stage: str, msg: str) -> None:
            _set_state(stage=stage, message=msg)

        # 0) 打开 9222：未打开则先启动调试 Chrome；已打开则跳过启动，直接做后续登录+同步
        import config as _ads_cfg
        from backend.amazon import cdp_alive, ensure_cdp
        was_open = False
        try:
            was_open = bool(cdp_alive(_ads_cfg.CDP_URL, timeout=2))
        except Exception:               # noqa: BLE001
            was_open = False
        result["open_mode"] = "already_open" if was_open else "launched"
        if was_open:
            progress("open", "检测到 9222 已打开，跳过启动，开始打开登录页…")
            print("[QuickLogin] 9222 已在运行，跳过启动，继续后续登录+同步登录态",
                  flush=True)
        else:
            progress("open", "未检测到 9222，正在启动调试 Chrome…")
            print(f"[QuickLogin] 未检测到 9222，启动调试 Chrome（profile: "
                  f"{getattr(_ads_cfg, 'CHROME_DEBUG_USER_DATA', '')}）…", flush=True)
            launch_ok = False
            try:
                launch_ok = bool(ensure_cdp(_ads_cfg.CDP_URL, wait=20))
            except Exception as exc:    # noqa: BLE001
                result["open_launch_error"] = f"{type(exc).__name__}: {exc}"
            if not launch_ok:
                raise RuntimeError(
                    "启动 9222 调试 Chrome 失败（请检查 Chrome 可执行路径 / 端口 9222）")
            progress("open", "9222 已启动，正在打开登录页（清理旧登录态）…")

        result["open"] = {"browser_was_open": was_open}
        print(f"[QuickLogin] 打开 9222 登录页: 账号套「{cfg.get('name') or cfg.get('id')}」",
              flush=True)
        try:
            open_res = auth_flow.open_login_pages(fresh=True)
        except Exception as exc:        # noqa: BLE001
            open_res = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        result["open"].update({
            "ok": bool(open_res.get("ok")),
            "fresh": bool(open_res.get("fresh", True)),
            "cookies_cleared": int(open_res.get("cookies_cleared") or 0),
            "tabs_closed": int(open_res.get("tabs_closed") or 0),
            "error": str(open_res.get("error") or "")[:300],
        })

        login_res: Dict[str, Any] = {}
        for site, (account, password) in creds.items():
            progress(f"login_{site}", f"正在登录{SITE_LABELS[site]}…")
            if not account or not password:
                login_res[site] = {"ok": False, "error": "账号或密码为空"}
                continue
            try:
                login_res[site] = auth_flow.login_site(site, account, password)
            except Exception as exc:    # noqa: BLE001
                login_res[site] = {"ok": False,
                                   "error": f"{type(exc).__name__}: {str(exc)[:240]}"}
            print(f"[QuickLogin] {SITE_LABELS[site]} 登录结果: "
                  f"{'成功' if (login_res.get(site) or {}).get('ok') else '失败'}",
                  flush=True)
        result["login"] = login_res

        logged = [s for s in SITES if (login_res.get(s) or {}).get("ok")]
        sync_res: Dict[str, Any] = {"saved": False, "sites": [], "error": ""}
        if logged:
            progress("sync", "正在同步登录态…")
            try:
                sync_res = auth_flow.sync_login_states("")
            except Exception as exc:    # noqa: BLE001
                sync_res = {"saved": False, "sites": [],
                            "error": f"{type(exc).__name__}: {str(exc)[:240]}"}
            for item in sync_res.get("sites") or []:
                site = str(item.get("key") or "")
                acc_key = str((item.get("account") or {}).get("key") or "")
                if item.get("saved") and site in logged and acc_key:
                    try:
                        set_default_account(site, acc_key)
                    except Exception as exc:    # noqa: BLE001
                        item["set_default_error"] = str(exc)[:200]
        result["sync"] = sync_res

        parts: List[str] = []
        sites_out: Dict[str, Any] = {}
        all_ok = True
        any_login = False
        for site in SITES:
            label = SITE_LABELS[site]
            lr = login_res.get(site) or {}
            l_ok = bool(lr.get("ok"))
            l_msg = _login_msg(lr)
            if l_ok:
                any_login = True
                s_ok, s_msg = _sync_site_info(site, sync_res)
            else:
                s_ok, s_msg = False, "未登录，未同步"
            site_ok = bool(l_ok and s_ok)
            if not site_ok:
                all_ok = False
            if l_ok and s_ok:
                parts.append(f"{label} {l_msg}/{s_msg}")
            elif l_ok:
                parts.append(f"{label} {l_msg}，同步登录态失败：{s_msg}")
            else:
                parts.append(f"{label} 登录失败：{l_msg}")
            sites_out[site] = {"label": label, "login_ok": l_ok, "login_msg": l_msg,
                               "sync_ok": s_ok, "sync_msg": s_msg, "ok": site_ok}
        result["sites"] = sites_out

        ok = all_ok
        if ok:
            status = "success"
            message = "自动登录并同步登录态成功：" + "；".join(parts)
        elif any_login:
            status = "partial"
            message = "自动登录部分成功：" + "；".join(parts)
        else:
            status = "failed"
            message = "自动登录失败：" + "；".join(parts)
        open_err = str(open_res.get("error") or "")
        if open_err and not any_login and open_err not in message:
            message += f"（{open_err[:200]}）"
        message += "（9222 复用已打开窗口）" if was_open else "（已启动 9222）"
        result.update(ok=ok, status=status, message=message[:600])
        print(f"[QuickLogin] 完成: {message}", flush=True)
    except Exception as exc:            # noqa: BLE001
        ok = False
        status = "failed"
        result.update(ok=False, status=status,
                      error=f"{type(exc).__name__}: {str(exc)[:300]}")
        message = f"自动登录异常：{result['error']}"
        result["message"] = message
        print(f"[QuickLogin] {message}", flush=True)
    finally:
        finished = _now()
        with _STATE_LOCK:
            _STATE.update(running=False, finished_at=finished, ok=bool(ok),
                          status=status, message=message, stage="", result=result)


def start_quick_login(account_id: int) -> Dict[str, Any]:
    """启动一次快速登录（后台线程），返回启动结果"""
    from backend import login_accounts as la

    cfg = la.get_login_account(int(account_id))
    if not cfg:
        raise ValueError("登陆账号配置不存在")
    if not (cfg.get("sellfox_user") and cfg.get("sellfox_pass")
            and cfg.get("dxm_user") and cfg.get("dxm_pass")):
        raise ValueError("该账号套的赛狐/店小秘账号和密码未填写完整")

    # 先检查自动采集是否在运行（不持本模块锁，避免交叉加锁顺序问题）
    try:
        from backend.auto_collect import auto_collect_status
        if auto_collect_status().get("running"):
            return {"ok": False, "running": True,
                    "error": "自动采集正在运行，请稍后再试"}
    except Exception:                   # noqa: BLE001
        pass

    with _STATE_LOCK:
        if _STATE.get("running"):
            return {"ok": False, "running": True,
                    "error": "自动登录正在运行，请稍后再试"}
        started = _now()
        name = cfg.get("name") or f"账号套{cfg.get('id') or ''}"
        _STATE.update(running=True, account_id=int(cfg.get("id") or 0),
                      account_name=name, stage="start", message="正在启动…",
                      started_at=started, finished_at="", ok=False,
                      status="", result={})
    thread = threading.Thread(target=_run_quick_login, args=(cfg,),
                              name="quick-login", daemon=True)
    thread.start()
    return {"ok": True, "account_id": int(cfg.get("id") or 0),
            "account_name": name, "started_at": started}


# ───────────────────────── HTTP API ─────────────────────────

@router.post("/quick-login")
def api_quick_login(payload: Dict[str, Any] = Body(...)) -> Dict[str, Any]:
    try:
        account_id = int(payload.get("id") or 0)
    except (TypeError, ValueError):
        raise HTTPException(400, "id 不合法")
    if account_id <= 0:
        raise HTTPException(400, "缺少登陆账号配置 id")
    try:
        res = start_quick_login(account_id)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    if not res.get("ok"):
        raise HTTPException(409 if res.get("running") else 400,
                            res.get("error") or "自动登录启动失败")
    return res


@router.get("/quick-login/status")
def api_quick_login_status() -> Dict[str, Any]:
    return quick_login_status()
