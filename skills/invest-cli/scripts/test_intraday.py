#!/usr/bin/env python3
"""intraday 子命令与盘中微观结构适配器回归 — 全部离线（真实响应落盘 fixtures）。

覆盖四层，缺一不可：
1. **解析器锁定**：五档盘口下标 9..28、手→股 ×100、逐笔行字段、东财 fflow/margin/
   dividend 字段映射与单位；fixture 是真实上游响应，下标或单位写错直接红。
2. **末页倒取（对照旧版缺陷）**：腾讯逐笔必须从末页倒取最新成交；cn-market-data
   固定取 p=0 再 slice(-limit)，拿到的是开盘最早的 70 笔。这里用假分页锁住
   「非 p=0」与「指数探测 + 二分，不线性翻页」。
3. **契约与降级**：intraday 统一信封（ok/source/as_of/volume_unit/data/error/meta）、
   无效代码零网络请求、空数据 ok=true + 空列表 + note、单块失败仍保留成功块、
   东财→westock 兜底（同一 DTO + fallback_from/fallback_error）、双源失败保留两边原因。
4. **westock 空标题假成功**：`westock dividend sh515080` 只回 `#### sh515080` 却
   ok=true；修正后必须 ok=false（带正文的 events/buyback 输出不受影响，见
   test_westock_source.py）。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

_SCRIPTS = Path(__file__).resolve().parent
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))

_FIX = json.loads((_SCRIPTS / "tests_fixtures" / "intraday_samples.json")
                  .read_text(encoding="utf-8"))


# ── 1. 腾讯：五档盘口解析（qt 同响应下标 9..28） ───────────────────────────

def test_parse_order_book_from_real_qt_fixture() -> None:
    from sources import tencent

    book = tencent.parse_order_book(_FIX["qt_sh601398"], "sh601398")
    assert book is not None
    assert book["name"] == "工商银行"
    assert book["time"] == "2026-12-16 16:14:48"
    assert book["volume_unit"] == "股"
    assert [b["level"] for b in book["bids"]] == [1, 2, 3, 4, 5]
    assert [a["level"] for a in book["asks"]] == [1, 2, 3, 4, 5]
    # 买一 2625 手 → 262500 股；卖一 25837 手 → 2583700 股
    assert book["bids"][0] == {"level": 1, "price": 8.77, "volume": 262500}
    assert book["asks"][0] == {"level": 1, "price": 8.78, "volume": 2583700}


def test_parse_order_book_rejects_short_or_zero_book() -> None:
    from sources import tencent

    assert tencent.parse_order_book("", "sh601398") is None
    assert tencent.parse_order_book('v_sh601398="1~x~601398~0"', "sh601398") is None
    payload = _FIX["qt_sh601398"].split('"', 1)[1].rsplit('"', 1)[0]
    fields = payload.split("~")
    for i in range(9, 29):
        fields[i] = "0"
    zero_book = 'v_sh601398="' + "~".join(fields) + '";'
    assert tencent.parse_order_book(zero_book, "sh601398") is None, "停牌全 0 不得当盘口"


def test_order_book_invalid_market_rejected_without_network(monkeypatch) -> None:
    from sources import tencent

    called = {"n": 0}

    def boom(*a, **kw):
        called["n"] += 1
        raise AssertionError("非沪深代码不应发起网络请求")

    monkeypatch.setattr(tencent, "_http_get", boom)
    res = tencent.order_book("hk00700")
    assert res["ok"] is False and "沪深" in res["error"]
    assert called["n"] == 0


# ── 2. 腾讯：逐笔解析 + 末页定位 + 倒取 ────────────────────────────────────

def test_parse_trade_ticks_real_pages() -> None:
    from sources import tencent

    page0 = tencent.parse_trade_ticks(_FIX["tick_sh601398_page0"])
    assert len(page0) >= 50
    first = page0[0]
    assert first["seq"] == 0
    assert first["time"] == "09:25:01"
    assert first["price"] == 8.66
    assert first["volume"] == 1600800       # 16008 手 ×100
    assert first["amount"] == 13862928.0
    assert first["side"] == "S"

    last_page = tencent.parse_trade_ticks(_FIX["tick_sh601398_last_page"])
    assert last_page, "末页 fixture 应解析出行"
    assert last_page[-1]["seq"] > page0[-1]["seq"], "末页必须晚于首页（不能把 p=0 当最新）"
    assert last_page[-1]["time"] == "15:15:12"
    assert last_page[-1]["volume"] == 500    # 5 手 ×100

    assert tencent.parse_trade_ticks("") == []
    assert tencent.parse_trade_ticks("v_detail_data_sh601398=[]") == []


def test_find_latest_tick_page_is_sublinear() -> None:
    """7 页有效（0..6）→ 必须定位到 6，且不能逐页线性翻到空页。"""
    from sources import tencent

    pages = {i: [{"seq": i * 3 + j} for j in range(3)] for i in range(7)}
    calls: list[int] = []

    def fetch(page: int) -> list[dict]:
        calls.append(page)
        return pages.get(page, [])

    last_page, rows = tencent.find_latest_tick_page(fetch)
    assert last_page == 6 and rows[0]["seq"] == 18
    assert 0 in calls and 6 in calls
    assert len(calls) <= 9, f"应为指数探测+二分而非线性翻页：{calls}"
    assert tencent.find_latest_tick_page(lambda p: []) == (0, [])


def test_ticks_collects_latest_across_pages(monkeypatch) -> None:
    """limit 超过末页行数时向前补页，最终仍是全序列最新的 limit 笔。"""
    from sources import tencent

    pages = {
        0: 'v_detail_data_sh601398=[0,"0/09:30:00/10.0/0/100/100000/B|1/09:30:01/10.1/0/100/101000/S"]',
        1: 'v_detail_data_sh601398=[1,"2/09:30:02/10.2/0/200/204000/B|3/09:30:03/10.3/0/200/206000/B"]',
    }

    def fake_get(url: str) -> str:
        page = int(url.rsplit("p=", 1)[1])
        return pages.get(page, "")

    monkeypatch.setattr(tencent, "_http_get_gbk", fake_get)
    res = tencent.ticks("sh601398", limit=3)
    assert res["ok"] is True
    items = res["data"]["items"]
    assert [it["seq"] for it in items] == [1, 2, 3], "必须是末尾 3 笔而非首页 3 笔"
    assert items[-1]["price"] == 10.3
    assert items[-1]["volume"] == 20000     # 200 手 ×100
    assert res["data"]["last_page"] == 1


def test_ticks_empty_upstream_is_ok_with_note(monkeypatch) -> None:
    from sources import tencent

    monkeypatch.setattr(tencent, "_http_get_gbk", lambda url: "")
    res = tencent.ticks("sh601398", limit=5)
    assert res["ok"] is True
    assert res["data"]["items"] == []
    assert "note" in res["data"]


# ── 3. 东财：资金流 / 两融 / 分红解析（真实 payload fixtures） ───────────────

def test_parse_minute_flow_real_fixture() -> None:
    from sources import eastmoney

    parsed = eastmoney.parse_minute_flow(_FIX["minute_flow_sh601398"], "sh601398")
    assert parsed["code"] == "601398" and parsed["name"] == "工商银行"
    pt = parsed["points"][0]
    assert pt == {
        "time": "2026-12-16 09:31",
        "main_net_inflow": -8233291.0,
        "small_net_inflow": 6909331.0,
        "medium_net_inflow": 1358641.0,
        "large_net_inflow": -8949285.0,
        "super_net_inflow": 715994.0,
    }


def test_minute_flow_slices_limit_and_handles_empty(monkeypatch) -> None:
    from sources import eastmoney

    lines = [
        "2026-12-16 09:31,1,2,3,4,5",
        "2026-12-16 09:32,6,7,8,9,10",
        "2026-12-16 09:33,11,12,13,14,15",
    ]
    monkeypatch.setattr(
        eastmoney, "_fetch_json",
        lambda url, timeout=10: {"data": {"code": "601398", "name": "工商银行", "klines": lines}})
    res = eastmoney.minute_flow("sh601398", limit=2)
    assert res["ok"] is True
    assert [p["time"] for p in res["data"]["points"]] == [
        "2026-12-16 09:32", "2026-12-16 09:33"]
    assert res["data"]["points"][-1]["main_net_inflow"] == 11.0

    monkeypatch.setattr(
        eastmoney, "_fetch_json",
        lambda url, timeout=10: {"data": {"code": "601398", "name": "工商银行", "klines": []}})
    empty = eastmoney.minute_flow("sh601398")
    assert empty["ok"] is True and empty["data"]["points"] == [] and empty["data"].get("note")


def test_minute_flow_transport_error_is_not_empty(monkeypatch) -> None:
    from sources import eastmoney

    def boom(url, timeout=10):
        raise eastmoney.EastmoneyHTTPError("东财请求失败: Remote end closed")

    monkeypatch.setattr(eastmoney, "_fetch_json", boom)
    res = eastmoney.minute_flow("sh601398")
    assert res["ok"] is False and "东财请求失败" in res["error"]


def test_parse_daily_flow_real_fixture_and_ratios() -> None:
    from sources import eastmoney

    parsed = eastmoney.parse_daily_flow(_FIX["daily_flow_sh601398"], "sh601398")
    assert len(parsed["items"]) == 2
    old, new = parsed["items"]
    assert old["date"] == "2026-06-23"
    assert old["main_net_inflow"] == 466376080.0
    assert old["small_net_inflow"] == -353214528.0
    assert old["medium_net_inflow"] == -113161568.0
    assert old["large_net_inflow"] == 135148240.0
    assert old["super_net_inflow"] == 331227840.0
    assert old["main_net_ratio"] == 11.8
    assert old["small_net_ratio"] == -8.93
    assert old["super_net_ratio"] == 8.38
    assert new["date"] == "2026-12-16"


def test_daily_flow_date_filter_and_limit(monkeypatch) -> None:
    from sources import eastmoney

    klines = [
        "2026-12-14,1,2,3,4,5,1,2,3,4,5",
        "2026-12-15,1,2,3,4,5,1,2,3,4,5",
        "2026-12-16,1,2,3,4,5,1,2,3,4,5",
    ]
    monkeypatch.setattr(
        eastmoney, "_fetch_json",
        lambda url, timeout=10: {"data": {"code": "601398", "name": "工商银行", "klines": klines}})
    res = eastmoney.daily_flow("sh601398", limit=10, start="2026-12-15", end="2026-12-16")
    assert [it["date"] for it in res["data"]["items"]] == ["2026-12-15", "2026-12-16"]
    res_one = eastmoney.daily_flow("sh601398", limit=1)
    assert [it["date"] for it in res_one["data"]["items"]] == ["2026-12-16"]


def test_parse_margin_real_fixture() -> None:
    from sources import eastmoney

    parsed = eastmoney.parse_margin(_FIX["margin_sh601398"], "sh601398")
    row = parsed["items"][0]
    assert row["trade_date"] == "2026-12-15"
    assert row["name"] == "工商银行"
    assert row["financing_balance"] == 1920885646.0
    assert row["financing_buy_amount"] == 137558596.0
    assert row["financing_repay_amount"] == 276701018.0
    assert row["financing_net_buy_amount"] == -139142422.0
    assert row["financing_balance_ratio"] == 0.08198647
    assert row["securities_lending_balance"] == 380562039.0
    assert row["margin_balance"] == 2301447685.0
    assert row["close_price"] == 8.69
    assert row["change_pct"] == -1.0251


def test_margin_empty_result_is_ok_with_note(monkeypatch) -> None:
    from sources import eastmoney

    monkeypatch.setattr(eastmoney, "_fetch_json", lambda url, timeout=10: {"result": None})
    res = eastmoney.margin("sh601398")
    assert res["ok"] is True and res["data"]["items"] == [] and res["data"].get("note")


def test_parse_stock_dividends_real_fixture_and_non_distribution_filter() -> None:
    from sources import eastmoney

    parsed = eastmoney.parse_stock_dividends(_FIX["stock_dividend_sh601398"], "sh601398")
    first = parsed["items"][0]
    assert first["report_date"] == "2026-06-30"
    assert first["notice_date"] == "2026-10-15"
    assert first["plan"].startswith("10派1.511元")
    assert first["ex_dividend_date"] == "2026-10-21"
    assert first["cash_per_share"] == 0.1511
    assert first["progress"] == "实施分配"
    second = parsed["items"][1]
    assert second["cash_per_share"] == 0.1689
    assert second["ex_dividend_date"] == "2026-05-13"

    payload = {"result": {"data": [
        {"IMPL_PLAN_PROFILE": "不分配不转增", "REPORT_DATE": "2025-12-31 00:00:00"},
        {"IMPL_PLAN_PROFILE": "10派2元(含税)", "REPORT_DATE": "2024-12-31 00:00:00",
         "PRETAX_BONUS_RMB": 2.0, "NOTICE_DATE": "2025-04-01 00:00:00"},
    ]}}
    items = eastmoney.parse_stock_dividends(payload, "sh601398")["items"]
    assert len(items) == 1 and items[0]["cash_per_share"] == 0.2


def test_parse_fund_dividends_real_fixture() -> None:
    from sources import eastmoney

    parsed = eastmoney.parse_fund_dividends(_FIX["fund_dividend_sh515080"], "sh515080")
    first = parsed["items"][0]
    assert first["notice_date"] == "2026-12-16"
    assert first["ex_dividend_date"] == "2026-12-21"
    assert first["record_date"] == "2026-12-18"
    assert first["pay_date"] == "2026-12-24"
    assert first["cash_per_share"] == 0.02
    assert first["plan"] == "0.0200元"


def test_dividend_routes_etf_to_fund_endpoint_and_stock_to_stock(monkeypatch) -> None:
    from sources import eastmoney

    calls: list[str] = []

    def fake(url: str, timeout: float = 10):
        calls.append(url)
        if "RPT_F10_FUND_DIVIDEND" in url:
            return _FIX["fund_dividend_sh515080"]
        return _FIX["stock_dividend_sh601398"]

    monkeypatch.setattr(eastmoney, "_fetch_json", fake)
    etf = eastmoney.dividend("sh515080", limit=1)
    assert etf["ok"] is True and etf["data"]["instrument"] == "fund"
    assert len(calls) == 1 and "RPT_F10_FUND_DIVIDEND" in calls[0], "ETF 应直接走基金分红接口"

    calls.clear()
    stock = eastmoney.dividend("sh601398", limit=1)
    assert stock["ok"] is True and stock["data"]["instrument"] == "stock"
    assert len(calls) == 1 and "RPT_SHAREBONUS_DET" in calls[0]


# ── 4. cmd_intraday：信封 / 选区 / 错误语义 / 兜底 ──────────────────────────

def test_parse_sections_default_aliases_and_unknown() -> None:
    import cmd_intraday

    assert cmd_intraday.parse_sections("") == (list(cmd_intraday.DEFAULT_SECTIONS), "")
    picked, err = cmd_intraday.parse_sections("book,flow,etf_dividend,book")
    assert err == "" and picked == ["order_book", "minute_flow", "dividend"]
    picked_all, _ = cmd_intraday.parse_sections("all")
    assert picked_all == list(cmd_intraday.ALL_SECTIONS)
    bad, err = cmd_intraday.parse_sections("book,bogus")
    assert bad == [] and "未知区块" in err


def test_invalid_code_fails_before_any_network(monkeypatch, capsys) -> None:
    import cmd_intraday
    from sources import eastmoney, tencent

    def boom(*a, **kw):
        raise AssertionError("无效代码不得发起任何网络请求")

    for attr in ("order_book", "ticks"):
        monkeypatch.setattr(tencent, attr, boom)
    for attr in ("minute_flow", "daily_flow", "margin", "dividend"):
        monkeypatch.setattr(eastmoney, attr, boom)

    rc = cmd_intraday.run("00700", sections="all", as_json=True)
    out = json.loads(capsys.readouterr().out)
    assert rc == 1 and out["ok"] is False
    assert out["source"] == "invest-cli"
    assert "沪深" in out["error"]
    assert out["data"] == {}


def test_all_sections_success_envelope_contract(monkeypatch, capsys) -> None:
    import cmd_intraday

    def fake_fetch(section: str, sym: str, limit: int) -> dict:
        src = "tencent" if section in ("order_book", "ticks") else "eastmoney"
        if section == "order_book":
            data = {"symbol": sym, "name": "工商银行", "time": "2026-12-16 15:00:00",
                    "bids": [], "asks": [], "volume_unit": "股"}
        else:
            data = {"symbol": sym, "items": [{"time": "15:00:00"}], "count": 1}
        return {"source": src, "kind": section, "ok": True, "data": data, "error": None}

    monkeypatch.setattr(cmd_intraday, "_fetch_section", fake_fetch)
    rc = cmd_intraday.run("601398", sections="all", limit=5, as_json=True)
    out = json.loads(capsys.readouterr().out)
    assert rc == 0 and out["ok"] is True
    assert {"ok", "source", "as_of", "volume_unit", "data", "error", "meta"} <= set(out)
    assert out["volume_unit"] == "股"
    assert out["as_of"].endswith("+08:00")
    assert out["source"] == "tencent+eastmoney"
    assert out["error"] is None
    assert list(out["data"].keys()) == list(cmd_intraday.ALL_SECTIONS)
    assert all(v["ok"] for v in out["meta"]["sections"].values())
    assert out["meta"]["data_as_of"]["order_book"] == "2026-12-16 15:00:00"


def test_partial_failure_keeps_successful_blocks(monkeypatch, capsys) -> None:
    import cmd_intraday

    def fake_fetch(section: str, sym: str, limit: int) -> dict:
        if section == "ticks":
            return {"source": "tencent", "kind": section, "ok": False, "data": None,
                    "error": "腾讯行情请求失败: timeout"}
        return {"source": "tencent", "kind": section, "ok": True,
                "data": {"symbol": sym, "bids": [], "asks": []}, "error": None}

    monkeypatch.setattr(cmd_intraday, "_fetch_section", fake_fetch)
    rc = cmd_intraday.run("601398", sections="order_book,ticks", as_json=True)
    out = json.loads(capsys.readouterr().out)
    assert rc == 1 and out["ok"] is False
    assert "ticks" in out["error"] and "timeout" in out["error"]
    assert "order_book" in out["data"] and "ticks" not in out["data"]
    assert out["meta"]["sections"]["order_book"]["ok"] is True
    assert out["meta"]["sections"]["ticks"]["ok"] is False


def _westock_ok(output: str) -> dict:
    return {"source": "westock", "kind": "cli", "ok": True,
            "data": {"command": "westock fake", "argv_normalized": False, "output": output},
            "error": None}


def test_daily_flow_falls_back_to_westock_as_same_dto(monkeypatch) -> None:
    import cmd_intraday
    from sources import eastmoney, westock

    monkeypatch.setattr(eastmoney, "daily_flow", lambda *a, **kw: {
        "source": "eastmoney", "kind": "daily_flow", "ok": False, "data": None,
        "error": "东财请求失败: timeout"})
    monkeypatch.setattr(westock, "call", lambda args: _westock_ok(_FIX["westock_flow_sh601398"]))
    res = cmd_intraday._fetch_section("daily_flow", "sh601398", 3)
    assert res["ok"] is True and res["source"] == "westock"
    assert res["data"]["fallback_from"] == "eastmoney"
    assert "timeout" in res["data"]["fallback_error"]
    item = res["data"]["items"][0]
    assert item["date"] == "2026-12-16"
    assert item["main_net_inflow"] == 353550019.0
    assert item["super_net_inflow"] == 332857348.0
    assert item["large_net_inflow"] == 20692671.0
    assert item["medium_net_inflow"] == -172148843.0
    assert item["small_net_inflow"] == -181401175.0


def test_margin_falls_back_to_westock_as_same_dto(monkeypatch) -> None:
    import cmd_intraday
    from sources import eastmoney, westock

    monkeypatch.setattr(eastmoney, "margin", lambda *a, **kw: {
        "source": "eastmoney", "kind": "margin", "ok": False, "data": None,
        "error": "东财请求失败: 403"})
    monkeypatch.setattr(westock, "call", lambda args: _westock_ok(_FIX["westock_margin_sh601398"]))
    res = cmd_intraday._fetch_section("margin", "sh601398", 7)
    assert res["ok"] is True and res["source"] == "westock"
    assert res["data"]["fallback_from"] == "eastmoney"
    item = res["data"]["items"][0]
    assert item["trade_date"] == "2026-12-15"
    assert item["financing_balance"] == 1920885646.0
    assert item["securities_lending_balance"] == 380562039.0
    assert item["margin_balance"] == 2301447685.0
    assert item["close_price"] == 8.69


def test_dividend_falls_back_to_westock_with_exact_plan_math(monkeypatch) -> None:
    import cmd_intraday
    from sources import eastmoney, westock

    monkeypatch.setattr(eastmoney, "dividend", lambda *a, **kw: {
        "source": "eastmoney", "kind": "dividend", "ok": False, "data": None,
        "error": "东财请求失败: timeout"})
    monkeypatch.setattr(westock, "call", lambda args: _westock_ok(_FIX["westock_dividend_sh601398"]))
    res = cmd_intraday._fetch_section("dividend", "sh601398", 10)
    assert res["ok"] is True and res["source"] == "westock"
    assert res["data"]["fallback_from"] == "eastmoney"
    first = res["data"]["items"][0]
    # 方案原文「10派1.689元」→ 每股 0.1689（不是 westock 的 1.69 舍入值 /10）
    assert first["cash_per_share"] == 0.1689
    assert first["ex_dividend_date"] == "2026-05-13"
    assert first["report_date"] == "2025-12-31"


def test_double_source_failure_keeps_both_reasons(monkeypatch) -> None:
    import cmd_intraday
    from sources import eastmoney, westock

    monkeypatch.setattr(eastmoney, "daily_flow", lambda *a, **kw: {
        "source": "eastmoney", "kind": "daily_flow", "ok": False, "data": None,
        "error": "东财请求失败: timeout"})
    monkeypatch.setattr(westock, "call", lambda args: {
        "source": "westock", "kind": "cli", "ok": False, "data": None,
        "error": "westock fund flow sh601398 失败(rc=1)"})
    res = cmd_intraday._fetch_section("daily_flow", "sh601398", 3)
    assert res["ok"] is False
    assert "东财:" in res["error"] and "westock:" in res["error"]
    assert "timeout" in res["error"] and "rc=1" in res["error"]


def test_etf_dividend_empty_after_westock_fix_and_eastmoney_failure(monkeypatch) -> None:
    """ETF 走 westock 只能拿到空标题（已判失败）→ 双源失败 error 同时保留两边原因。"""
    import cmd_intraday
    from sources import eastmoney, westock

    monkeypatch.setattr(eastmoney, "dividend", lambda *a, **kw: {
        "source": "eastmoney", "kind": "dividend", "ok": False, "data": None,
        "error": "东财请求失败: timeout"})
    monkeypatch.setattr(westock, "call", lambda args: {
        "source": "westock", "kind": "cli", "ok": False, "data": None,
        "error": "westock dividend sh515080 只返回了标题，视为空结果"})
    res = cmd_intraday._fetch_section("dividend", "sh515080", 5)
    assert res["ok"] is False
    assert "东财:" in res["error"] and "westock:" in res["error"]


# ── 5. westock 空标题假成功回归 ─────────────────────────────────────────────

class _FakeProc:
    def __init__(self, rc=0, out="", err=""):
        self.returncode, self.stdout, self.stderr = rc, out, err


def test_westock_empty_heading_output_is_rejected(monkeypatch) -> None:
    from sources import westock

    monkeypatch.setattr(westock.shutil, "which", lambda name: "/fake/westock")
    monkeypatch.setattr(
        westock.subprocess, "run",
        lambda *a, **kw: _FakeProc(rc=0, out=_FIX["westock_dividend_sh515080"]))
    res = westock.call(["dividend", "sh515080"])
    assert res["ok"] is False, "只有标题行的输出不是数据（旧实现返回 ok=True 假成功）"
    assert "只返回了标题" in res["error"]
