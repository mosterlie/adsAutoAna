# -*- coding: utf-8 -*-
"""搜索词处置：把页面标记（自动/手动 × 匹配/否定 × 精准/词组）落到两个广告活动。

流程：
1. preview：读当前状态（活动级否定、手动活动关键词），生成「新增/更新/跳过」指令，不写。
2. execute：按同样的规则重新计算后执行，逐条返回结果。

更新策略：
* 否定词存量匹配方式不一致 → 先建新词，成功后再归档旧词（避免中途失败丢掉覆盖）。
* 关键词存量匹配方式不一致 → 同样先建新建，再归档旧关键词。
"""
from __future__ import annotations

import os
import re
from datetime import date
from typing import Any, Dict, List, Optional

from backend import ads_store
from backend.ads_ops.errors import (AuthError, SellerAPIError, TransportError)
from backend.ads_ops.transport import SellfoxTransport

NEG_LABELS = {"negativeExact": "否定精准", "negativePhrase": "否定词组"}
KW_LABELS = {"broad": "广泛", "phrase": "词组", "exact": "精准"}
MARK_FIELDS = [
    ("auto_neg_exact", "自动·否定精准"), ("auto_neg_phrase", "自动·否定词组"),
    ("manual_match_ad", "手动·匹配·广泛"), ("manual_match_phrase", "手动·匹配·词组"),
    ("manual_match_exact", "手动·匹配·精准"),
    ("manual_neg_exact", "手动·否定精准"), ("manual_neg_phrase", "手动·否定词组"),
]
_BAD_CHARS = re.compile(r"[_|]")


def write_enabled() -> bool:
    return os.environ.get("ADS_WRITE_ENABLED", "1").lower() in (
        "1", "true", "yes", "on")


def _shop_of_campaign(campaign_id: str) -> str:
    try:
        conn = ads_store.get_conn()
        try:
            row = conn.execute("SELECT shop_id FROM dim_campaign WHERE campaign_id=?",
                               (str(campaign_id),)).fetchone()
        finally:
            conn.close()
        if row and row["shop_id"]:
            return str(row["shop_id"])
    except Exception:  # noqa: BLE001
        pass
    return "711811"


def _campaign_name(campaign_id: str) -> str:
    try:
        conn = ads_store.get_conn()
        try:
            row = conn.execute("SELECT name FROM dim_campaign WHERE campaign_id=?",
                               (str(campaign_id),)).fetchone()
        finally:
            conn.close()
        if row and row["name"]:
            return str(row["name"])
    except Exception:  # noqa: BLE001
        pass
    return str(campaign_id)


def _find_campaign(name: str) -> str:
    try:
        conn = ads_store.get_conn()
        try:
            row = conn.execute("SELECT campaign_id FROM dim_campaign WHERE name=?",
                               (name,)).fetchone()
        finally:
            conn.close()
        if row and row["campaign_id"]:
            return str(row["campaign_id"])
    except Exception:  # noqa: BLE001
        pass
    return ""


def campaign_pair(campaign_id: str) -> Dict[str, Any]:
    """排名页所在活动 + 对应的手动活动（名字 + _手动）。"""
    name = _campaign_name(campaign_id)
    manual_name = name if name.endswith("_手动") else name + "_手动"
    manual_id = _find_campaign(manual_name)
    return {"auto": {"id": str(campaign_id), "name": name},
            "manual": {"id": manual_id, "name": manual_name}}


def _term_err(term: str) -> str:
    if not term:
        return "搜索词为空"
    if len(term) > 80:
        return "超过 80 字符"
    if _BAD_CHARS.search(term):
        return "含 _ 或 |，亚马逊不接受"
    return ""


