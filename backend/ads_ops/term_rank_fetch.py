# -*- coding: utf-8 -*-
"""按活动抓取搜索词排名（广告位 + 自然位），写入 fact_term_rank。

流程（与人工分析一致）：
1. 用活动名/ID 解析活动
2. 从 fact_search_term 取该活动搜索词（按点击降序）
3. 读赛狐实时投放产品 ASIN，并扩展到同父体全部子体
4. 逐词抓亚马逊前 N 页，记录最佳广告位与最佳自然位
5. 写入快照，页面即可查询

任务在后台线程执行，前端轮询进度。
"""
from __future__ import annotations

import threading
import time
from typing import Any, Dict, List, Optional

import config
from backend import ads_store, amazon
from backend.ads_ops.resolver import Resolver
from backend.ads_ops.transport import SellfoxTransport

JOBS: Dict[str, Dict[str, Any]] = {}
_LOCK = threading.Lock()
_ACTIVE: Optional[str] = None


def _now() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


def resolve_campaign(ref: str) -> Optional[Dict[str, Any]]:
    ref = str(ref or "").strip()
    if not ref:
        return None
    conn = ads_store.get_conn()
    ads_store.init(conn)
    try:
        row = conn.execute(
            "SELECT campaign_id, name FROM dim_campaign WHERE campaign_id=? OR name=?",
            (ref, ref)).fetchone()
        if not row:
            row = conn.execute(
                "SELECT campaign_id, name FROM dim_campaign WHERE name LIKE ? LIMIT 1",
                (f"%{ref}%",)).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def _terms(campaign_id: str, limit: int) -> List[Dict[str, Any]]:
    conn = ads_store.get_conn()
    ads_store.init(conn)
    try:
        return [dict(r) for r in conn.execute(
            """SELECT term, SUM(clicks) AS clicks, ROUND(SUM(cost), 2) AS cost,
                      SUM(orders) AS orders
               FROM fact_search_term
               WHERE campaign_id=? AND query_type='keyword' AND scope='campaign'
               GROUP BY term
               ORDER BY clicks DESC, cost DESC
               LIMIT ?""", (str(campaign_id), int(limit)))]
    finally:
        conn.close()


def _live_asins(campaign_id: str) -> List[str]:
    """优先赛狐实时投放产品；失败时退回本地投放产品 / 活动名里的 ASIN。"""
    try:
        resolver = Resolver(SellfoxTransport())
        rows = resolver.list_ad_products(campaign_id)
        asins = [str(r.get("asin") or "").strip().upper() for r in rows
                 if str(r.get("state") or "enabled") != "archived"]
        asins = [a for a in asins if a]
        if asins:
            return asins
    except Exception:  # noqa: BLE001
        pass
    conn = ads_store.get_conn()
    ads_store.init(conn)
    try:
        rows = conn.execute(
            "SELECT asin FROM dim_campaign_product WHERE campaign_id=?",
            (str(campaign_id),)).fetchall()
        asins = [str(r["asin"]).upper() for r in rows if r["asin"]]
        if asins:
            return asins
        row = conn.execute("SELECT name FROM dim_campaign WHERE campaign_id=?",
                           (str(campaign_id),)).fetchone()
    finally:
        conn.close()
    if row and row["name"]:
        import re
        found = re.findall(r"B0[A-Z0-9]{8}", str(row["name"]).upper())
        return found[:1]
    return []


def _family(asins: List[str]) -> set:
    """扩展到同父体全部子体 + 父体本身。"""
    out = {a.upper() for a in asins}
    if not out:
        return out
    conn = ads_store.get_conn()
    ads_store.init(conn)
    try:
        marks = ",".join("?" * len(out))
        parents = set()
        for table in ("online_products", "dim_product"):
            try:
                rows = conn.execute(
                    f"SELECT asin, parent_asin FROM {table} "
                    f"WHERE asin IN ({marks})", tuple(out)).fetchall()
            except Exception:  # noqa: BLE001
                continue
            for r in rows:
                if r["parent_asin"]:
                    parents.add(str(r["parent_asin"]).upper())
        # 给定的 ASIN 本身可能就是父体：把它们也当父体查一次子体
        parents |= {a for a in out}
        if parents:
            out |= parents
            pmarks = ",".join("?" * len(parents))
            for table in ("online_products", "dim_product"):
                try:
                    rows = conn.execute(
                        f"SELECT asin FROM {table} WHERE parent_asin IN ({pmarks})",
                        tuple(parents)).fetchall()
                except Exception:  # noqa: BLE001
                    continue
                out |= {str(r["asin"]).upper() for r in rows if r["asin"]}
        return out
    finally:
        conn.close()


