# -*- coding: utf-8 -*-
"""只读查询与工具清单 API。"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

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
