# -*- coding: utf-8 -*-
"""登陆账号配置（多套）+ 自动采集执行记录

每套配置 = 赛狐账号密码 + 店小秘账号密码，可启用/停用，允许多套填相同账号。
自动采集记录：
  auto_collect_runs       每次自动采集批次（时间/触发方式/成功失败套数）
  auto_collect_set_runs   批次下每套账号的登陆/采集/退出明细
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Body, HTTPException

router = APIRouter(prefix="/api/login-accounts")

SCHEMA = """
CREATE TABLE IF NOT EXISTS login_account_sets (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    name          TEXT NOT NULL DEFAULT '',
    sellfox_user  TEXT NOT NULL DEFAULT '',
    sellfox_pass  TEXT NOT NULL DEFAULT '',
    dxm_user      TEXT NOT NULL DEFAULT '',
    dxm_pass      TEXT NOT NULL DEFAULT '',
    enabled       INTEGER NOT NULL DEFAULT 1,
    created_at    TEXT,
    updated_at    TEXT
);
CREATE TABLE IF NOT EXISTS auto_collect_runs (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at      TEXT,
    finished_at     TEXT,
    trigger_source  TEXT DEFAULT '',
    status          TEXT DEFAULT 'running',
    total_sets      INTEGER DEFAULT 0,
    success_sets    INTEGER DEFAULT 0,
    failed_sets     INTEGER DEFAULT 0,
    message         TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS auto_collect_set_runs (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id              INTEGER NOT NULL,
    set_id              INTEGER,
    set_name            TEXT DEFAULT '',
    sellfox_user        TEXT DEFAULT '',
    dxm_user            TEXT DEFAULT '',
    started_at          TEXT,
    finished_at         TEXT,
    status              TEXT DEFAULT '',
    login_sellfox_ok    INTEGER,
    login_sellfox_msg   TEXT DEFAULT '',
    login_dxm_ok        INTEGER,
    login_dxm_msg       TEXT DEFAULT '',
    sync_ok             INTEGER,
    sync_msg            TEXT DEFAULT '',
    collect_status      TEXT DEFAULT '',
    collect_msg         TEXT DEFAULT '',
    logout_sellfox_ok   INTEGER,
    logout_sellfox_msg  TEXT DEFAULT '',
    logout_dxm_ok       INTEGER,
    logout_dxm_msg      TEXT DEFAULT '',
    result_json         TEXT DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_auto_set_runs_run
    ON auto_collect_set_runs(run_id);
CREATE TABLE IF NOT EXISTS auto_collect_logs (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id      INTEGER NOT NULL DEFAULT 0,
    set_name    TEXT NOT NULL DEFAULT '',
    created_at  TEXT NOT NULL DEFAULT '',
    message     TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_auto_collect_logs_run
    ON auto_collect_logs(run_id, id);
"""


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _connect() -> sqlite3.Connection:
    from backend import database as db
    conn = db.get_conn()
    conn.executescript(SCHEMA)
    return conn


def _row_item(row: sqlite3.Row) -> Dict[str, Any]:
    return {
        "id": int(row["id"]),
        "name": row["name"] or "",
        "sellfox_user": row["sellfox_user"] or "",
        "sellfox_pass": row["sellfox_pass"] or "",
        "dxm_user": row["dxm_user"] or "",
        "dxm_pass": row["dxm_pass"] or "",
        "enabled": bool(row["enabled"]),
        "created_at": row["created_at"] or "",
        "updated_at": row["updated_at"] or "",
    }


# ───────────────────────── 配置 CRUD ─────────────────────────

def list_login_accounts(enabled_only: bool = False) -> List[Dict[str, Any]]:
    conn = _connect()
    try:
        sql = "SELECT * FROM login_account_sets"
        if enabled_only:
            sql += " WHERE enabled=1"
        sql += " ORDER BY id ASC"
        return [_row_item(r) for r in conn.execute(sql).fetchall()]
    finally:
        conn.close()


def get_login_account(set_id: int) -> Optional[Dict[str, Any]]:
    conn = _connect()
    try:
        row = conn.execute("SELECT * FROM login_account_sets WHERE id=?",
                           (int(set_id),)).fetchone()
        return _row_item(row) if row else None
    finally:
        conn.close()


def _bool_val(v: Any, default: bool = True) -> int:
    if v is None:
        return 1 if default else 0
    if isinstance(v, str):
        return 0 if v.strip().lower() in ("0", "false", "off", "no", "") else 1
    return 1 if v else 0


def save_login_account(payload: Dict[str, Any]) -> Dict[str, Any]:
    set_id = payload.get("id")
    try:
        set_id = int(set_id) if set_id not in (None, "", 0, "0") else 0
    except (TypeError, ValueError):
        raise ValueError("id 不合法")
    name = str(payload.get("name") or "").strip()[:60]
    sellfox_user = str(payload.get("sellfox_user") or "").strip()
    sellfox_pass = str(payload.get("sellfox_pass") or "")
    dxm_user = str(payload.get("dxm_user") or "").strip()
    dxm_pass = str(payload.get("dxm_pass") or "")
    if not sellfox_user or not sellfox_pass or not dxm_user or not dxm_pass:
        raise ValueError("赛狐账号、赛狐密码、店小秘账号、店小秘密码均不能为空")
    enabled = _bool_val(payload.get("enabled", True))
    now = _now()
    conn = _connect()
    try:
        if set_id:
            row = conn.execute("SELECT * FROM login_account_sets WHERE id=?",
                               (set_id,)).fetchone()
            if not row:
                raise ValueError("账号配置不存在")
            if not name:
                name = row["name"] or f"账号套{set_id}"
            conn.execute(
                "UPDATE login_account_sets SET name=?, sellfox_user=?, "
                "sellfox_pass=?, dxm_user=?, dxm_pass=?, enabled=?, updated_at=? "
                "WHERE id=?",
                (name, sellfox_user, sellfox_pass, dxm_user, dxm_pass,
                 enabled, now, set_id))
            conn.commit()
            new_id = set_id
        else:
            cur = conn.execute(
                "INSERT INTO login_account_sets(name, sellfox_user, sellfox_pass, "
                "dxm_user, dxm_pass, enabled, created_at, updated_at) "
                "VALUES(?,?,?,?,?,?,?,?)",
                (name, sellfox_user, sellfox_pass, dxm_user, dxm_pass,
                 enabled, now, now))
            new_id = int(cur.lastrowid)
            if not name:
                name = f"账号套{new_id}"
                conn.execute("UPDATE login_account_sets SET name=? WHERE id=?",
                             (name, new_id))
            conn.commit()
    finally:
        conn.close()
    return get_login_account(new_id) or {}


def toggle_login_account(set_id: int, enabled: Any) -> Dict[str, Any]:
    val = _bool_val(enabled, default=False)
    now = _now()
    conn = _connect()
    try:
        cur = conn.execute(
            "UPDATE login_account_sets SET enabled=?, updated_at=? WHERE id=?",
            (val, now, int(set_id)))
        conn.commit()
        if cur.rowcount == 0:
            raise ValueError("账号配置不存在")
    finally:
        conn.close()
    return get_login_account(set_id) or {}


def delete_login_account(set_id: int) -> bool:
    conn = _connect()
    try:
        cur = conn.execute("DELETE FROM login_account_sets WHERE id=?",
                           (int(set_id),))
        conn.commit()
        return cur.rowcount > 0
    finally:
        conn.close()


# ───────────────────────── 自动采集记录读写 ─────────────────────────

def create_auto_run(trigger_source: str) -> int:
    conn = _connect()
    try:
        cur = conn.execute(
            "INSERT INTO auto_collect_runs(started_at, trigger_source, status, message) "
            "VALUES(?,?,?,?)",
            (_now(), trigger_source, "running", ""))
        conn.commit()
        return int(cur.lastrowid)
    finally:
        conn.close()


def update_auto_run(run_id: int, **fields: Any) -> None:
    allowed = ("finished_at", "status", "total_sets", "success_sets",
               "failed_sets", "message")
    pairs = [(k, fields[k]) for k in fields if k in allowed]
    if not run_id or not pairs:
        return
    conn = _connect()
    try:
        conn.execute(
            "UPDATE auto_collect_runs SET " + ", ".join(f"{k}=?" for k, _ in pairs)
            + " WHERE id=?",
            [v for _, v in pairs] + [int(run_id)])
        conn.commit()
    finally:
        conn.close()


def record_auto_set_run(run_id: int, cfg: Dict[str, Any],
                        started_at: str, finished_at: str,
                        summary: Dict[str, Any],
                        result: Dict[str, Any]) -> int:
    """记录一套账号本次的登录 / 采集 / 退出情况"""
    raw_json = json.dumps(result, ensure_ascii=False, default=str)
    if len(raw_json) > 200000:
        raw_json = raw_json[:200000]
    conn = _connect()
    try:
        cur = conn.execute(
            "INSERT INTO auto_collect_set_runs("
            "run_id, set_id, set_name, sellfox_user, dxm_user, started_at, "
            "finished_at, status, login_sellfox_ok, login_sellfox_msg, "
            "login_dxm_ok, login_dxm_msg, sync_ok, sync_msg, "
            "collect_status, collect_msg, logout_sellfox_ok, logout_sellfox_msg, "
            "logout_dxm_ok, logout_dxm_msg, result_json) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (int(run_id), cfg.get("id"), cfg.get("name") or "",
             cfg.get("sellfox_user") or "", cfg.get("dxm_user") or "",
             started_at, finished_at, summary.get("status") or "",
             summary.get("login_sellfox_ok"), summary.get("login_sellfox_msg") or "",
             summary.get("login_dxm_ok"), summary.get("login_dxm_msg") or "",
             summary.get("sync_ok"), summary.get("sync_msg") or "",
             summary.get("collect_status") or "", summary.get("collect_msg") or "",
             summary.get("logout_sellfox_ok"), summary.get("logout_sellfox_msg") or "",
             summary.get("logout_dxm_ok"), summary.get("logout_dxm_msg") or "",
             raw_json))
        conn.commit()
        return int(cur.lastrowid)
    finally:
        conn.close()


def list_auto_runs(limit: int = 20) -> List[Dict[str, Any]]:
    conn = _connect()
    try:
        runs = conn.execute(
            "SELECT * FROM auto_collect_runs ORDER BY id DESC LIMIT ?",
            (max(1, min(int(limit), 100)),)).fetchall()
        out: List[Dict[str, Any]] = []
        for run in runs:
            run_id = int(run["id"])
            sets = conn.execute(
                "SELECT * FROM auto_collect_set_runs WHERE run_id=? ORDER BY id ASC",
                (run_id,)).fetchall()
            set_items: List[Dict[str, Any]] = []
            for s in sets:
                item = dict(s)
                item.pop("result_json", None)
                for k in ("login_sellfox_ok", "login_dxm_ok", "sync_ok",
                          "logout_sellfox_ok", "logout_dxm_ok"):
                    if item.get(k) is not None:
                        item[k] = bool(item.get(k))
                set_items.append(item)
            r = dict(run)
            r["sets"] = set_items
            out.append(r)
        return out
    finally:
        conn.close()


# ───────────────────────── 自动采集详细进度日志 ─────────────────────────

def add_auto_log(run_id: int, message: str, set_name: str = "",
                 created_at: str = "") -> int:
    """追加一条自动采集执行日志 (供详情弹窗滚动实时展示)"""
    if not run_id:
        return 0
    text = str(message or "").strip()[:1500]
    if not text:
        return 0
    conn = _connect()
    try:
        cur = conn.execute(
            "INSERT INTO auto_collect_logs(run_id, set_name, created_at, message) "
            "VALUES(?,?,?,?)",
            (int(run_id), str(set_name or "")[:120], created_at or _now(), text))
        conn.commit()
        return int(cur.lastrowid)
    finally:
        conn.close()


def list_auto_logs(run_id: int, after_id: int = 0, limit: int = 500) -> Dict[str, Any]:
    """按批次读取详细日志; after_id 用于前端增量拉取新行"""
    rid = int(run_id or 0)
    after = int(after_id or 0)
    limit = max(1, min(int(limit or 500), 1000))
    conn = _connect()
    try:
        rows = conn.execute(
            "SELECT id, run_id, set_name, created_at, message FROM auto_collect_logs "
            "WHERE run_id = ? AND id > ? ORDER BY id ASC LIMIT ?",
            (rid, after, limit)).fetchall()
        items = [dict(r) for r in rows]
        last_id = int(items[-1]["id"]) if items else after
        total = conn.execute(
            "SELECT COUNT(1) AS c FROM auto_collect_logs WHERE run_id = ?",
            (rid,)).fetchone()["c"]
        return {"run_id": rid, "items": items, "last_id": last_id,
                "total": int(total or 0)}
    finally:
        conn.close()


# ───────────────────────── HTTP API ─────────────────────────

@router.get("/list")
def api_list() -> Dict[str, Any]:
    return {"items": list_login_accounts(enabled_only=False)}


@router.post("/save")
def api_save(payload: Dict[str, Any] = Body(...)) -> Dict[str, Any]:
    try:
        item = save_login_account(payload)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"ok": True, "item": item}


@router.post("/toggle")
def api_toggle(payload: Dict[str, Any] = Body(...)) -> Dict[str, Any]:
    try:
        item = toggle_login_account(int(payload.get("id") or 0),
                                    payload.get("enabled"))
    except (TypeError, ValueError) as e:
        raise HTTPException(400, str(e))
    return {"ok": True, "item": item}


@router.post("/delete")
def api_delete(payload: Dict[str, Any] = Body(...)) -> Dict[str, Any]:
    try:
        ok = delete_login_account(int(payload.get("id") or 0))
    except (TypeError, ValueError) as e:
        raise HTTPException(400, str(e))
    if not ok:
        raise HTTPException(404, "账号配置不存在")
    return {"ok": True}