def _list_negatives(transport: SellfoxTransport, shop: str, campaign_id: str,
                    levels: Optional[List[str]] = None) -> List[Dict[str, Any]]:
    levels = levels or ["campaign"]
    body = {
        "orderField": "adCost", "orderType": "desc", "shopIdList": [shop],
        "campaignIdList": [str(campaign_id)], "groupIdList": [],
        "adType": "sp", "neType": "keyword", "neLevels": levels,
        "matchType": "", "servingStatusList": [], "startDate": None,
        "endDate": None, "neBeforeAfterDay": 30, "dataFrom": 2,
        "searchType": "exact", "searchField": "name", "searchValue": "",
        "devIds": [], "useAdvanced": False, "pageNo": 1, "pageSize": 300,
        "onlyShowImpressions": False,
    }
    resp = transport.request("gw", "multiple/neTarget/getAllNeTargetData",
                             body, encoding="json", retry=True)
    rows = list(((resp.get("data") or {}).get("page") or {}).get("rows") or [])
    for r in rows:
        r["ne_level"] = levels[0]
    return rows


def _list_keywords(transport: SellfoxTransport, shop: str, campaign_id: str) -> List[Dict[str, Any]]:
    body = {
        "orderField": "adCost", "orderType": "desc",
        "shopIdList": [shop], "campaignIdList": [str(campaign_id)],
        "adType": "sp", "targetType": "keyword", "matchTypes": [],
        "statusList": ["enabled", "paused"], "startDate": "2020-01-01",
        "endDate": date.today().isoformat(), "pageNo": 1, "pageSize": 500,
        "fromSingle": True, "useAdvanced": False,
    }
    resp = transport.request("gw", "multiple/target/getAllTargetData",
                             body, encoding="json", retry=True)
    return list(((resp.get("data") or {}).get("page") or {}).get("rows") or [])


def _groups(transport: SellfoxTransport, shop: str, campaign_id: str) -> List[Dict[str, Any]]:
    body = {
        "shopIdList": [shop], "campaignIdList": [str(campaign_id)],
        "adType": "sp", "startDate": "2020-01-01",
        "endDate": date.today().isoformat(), "statusList": [],
        "pageNo": 1, "pageSize": 200, "fromSingle": True,
    }
    resp = transport.request("gw", "multiple/group/getAllGroupData",
                             body, encoding="json", retry=True)
    return list((((resp.get("data") or {}).get("page") or {}).get("rows")) or [])


def _norm(text: Any) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip().lower()


def _num(value: Any) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _suggested(rows: List[Dict[str, Any]]) -> float:
    """同词已有行的建议竞价（列表行自带 suggestBid，取最大值）。"""
    vals = [_num(r.get("suggestBid")) for r in rows if r.get("suggestBid")]
    vals = [v for v in vals if v > 0]
    return max(vals) if vals else 0.0


def _median(values: List[float]) -> float:
    vals = sorted(v for v in values if v > 0)
    if not vals:
        return 0.0
    mid = len(vals) // 2
    return vals[mid] if len(vals) % 2 else round((vals[mid - 1] + vals[mid]) / 2, 2)


