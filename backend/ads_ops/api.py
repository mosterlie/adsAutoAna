# -*- coding: utf-8 -*-
"""广告写动作 FastAPI 入口。

只暴露业务动作，不暴露任意赛狐 URL。
"""
from __future__ import annotations

import os
import re
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from backend.ads_ops import audit, registry
from backend.ads_ops.actions import HANDLERS
from backend.ads_ops.errors import (AdsActionError, AuthError, SellerAPIError,
                                    TransportError)
from backend.ads_ops.executor import Executor
from backend.ads_ops.schema import ExecuteRequest, PreviewRequest
from backend.ads_ops.transport import SellfoxTransport

router = APIRouter(prefix="/api/ads/actions", tags=["ads-actions"])
_executor = Executor()


def _source(request: Request) -> tuple[str, str]:
    return (request.headers.get("x-ads-source") or "api",
            request.headers.get("x-ads-actor") or "")


def _error(exc: AdsActionError) -> JSONResponse:
    return JSONResponse(status_code=exc.http_status, content=exc.to_dict())


@router.get("")
def list_actions() -> Dict[str, Any]:
    data = registry.describe()
    for action in data["actions"]:
        action["implemented"] = action["name"] in HANDLERS
        # 所有动作都走 preview -> confirm_token -> execute
        action["confirm_required"] = True
    data["write_enabled"] = os.environ.get("ADS_WRITE_ENABLED", "1").lower() in (
        "1", "true", "yes", "on")
    data["l3_enabled"] = os.environ.get("ADS_L3_ENABLED", "0").lower() in (
        "1", "true", "yes", "on")
    return data


@router.post("/preview")
def preview(req: PreviewRequest, request: Request):
    source, actor = _source(request)
    try:
        return _executor.preview(req.action, req.selector, req.params,
                                 source=source, actor=actor)
    except AdsActionError as exc:
        return _error(exc)
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=500, content={
            "ok": False, "status": "internal_error",
            "message": str(exc)[:300]})


@router.post("/execute")
def execute(req: ExecuteRequest, request: Request):
    source, actor = _source(request)
    try:
        return _executor.execute(req.confirm_token, action=req.action,
                                 selector=req.selector, params=req.params,
                                 source=source, actor=actor)
    except AdsActionError as exc:
        return _error(exc)
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=500, content={
            "ok": False, "status": "internal_error",
            "message": str(exc)[:300]})


@router.get("/logs/{request_id}")
def action_log(request_id: str):
    try:
        return {"ok": True, "log": _executor.log(request_id)}
    except AdsActionError as exc:
        return _error(exc)


# ---------------------------------------------------------------------------
# 活动级否定关键词（查询页搜索词 sheet：本地标记后批量提交）
# ---------------------------------------------------------------------------
NEG_MATCH_TYPES = {"negativeExact", "negativePhrase"}
_NEG_BAD_CHARS = re.compile(r"[_|]")


class CampaignNegativeItem(BaseModel):
    keyword: str
    match_type: str = "negativeExact"
    keyword_cn: str = ""


class CampaignNegativeBatchRequest(BaseModel):
    campaign_id: str
    keywords: list[CampaignNegativeItem] = []


def _write_enabled() -> bool:
    return os.environ.get("ADS_WRITE_ENABLED", "1").lower() in (
        "1", "true", "yes", "on")


def _shop_of_campaign(campaign_id: str) -> str:
    """本地 dim_campaign 有记录时按活动取店铺，否则用默认店铺。"""
    from backend import ads_store
    try:
        conn = ads_store.get_conn()
        try:
            row = conn.execute(
                "SELECT shop_id FROM dim_campaign WHERE campaign_id=?",
                (str(campaign_id),)).fetchone()
        finally:
            conn.close()
        if row and row["shop_id"]:
            return str(row["shop_id"])
    except Exception:                       # noqa: BLE001
        pass
    return str(getattr(ads_store, "DEFAULT_SHOP_ID", "711811"))


def _list_campaign_negatives(transport: SellfoxTransport, shop_id: str,
                             campaign_id: str) -> list:
    body = {
        "orderField": "adCost", "orderType": "desc", "shopIdList": [shop_id],
        "campaignIdList": [str(campaign_id)], "groupIdList": [],
        "adType": "sp", "neType": "keyword", "neLevels": ["campaign"],
        "matchType": "", "servingStatusList": [], "startDate": None,
        "endDate": None, "neBeforeAfterDay": 30, "dataFrom": 2,
        "searchType": "exact", "searchField": "name", "searchValue": "",
        "devIds": [], "useAdvanced": False, "pageNo": 1, "pageSize": 200,
        "onlyShowImpressions": False,
    }
    resp = transport.request("gw", "multiple/neTarget/getAllNeTargetData",
                             body, encoding="json", retry=True)
    return list(((resp.get("data") or {}).get("page") or {}).get("rows") or [])


