# -*- coding: utf-8 -*-
"""只读查询与工具清单 API。"""
from __future__ import annotations

import json
import os
import re
from typing import Any, Dict, List, Optional

import config
from fastapi import APIRouter
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

from backend.ads_ops.campaign_analysis import CampaignAnalysisService
from backend.ads_ops.campaign_export import build_workbook
from backend.ads_ops.campaign_groups import CampaignGroupsService
from backend.ads_ops.errors import AdsActionError
from backend.ads_ops.query import AdsQueryService
from backend.ads_ops.tool_manifest import build_manifest

router = APIRouter(prefix="/api/ads", tags=["ads-query"])
_query = AdsQueryService()


class QueryRequest(BaseModel):
    resource: str
    date_from: Optional[str] = None
    date_to: Optional[str] = None
    filters: Dict[str, Any] = Field(default_factory=dict)
    limit: int = Field(default=200, ge=1, le=1000)
    offset: int = Field(default=0, ge=0)


class CampaignAnalysisRequest(BaseModel):
    campaign_id: str
    date_from: str
    date_to: str
    target_acos: float = Field(default=35.0, gt=0, le=500)


@router.get("/tools")
def tools() -> Dict[str, Any]:
    return build_manifest()


@router.get("/tools/actions")
def action_catalog(action: str = "") -> Dict[str, Any]:
    manifest = build_manifest()
    rows = manifest["actions"]
    if action:
        rows = [x for x in rows if x["name"] == action]
    return {"ok": True, "count": len(rows), "actions": rows}


@router.get("/campaigns")
def local_campaigns() -> Dict[str, Any]:
    rows = CampaignAnalysisService().campaigns()
    return {"ok": True, "count": len(rows), "rows": rows}


class TermApplyRequest(BaseModel):
    campaign_id: str
    terms: List[str] = []
    bid_overrides: Dict[str, float] = {}


@router.post("/term-apply/preview")
def term_apply_preview(req: TermApplyRequest):
    """按页面标记生成处置指令（只读，不写赛狐）。"""
    from backend.ads_ops import term_apply
    if not req.terms:
        return JSONResponse(status_code=400, content={"ok": False,
                                                      "message": "未选择搜索词"})
    try:
        return term_apply.build_preview(req.campaign_id, req.terms)
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=500, content={
            "ok": False, "message": f"{type(exc).__name__}: {str(exc)[:300]}"})


@router.post("/term-apply/execute")
def term_apply_execute(req: TermApplyRequest):
    """确认后执行：新增/更新否定与关键词，逐条返回结果。"""
    from backend.ads_ops import term_apply
    if not req.terms:
        return JSONResponse(status_code=400, content={"ok": False,
                                                      "message": "未选择搜索词"})
    try:
        return term_apply.execute(req.campaign_id, req.terms, req.bid_overrides)
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=500, content={
            "ok": False, "message": f"{type(exc).__name__}: {str(exc)[:300]}"})


_ASIN_SCAN_ALIAS = {"full": "asin_scan_pickle_net",
                    "top3": "asin_scan_top3", "top10": "asin_scan_top10"}


def _scan_path(key: str):
    k = _ASIN_SCAN_ALIAS.get(key, key)
    if not re.fullmatch(r"[A-Za-z0-9_\-]+", k or ""):
        return None, k
    return os.path.join(config.DATA_DIR, k + ".json"), k


@router.get("/asin-scans")
def asin_scan_list() -> Dict[str, Any]:
    """可用的搜索数据源列表（含查询词、页码、商品数、时间）。"""
    out = []
    try:
        names = sorted(os.listdir(config.DATA_DIR))
    except Exception:  # noqa: BLE001
        names = []
    for fn in names:
        if not (fn.startswith("asin_scan") and fn.endswith(".json")):
            continue
        path = os.path.join(config.DATA_DIR, fn)
        item = {"key": fn[:-5], "query": "", "page": 1, "products": 0,
                "scanned_at": "", "done": False, "size": os.path.getsize(path)}
        try:
            with open(path, encoding="utf-8") as f:
                d = json.load(f)
            item.update(query=d.get("query") or "", page=d.get("page") or 1,
                        products=len(d.get("products") or []),
                        scanned_at=d.get("finished_at") or d.get("scanned_at") or "",
                        done=bool(d.get("done")))
        except Exception:  # noqa: BLE001
            pass
        out.append(item)
    out.sort(key=lambda x: x.get("scanned_at") or "", reverse=True)
    return {"ok": True, "datasets": out}