def build_preview(campaign_id: str, terms: List[str]) -> Dict[str, Any]:
    """只读：算出每个词在两个活动里要做什么。"""
    pair = campaign_pair(campaign_id)
    auto_id, auto_name = pair["auto"]["id"], pair["auto"]["name"]
    manual_id, manual_name = pair["manual"]["id"], pair["manual"]["name"]
    shop = _shop_of_campaign(auto_id)
    transport = SellfoxTransport(retries=0)

    plans = ads_store.get_term_plans(auto_id)
    auto_negs = (_list_negatives(transport, shop, auto_id, ["campaign"])
                 + _list_negatives(transport, shop, auto_id, ["group"]))
    manual_negs = ((_list_negatives(transport, shop, manual_id, ["campaign"])
                    + _list_negatives(transport, shop, manual_id, ["group"]))
                   if manual_id else [])
    manual_kws = _list_keywords(transport, shop, manual_id) if manual_id else []
    groups = _groups(transport, shop, manual_id) if manual_id else []
    group = groups[0] if groups else {}
    group_id = str(group.get("adGroupId") or group.get("groupId") or "")
    default_bid = group.get("defaultBid") or 30

    def neg_index(rows):
        out: Dict[str, List[Dict[str, Any]]] = {}
        for r in rows:
            if str(r.get("state") or "enabled") == "archived":
                continue
            if str(r.get("neType") or "keyword") not in ("keyword", ""):
                continue
            out.setdefault(_norm(r.get("keywordText")), []).append(r)
        return out

    def kw_index(rows):
        out: Dict[str, List[Dict[str, Any]]] = {}
        for r in rows:
            if str(r.get("state") or "enabled") == "archived":
                continue
            out.setdefault(_norm(r.get("keywordText")), []).append(r)
        return out

    a_neg, m_neg, m_kw = neg_index(auto_negs), neg_index(manual_negs), kw_index(manual_kws)
    # 新词没有可用的文本建议价接口，用同活动关键词的建议价中位数做参考值
    campaign_median = _median([_num(r.get("suggestBid")) for r in manual_kws])

    actions: List[Dict[str, Any]] = []
    plan_map: Dict[str, Dict[str, Any]] = {}
    for term in terms:
        plan = (plans.get((auto_id, term)) or {})
        plan_map[term] = plan
        has_plan = any(int(plan.get(k) or 0) for k in ads_store.PLAN_BOOL_FIELDS)
        if not has_plan:
            continue
        terr = _term_err(term)
        if terr:
            actions.append({
                "term": term, "change": "error", "message": terr,
                "campaign_id": auto_id, "campaign_name": auto_name,
                "campaign_type": "auto", "kind": "negative",
                "match_type": "", "label": "-",
            })
            continue

        # 自动活动：否定
        for field, mt in (("auto_neg_exact", "negativeExact"),
                          ("auto_neg_phrase", "negativePhrase")):
            if not int(plan.get(field) or 0):
                continue
            existing = a_neg.get(_norm(term)) or []
            same = [x for x in existing if str(x.get("matchType")) == mt]
            if same:
                lv = "/".join(sorted({str(x.get("ne_level") or "") for x in same})) or "活动"
                change, message = "skip", f"已存在（{lv}级），跳过"
            else:
                change, message = "create", "新增活动级否定"
            actions.append({
                "term": term, "campaign_id": auto_id, "campaign_name": auto_name,
                "campaign_type": "auto", "kind": "negative", "match_type": mt,
                "label": NEG_LABELS[mt], "change": change, "message": message,
                "before": [{"match_type": x.get("matchType"), "id": str(x.get("id") or ""),
                            "ne_target_id": str(x.get("neTargetId") or ""),
                            "ne_level": str(x.get("ne_level") or "")}
                           for x in same],
            })

        # 手动活动
        if not manual_id:
            actions.append({
                "term": term, "campaign_id": "", "campaign_name": manual_name,
                "campaign_type": "manual", "kind": "keyword", "match_type": "",
                "label": "-", "change": "error",
                "message": "未找到手动活动（名称需为 <自动活动名>_手动）",
            })
            continue

        for field, mt in (("manual_match_ad", "broad"),
                          ("manual_match_phrase", "phrase"),
                          ("manual_match_exact", "exact")):
            if not int(plan.get(field) or 0):
                continue
            existing = m_kw.get(_norm(term)) or []
            same = [x for x in existing if str(x.get("matchType")) == mt]
            other = [x for x in existing if str(x.get("matchType")) != mt]
            sug = _suggested(existing)
            if sug:
                bid, source = sug, "suggested"
            elif campaign_median:
                bid, source = campaign_median, "campaign_median"
            else:
                bid, source = float(default_bid or 0), "default"
            keep = "、".join(sorted({KW_LABELS.get(str(x.get("matchType")), "")
                                     for x in same} - {""}))
            keep_other = "、".join(sorted({KW_LABELS.get(str(x.get("matchType")), "")
                                           for x in other} - {""}))
            if same:
                change, message = "skip", f"关键词已存在（{keep}），跳过"
            else:
                change, message = "create", ""
            actions.append({
                "term": term, "campaign_id": manual_id, "campaign_name": manual_name,
                "campaign_type": "manual", "kind": "keyword", "match_type": mt,
                "label": KW_LABELS[mt], "change": change, "message": message,
                "bid": round(bid, 2), "bid_source": source,
                "group_id": group_id, "group_name": group.get("name") or group_id,
                "keep_other": keep_other,
                "before": [{"match_type": x.get("matchType"), "id": str(x.get("id") or ""),
                            "target_id": str(x.get("targetId") or ""),
                            "bid": x.get("bid")} for x in same],
            })

        for field, mt in (("manual_neg_exact", "negativeExact"),
                          ("manual_neg_phrase", "negativePhrase")):
            if not int(plan.get(field) or 0):
                continue
            existing = m_neg.get(_norm(term)) or []
            same = [x for x in existing if str(x.get("matchType")) == mt]
            if same:
                lv = "/".join(sorted({str(x.get("ne_level") or "") for x in same})) or "活动"
                change, message = "skip", f"已存在（{lv}级），跳过"
            else:
                change, message = "create", "新增活动级否定"
            actions.append({
                "term": term, "campaign_id": manual_id, "campaign_name": manual_name,
                "campaign_type": "manual", "kind": "negative", "match_type": mt,
                "label": NEG_LABELS[mt], "change": change, "message": message,
                "before": [{"match_type": x.get("matchType"), "id": str(x.get("id") or ""),
                            "ne_target_id": str(x.get("neTargetId") or ""),
                            "ne_level": str(x.get("ne_level") or "")}
                           for x in same],
            })

    # 新建关键词：按「词 + 匹配 + 广告组」批量取真实建议竞价
    kw_creates = [a for a in actions
                  if a["kind"] == "keyword" and a["change"] == "create"]
    if kw_creates:
        try:
            details = [{"keyword": a["term"], "adCampaignId": a["campaign_id"],
                        "adGroupId": a["group_id"], "matchType": a["match_type"]}
                       for a in kw_creates]
            resp = transport.request(
                "gw", "spKeyword/batchGetSuggestedBid",
                {"shopId": shop, "keywordDetails": details},
                encoding="json", retry=False)
            by_index = {int(r.get("index") or 0): r for r in (resp.get("data") or [])}
            for i, a in enumerate(kw_creates):
                hit = by_index.get(i) or {}
                suggested = _num(hit.get("suggested"))
                if suggested:
                    a["bid"] = round(suggested, 2)
                    a["bid_source"] = "suggested"
                    a["bid_range"] = [hit.get("rangeStart"), hit.get("rangeEnd")]
        except Exception:  # noqa: BLE001 建议价失败不阻塞预览
            pass

    for a in actions:
        if a["kind"] == "keyword" and a["change"] == "create":
            if a["bid_source"] == "suggested":
                label = f"建议竞价 {a['bid']:.2f}"
            elif a["bid_source"] == "campaign_median":
                label = f"参考建议价 {a['bid']:.2f}（同活动词中位）"
            else:
                label = f"默认竞价 {a['bid']:.2f}"
            a["message"] = (f"新增关键词（广告组 "
                            f"{a.get('group_name') or a['group_id']}，{label}）")
            if a.get("keep_other"):
                a["message"] += f"；已存在{a['keep_other']}，保留"

    for a in actions:
        p = plan_map.get(a["term"]) or {}
        a["marks"] = [label for field, label in MARK_FIELDS
                      if int(p.get(field) or 0)]

    counts = {"create": 0, "update": 0, "skip": 0, "error": 0}
    for a in actions:
        counts[a["change"]] = counts.get(a["change"], 0) + 1
    return {"ok": True, "campaigns": pair, "actions": actions,
            "counts": counts, "terms": len(terms), "shop_id": shop}