def _neg_term(raw: Any) -> str:
    return re.sub(r"\s+", " ", str(raw or "")).strip()


def _neg_term_error(term: str) -> str:
    if not term:
        return "搜索词不能为空"
    if len(term) > 80:
        return f"超过 80 字符（当前 {len(term)}）"
    if _NEG_BAD_CHARS.search(term):
        return "亚马逊不接受含 _ 或 | 的否定关键词"
    return ""


@router.post("/campaign-negative-keywords")
def campaign_negative_keywords(req: CampaignNegativeBatchRequest):
    """一次提交一个活动下的多个搜索词为活动级否定关键词。

    赛狐的 createSpCampaignNeKeywords 本身支持 neKeywords 数组，
    这里按词校验后整批提交，再按词返回结果并读回校验。
    """
    if not _write_enabled():
        return JSONResponse(status_code=403, content={
            "ok": False, "message": "写操作已关闭（ADS_WRITE_ENABLED=0）"})

    campaign_id = str(req.campaign_id or "").strip()
    if not campaign_id:
        return JSONResponse(status_code=400, content={
            "ok": False, "message": "缺少 campaign_id"})

    results: List[Dict[str, Any]] = []
    payload_items: List[Dict[str, Any]] = []
    seen: set = set()
    for raw in req.keywords or []:
        term = _neg_term(raw.keyword)
        err = _neg_term_error(term)
        if err:
            results.append({"keyword": term, "ok": False, "message": err})
            continue
        if term.lower() in seen:
            continue
        seen.add(term.lower())
        match_type = (raw.match_type if raw.match_type in NEG_MATCH_TYPES
                      else "negativeExact")
        item: Dict[str, Any] = {"keywordText": term, "matchType": match_type}
        cn = str(raw.keyword_cn or "").strip()
        if cn and cn not in {"-", "未配置"} and not cn.endswith("…"):
            item["keywordTextCn"] = cn
        payload_items.append(item)

    if not payload_items:
        return JSONResponse(status_code=400, content={
            "ok": False, "message": "没有可提交的搜索词",
            "results": results})

    shop_id = _shop_of_campaign(campaign_id)
    try:
        transport = SellfoxTransport(retries=0)
        resp = transport.request(
            "gw", "negative/createSpCampaignNeKeywords",
            {"shopId": shop_id, "campaignId": campaign_id,
             "neKeywords": payload_items},
            encoding="json", retry=False)
    except AuthError as exc:
        return JSONResponse(status_code=401, content={"ok": False,
                                                      "message": str(exc)})
    except (TransportError, SellerAPIError) as exc:
        return JSONResponse(status_code=502, content={"ok": False,
                                                      "message": str(exc)[:300],
                                                      "results": results})
    except Exception as exc:                # noqa: BLE001
        return JSONResponse(status_code=500, content={
            "ok": False, "message": str(exc)[:300], "results": results})

    data = resp.get("data") if isinstance(resp.get("data"), dict) else {}
    success = data.get("successList") or []
    errors = data.get("errMsgList") or []

    err_by_term: Dict[str, str] = {}
    generic_errors: List[str] = []
    for e in errors:
        if isinstance(e, dict):
            key = _neg_term(e.get("keywordText") or e.get("keyword")).lower()
            msg = str(e.get("errMsg") or e.get("message") or e)
            if key:
                err_by_term[key] = msg[:200]
            else:
                generic_errors.append(msg[:200])
        else:
            generic_errors.append(str(e)[:200])

    found: Optional[set] = None
    try:
        rows = _list_campaign_negatives(transport, shop_id, campaign_id)
        found = {_neg_term(r.get("keywordText")).lower() for r in rows
                 if str(r.get("state") or "enabled") != "archived"}
    except Exception:                       # noqa: BLE001
        found = None

    ok_count = 0
    for item in payload_items:
        term = item["keywordText"]
        key = term.lower()
        msg_err = err_by_term.get(key) or ("；".join(generic_errors)[:200])
        verified = found is not None and key in found
        if msg_err:
            results.append({"keyword": term, "ok": False,
                            "match_type": item["matchType"],
                            "message": msg_err})
            continue
        if found is not None and not verified:
            results.append({"keyword": term, "ok": False,
                            "match_type": item["matchType"],
                            "message": "赛狐返回成功，但读回未找到，请到赛狐确认"})
            continue
        ok_count += 1
        results.append({"keyword": term, "ok": True,
                        "match_type": item["matchType"],
                        "message": "已提交并读回确认" if found is not None
                        else "已提交（未读回）"})

    total = len(payload_items)
    ok = ok_count == total
    if ok:
        message = f"已提交 {ok_count} 个活动级否定关键词"
        if found is None:
            message += "（未能读回确认）"
    else:
        message = f"提交 {total} 个，成功 {ok_count} 个，失败 {total - ok_count} 个"
    return {"ok": ok, "message": message, "campaign_id": campaign_id,
            "total": total, "ok_count": ok_count,
            "results": results, "created": success}
