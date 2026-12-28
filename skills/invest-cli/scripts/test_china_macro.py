#!/usr/bin/env python3
"""中国宏观适配器回归测试 — 不联网，mock 东财 JSON 与央行 HTML 两条通道。

覆盖：9 类指标 + 10Y 国债收益率各返回最近 N 期与 as_of；缺失值跳过不补 0；
部分失败不写失败缓存；央行社融表未补零月份归一化、空行跳过、畸形表报错；
全失败返回 fail_envelope；detect() 真实探测判据；intent macro 中国分支降级链。
"""
from __future__ import annotations

import json
import urllib.error
from pathlib import Path

_SCRIPTS = Path(__file__).resolve().parent

import sources.china_macro as cm  # noqa: E402


_EM_ROWS = {
    "RPT_ECONOMY_GDP": [
        {"TIME": "2026年第1-3季度", "DOMESTICL_PRODUCT_BASE": 1071071.2, "SUM_SAME": 4.6},
        {"TIME": "2026年第1-2季度", "DOMESTICL_PRODUCT_BASE": 700000.0, "SUM_SAME": 4.8},
    ],
    "RPT_ECONOMY_CPI": [
        {"TIME": "2026年11月份", "NATIONAL_SAME": 0.6, "NATIONAL_SEQUENTIAL": -0.2},
        {"TIME": "2026年10月份", "NATIONAL_SAME": 0.4, "NATIONAL_SEQUENTIAL": 0.1},
    ],
    "RPT_ECONOMY_PPI": [
        {"TIME": "2026年11月份", "BASE_SAME": 5.3},
        {"TIME": "2026年10月份", "BASE_SAME": 4.9},
    ],
    "RPT_ECONOMY_PMI": [
        {"TIME": "2026年11月份", "MAKE_INDEX": 49.4, "NMAKE_INDEX": 49.7},
        {"TIME": "2026年10月份", "MAKE_INDEX": 49.0, "NMAKE_INDEX": 50.1},
    ],
    "RPT_ECONOMY_CURRENCY_SUPPLY": [
        {"TIME": "2026年11月份", "BASIC_CURRENCY": 3610439.85, "BASIC_CURRENCY_SAME": 7.1},
        {"TIME": "2026年10月份", "BASIC_CURRENCY": 3550000.0, "BASIC_CURRENCY_SAME": 7.3},
    ],
    "RPT_ECONOMY_INDUS_GROW": [
        {"TIME": "2026年11月份", "BASE_SAME": 4.6, "BASE_ACCUMULATE": 5.2},
        {"TIME": "2026年10月份", "BASE_SAME": 4.9, "BASE_ACCUMULATE": 5.4},
    ],
    "RPT_ECONOMY_ASSET_INVEST": [
        {"TIME": "2026年11月份", "BASE": 30283, "BASE_SAME": -13.78, "BASE_ACCUMULATE": 395107},
        {"TIME": "2026年10月份", "BASE": 31000, "BASE_SAME": -12.0, "BASE_ACCUMULATE": 364824},
    ],
    "RPT_ECONOMY_TOTAL_RETAIL": [
        {"TIME": "2026年11月份", "RETAIL_TOTAL": 44096.2, "RETAIL_TOTAL_SAME": 0.5,
         "RETAIL_TOTAL_ACCUMULATE": 460560.1, "RETAIL_ACCUMULATE_SAME": 1.0},
        {"TIME": "2026年10月份", "RETAIL_TOTAL": 45000.0, "RETAIL_TOTAL_SAME": 1.2,
         "RETAIL_TOTAL_ACCUMULATE": 416463.9, "RETAIL_ACCUMULATE_SAME": 1.1},
    ],
    "RPTA_WEB_TREASURYYIELD": [
        {"SOLAR_DATE": "2026-12-25 00:00:00", "EMM00166466": 1.5497, "EMM00588704": 1.121,
         "EMM00166462": 1.2819, "EMM00166469": 1.9613, "EMM01276014": 0.4287},
        {"SOLAR_DATE": "2026-12-24 00:00:00", "EMM00166466": 1.56, "EMM00588704": 1.13,
         "EMM00166462": 1.29, "EMM00166469": 1.97, "EMM01276014": 0.43},
    ],
}