def _create_negative(transport: SellfoxTransport, shop: str, campaign_id: str,
                     term: str, match_type: str) -> Dict[str, Any]:
    resp = transport.request(
        "gw", "negative/createSpCampaignNeKeywords",
        {"shopId": shop, "campaignId": str(campaign_id),
         "neKeywords": [{"keywordText": term, "matchType": match_type}]},
        encoding="json", retry=False)
    data = resp.get("data") if isinstance(resp.get("data"), dict) else {}
    errors = data.get("errMsgList") or []
    return {"ok": not errors, "errors": errors, "raw": data}


def _archive_negative(transport: SellfoxTransport, shop: str, item: Dict[str, Any]) -> Dict[str, Any]:
    resp = transport.request(
        "gw", "multiple/neTarget/updateBatchMultiShop",
        {"vos": [{"shopId": int(shop) if str(shop).isdigit() else shop,
                  "adType": "sp", "neLevel": "campaign", "neType": "keyword",
                  "neTargetId": str(item.get("ne_target_id") or ""),
                  "id": str(item.get("id") or "")}]},
        encoding="json", retry=False)
    return {"ok": True, "raw": resp}


def _uid(transport: SellfoxTransport) -> str:
    """赛狐用户 id（创建关键词的 uid 字段），带进程内缓存。"""
    cached = getattr(_uid, "_cache", "")
    if cached:
        return cached
    try:
        import requests
        resp = requests.get("https://www.sellfox.com/api/account/user.json",
                            cookies=transport.cookies,
                            headers={"Referer": "https://www.sellfox.com/"},
                            timeout=20).json()
        uid = str(((resp.get("data") or {}).get("user") or {}).get("id") or "")
    except Exception:  # noqa: BLE001
        uid = ""
    _uid._cache = uid
    return uid


