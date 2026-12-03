# -*- coding: utf-8 -*-
"""每日定时任务。

规则：
- 01:30 打开 9222 调试 Chrome（未运行则拉起，已运行则复用并补开站点页）。
- 01:40 同步登录态（从调试 Chrome 读赛狐 / 店小秘 Cookie 写库）。
- 02:00 触发「采集最新」。
- 服务启动时只计算下一次时间，不补跑当天已经错过的任务。
- 触发失败、任务正在运行、执行异常：只记录，不重试、不补偿。
"""
from __future__ import annotations

import os
import threading
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

_LOCK = threading.Lock()
_STOP = threading.Event()
_STARTED = False
_NEXT_RUN: Optional[datetime] = None
_LAST_TRIGGER: str = ""
_LAST_RESULT: str = ""

# 每天固定时刻执行的任务；同一天内按时间顺序执行。
JOBS: List[Dict[str, Any]] = [
    {"key": "browser", "label": "打开9222", "hour": 1, "minute": 30},
    {"key": "cookie_sync", "label": "同步登录态", "hour": 1, "minute": 40},
    {"key": "latest", "label": "采集最新", "hour": 2, "minute": 0},
]

_JOB_STATE: Dict[str, Dict[str, Any]] = {
    job["key"]: {"next_run": None, "last_trigger": "", "last_result": ""}
    for job in JOBS
}


def _log(message: str) -> None:
    print(f"[scheduler] {message}", flush=True)


def _job_target(job: Dict[str, Any], now: Optional[datetime] = None) -> datetime:
    """严格下一次 时:分；如果今天这个点已过，则返回明天同一时刻。"""
    now = now or datetime.now()
    target = now.replace(hour=int(job["hour"]), minute=int(job["minute"]),
                         second=0, microsecond=0)
    if now >= target:
        target += timedelta(days=1)
    return target


def _time_text(job: Dict[str, Any]) -> str:
    return f"{int(job['hour']):02d}:{int(job['minute']):02d}"


def next_run_at(now: Optional[datetime] = None) -> datetime:
    """兼容旧接口：返回「采集最新」的下一次执行时间。"""
    return _job_target(JOBS[-1], now)


def _run_job(job: Dict[str, Any]) -> str:
    """执行单个任务，返回结果描述；异常向上抛由调用方记录。"""
    key = job["key"]
    if key == "browser":
        from backend.cookies import open_debug_browser
        res = open_debug_browser()
        if not res.get("ok"):
            raise RuntimeError(res.get("message") or "调试 Chrome 未就绪")
        return str(res.get("message") or "调试 Chrome 已就绪")

    if key == "cookie_sync":
        from backend.api import sync_cookies
        res = sync_cookies(None)
        sites = res.get("sites") or []
        brief = " / ".join(
            f"{s.get('label') or s.get('key')} {s.get('count') or 0} 项"
            if s.get("saved") else
            f"{s.get('label') or s.get('key')}失败（{s.get('error') or '未知'}）"
            for s in sites)
        if not res.get("saved"):
            raise RuntimeError(brief or "没有读到可用的登录态")
        return brief

    if key == "latest":
        from backend.daily_probe_api import latest_start
        latest_start()
        return "started"

    raise RuntimeError(f"未知任务 {key}")


def _loop() -> None:
    global _NEXT_RUN, _LAST_TRIGGER, _LAST_RESULT
    # 短轮询而不是一次睡到第二天：电脑休眠唤醒后可重新对比真实时间。
    check_seconds = 30
    with _LOCK:
        for job in JOBS:
            _JOB_STATE[job["key"]]["next_run"] = _job_target(job)
        _NEXT_RUN = _JOB_STATE[JOBS[-1]["key"]]["next_run"]
    for job in JOBS:
        _log(f"下一次{job['label']}：{_JOB_STATE[job['key']]['next_run']:%Y-%m-%d %H:%M:%S}")

    while not _STOP.is_set():
        now = datetime.now()
        for job in JOBS:
            state = _JOB_STATE[job["key"]]
            target = state.get("next_run")
            if not target or now < target:
                continue
            # 超过 5 分钟视为错过；只记录，不补跑。
            if now > target + timedelta(minutes=5):
                state["last_trigger"] = now.strftime("%Y-%m-%d %H:%M:%S")
                state["last_result"] = f"missed：已错过 {target:%H:%M}，不补偿"
                _log(f"{job['label']}：{state['last_result']}")
            else:
                state["last_trigger"] = now.strftime("%Y-%m-%d %H:%M:%S")
                _log(f"触发定时任务：{job['label']}")
                try:
                    detail = _run_job(job)
                    state["last_result"] = "started" if not detail else f"started：{detail}"
                    _log(f"{job['label']} 已执行：{state['last_result']}")
                except Exception as exc:  # noqa: BLE001
                    # 不重试、不补偿。
                    state["last_result"] = f"failed：{type(exc).__name__}: {str(exc)[:200]}"
                    _log(f"{job['label']} 执行失败（不补偿）：{state['last_result']}")
            state["next_run"] = _job_target(job, now)
            with _LOCK:
                _NEXT_RUN = _JOB_STATE[JOBS[-1]["key"]]["next_run"]
                _LAST_TRIGGER = state["last_trigger"]
                _LAST_RESULT = state["last_result"]
            _log(f"下一次{job['label']}：{state['next_run']:%Y-%m-%d %H:%M:%S}")

        # 找到最近的待执行时间做等待；最多 30 秒醒一次。
        upcoming = [s["next_run"] for s in _JOB_STATE.values() if s.get("next_run")]
        if not upcoming:
            if _STOP.wait(check_seconds):
                return
            continue
        wait_seconds = min(check_seconds,
                           max(0.0, (min(upcoming) - datetime.now()).total_seconds()))
        if _STOP.wait(wait_seconds):
            return


def start_scheduler() -> None:
    """在 FastAPI 启动时调用；重复调用不会重复启动线程。"""
    global _STARTED
    if os.environ.get("LATEST_CRON_DISABLED", "").strip() in ("1", "true", "yes"):
        _log("LATEST_CRON_DISABLED=1，定时任务未启动")
        return
    with _LOCK:
        if _STARTED:
            return
        _STARTED = True
        _STOP.clear()
    threading.Thread(target=_loop, name="daily-latest-scheduler", daemon=True).start()


def scheduler_status() -> Dict[str, Any]:
    with _LOCK:
        jobs = []
        for job in JOBS:
            state = _JOB_STATE[job["key"]]
            jobs.append({
                "key": job["key"],
                "label": job["label"],
                "time": _time_text(job),
                "next_run": state["next_run"].strftime("%Y-%m-%d %H:%M:%S")
                if state.get("next_run") else "",
                "last_trigger": state.get("last_trigger") or "",
                "last_result": state.get("last_result") or "",
            })
        latest = _JOB_STATE[JOBS[-1]["key"]]
        return {
            "enabled": _STARTED,
            "next_run": latest["next_run"].strftime("%Y-%m-%d %H:%M:%S")
            if latest.get("next_run") else "",
            "last_trigger": latest.get("last_trigger") or "",
            "last_result": latest.get("last_result") or "",
            "timezone": datetime.now().astimezone().tzname() or "",
            "jobs": jobs,
        }