_PBC_INDEX = (
    "<a href='/diaochatongjisi/116219/116319/2025ntjsj/shrzgm/index.html'>2025</a>"
    "<a href='/diaochatongjisi/116219/116319/2026ntjsj/shrzgm/index.html'>2026</a>"
)
_PBC_YEAR = (
    "<a href='/diaochatongjisi/attachDir/2026/12/flow.htm'>htm</a>"
    "<a href='/diaochatongjisi/attachDir/2026/12/stock.htm'>htm</a>"
)
_PBC_FLOW = """<table>
<tr><td>社会融资规模增量统计表</td></tr>
<tr><td>社会融资规模增量</td><td>人民币贷款</td><td>外币贷款（折合人民币）</td><td>委托贷款</td>
<td>信托贷款</td><td>未贴现银行承兑汇票</td><td>企业债券</td><td>政府债券</td>
<td>非金融企业境内股票融资</td><td>存款类金融机构资产支持证券</td><td>贷款核销</td></tr>
<tr><td>2026.11</td><td>24800</td><td>12000</td><td>100</td><td>-50</td><td>-4</td><td>6293</td>
<td>5033</td><td>9764</td><td>291</td><td>-99</td><td>355</td></tr>
<tr><td>2026.10</td><td>21000</td><td>11000</td><td>80</td><td>-40</td><td>-3</td><td>5000</td>
<td>4800</td><td>9000</td><td>250</td><td>-80</td><td>300</td></tr>
<tr><td>&nbsp;</td><td></td><td></td><td></td><td></td><td></td><td></td><td></td><td></td><td></td><td></td><td></td></tr>
</table>"""
_PBC_STOCK = """<table>
<tr><td>社会融资规模存量统计表</td><td></td><td></td><td></td></tr>
<tr><td>项目 Items</td><td>2026.1</td><td>2026.2</td><td>2026.10</td><td>2026.11</td><td>2026.12</td></tr>
<tr><td>社会融资规模存量 AFRE(stock)</td>
<td>449.11</td><td>8.2</td><td>450.0</td><td>8.1</td><td>460.0</td><td>7.5</td>
<td>470.67</td><td>7.0</td><td>&nbsp;</td><td></td></tr>
</table>"""


def _fake_json(url, host, key, ttl, timeout=cm.DEFAULT_TIMEOUT):
    for report, rows in _EM_ROWS.items():
        if f"reportName={report}" in url:
            return {"result": {"data": rows}}
    raise AssertionError(f"unexpected url: {url}")


def _fake_text(url, host, key, ttl, encoding="utf-8"):
    if url == cm._PBC_INDEX_URL:
        return _PBC_INDEX
    if url.endswith("2026ntjsj/shrzgm/index.html"):
        return _PBC_YEAR
    if url.endswith("/flow.htm"):
        return _PBC_FLOW
    if url.endswith("/stock.htm"):
        return _PBC_STOCK
    raise AssertionError(f"unexpected url: {url}")


def test_cn_macro_returns_nine_indicators_and_bond_yield(monkeypatch) -> None:
    monkeypatch.setattr(cm, "_fetch_json", _fake_json)
    monkeypatch.setattr(cm, "_fetch_text", _fake_text)

    res = cm.cn_macro(limit=2)
    assert res["ok"] is True and res["source"] == "china_macro" and res["kind"] == "cn_macro"
    data = res["data"]
    expected = {
        "gdp", "cpi", "ppi", "pmi", "m2", "industrial_output",
        "fixed_asset_investment", "retail_sales", "social_financing", "bond_yield_10y",
    }
    assert set(data["series"]) == expected
    assert set(data["latest"]) == expected
    assert set(data["as_of"]) == expected
    assert data["errors"] == []

    assert data["latest"]["gdp"]["yoy_pct"] == 4.6
    assert data["latest"]["cpi"]["yoy_pct"] == 0.6
    assert data["latest"]["ppi"]["yoy_pct"] == 5.3
    assert data["latest"]["pmi"]["manufacturing"] == 49.4
    assert data["latest"]["m2"]["yoy_pct"] == 7.1
    assert data["latest"]["industrial_output"]["yoy_pct"] == 4.6
    assert data["latest"]["fixed_asset_investment"]["yoy_pct"] == -13.78
    assert data["latest"]["retail_sales"]["yoy_pct"] == 0.5
    assert data["latest"]["bond_yield_10y"]["yield_10y_pct"] == 1.5497
    assert data["latest"]["bond_yield_10y"]["spread_10y_2y_pct"] == 0.4287
    assert data["as_of"]["bond_yield_10y"] == "2026-12-25"

    # 社融：存量（万亿元）+ 同比 + 增量（亿元）合并，按归一化月份降序，2026.12 空行跳过
    sf = data["series"]["social_financing"]
    assert [r["period"] for r in sf] == ["2026.11", "2026.10"]
    assert sf[0]["stock_trillion_cny"] == 470.67 and sf[0]["yoy_pct"] == 7.0
    assert sf[0]["flow_100m_cny"] == 24800 and sf[0]["gov_bonds_100m_cny"] == 9764
    assert data["as_of"]["social_financing"] == "2026.11"
    assert len(data["series"]["cpi"]) == 2


