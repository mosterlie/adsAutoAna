# -*- coding: utf-8 -*-
"""步骤 4 采集实现：登录态同步完成后，退出前执行的两项采集

1. 每日最新采集（对应顶栏「采集最新」按钮 /api/daily/latest/start）：
   - 在线产品全量 + 上一日全量广告数据 + 上一日在投活动精简采集
   - 直接调用 daily_probe_api.latest_start()，等待后台任务完成并读取落库结果
2. browser_toolkit 每日自动同步定时任务（server/services/order_daily_sync_service.py）：
   - 每日 02:00 定时任务同一套逻辑：妙手订单同步 → 履约落库 → 初岛/佐川轨迹
     → 发货文档回补/登记 → 邮件同步
   - 直接调用 OrderDailySyncService.run()，等待执行完成并汇总各步骤结果

任一任务失败不影响另一任务继续执行；最终 ok = 两项都成功。
"""
from __future__ import annotations

import os
import sys
import time
from typing import Any, Callable, Dict, List, Optional

import config

LATEST_NAME = "每日最新采集"
ERP_SYNC_NAME = "ERP每日自动同步"


def _emit(progress: Optional[Callable[[str], Any]], msg: str) -> None:
    if progress:
        try:
            progress(msg)
        except Exception:               # noqa: BLE001
            pass


def _flush_latest_progress(progress, state: Dict[str, Any], last_seq: int) -> int:
    """把每日最新采集新产生的进度逐条回传 (按 seq 去重, 支持列表截断)"""
    for item in list(state.get("progress") or []):
        try:
            seq = int(item.get("seq") or 0)
        except (TypeError, ValueError):
            seq = 0
        if seq and seq <= last_seq:
            continue
        if seq:
            last_seq = seq
        t = str(item.get("time") or "").strip()
        msg = str(item.get("message") or "").strip()
        detail = str(item.get("detail") or "").strip()
        if msg:
            _emit(progress, f"[最新采集] {t} {msg}" + (f" · {detail}" if detail else ""))
    return last_seq


def _run_daily_latest_once(progress=None) -> Dict[str, Any]:
    """执行一次完整的「采集最新」并等待结束，返回落库批次结果"""
    from backend import ads_store, daily_probe_api as dpa

    _emit(progress, f"开始「{LATEST_NAME}」…")
    try:
        started = dpa.latest_start()
    except Exception as exc:        # noqa: BLE001  包含 409 正在运行
        detail = str(getattr(exc, "detail", "") or exc)
        raise RuntimeError(f"启动{LATEST_NAME}失败：{detail[:240]}") from exc
    state = (started or {}).get("state") or {}
    run_id = int(state.get("runId") or dpa.LATEST_STATE.get("runId") or 0)
    _emit(progress, f"「{LATEST_NAME}」已启动（批次 #{run_id or '-'}）")
    # 等待该批次结束（latest_start 在后台线程跑 _run_latest_refresh），实时转发其进度日志
    last_seq = 0
    while dpa.LATEST_STATE.get("running"):
        last_seq = _flush_latest_progress(progress, dpa.LATEST_STATE, last_seq)
        time.sleep(0.6)
    last_seq = _flush_latest_progress(progress, dpa.LATEST_STATE, last_seq)
    # 状态先置 running=False，随后才写库；轮询 DB 直到该批次落盘完成
    row: Dict[str, Any] = {}
    deadline = time.time() + 20
    while time.time() < deadline:
        conn = ads_store.get_conn()
        try:
            r = conn.execute("SELECT * FROM latest_refresh_runs WHERE id=?",
                             (run_id,)).fetchone()
            row = dict(r) if r else {}
        except Exception:           # noqa: BLE001
            row = {}
        finally:
            conn.close()
        if row and row.get("finished_at") and row.get("status") != "running":
            break
        time.sleep(0.5)
    if not row:
        st = dpa.latest_status()
        row = {
            "id": run_id,
            "status": "failed" if st.get("error") else "done",
            "finished_at": st.get("finishedAt") or "",
            "day": st.get("day") or "",
            "online_count": 0,
            "ad_data_status": "",
            "active_total": 0,
            "search_done": 0,
            "search_skipped": 0,
            "errors_json": "[]",
        }
    return row


def run_daily_latest_task(progress=None) -> Dict[str, Any]:
    row = _run_daily_latest_once(progress)
    errors: List[str] = []
    try:
        import json
        errs = json.loads(row.get("errors_json") or "[]")
        if isinstance(errs, list):
            errors = [str(x) for x in errs]
    except Exception:               # noqa: BLE001
        errors = []
    row_status = str(row.get("status") or "")
    ok = row_status == "done"
    parts = [
        f"日期 {row.get('day') or '-'}",
        f"在线产品 {row.get('online_count') or 0}",
        f"广告数据 {row.get('ad_data_status') or '-'}",
        f"精简采集 {row.get('search_done') or 0}/{row.get('active_total') or 0}"
        f"（跳过 {row.get('search_skipped') or 0}）",
    ]
    if row_status and row_status != "done":
        parts.append(f"状态 {row_status}")
    if errors:
        parts.append("错误：" + "；".join(errors))
    detail = "；".join(parts)[:500]
    _emit(progress, f"「{LATEST_NAME}」结果：{detail}")
    compact = {k: row.get(k) for k in (
        "id", "day", "status", "online_count", "ad_data_status",
        "active_total", "search_done", "search_skipped", "started_at",
        "finished_at")}
    return {
        "key": "daily_latest",
        "name": LATEST_NAME,
        "ok": ok,
        "status": row_status or ("success" if ok else "failed"),
        "detail": detail,
        "result": {"summary": compact, "errors": errors[:10]},
    }