@router.get("/asin-scan")
def asin_scan_result(dataset: str = "full") -> Dict[str, Any]:
    """搜索结果 ASIN 扫描结果（商品 + 全部兄弟 ASIN）。"""
    path, key = _scan_path(dataset)
    if not path or not os.path.exists(path):
        return JSONResponse(status_code=404, content={
            "ok": False, "message": f"数据源不存在：{dataset}"})
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=500, content={
            "ok": False, "message": f"读取结果失败：{exc}"})


@router.delete("/asin-scan")
def asin_scan_delete(dataset: str) -> Dict[str, Any]:
    """删除一个搜索数据源文件。"""
    path, key = _scan_path(dataset)
    if not path or not os.path.exists(path):
        return JSONResponse(status_code=404, content={"ok": False, "message": "数据源不存在"})
    try:
        os.remove(path)
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=500, content={"ok": False, "message": f"删除失败：{exc}"})
    return {"ok": True, "deleted": key}


@router.get("/asin-group")
def asin_group(asin: str) -> Dict[str, Any]:
    """按 ASIN 查在线产品里的父体及其全部子 ASIN。"""
    asin = str(asin or "").strip().upper()
    if len(asin) != 10:
        return JSONResponse(status_code=400, content={"ok": False, "message": "请输入 10 位 ASIN"})
    from backend import ads_store
    conn = ads_store.get_conn()
    try:
        row = conn.execute(
            "SELECT asin, sku, title, main_image, parent_asin, raw_json, online_status "
            "FROM online_products WHERE asin=?", (asin,)).fetchone()
        if not row:
            return JSONResponse(status_code=404,
                                content={"ok": False, "message": f"在线产品中没有 {asin}"})
        parent = (row["parent_asin"] or row["asin"]).upper()
        members = conn.execute(
            "SELECT asin, sku, title, main_image, parent_asin, raw_json, online_status "
            "FROM online_products WHERE parent_asin=? OR asin=? ORDER BY asin",
            (parent, parent)).fetchall()
        if not members:
            members = [row]
    finally:
        conn.close()

    def raw_of(r):
        try:
            return json.loads(r["raw_json"] or "{}")
        except Exception:  # noqa: BLE001
            return {}

    def price_of(raw):
        for k in ("listingPrice", "standardPrice", "landedPrice"):
            v = raw.get(k)
            try:
                f = float(v)
            except (TypeError, ValueError):
                continue
            if f > 0:
                return f"¥{f:,.0f}"
        return ""

    def dims_of(r, raw):
        vs = raw.get("variationStrMap") or {}
        if isinstance(vs, dict) and vs:
            vals = [str(v).strip() for v in vs.values() if str(v or "").strip()]
            if vals:
                return " / ".join(vals)
        sku = str(r["sku"] or "")
        return sku.split("-", 1)[1] if "-" in sku else ""

    items = []
    for r in members:
        raw = raw_of(r)
        items.append({
            "asin": r["asin"], "sku": r["sku"] or "",
            "dims": dims_of(r, raw),
            "title": r["title"] or "", "price": price_of(raw),
            "image": raw.get("mainBigImage") or r["main_image"] or "",
            "parent": parent, "brand": raw.get("amazonBrand") or "",
            "status": r["online_status"] or "",
            "is_main": r["asin"] == asin,
        })
    items.sort(key=lambda x: (x["asin"] != asin, x["asin"]))
    main = next((x for x in items if x["is_main"]), items[0])
    return {"ok": True, "asin": asin, "parent": parent, "brand": main["brand"],
            "items": items, "count": len(items)}


class RankFetchRequest(BaseModel):
    campaign: str
    max_page: int = 2
    limit: int = 80