def _create_keyword(transport: SellfoxTransport, shop: str, action: Dict[str, Any]) -> Dict[str, Any]:
    """真实接口：sp/create/target/create（UI「添加关键词投放」提交时调用）。

    请求体（2026-12-05 抓包实测）：
      {uid, shopId, campaignId, groupId(Amazon adGroupId), keywordTarget:true,
       keywords:[{isAdd, keywordText, keywordTextCn, matchType, sourceBid, _XID, bid}],
       targetings:[]}
    """
    bid = float(action.get("bid") or 0)
    bid_text = f"{bid:g}"
    resp = transport.request(
        "gw", "sp/create/target/create",
        {"uid": _uid(transport), "shopId": shop,
         "campaignId": str(action.get("campaign_id")),
         "groupId": str(action.get("group_id") or ""),
         "keywordTarget": True,
         "keywords": [{
             "isAdd": True,
             "keywordText": action["term"],
             "keywordTextCn": action.get("term_cn") or "",
             "matchType": action["match_type"],
             "sourceBid": "",
             "_XID": "row_1",
             "bid": bid_text,
         }],
         "targetings": []},
        encoding="json", retry=False)
    data = resp.get("data") if isinstance(resp.get("data"), dict) else {}
    errors = data.get("targetErrMsg") or data.get("errMsgList") or []
    return {"ok": not errors, "errors": errors, "raw": data}


def _archive_keyword(transport: SellfoxTransport, shop: str, item: Dict[str, Any]) -> Dict[str, Any]:
    resp = transport.request(
        "gw", "spKeyword/archive",
        {"shopId": shop, "id": str(item.get("id") or "")},
        encoding="form", retry=False)
    return {"ok": True, "raw": resp}


def _update_keyword_bid(transport: SellfoxTransport, shop: str,
                        internal_id: str, bid: float) -> Dict[str, Any]:
    return transport.request(
        "gw", "spKeyword/updateBid",
        {"shopId": shop, "id": str(internal_id), "bid": f"{bid:.2f}"},
        encoding="form", retry=False)


