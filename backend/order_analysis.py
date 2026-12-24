# -*- coding: utf-8 -*-
"""广告出单分析：按活动/日期把赛狐回传的订单归因维度拼成一条可读记录。

归因来源优先级（均为赛狐/亚马逊侧已归因结果，不是本地订单匹配）：
  1) ad_records 原始日数据（product / placement / group / target）
  2) 早期 fact_* 事实表（fact_product / fact_campaign placement / fact_target）
  3) 缺失时按需调用赛狐接口补拉，并缓存到 order_attr_cache
  4) 搜索词 / 搜索 ASIN 来自 fact_search_term（scope='campaign'）

限制：
  - 赛狐只返回聚合订单数（adOrderNum），没有单笔订单号/买家/精确下单时间；
  - 搜索词与搜索 ASIN 互斥，一笔订单只会落在其中一个维度；
  - 搜索词/ASIN 与子 SKU 是两套独立归因维度，不能强制一一对应；
  - 自动投放匹配位缺失时，可由搜索维度 matchType 推断（会标注来源）。
"""
from __future__ import annotations

import json
import time
from collections import defaultdict
from datetime import datetime
from typing import Any, Dict, List, Set, Tuple

from backend import ads_store

# 未过滤的全量出单归因缓存（q / targeting_type 过滤在内存完成，避免每次重复扫描 ad_records）
_CACHE_TTL = 600.0
_CACHE: Dict[Tuple[str, str], Tuple[float, List[Dict[str, Any]], List[str]]] = {}

MATCH_LABELS = {
    "close_match": "紧密匹配",
    "loose_match": "宽泛匹配",
    "substitutes": "同类商品",
    "complements": "关联商品",
    "broad": "广泛匹配",
    "phrase": "词组匹配",
    "exact": "精准匹配",
    "asinExpandedFrom": "ASIN 扩展",
    "asinSameAs": "同 ASIN",
    "asinSubstituteRelated": "同类商品",
    "asinAccessoryRelated": "关联商品",
    "queryHighRelMatches": "紧密匹配",
    "queryBroadRelMatches": "宽泛匹配",
}

AUTO_TARGET_BY_MATCH = {
    "close_match": ("queryHighRelMatches", "紧密匹配"),
    "loose_match": ("queryBroadRelMatches", "宽泛匹配"),
    "substitutes": ("asinSubstituteRelated", "同类商品"),
    "complements": ("asinAccessoryRelated", "关联商品"),
}
AUTO_TARGET_LABELS = {
    "queryHighRelMatches": "紧密匹配",
    "queryBroadRelMatches": "宽泛匹配",
    "asinSubstituteRelated": "同类商品",
    "asinAccessoryRelated": "关联商品",
    "close_match": "紧密匹配",
    "loose_match": "宽泛匹配",
    "substitutes": "同类商品",
    "complements": "关联商品",
}
PLACEMENT_LABELS = {
    "placementTop": "搜索结果顶部",
    "placementRestOfSearch": "搜索结果其余位置",
    "placementProductPage": "商品详情页",
    "offAmazon": "站外",
}
TARGETING_TYPE_LABELS = {"auto": "自动", "manual": "手动"}


def _f(v: Any) -> float:
    try:
        return float(str(v).replace(",", ""))
    except (TypeError, ValueError):
        return 0.0


def _i(v: Any) -> int:
    try:
        return int(float(str(v).replace(",", "")))
    except (TypeError, ValueError):
        return 0


def _match_label(code: str) -> str:
    code = str(code or "").strip()
    if not code:
        return ""
    return MATCH_LABELS.get(code, code)


def _placement_label(code: str) -> str:
    code = str(code or "").strip()
    if not code:
        return ""
    return PLACEMENT_LABELS.get(code, code)


def _auto_target_label(code: str) -> str:
    code = str(code or "").strip()
    if not code:
        return ""
    return AUTO_TARGET_LABELS.get(code, code)


def _ensure_cache(conn) -> None:
    conn.execute("""
        CREATE TABLE IF NOT EXISTS order_attr_cache (
          campaign_id TEXT NOT NULL,
          date TEXT NOT NULL,
          payload_json TEXT NOT NULL,
          updated_at TEXT,
          PRIMARY KEY (campaign_id, date)
        )
    """)
    conn.commit()