@router.post("/term-rank/fetch")
def term_rank_fetch(req: RankFetchRequest):
    """录入活动后自动抓取该活动搜索词的广告位/自然位（后台任务）。"""
    from backend.ads_ops import term_rank_fetch as svc
    if not str(req.campaign or "").strip():
        return JSONResponse(status_code=400, content={"ok": False,
                                                      "message": "请输入活动名称或 ID"})
    return svc.start(req.campaign, req.max_page, req.limit)


@router.get("/term-rank/job/{job_id}")
def term_rank_job(job_id: str):
    from backend.ads_ops import term_rank_fetch as svc
    return svc.get(job_id)


@router.get("/term-ranks")
def term_ranks(campaign_id: str = "") -> Dict[str, Any]:
    """搜索词排名快照（每个活动+词取最近一次），附带本地处置计划。"""
    from urllib.parse import quote

    from backend import ads_store
    rows = ads_store.term_ranks_latest(campaign_id)
    plans = ads_store.get_term_plans(campaign_id)
    for r in rows:
        r["amazon_url"] = ("https://www.amazon.co.jp/s?k="
                           + quote(str(r.get("term") or "")))
        p = plans.get((r["campaign_id"], r["term"])) or {}
        plan = {k: int(p.get(k) or 0) for k in ads_store.PLAN_BOOL_FIELDS}
        plan["remark"] = str(p.get("remark") or "")
        r["plan"] = plan
    return {"ok": True, "campaigns": ads_store.term_rank_campaigns(),
            "items": rows, "count": len(rows),
            "fetched_at": max((r.get("fetched_at") or "" for r in rows), default="")}


class TermPlanRequest(BaseModel):
    campaign_id: str
    term: str
    field: str
    value: Any = None


@router.post("/term-plan")
def save_term_plan(req: TermPlanRequest):
    """保存单个词的处置计划（自动/手动否定与匹配方式），不写入赛狐。"""
    from backend import ads_store
    try:
        row = ads_store.set_term_plan(req.campaign_id, req.term, req.field, req.value)
    except ValueError as exc:
        return JSONResponse(status_code=400, content={"ok": False,
                                                      "message": str(exc)})
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=500, content={"ok": False,
                                                      "message": str(exc)[:300]})
    return {"ok": True, "plan": row}


@router.get("/campaign-groups")
def live_campaign_groups(refresh: bool = False):
    """赛狐实时全部活动 + 广告组（用于总览，不依赖本地采集覆盖）。"""
    try:
        data = CampaignGroupsService().load(refresh=refresh)
        return {"ok": True, **data}
    except AdsActionError as exc:
        return JSONResponse(status_code=exc.http_status, content=exc.to_dict())
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=500, content={
            "ok": False, "status": "campaign_groups_error",
            "message": str(exc)[:300]})


@router.post("/campaign-analysis")
def campaign_analysis(req: CampaignAnalysisRequest):
    try:
        return CampaignAnalysisService().analyze(
            req.campaign_id, req.date_from, req.date_to, req.target_acos)
    except AdsActionError as exc:
        return JSONResponse(status_code=exc.http_status, content=exc.to_dict())
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=500, content={
            "ok": False, "status": "analysis_error", "message": str(exc)[:300]})


@router.post("/campaign-analysis/export")
def campaign_analysis_export(req: CampaignAnalysisRequest):
    try:
        analysis = CampaignAnalysisService().analyze(
            req.campaign_id, req.date_from, req.date_to, req.target_acos)
        stream = build_workbook(analysis)
        filename = f"campaign_analysis_{req.campaign_id}_{req.date_from}_{req.date_to}.xlsx"
        return StreamingResponse(
            stream,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'})
    except AdsActionError as exc:
        return JSONResponse(status_code=exc.http_status, content=exc.to_dict())
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=500, content={
            "ok": False, "status": "export_error", "message": str(exc)[:300]})


@router.post("/query")
def query(req: QueryRequest):
    try:
        return _query.query(
            resource=req.resource, date_from=req.date_from, date_to=req.date_to,
            filters=req.filters, limit=req.limit, offset=req.offset)
    except AdsActionError as exc:
        return JSONResponse(status_code=exc.http_status, content=exc.to_dict())
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=500, content={
            "ok": False, "status": "query_error", "message": str(exc)[:300]})
