# -*- coding: utf-8 -*-
"""搜索词处置任务：失败日志与手工活动计划离线测试。"""
import sqlite3

from backend import search_ops
from backend.ads_ops.errors import SellerAPIError


def _conn():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript("""
        CREATE TABLE online_products(
          asin TEXT, sku TEXT, parent_asin TEXT, raw_json TEXT);
        CREATE TABLE dim_product(
          asin TEXT, sku TEXT, parent_asin TEXT);
        CREATE TABLE dim_campaign(
          campaign_id TEXT, name TEXT, daily_budget TEXT);
    """)
    return conn


def test_error_summary_includes_seller_reason():
    exc = SellerAPIError("追加广告组失败",
                         details={"groupResp": {"code": -1,
                                                "groupErrMsg": "名称已存在"}})
    assert search_ops._error_summary(exc) == "追加广告组失败：名称已存在"
    detail = search_ops._error_detail(exc)
    assert detail["status"] == "seller_api_error"
    assert detail["details"]["groupResp"]["groupErrMsg"] == "名称已存在"


def test_log_failure_prints_details(caplog):
    exc = SellerAPIError("追加广告组失败",
                         details={"groupResp": {"code": -1,
                                                "groupErrMsg": "名称已存在"}})
    item = {"id": "ins_1", "action": "add_group", "term": "测试词",
            "campaign_name": "CA_测试_B0TEST", "campaign_id": "c1",
            "group_name": "GR_测试_B0TEST"}
    with caplog.at_level("ERROR", logger="search_ops"):
        info = search_ops._log_failure("op_test", item, exc, "confirm")
    assert info["summary"] == "追加广告组失败：名称已存在"
    assert "追加广告组失败：名称已存在" in caplog.text
    assert "GR_测试_B0TEST" in caplog.text
    assert "名称已存在" in caplog.text


def test_manual_instruction_reuses_existing_group(monkeypatch):
    conn = _conn()
    conn.execute("INSERT INTO online_products VALUES(?,?,?,?)",
                 ("B0CHILD001", "sku-1", "B0TEST1234",
                  '{"standardPrice": 100}'))
    conn.execute("INSERT INTO dim_campaign VALUES(?,?,?)",
                 ("c1", "CA_测试品_B0TEST1234_手动", "300"))
    campaign = "CA_测试品_B0TEST1234_手动"
    group = "GR_测试品_B0TEST1234_手动"
    monkeypatch.setattr(search_ops, "_live_overview", lambda: {
        "campaigns": [{"campaign_id": "c1", "campaign_name": campaign,
                       "targeting_type": "manual"}],
        "groups": [{"campaign_id": "c1", "group_name": group,
                    "amazon_group_id": "ag1", "group_id": "gi1",
                    "state": "enabled"}],
    })
    item = {"campaign_id": "c1", "campaign_name": campaign,
            "group_id": "gi1", "group_name": group, "term": "测试词",
            "cpc": 60, "parent_asins": ["B0TEST1234"]}
    items = search_ops._manual_instructions(conn, item, "keyword")
    assert len(items) == 1
    ins = items[0]
    assert ins["action"] == "add_keywords"
    assert ins["selector"] == {"campaign_id": "c1", "group": group}
    assert ins["group_id"] == "ag1"
    kws = ins["params"]["keywords"]
    assert {k["match_type"] for k in kws} == {"broad", "phrase", "exact"}
    assert all(k["bid"] == 60 for k in kws)


def test_manual_instruction_adds_group_when_group_missing(monkeypatch):
    conn = _conn()
    conn.execute("INSERT INTO online_products VALUES(?,?,?,?)",
                 ("B0CHILD001", "sku-1", "B0TEST1234",
                  '{"standardPrice": 100}'))
    conn.execute("INSERT INTO dim_campaign VALUES(?,?,?)",
                 ("c1", "CA_测试品_B0TEST1234_手动", "300"))
    campaign = "CA_测试品_B0TEST1234_手动"
    monkeypatch.setattr(search_ops, "_live_overview", lambda: {
        "campaigns": [{"campaign_id": "c1", "campaign_name": campaign,
                       "targeting_type": "manual"}],
        "groups": [],
    })
    item = {"campaign_id": "c1", "campaign_name": campaign,
            "group_id": "gi1", "group_name": "GR_测试品_B0TEST1234_手动",
            "term": "测试词", "cpc": 60,
            "parent_asins": ["B0TEST1234"]}
    items = search_ops._manual_instructions(conn, item, "keyword")
    assert items[0]["action"] == "add_group"