def test_missing_values_are_dropped_not_zero(monkeypatch) -> None:
    rows = {
        "RPT_ECONOMY_CPI": [
            {"TIME": "2026年11月份", "NATIONAL_SAME": None, "NATIONAL_SEQUENTIAL": "-"},
            {"TIME": "2026年10月份", "NATIONAL_SAME": 0.4, "NATIONAL_SEQUENTIAL": 0.1},
        ],
    }

    def _json(url, host, key, ttl, timeout=cm.DEFAULT_TIMEOUT):
        for report, data in rows.items():
            if f"reportName={report}" in url:
                return {"result": {"data": data}}
        raise RuntimeError("down")

    monkeypatch.setattr(cm, "_fetch_json", _json)
    monkeypatch.setattr(cm, "_fetch_text", lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("down")))

    res = cm.cn_macro(limit=2)
    assert res["ok"] is True
    cpi = res["data"]["series"]["cpi"]
    assert len(cpi) == 1 and cpi[0]["period"] == "2026年10月份"
    assert res["data"]["as_of"]["cpi"] == "2026年10月份"
    assert any("gdp" in e for e in res["data"]["errors"])
    assert any("social_financing" in e for e in res["data"]["errors"])


def test_partial_failure_does_not_pollute_cache(monkeypatch, tmp_path) -> None:
    """失败请求不得写缓存：PPI 抛网络错后缓存目录里没有 PPI 条目，下次仍会重试。"""
    monkeypatch.setenv("INVEST_CLI_CACHE_DIR", str(tmp_path))

    class _Resp:
        def __init__(self, body: bytes) -> None:
            self._body = body

        def read(self) -> bytes:
            return self._body

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    calls: list[str] = []

    def _open(req, timeout, allowed_host=None):
        url = req.full_url
        calls.append(url)
        if "RPT_ECONOMY_PPI" in url:
            raise urllib.error.URLError("timeout")
        for report, rows in _EM_ROWS.items():
            if f"reportName={report}" in url:
                return _Resp(json.dumps({"result": {"data": rows}}).encode())
        raise AssertionError(url)

    monkeypatch.setattr(cm, "guarded_open", _open)
    monkeypatch.setattr(cm, "_fetch_text", lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("down")))

    res = cm.cn_macro(limit=2)
    assert res["ok"] is True
    assert any("ppi" in e for e in res["data"]["errors"])
    assert "ppi" not in res["data"]["series"]
    import _common

    ppi_path = _common.cache_path("china_macro", "em_RPT_ECONOMY_PPI_REPORT_DATE", create=False)
    cpi_path = _common.cache_path("china_macro", "em_RPT_ECONOMY_CPI_REPORT_DATE", create=False)
    assert not ppi_path.exists(), "失败请求被写进了缓存"
    assert cpi_path.exists()

    # 第二次调用 PPI 仍会重试（未被负缓存短路）
    before = sum(1 for u in calls if "RPT_ECONOMY_PPI" in u)
    cm.cn_macro(limit=2)
    after = sum(1 for u in calls if "RPT_ECONOMY_PPI" in u)
    assert after == before + 1


def test_detect_bypasses_cache_for_live_probe(monkeypatch, tmp_path) -> None:
    """detect() 必须绕过长缓存实时探测，不读写 6 小时缓存。"""
    monkeypatch.setenv("INVEST_CLI_CACHE_DIR", str(tmp_path))

    class _Resp:
        def __init__(self, body: bytes) -> None:
            self._body = body

        def read(self) -> bytes:
            return self._body

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    calls = 0

    def _open(req, timeout, allowed_host=None):
        nonlocal calls
        calls += 1
        return _Resp(json.dumps({"result": {"data": [{"NATIONAL_SAME": 0.6}]}}).encode())

    monkeypatch.setattr(cm, "guarded_open", _open)
    assert cm.detect()[0] is True
    assert cm.detect()[0] is True
    assert calls == 2
    assert list((tmp_path / "china_macro").glob("*.json")) == []


def test_pbc_social_financing_falls_back_to_previous_year(monkeypatch) -> None:
    """年初最新年度目录若尚无 .htm 链接，应回退上一年度目录。"""
    def _text(url, host, key, ttl, encoding="utf-8"):
        if url == cm._PBC_INDEX_URL:
            return (
                "<a href='/diaochatongjisi/116219/116319/2026ntjsj/shrzgm/index.html'>2026</a>"
                "<a href='/diaochatongjisi/116219/116319/2027ntjsj/shrzgm/index.html'>2027</a>"
            )
        if url.endswith("2027ntjsj/shrzgm/index.html"):
            return "<div>暂无统计表</div>"
        if url.endswith("2026ntjsj/shrzgm/index.html"):
            return _PBC_YEAR
        if url.endswith("/flow.htm"):
            return _PBC_FLOW
        if url.endswith("/stock.htm"):
            return _PBC_STOCK
        raise AssertionError(url)

    monkeypatch.setattr(cm, "_fetch_text", _text)
    series, errors = cm._pbc_social_financing(2)
    assert errors == []
    assert [r["period"] for r in series] == ["2026.11", "2026.10"]