def execute(campaign_id: str, terms: List[str],
            bid_overrides: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    if not write_enabled():
        return {"ok": False, "message": "写操作已关闭（ADS_WRITE_ENABLED=0）"}
    preview = build_preview(campaign_id, terms)
    # 预览里用户二次调整过的竞价优先
    for a in preview["actions"]:
        if a["kind"] != "keyword" or a["change"] == "skip":
            continue
        raw = (bid_overrides or {}).get(f'{a["term"]}|{a["match_type"]}')
        if raw is None:
            continue
        try:
            val = float(raw)
        except (TypeError, ValueError):
            continue
        if val > 0:
            a["bid"] = round(val, 2)
            a["bid_source"] = "manual"
    shop = preview["shop_id"]
    transport = SellfoxTransport(retries=0)
    results: List[Dict[str, Any]] = []
    created_kw: List[Dict[str, Any]] = []
    for a in preview["actions"]:
        if a["change"] == "skip":
            results.append({**a, "result": "skipped"})
            continue
        if a["change"] == "error":
            results.append({**a, "result": "error"})
            continue
        try:
            if a["kind"] == "negative":
                created = _create_negative(transport, shop, a["campaign_id"],
                                           a["term"], a["match_type"])
                archived = []
                if created["ok"] and a["change"] == "update":
                    for old in a.get("before") or []:
                        archived.append(_archive_negative(transport, shop, old))
                results.append({**a, "result": "done" if created["ok"] else "failed",
                                "error": created["errors"] or "",
                                "archived": len(archived)})
            else:
                created = _create_keyword(transport, shop, a)
                archived = []
                if created["ok"] and a["change"] == "update":
                    for old in a.get("before") or []:
                        archived.append(_archive_keyword(transport, shop, old))
                row_result = {**a, "result": "done" if created["ok"] else "failed",
                              "error": created["errors"] or "",
                              "archived": len(archived)}
                results.append(row_result)
                if created["ok"]:
                    created_kw.append(row_result)
        except AuthError as exc:
            results.append({**a, "result": "failed", "error": str(exc)[:200]})
        except (TransportError, SellerAPIError) as exc:
            results.append({**a, "result": "failed", "error": str(exc)[:300]})
        except Exception as exc:  # noqa: BLE001
            results.append({**a, "result": "failed",
                            "error": f"{type(exc).__name__}: {str(exc)[:200]}"})

    # 新建关键词后按列表行的 suggestBid 回写建议竞价（新词无文本建议价入口）
    if created_kw:
        manual_id = (preview.get("campaigns") or {}).get("manual", {}).get("id")
        try:
            # 创建是异步的：轮询读回，最多等 ~6 秒
            rows: List[Dict[str, Any]] = []
            for attempt in range(5):
                rows = _list_keywords(transport, shop, manual_id)
                names = {_norm(r.get("keywordText")) for r in rows}
                if all(_norm(item["term"]) in names for item in created_kw):
                    break
                if attempt < 4:
                    import time as _time
                    _time.sleep(1.5)
            index: Dict[Any, List[Dict[str, Any]]] = {}
            for r in rows:
                index.setdefault((_norm(r.get("keywordText")),
                                  str(r.get("matchType"))), []).append(r)
            for item in created_kw:
                hit = index.get((_norm(item["term"]), item["match_type"])) or []
                if not hit:
                    item["bid_error"] = "读回未找到新关键词，竞价保持初始值"
                    continue
                row = hit[0]
                suggested = _num(row.get("suggestBid"))
                current = _num(row.get("bid"))
                if (item.get("bid_source") != "manual" and suggested > 0
                        and abs(suggested - current) > 0.001):
                    _update_keyword_bid(transport, shop, str(row.get("id") or ""), suggested)
                    item["bid_final"] = round(suggested, 2)
                    item["bid_updated"] = True
                else:
                    item["bid_final"] = round(current or suggested, 2)
        except Exception as exc:  # noqa: BLE001
            for item in created_kw:
                item["bid_error"] = f"建议竞价回写失败：{str(exc)[:120]}"

    done = sum(1 for x in results if x.get("result") == "done")
    failed = sum(1 for x in results if x.get("result") == "failed")
    skipped = sum(1 for x in results if x.get("result") == "skipped")
    errors = sum(1 for x in results if x.get("result") == "error")
    return {"ok": failed == 0, "results": results,
            "summary": {"done": done, "failed": failed,
                        "skipped": skipped, "error": errors}}