def _scan(term: str, our_asins: set, max_page: int) -> Dict[str, Any]:
    hits: List[Dict[str, Any]] = []
    scanned = 0
    for page in range(1, max_page + 1):
        url = amazon.search_url(term) + (f"&page={page}" if page > 1 else "")
        amazon.acquire_lock()
        try:
            amazon.pace()
            res = amazon._live_fetch(term, url, config.CDP_URL, 0, False, 45000, "co.jp")
        finally:
            amazon.release_lock()
        if res.get("blocked"):
            return {"hits": hits, "pages_scanned": scanned, "blocked": True}
        items = res.get("items") or []
        ads = [x for x in items if x.get("sponsored")]
        for x in items:
            if str(x.get("asin") or "").upper() in our_asins:
                idx = [j for j, a in enumerate(ads, 1) if a is x]
                hits.append({"page": page, "position": x.get("position"),
                             "ad_index": idx[0] if idx else None,
                             "sponsored": bool(x.get("sponsored")),
                             "asin": x.get("asin"), "price": x.get("price_value")})
        scanned = page
        if hits:
            break
    return {"hits": hits, "pages_scanned": scanned, "blocked": False}


def _run(job_id: str, ref: str, max_page: int, limit: int) -> None:
    global _ACTIVE
    job = JOBS[job_id]
    try:
        camp = resolve_campaign(ref)
        if not camp:
            job.update(status="error", error=f"未找到活动：{ref}")
            return
        job["campaign"] = camp
        terms = _terms(camp["campaign_id"], limit)
        if not terms:
            job.update(status="error",
                       error=f"活动 {camp['name']} 没有搜索词数据，请先采集搜索词报表")
            return
        job["total"] = len(terms)
        our = _family(_live_asins(camp["campaign_id"]))
        job["asins"] = sorted(our)
        if not our:
            job.update(status="error", error="未取到该活动的投放 ASIN（赛狐无投放产品且本地无记录）")
            return

        fetched_at = _now()
        rows: List[Dict[str, Any]] = []
        for i, t in enumerate(terms, 1):
            term = str(t["term"])
            job["current"] = term
            try:
                res = _scan(term, our, max_page)
            except Exception as exc:  # noqa: BLE001
                job.update(status="error",
                           error=f"抓取 {term} 失败：{type(exc).__name__}: {str(exc)[:160]}")
                return
            hits = res["hits"]
            ads = sorted([h for h in hits if h.get("sponsored")],
                         key=lambda h: (h["page"], h["position"] or 999))
            orgs = sorted([h for h in hits if not h.get("sponsored")],
                          key=lambda h: (h["page"], h["position"] or 999))
            main = ads[0] if ads else (orgs[0] if orgs else None)
            best_org = orgs[0] if orgs else None
            rows.append({
                "term": term, "clicks": t.get("clicks"), "cost": t.get("cost"),
                "orders": t.get("orders"),
                "asin": main["asin"] if main else "",
                "page": main["page"] if main else None,
                "position": main["position"] if main else None,
                "ad_index": main["ad_index"] if main else None,
                "sponsored": bool(main and main.get("sponsored")),
                "organic_page": best_org["page"] if best_org else None,
                "organic_position": best_org["position"] if best_org else None,
                "organic_asin": best_org["asin"] if best_org else "",
                "price": main.get("price") if main else None,
                "pages_scanned": res["pages_scanned"],
            })
            job["done"] = i
            job["found"] = sum(1 for x in rows if x["page"])
            if res.get("blocked"):
                job.update(status="error",
                           error="亚马逊触发人机校验，已停止。请稍后重试或减少词数")
                ads_store.write_term_ranks(camp["campaign_id"], fetched_at, rows)
                return
            time.sleep(1.0)

        ads_store.write_term_ranks(camp["campaign_id"], fetched_at, rows)
        job.update(status="done", fetched_at=fetched_at,
                   summary={"terms": len(rows),
                            "with_position": sum(1 for x in rows if x["page"]),
                            "with_organic": sum(1 for x in rows if x["organic_position"])})
    except Exception as exc:  # noqa: BLE001
        job.update(status="error", error=f"{type(exc).__name__}: {str(exc)[:200]}")
    finally:
        with _LOCK:
            if _ACTIVE == job_id:
                _ACTIVE = None


def start(ref: str, max_page: int = 2, limit: int = 80) -> Dict[str, Any]:
    global _ACTIVE
    with _LOCK:
        if _ACTIVE and JOBS.get(_ACTIVE, {}).get("status") == "running":
            return {"ok": False, "message": "已有抓取任务在运行，请等待完成"}
        job_id = f"rk{int(time.time() * 1000)}"
        JOBS[job_id] = {"id": job_id, "status": "running", "campaign": None,
                        "total": 0, "done": 0, "found": 0, "current": "",
                        "error": "", "started": time.time(),
                        "asins": [], "summary": None, "fetched_at": ""}
        _ACTIVE = job_id
    threading.Thread(target=_run, args=(job_id, ref, max(1, int(max_page)),
                                        max(1, int(limit))), daemon=True).start()
    return {"ok": True, "job_id": job_id}


def get(job_id: str) -> Dict[str, Any]:
    job = JOBS.get(job_id)
    if not job:
        return {"ok": False, "message": "任务不存在"}
    out = dict(job)
    out["ok"] = True
    out["elapsed"] = round(time.time() - job["started"], 1)
    return out