def _erp_module():
    erp_dir = str(getattr(config, "BROWSER_TOOLKIT_DIR", "") or "")
    if not erp_dir or not os.path.isdir(erp_dir):
        raise RuntimeError(f"未找到 browser_toolkit 目录: {erp_dir or '(未配置)'}")
    if erp_dir not in sys.path:
        sys.path.insert(0, erp_dir)
    from server.services.order_daily_sync_service import OrderDailySyncService
    return OrderDailySyncService


def run_erp_daily_sync_task(progress=None) -> Dict[str, Any]:
    svc = _erp_module()
    _emit(progress, f"开始「{ERP_SYNC_NAME}」（妙手订单同步 → 履约落库 → 轨迹 → 发货文档 → 邮件）…")
    on_prog = (lambda m: _emit(progress, f"[ERP] {m}")) if progress else None
    res = svc.run(trigger="auto_collect", on_progress=on_prog)
    if not isinstance(res, dict):
        res = {"ok": False, "error": "ERP 每日同步返回异常"}
    if res.get("skipped"):
        _emit(progress, f"「{ERP_SYNC_NAME}」跳过：{res.get('msg') or '已有同步任务在运行'}")
        return {
            "key": "erp_daily_sync",
            "name": ERP_SYNC_NAME,
            "ok": False,
            "status": "skipped",
            "detail": str(res.get("msg") or "已有同步任务在运行")[:300],
            "result": res,
        }
    ok = bool(res.get("ok"))
    steps = res.get("steps") or {}
    parts: List[str] = []
    ms = steps.get("miaoshou") or {}
    parts.append(f"妙手拉取 {ms.get('fetched', 0)} / 新增 {ms.get('inserted', 0)}"
                 f" / 更新 {ms.get('updated', 0)}")
    fm = steps.get("fulfillment") or {}
    if fm:
        parts.append(f"履约 {fm.get('orders', 0)} 单")
    cd = steps.get("chudao") or {}
    if cd:
        parts.append(f"初岛轨迹 {cd.get('refreshed', 0)} 单")
    sg = steps.get("sagawa") or {}
    if sg:
        parts.append(f"佐川命中 {sg.get('queried', 0)} / 签收 {sg.get('delivered', 0)}")
    sd = steps.get("ship_doc") or {}
    if sd:
        parts.append(f"发货文档回补 {sd.get('domestic_backfilled', 0)} 单")
    ml = steps.get("mail") or {}
    if ml:
        parts.append(f"邮件新增 {ml.get('inserted', 0)} 封")
    if res.get("error"):
        parts.append(f"错误：{res.get('error')}")
    detail = f"近 {res.get('days') or '-'} 天；" + "；".join(parts)
    _emit(progress, f"「{ERP_SYNC_NAME}」结果：{detail[:450]}")
    compact = {
        "ok": ok,
        "trigger": res.get("trigger") or "",
        "days": res.get("days"),
        "duration_s": res.get("duration_s"),
        "steps": steps,
        "error": res.get("error") or "",
    }
    return {
        "key": "erp_daily_sync",
        "name": ERP_SYNC_NAME,
        "ok": ok,
        "status": "success" if ok else "failed",
        "detail": detail[:500],
        "result": compact,
    }


def run_collect_tasks(ctx: Dict[str, Any] = None, progress=None) -> Dict[str, Any]:
    """步骤 4 统一采集入口（ctx 为 auth_flow.get_login_context() 上下文，可为空）

    progress: 可选进度回调，逐条回传两项采集任务的实时进展日志。
    """
    tasks: List[Dict[str, Any]] = []
    for fn in (run_daily_latest_task, run_erp_daily_sync_task):
        try:
            tasks.append(fn(progress))
        except Exception as exc:      # noqa: BLE001
            name = LATEST_NAME if fn is run_daily_latest_task else ERP_SYNC_NAME
            key = "daily_latest" if fn is run_daily_latest_task else "erp_daily_sync"
            detail = f"{type(exc).__name__}: {str(exc)[:300]}"
            _emit(progress, f"「{name}」执行异常：{detail}")
            tasks.append({
                "key": key, "name": name, "ok": False, "status": "failed",
                "detail": detail,
            })
    ok = all(bool(t.get("ok")) for t in tasks)
    detail = "；".join(
        f"{t.get('name')}：{'成功' if t.get('ok') else '失败'}（{t.get('detail')}）"
        for t in tasks)
    _emit(progress, f"采集任务汇总：{detail[:500]}")
    return {"ok": ok, "detail": detail[:800], "tasks": tasks}