def test_pbc_stock_parser_normalizes_unpadded_months() -> None:
    rows = cm._parse_pbc_stock(_PBC_STOCK)
    assert [r["period"] for r in rows] == ["2026.11", "2026.10", "2026.02", "2026.01"]
    assert rows[0] == {"period": "2026.11", "stock_trillion_cny": 470.67, "yoy_pct": 7.0}


def test_pbc_flow_parser_skips_blank_and_malformed_rows() -> None:
    html = """<table>
<tr><td>社会融资规模增量统计表</td></tr>
<tr><td>2026.1</td><td>100</td><td>50</td><td>1</td><td>0</td><td>0</td><td>0</td>
<td>0</td><td>0</td><td>0</td><td>0</td><td>0</td></tr>
<tr><td>2026.02</td><td>-</td><td>1</td><td>1</td><td>1</td><td>1</td><td>1</td>
<td>1</td><td>1</td><td>1</td><td>1</td><td>1</td></tr>
<tr><td>2026.03</td><td>1</td><td>1</td></tr>
<tr><td>合计</td><td>1</td><td>1</td><td>1</td><td>1</td><td>1</td><td>1</td>
<td>1</td><td>1</td><td>1</td><td>1</td><td>1</td></tr>
</table>"""
    rows = cm._parse_pbc_flow(html)
    assert [r["period"] for r in rows] == ["2026.01"]
    assert rows[0]["total_100m_cny"] == 100.0


def test_pbc_stock_parser_rejects_malformed_table() -> None:
    import pytest

    with pytest.raises(RuntimeError, match="月份表头"):
        cm._parse_pbc_stock("<table><tr><td>社会融资规模存量统计表</td></tr></table>")
    with pytest.raises(RuntimeError, match="社会融资规模存量"):
        cm._parse_pbc_stock(
            "<table><tr><td>项目</td><td>2026.1</td><td>2026.2</td></tr>"
            "<tr><td>其他行</td><td>1</td><td>2</td></tr></table>"
        )


def test_all_fail_returns_fail_envelope(monkeypatch) -> None:
    monkeypatch.setattr(cm, "_fetch_json", lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("down")))
    monkeypatch.setattr(cm, "_fetch_text", lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("down")))
    res = cm.cn_macro()
    assert res["ok"] is False and res["source"] == "china_macro" and res["kind"] == "cn_macro"
    assert res["data"] is None and "down" in res["error"]


def test_detect_uses_real_probe(monkeypatch) -> None:
    monkeypatch.setattr(cm, "_em_macro_series", lambda *a, **kw: [{"NATIONAL_SAME": 0.6}])
    ok, detail = cm.detect()
    assert ok is True and "免 Key" in detail

    monkeypatch.setattr(cm, "_em_macro_series", lambda *a, **kw: [{"NATIONAL_SAME": None}])
    ok, detail = cm.detect()
    assert ok is False and "探测失败" in detail

    monkeypatch.setattr(cm, "_em_macro_series", lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("timeout")))
    ok, detail = cm.detect()
    assert ok is False and "timeout" in detail


def test_intent_cn_falls_back_to_ttskill_then_argo(monkeypatch) -> None:
    """china_macro 失败 → ttskill；ttskill 也失败 → argo nbs_stats。"""
    import cmd_intent as m
    from sources import argo as argo_src, china_macro, registry as reg_mod, ttskill

    monkeypatch.setattr(reg_mod, "detect", lambda conf: (True, "ok"))
    monkeypatch.setattr(china_macro, "cn_macro", lambda: {"ok": False, "data": None, "error": "down"})
    monkeypatch.setattr(ttskill, "invoke_scene", lambda scene, args: {"ok": True, "source": "ttskill", "data": {}})
    assert m._macro_pipeline("中国 CPI")["source"] == "ttskill"

    monkeypatch.setattr(ttskill, "invoke_scene", lambda scene, args: {"ok": False, "data": None, "error": "down"})
    seen: list[tuple[str, str]] = []
    monkeypatch.setattr(
        argo_src, "search",
        lambda q, engine="": (seen.append((engine, q)), {"ok": True, "source": "argo", "data": []})[1],
    )
    assert m._macro_pipeline("中国 CPI")["source"] == "argo"
    assert seen[-1][0] == "nbs_stats"