def _cache_get(conn, cid: str, date: str) -> Dict[str, Any]:
    _ensure_cache(conn)
    row = conn.execute(
        "SELECT payload_json FROM order_attr_cache WHERE campaign_id=? AND date=?",
        (str(cid), str(date))).fetchone()
    if not row:
        return {}
    try:
        data = json.loads(row["payload_json"] or "{}")
        return data if isinstance(data, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


def _cache_put(conn, cid: str, date: str, payload: Dict[str, Any]) -> None:
    _ensure_cache(conn)
    conn.execute(
        "INSERT INTO order_attr_cache(campaign_id,date,payload_json,updated_at) "
        "VALUES(?,?,?,?) ON CONFLICT(campaign_id,date) DO UPDATE SET "
        "payload_json=excluded.payload_json, updated_at=excluded.updated_at",
        (str(cid), str(date), json.dumps(payload, ensure_ascii=False),
         datetime.now().strftime("%Y-%m-%d %H:%M:%S")))
    conn.commit()


def _normalize_live_products(raw: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for p in raw or []:
        sm = p.get("sum") or {}
        orders = _f(sm.get("adOrderNum"))
        if orders <= 0:
            continue
        units = 0.0
        for h in p.get("total") or []:
            m = h.get("metrics") or {}
            units += (_f(m.get("orderNum"))
                      or (_f(m.get("adSaleNum")) + _f(m.get("adOtherSaleNum"))))
        if units <= 0:
            units = _f(sm.get("orderNum")) or (_f(sm.get("adSaleNum")) + _f(sm.get("adOtherSaleNum")))
        out.append({
            "asin": str(p.get("asin") or ""),
            "sku": str(p.get("sku") or ""),
            "orders": orders,
            "units": units,
            "units_basis": "orderNum",
            "sales": _f(sm.get("adSale")),
            "cost": _f(sm.get("adCost")),
            "clicks": _f(sm.get("clicks")),
            "impressions": _f(sm.get("impressions")),
            "source": "live",
        })
    return out


def _normalize_live_placements(raw: Dict[str, Any]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for code, item in (raw or {}).items():
        sm = (item or {}).get("sum") or {}
        orders = _f(sm.get("adOrderNum"))
        if orders <= 0:
            continue
        out.append({
            "placement": code,
            "orders": orders,
            "sales": _f(sm.get("adSale")),
            "cost": _f(sm.get("adCost")),
            "source": "live",
        })
    return out


def _normalize_live_targets(raw: Dict[str, Any]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for tid, item in (raw or {}).items():
        sm = (item or {}).get("sum") or {}
        orders = _f(sm.get("adOrderNum"))
        if orders <= 0:
            continue
        code = str((item or {}).get("label") or "")
        out.append({
            "target_id": str(tid),
            "target_type": str((item or {}).get("type") or ""),
            "match_type": str((item or {}).get("match_type") or ""),
            "target_text": _auto_target_label(code) if code in AUTO_TARGET_LABELS else code,
            "target_code": code,
            "orders": orders,
            "sales": _f(sm.get("adSale")),
            "cost": _f(sm.get("adCost")),
            "source": "live",
        })
    return out


def _normalize_live_search(raw: Dict[str, Any]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for qtype, key in (("keyword", "keyword"), ("asin", "asin")):
        for r in (raw or {}).get(key) or []:
            orders = _f(r.get("adOrderNum"))
            if orders <= 0:
                continue
            out.append({
                "query_type": qtype,
                "term": str(r.get("query") or ""),
                "match_type": str(r.get("matchType") or ""),
                "orders": orders,
                "sales": _f(r.get("adSale")),
                "cost": _f(r.get("adCost")),
                "clicks": _f(r.get("clicks")),
                "source": "live",
            })
    return out


def _fetch_live(conn, cid: str, date: str, need: Set[str]) -> Dict[str, Any]:
    """缺失维度实时调用赛狐接口补拉并缓存（只补 need 中的维度）。"""
    payload = _cache_get(conn, cid, date)
    fetched = set(payload.get("_fetched") or [])
    if "product" in fetched:
        cached_prods = payload.get("products") or []
        if cached_prods and (all(not _f(x.get("units")) for x in cached_prods)
                             or all(x.get("units_basis") != "orderNum" for x in cached_prods)):
            fetched.discard("product")
    todo = set(need) - fetched
    if not todo:
        return payload
    from backend import daily_probe_api as dp

    errs: List[Dict[str, str]] = []
    if "product" in todo:
        try:
            prods = dp.list_products(cid, date) or []
            raw = dp.collect_products(cid, date, prods, errs) or []
            payload["products"] = _normalize_live_products(raw)
        except Exception:  # noqa: BLE001
            payload.setdefault("products", [])
    if "placement" in todo:
        try:
            payload["placements"] = _normalize_live_placements(
                dp.collect_placements(cid, date, "", errs) or {})
        except Exception:  # noqa: BLE001
            payload.setdefault("placements", [])
    if "target" in todo:
        try:
            targets = dp.list_targets(cid, date) or []
            raw_t = dp.collect_targets_hour(cid, date, "", targets, errs) or {}
            payload["targets"] = _normalize_live_targets(raw_t)
        except Exception:  # noqa: BLE001
            payload.setdefault("targets", [])
    if "search" in todo:
        try:
            payload["search"] = _normalize_live_search(
                dp.collect_search(cid, date, errs) or {})
        except Exception:  # noqa: BLE001
            payload.setdefault("search", [])
    payload["_fetched"] = sorted(fetched | todo)
    payload["_fetched_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    _cache_put(conn, cid, date, payload)
    return payload


def _load_ad_records(conn, start: str, end: str,
                     order_cids: Set[str]) -> Dict[str, Any]:
    out: Dict[str, Any] = {
        "product": defaultdict(list),
        "placement": defaultdict(list),
        "group": defaultdict(dict),
        "target": defaultdict(list),
    }
    where_date = " AND range_start BETWEEN ? AND ?" if start and end else ""
    args: List[Any] = [start, end] if start and end else []
    for tab in ("product", "placement", "group", "target"):
        order_clause = (" AND CAST(json_extract(raw_json,'$.adOrderNum') AS REAL) > 0"
                        if tab != "group" else "")
        rows = conn.execute(
            f"SELECT range_start, raw_json FROM ad_records "
            f"WHERE tab=? AND scope='sp'{order_clause}{where_date}",
            [tab] + args).fetchall()
        for r in rows:
            try:
                d = json.loads(r["raw_json"] or "{}")
            except Exception:  # noqa: BLE001
                continue
            cid = str(d.get("campaignId") or "")
            if cid not in order_cids:
                continue
            key = (str(r["range_start"]), cid)
            if tab == "product":
                out["product"][key].append({
                    "asin": str(d.get("asin") or ""),
                    "sku": str(d.get("sku") or ""),
                    "ad_group_id": str(d.get("adGroupId") or ""),
                    "ad_group_name": str(d.get("adGroupName") or ""),
                    "orders": _f(d.get("adOrderNum")),
                    "units": (_f(d.get("orderNum"))
                              or _f(d.get("saleNum"))
                              or (_f(d.get("adSaleNum")) + _f(d.get("adOtherSaleNum")))),
                    "sales": _f(d.get("adSale")),
                    "cost": _f(d.get("adCost")),
                    "clicks": _f(d.get("clicks")),
                    "impressions": _f(d.get("impressions")),
                    "source": "ad_records",
                })
            elif tab == "placement":
                out["placement"][key].append({
                    "placement": str(d.get("predicate") or d.get("placement") or ""),
                    "orders": _f(d.get("adOrderNum")),
                    "sales": _f(d.get("adSale")),
                    "cost": _f(d.get("adCost")),
                    "source": "ad_records",
                })
            elif tab == "group":
                gid = str(d.get("adGroupId") or "")
                if gid:
                    out["group"][key][gid] = str(d.get("name") or d.get("adGroupName") or "")
                if d.get("portfolioName") and key not in out["group"]:
                    out["group"][key]["__portfolio__"] = str(d.get("portfolioName"))
            else:  # target
                text = (d.get("keywordText") or d.get("targetText")
                        or d.get("targetName") or d.get("targetingValue") or "")
                out["target"][key].append({
                    "target_id": str(d.get("targetId") or d.get("keywordId") or ""),
                    "target_type": str(d.get("targetType") or ""),
                    "match_type": str(d.get("matchType") or ""),
                    "target_text": str(text or ""),
                    "orders": _f(d.get("adOrderNum")),
                    "sales": _f(d.get("adSale")),
                    "cost": _f(d.get("adCost")),
                    "source": "ad_records",
                })
    return out


def _load_fact_details(conn, start: str, end: str,
                       order_cids: Set[str]) -> Dict[str, Any]:
    out = {
        "product": defaultdict(list),
        "placement": defaultdict(list),
        "target": defaultdict(list),
    }
    where_date = " AND date BETWEEN ? AND ?" if start and end else ""
    args: List[Any] = [start, end] if start and end else []

    for r in conn.execute(
            f"SELECT date,campaign_id,asin,group_id,orders,sales,cost,clicks,impressions "
            f"FROM fact_product WHERE hour=-1 AND system='total' AND orders>0{where_date}",
            args).fetchall():
        cid = str(r["campaign_id"])
        if cid not in order_cids:
            continue
        out["product"][(str(r["date"]), cid)].append({
            "asin": str(r["asin"] or ""),
            "sku": "",
            "ad_group_id": str(r["group_id"] or ""),
            "ad_group_name": "",
            "orders": _f(r["orders"]),
            "units": 0.0,
            "sales": _f(r["sales"]),
            "cost": _f(r["cost"]),
            "clicks": _f(r["clicks"]),
            "impressions": _f(r["impressions"]),
            "source": "fact_product",
        })

    for r in conn.execute(
            f"SELECT date,campaign_id,placement,orders,sales,cost "
            f"FROM fact_campaign WHERE hour=-1 AND placement!='' AND orders>0{where_date}",
            args).fetchall():
        cid = str(r["campaign_id"])
        if cid not in order_cids:
            continue
        out["placement"][(str(r["date"]), cid)].append({
            "placement": str(r["placement"] or ""),
            "orders": _f(r["orders"]),
            "sales": _f(r["sales"]),
            "cost": _f(r["cost"]),
            "source": "fact_campaign",
        })

    tgt_meta: Dict[str, Dict[str, Any]] = {}
    for r in conn.execute("SELECT target_id,target_type,target_text,match_type FROM dim_target"):
        tgt_meta[str(r["target_id"])] = dict(r)
    for r in conn.execute(
            f"SELECT date,campaign_id,target_id,group_id,orders,sales,cost "
            f"FROM fact_target WHERE hour=-1 AND orders>0{where_date}", args).fetchall():
        cid = str(r["campaign_id"])
        if cid not in order_cids:
            continue
        tid = str(r["target_id"] or "")
        meta = tgt_meta.get(tid) or {}
        out["target"][(str(r["date"]), cid)].append({
            "target_id": tid,
            "target_type": str(meta.get("target_type") or ""),
            "match_type": str(meta.get("match_type") or ""),
            "target_text": str(meta.get("target_text") or ""),
            "orders": _f(r["orders"]),
            "sales": _f(r["sales"]),
            "cost": _f(r["cost"]),
            "source": "fact_target",
        })
    return out


def _load_search_terms(conn, start: str, end: str,
                       order_cids: Set[str]) -> Dict[Tuple[str, str], List[Dict[str, Any]]]:
    out: Dict[Tuple[str, str], List[Dict[str, Any]]] = defaultdict(list)
    where_date = " AND date BETWEEN ? AND ?" if start and end else ""
    args: List[Any] = [start, end] if start and end else []
    for r in conn.execute(
            f"SELECT date,campaign_id,query_type,term,match_type,orders,cost "
            f"FROM fact_search_term WHERE scope='campaign' AND orders>0{where_date}",
            args).fetchall():
        cid = str(r["campaign_id"])
        if cid not in order_cids:
            continue
        out[(str(r["date"]), cid)].append({
            "query_type": str(r["query_type"] or ""),
            "term": str(r["term"] or ""),
            "match_type": str(r["match_type"] or ""),
            "orders": _f(r["orders"]),
            "cost": _f(r["cost"]),
            "sales": 0.0,
            "source": "fact_search_term",
        })
    return out


def _load_hours(conn, start: str, end: str,
                order_cids: Set[str]) -> Dict[Tuple[str, str], List[int]]:
    out: Dict[Tuple[str, str], List[int]] = defaultdict(list)
    where_date = " AND date BETWEEN ? AND ?" if start and end else ""
    args: List[Any] = [start, end] if start and end else []
    for r in conn.execute(
            f"SELECT date,campaign_id,hour FROM fact_campaign "
            f"WHERE hour>=0 AND placement='' AND orders>0{where_date} ORDER BY hour",
            args).fetchall():
        cid = str(r["campaign_id"])
        if cid not in order_cids:
            continue
        out[(str(r["date"]), cid)].append(_i(r["hour"]))
    return out


def _load_meta(conn) -> Dict[str, Any]:
    campaigns: Dict[str, Dict[str, Any]] = {}
    for r in conn.execute(
            "SELECT campaign_id,name,targeting_type,portfolio_id,portfolio_name,status "
            "FROM dim_campaign"):
        campaigns[str(r["campaign_id"])] = {
            "name": str(r["name"] or ""),
            "targeting_type": str(r["targeting_type"] or ""),
            "portfolio_id": str(r["portfolio_id"] or ""),
            "portfolio_name": str(r["portfolio_name"] or ""),
        }
    portfolios: Dict[str, str] = {}
    for r in conn.execute("SELECT portfolio_id,portfolio_name FROM ad_portfolios"):
        portfolios[str(r["portfolio_id"])] = str(r["portfolio_name"] or "")
    groups_by_campaign: Dict[str, str] = {}
    groups_by_amz: Dict[Tuple[str, str], str] = {}
    for r in conn.execute("SELECT group_id,amazon_group_id,campaign_id,name FROM dim_group"):
        cid, name = str(r["campaign_id"] or ""), str(r["name"] or "")
        if cid and name:
            groups_by_campaign.setdefault(cid, name)
        if r["amazon_group_id"]:
            groups_by_amz[(cid, str(r["amazon_group_id"]))] = name

    online: Dict[str, Dict[str, Any]] = {}
    parent_skus: Dict[str, str] = {}
    for r in conn.execute(
            "SELECT asin,sku,parent_asin,is_variation FROM online_products"):
        asin = str(r["asin"] or "")
        if not asin:
            continue
        iv = str(r["is_variation"] or "")
        online[asin] = {
            "sku": str(r["sku"] or ""),
            "parent_asin": str(r["parent_asin"] or ""),
            "is_variation": iv,
        }
        if iv == "1":
            parent_skus[asin] = str(r["sku"] or "")
    dim_products: Dict[str, Dict[str, Any]] = {}
    for r in conn.execute("SELECT asin,sku,parent_asin FROM dim_product"):
        dim_products[str(r["asin"] or "")] = {
            "sku": str(r["sku"] or ""),
            "parent_asin": str(r["parent_asin"] or ""),
        }
    labels: Dict[str, str] = {}
    for r in conn.execute("SELECT asin,label FROM ol_ai_labels"):
        if r["label"]:
            labels[str(r["asin"])] = str(r["label"])
    return {
        "campaigns": campaigns,
        "portfolios": portfolios,
        "groups_by_campaign": groups_by_campaign,
        "groups_by_amz": groups_by_amz,
        "online": online,
        "parent_skus": parent_skus,
        "dim_products": dim_products,
        "labels": labels,
    }


def _child_info(asin: str, meta: Dict[str, Any]) -> Tuple[str, str, str]:
    """返回 (child_sku, parent_asin, parent_sku)"""
    asin = str(asin or "")
    info = meta["online"].get(asin) or meta["dim_products"].get(asin) or {}
    child_sku = str(info.get("sku") or "")
    parent_asin = str(info.get("parent_asin") or "")
    if not parent_asin:
        # 单品的 parent_asin 可能为空，回退自身
        parent_asin = asin
    parent_sku = meta["parent_skus"].get(parent_asin, "")
    if not parent_sku:
        pinfo = (meta["online"].get(parent_asin)
                 or meta["dim_products"].get(parent_asin) or {})
        parent_sku = str(pinfo.get("sku") or "")
    return child_sku, parent_asin, parent_sku


def _join_unique(values: List[str], sep: str = "、") -> str:
    seen: List[str] = []
    for v in values:
        s = str(v or "").strip()
        if s and s not in seen:
            seen.append(s)
    return sep.join(seen)


def _target_text(t: Dict[str, Any], targeting_type: str) -> str:
    code = str(t.get("target_code") or t.get("target_text") or "")
    ttype = str(t.get("target_type") or "")
    mt = str(t.get("match_type") or "")
    ml = _match_label(mt)
    if targeting_type == "auto" or ttype == "auto":
        label = _auto_target_label(code)
        return label or code or "自动投放"
    if ttype == "keyword" or mt in ("broad", "phrase", "exact"):
        kw = str(t.get("target_text") or "").strip()
        if kw:
            return f"关键词「{kw}」· {ml or mt}" if ml else f"关键词「{kw}」"
        return f"关键词 · {ml or mt}" if (ml or mt) else "关键词"
    if ttype == "targeting":
        txt = str(t.get("target_text") or "").strip()
        return f"商品/品类定向 {txt}".strip()
    return str(t.get("target_text") or "") or (ml or "投放")


def order_analysis(start: str = "", end: str = "", q: str = "",
                   targeting_type: str = "", refresh_missing: bool = False) -> Dict[str, Any]:
    """返回所有广告出单的分析结果（按活动+日期归因）。"""
    start = str(start or "").strip()
    end = str(end or "").strip()
    q = str(q or "").strip().lower()
    targeting_type = str(targeting_type or "").strip().lower()
    if start and end and end < start:
        start, end = end, start

    cache_key = (start, end)
    if not refresh_missing:
        hit = _CACHE.get(cache_key)
        if hit and time.time() - hit[0] < _CACHE_TTL:
            return _make_result(hit[1], hit[2], start, end, q, targeting_type)

    conn = ads_store.get_conn()
    try:
        ads_store.init(conn)
        where_date = " AND date BETWEEN ? AND ?" if start and end else ""
        args: List[Any] = [start, end] if start and end else []
        bases = [dict(r) for r in conn.execute(
            f"SELECT date,campaign_id,SUM(orders) orders,SUM(sales) sales,SUM(cost) cost "
            f"FROM fact_campaign WHERE hour=-1 AND placement='' AND orders>0{where_date} "
            f"GROUP BY date,campaign_id ORDER BY date DESC,campaign_id",
            args).fetchall()]
        if not bases:
            return {"ok": True, "rows": [], "summary": _empty_summary(),
                    "warnings": ["所选日期范围内没有广告订单"]}

        order_cids = {str(b["campaign_id"]) for b in bases}
        meta = _load_meta(conn)
        ad = _load_ad_records(conn, start, end, order_cids)
        fact = _load_fact_details(conn, start, end, order_cids)
        search_map = _load_search_terms(conn, start, end, order_cids)
        hour_map = _load_hours(conn, start, end, order_cids)

        # 合并本地明细：ad_records 优先，fact_* 兜底
        prod_map: Dict[Tuple[str, str], List[Dict[str, Any]]] = {}
        plc_map: Dict[Tuple[str, str], List[Dict[str, Any]]] = {}
        tgt_map: Dict[Tuple[str, str], List[Dict[str, Any]]] = {}
        group_map: Dict[Tuple[str, str], Dict[str, str]] = {}
        for key in set(ad["product"]) | set(fact["product"]):
            rows = ad["product"].get(key) or fact["product"].get(key) or []
            if rows:
                prod_map[key] = rows
        for key in set(ad["placement"]) | set(fact["placement"]):
            rows = ad["placement"].get(key) or fact["placement"].get(key) or []
            if rows:
                plc_map[key] = rows
        for key in set(ad["target"]) | set(fact["target"]):
            rows = ad["target"].get(key) or fact["target"].get(key) or []
            if rows:
                tgt_map[key] = rows
        for key, val in ad["group"].items():
            group_map[key] = dict(val)

        rows_out: List[Dict[str, Any]] = []
        warnings: List[str] = []
        for b in bases:
            date = str(b["date"])
            cid = str(b["campaign_id"])
            key = (date, cid)
            camp = meta["campaigns"].get(cid) or {}
            cname = camp.get("name") or ""
            ctype = camp.get("targeting_type") or ""
            if ctype not in ("auto", "manual"):
                # 回退从活动名/活动类型推断
                ctype = "manual" if cname.endswith("_手动") or "_手动" in cname else "auto"
            portfolio = (meta["portfolios"].get(camp.get("portfolio_id") or "")
                         or camp.get("portfolio_name") or "")
            if not portfolio:
                portfolio = (group_map.get(key) or {}).get("__portfolio__", "")

            products = prod_map.get(key) or []
            placements = plc_map.get(key) or []
            targets = tgt_map.get(key) or []
            searches = search_map.get(key) or []
            hours = hour_map.get(key) or []

            need: Set[str] = set()
            if not products:
                need.add("product")
            elif all(not _f(p.get("units")) for p in products):
                need.add("product")
            if not placements:
                need.add("placement")
            if not searches:
                need.add("search")
            if not targets and (ctype == "manual" or not searches):
                need.add("target")
            if refresh_missing and need:
                payload = _fetch_live(conn, cid, date, need)
                if "products" in payload and (not products
                        or all(not _f(p.get("units")) or p.get("units_basis") != "orderNum"
                               for p in products)):
                    products = payload.get("products") or products
                if "placements" in payload and not placements:
                    placements = payload.get("placements") or []
                if "targets" in payload and not targets:
                    targets = payload.get("targets") or []
                if "search" in payload and not searches:
                    searches = payload.get("search") or []
            else:
                # 即使不刷新，也读已有缓存（之前补拉过）
                cached = _cache_get(conn, cid, date)
                if ((not products or all(not _f(p.get("units")) or p.get("units_basis") != "orderNum"
                                         for p in products))
                        and cached.get("products")):
                    products = cached.get("products") or products
                if not placements and cached.get("placements"):
                    placements = cached.get("placements") or []
                if not targets and cached.get("targets"):
                    targets = cached.get("targets") or []
                if not searches and cached.get("search"):
                    searches = cached.get("search") or []

            if not products:
                products = [{
                    "asin": "", "sku": "", "orders": _f(b["orders"]),
                    "sales": _f(b["sales"]), "cost": _f(b["cost"]),
                    "clicks": 0.0, "impressions": 0.0,
                    "source": "missing",
                }]
                warnings.append(f"{date} {cname or cid} 缺少子 SKU 明细")

            # 投放展示
            target_labels: List[str] = []
            target_source = "target"
            for t in targets:
                if _f(t.get("orders")) <= 0:
                    continue
                target_labels.append(_target_text(t, ctype))
            if not target_labels and ctype == "auto":
                derived = []
                for s in searches:
                    if _f(s.get("orders")) <= 0:
                        continue
                    pair = AUTO_TARGET_BY_MATCH.get(str(s.get("match_type") or ""))
                    if pair:
                        derived.append(pair[1])
                if derived:
                    target_labels = derived
                    target_source = "search_inferred"
            target_text = _join_unique(target_labels) or ("自动投放" if ctype == "auto" else "手动投放")
            if ctype == "auto" and target_source == "search_inferred" and target_labels:
                target_text = "自动·" + target_text

            # 广告位
            plc_labels = []
            for p in placements:
                if _f(p.get("orders")) <= 0:
                    continue
                code = str(p.get("placement") or "")
                if code:
                    plc_labels.append(_placement_label(code))
            placement_text = _join_unique(plc_labels) or "-"

            # 搜索词 / 搜索 ASIN
            kw_terms: List[str] = []
            asin_terms: List[str] = []
            match_labels: List[str] = []
            search_orders = 0.0
            for s in searches:
                o = _f(s.get("orders"))
                if o <= 0:
                    continue
                search_orders += o
                qt = str(s.get("query_type") or "")
                term = str(s.get("term") or "")
                if qt == "keyword":
                    kw_terms.append(term)
                else:
                    asin_terms.append(term)
                ml = _match_label(str(s.get("match_type") or ""))
                if ml:
                    match_labels.append(ml)
            search_terms_list = []
            search_asins_list = []
            for term in kw_terms:
                if term and term not in search_terms_list:
                    search_terms_list.append(term)
            for term in asin_terms:
                if term and term not in search_asins_list:
                    search_asins_list.append(term)
            search_term_text = _join_unique(kw_terms)
            search_asin_text = _join_unique(asin_terms)
            match_text = _join_unique(match_labels)

            hour_text = _join_unique([
                f"{h:02d}:00-{(h + 1) % 24:02d}:00" for h in hours
            ])

            for p in products:
                child_asin = str(p.get("asin") or "")
                child_sku, parent_asin, parent_sku = _child_info(child_asin, meta)
                if not child_sku:
                    child_sku = str(p.get("sku") or "")
                ad_gid = str(p.get("ad_group_id") or "")
                gname = ((group_map.get(key) or {}).get(ad_gid)
                         or meta["groups_by_amz"].get((cid, ad_gid), "")
                         or p.get("ad_group_name")
                         or meta["groups_by_campaign"].get(cid, ""))
                orders = _f(p.get("orders"))
                if orders <= 0:
                    continue
                rows_out.append({
                    "date": date,
                    "hour_text": hour_text,
                    "hours": hours,
                    "parent_asin": parent_asin,
                    "parent_sku": parent_sku,
                    "child_asin": child_asin,
                    "child_sku": child_sku,
                    "product_label": meta["labels"].get(parent_asin, ""),
                    "campaign_id": cid,
                    "campaign_name": cname or cid,
                    "targeting_type": ctype,
                    "targeting_label": TARGETING_TYPE_LABELS.get(ctype, ctype),
                    "portfolio_name": portfolio,
                    "ad_group_id": ad_gid,
                    "ad_group_name": gname,
                    "targeting": target_text,
                    "targeting_source": target_source,
                    "placement": placement_text,
                    "search_term": search_term_text,
                    "search_asin": search_asin_text,
                    "search_terms": search_terms_list,
                    "search_asins": search_asins_list,
                    "match_type": match_text,
                    "search_orders": search_orders,
                    "orders": orders,
                    "units": _f(p.get("units")),
                    "sales": _f(p.get("sales")),
                    "cost": _f(p.get("cost")),
                    "detail_missing": p.get("source") == "missing",
                    "source": p.get("source") or "",
                })

        _CACHE[cache_key] = (time.time(),
                             [dict(r) for r in rows_out], list(warnings))
        return _make_result(rows_out, warnings, start, end, q, targeting_type)
    finally:
        conn.close()


def _make_result(rows: List[Dict[str, Any]], warnings: List[str],
                 start: str, end: str, q: str,
                 targeting_type: str) -> Dict[str, Any]:
    rows_out = [r for r in rows]
    if targeting_type in ("auto", "manual"):
        rows_out = [r for r in rows_out if r["targeting_type"] == targeting_type]
    if q:
        def _match(r: Dict[str, Any]) -> bool:
            blob = " ".join(str(r.get(k) or "") for k in (
                "parent_asin", "parent_sku", "child_asin", "child_sku",
                "product_label", "campaign_name", "campaign_id", "ad_group_name",
                "targeting", "placement", "search_term", "search_asin",
                "match_type", "targeting_label"))
            return q in blob.lower()
        rows_out = [r for r in rows_out if _match(r)]
    return {
        "ok": True,
        "start": start, "end": end,
        "rows": rows_out,
        "summary": _summarize(rows_out),
        "warnings": list(warnings or []),
    }


def _empty_summary() -> Dict[str, Any]:
    return {
        "orders": 0, "units": 0.0, "sales": 0.0, "cost": 0.0,
        "parents": 0, "children": 0, "campaigns": 0,
        "keyword_orders": 0.0, "asin_orders": 0.0, "unattributed_orders": 0.0,
        "detail_missing": 0,
    }


def _summarize(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    orders = sum(_f(r.get("orders")) for r in rows)
    kw_orders = sum(_f(r.get("orders")) for r in rows if r.get("search_term"))
    asin_orders = sum(_f(r.get("orders")) for r in rows if r.get("search_asin"))
    return {
        "orders": round(orders, 4),
        "units": round(sum(_f(r.get("units")) for r in rows), 4),
        "sales": round(sum(_f(r.get("sales")) for r in rows), 2),
        "cost": round(sum(_f(r.get("cost")) for r in rows), 2),
        "parents": len({r.get("parent_asin") for r in rows if r.get("parent_asin")}),
        "children": len({r.get("child_asin") for r in rows if r.get("child_asin")}),
        "campaigns": len({r.get("campaign_id") for r in rows if r.get("campaign_id")}),
        "keyword_orders": round(kw_orders, 4),
        "asin_orders": round(asin_orders, 4),
        "unattributed_orders": round(max(0.0, orders - kw_orders - asin_orders), 4),
        "detail_missing": sum(1 for r in rows if r.get("detail_missing")),
    }
