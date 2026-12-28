#!/usr/bin/env python3
"""P0/P1/P2 单元测试：确定性排雷与 Reverse DCF、组合风险、免 Key 宏观/转债/DefiLlama。"""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import pytest

_SCRIPTS = Path(__file__).resolve().parent
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))

import calc_engine as ce  # noqa: E402
import cmd_calc  # noqa: E402
import cmd_cn  # noqa: E402
import cmd_intent  # noqa: E402
from sources import china_macro, open_macro  # noqa: E402


def test_piotroski_f_score_full_and_partial() -> None:
    prev = {
        "revenue": 100.0, "gross_profit": 40.0, "net_income": 10.0,
        "operating_cash_flow": 12.0, "assets": 100.0, "liabilities": 50.0,
        "long_term_debt": 20.0, "cash": 10.0, "shares": 100.0,
    }
    curr = {
        "revenue": 130.0, "gross_profit": 60.0, "net_income": 18.0,
        "operating_cash_flow": 22.0, "assets": 110.0, "liabilities": 45.0,
        "long_term_debt": 15.0, "cash": 20.0, "shares": 98.0,
    }
    res = ce.piotroski_f_score(curr, prev)
    assert res["score"] == 9 and res["evaluated"] == 9

    # 单期缺失 prev 时不静默判 0，只评估有效项
    partial = ce.piotroski_f_score({"net_income": 10.0, "operating_cash_flow": 15.0, "assets": 100.0})
    assert partial["evaluated"] == 3 and partial["score"] == 3


def test_dupont_and_quality_exact_identity_and_guards() -> None:
    d = ce.dupont_and_quality({
        "revenue": 200.0, "net_income": 30.0, "operating_income": 40.0,
        "income_tax": 8.0, "operating_cash_flow": 36.0, "free_cash_flow": 25.0,
        "assets": 100.0, "equity": 50.0, "long_term_debt": 20.0, "cash": 10.0,
    })
    assert math.isclose(d["net_margin"], 0.15, rel_tol=1e-5)
    assert math.isclose(d["asset_turnover"], 2.0, rel_tol=1e-5)
    assert math.isclose(d["equity_multiplier"], 2.0, rel_tol=1e-5)
    assert math.isclose(d["roe_dupont"], 0.60, rel_tol=1e-5)
    assert math.isclose(d["cash_conversion"], 1.2, rel_tol=1e-4)
    # ROIC = 40*(1 - 8/40) / (50 + 20 - 10) = 32 / 60
    assert math.isclose(d["roic"], 32.0 / 60.0, rel_tol=1e-5)

    # 负权益不伪造权益乘数
    neg = ce.dupont_and_quality({"revenue": 100.0, "net_income": 5.0, "assets": 80.0, "equity": -10.0})
    assert neg["equity_multiplier"] is None and neg["roe_dupont"] is None


def test_reverse_dcf_round_trip_and_guards() -> None:
    target_g = 0.12
    fcf = 100.0
    mcap = ce._dcf_pv(fcf, target_g, wacc=0.10, terminal_g=0.03, years=10)
    res = ce.reverse_dcf(mcap, fcf, wacc=0.10, terminal_g=0.03, years=10)
    assert math.isclose(res["implied_fcf_cagr"], target_g, abs_tol=1e-5)
    assert len(res["sensitivity"]) == 3

    with pytest.raises(ValueError, match="FCF"):
        ce.reverse_dcf(1000.0, -5.0)
    with pytest.raises(ValueError, match="WACC"):
        ce.reverse_dcf(1000.0, 50.0, wacc=0.03, terminal_g=0.04)


def test_portfolio_risk_metrics_and_correlation() -> None:
    dates = [f"2026-01-{i:02d}" for i in range(1, 13)]
    # 资产 A 与 B 完全负相关波动，等权组合波动率应显著低于单资产
    a_px = [100, 110, 99, 108.9, 98.01, 107.811, 97.03, 106.733, 96.06, 105.666, 95.1, 104.61]
    b_px = [100, 90, 99, 89.1, 98.01, 88.209, 97.03, 87.327, 96.06, 86.454, 95.1, 85.59]
    res = ce.portfolio_risk({
        "A": list(zip(dates, a_px)),
        "B": list(zip(dates, b_px)),
    })
    assert res["observations"] == 11
    assert res["correlation"]["A"]["B"] < -0.95
    assert res["portfolio"]["annualized_volatility"] < res["assets"]["A"]["annualized_volatility"]
    assert res["portfolio"]["max_drawdown"] <= 0.0

    with pytest.raises(ValueError, match="重叠交易日不足"):
        ce.portfolio_risk({
            "A": [("2026-01-01", 10), ("2026-01-02", 11), ("2026-01-03", 12),
                  ("2026-01-04", 13), ("2026-01-05", 14), ("2026-01-06", 15)],
            "B": [("2026-02-01", 10), ("2026-02-02", 11), ("2026-02-03", 12),
                  ("2026-02-04", 13), ("2026-02-05", 14), ("2026-02-06", 15)],
        })


def test_open_macro_crypto_and_cb(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("INVEST_CLI_CACHE_DIR", str(tmp_path))

    def _fake_fetch(url, host, key, ttl, **kw):
        if "stablecoincharts" in url:
            return [
                {"date": str(1700000000 + i * 86400), "totalCirculatingUSD": {"peggedUSD": 200e9 + i * 5e8}}
                for i in range(100)
            ]
        if "MK0354" in url:
            return {"data": {"total": 520, "diff": [
                {"f12": "110001", "f14": "测试转债A", "f2": 115.0, "f3": 1.2,
                 "f232": "600001", "f234": "测试股A", "f235": 10.0, "f236": 105.0,
                 "f237": 9.52},
                {"f12": "110002", "f14": "高价转债B", "f2": 180.0, "f3": 3.0,
                 "f232": "600002", "f234": "测试股B", "f235": 10.0, "f236": 150.0,
                 "f237": 20.0},
                {"f12": "110003", "f14": "零溢价转债C", "f2": 110.0, "f3": 0.5,
                 "f232": "600003", "f234": "测试股C", "f235": 10.0, "f236": 110.0,
                 "f237": 0.0},
            ]}}
        raise AssertionError(f"unexpected url: {url}")

    monkeypatch.setattr(open_macro, "_fetch_json", _fake_fetch)

    cr = open_macro.crypto_liquidity()
    assert cr["ok"] is True
    assert cr["data"]["stablecoin_mcap_bn"] > 240.0
    assert cr["data"]["change_30d"]["pct"] > 0.02
    assert "扩张" in cr["data"]["regime"]

    # 紧凑缓存应只存 [date, value] 列表，且下次命中无需再调 _fetch_json
    cache_files = list((tmp_path / "open_macro").glob("*.json"))
    assert len(cache_files) == 1
    payload = json.loads(cache_files[0].read_text(encoding="utf-8"))
    assert isinstance(payload, list) and len(payload[0]) == 2

    cb = open_macro.cb_screen(limit=10, max_price=130.0)
    assert cb["ok"] is True
    assert cb["data"]["total_listed"] == 520
    assert cb["data"]["truncated"] is True
    assert cb["data"]["matched"] == 2
    assert cb["data"]["results"][0]["code"] == "110003"
    assert cb["data"]["results"][0]["double_low"] == 110.0

    # 0.0% 溢价率必须排在第一位，不得被 or 9e9 沉底
    cb_prem = open_macro.cb_screen(limit=10, sort="premium")
    assert cb_prem["data"]["results"][0]["code"] == "110003"
    assert cb_prem["data"]["results"][0]["premium_pct"] == 0.0


def test_intent_macro_lazy_detect_and_disabled_sources(monkeypatch) -> None:
    """按分支懒调 detect()，且遵守 INVEST_CLI_DISABLE_SOURCES 与 net_liquidity==0.0。"""
    from sources import argo as argo_src, fred as fred_src, registry as reg_mod

    probed: list[str] = []

    def _detect(conf):
        probed.append(conf.get("id", ""))
        return True, "ok"

    monkeypatch.setattr(reg_mod, "detect", _detect)
    monkeypatch.setattr(fred_src, "liquidity", lambda: {"ok": True, "source": "fred", "data": {"net_liquidity": 0.0}})
    res_us = cmd_intent._macro_pipeline("美联储 净流动性")
    assert res_us["source"] == "fred"
    assert probed == [], "FRED 成功时不应探测 open_macro/china_macro/ttskill"

    monkeypatch.setenv("INVEST_CLI_DISABLE_SOURCES", "china_macro,ttskill")
    monkeypatch.setattr(
        argo_src, "search",
        lambda q, engine="": {"ok": True, "source": "argo", "data": {"engine": engine}},
    )
    res_cn = cmd_intent._macro_pipeline("中国 CPI")
    assert res_cn["source"] == "argo"
    assert probed == [], "已停用的源不应再调 detect()"


def test_cmd_calc_manual_rdcf_and_intent_macro_routing(monkeypatch, capsys) -> None:
    rc = cmd_calc.run("rdcf", "", mcap=2000.0, fcf=100.0, wacc=0.10, terminal_g=0.03, years=10, as_json=True)
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["ok"] is True and out["kind"] == "calc_rdcf"
    assert out["data"]["rdcf"]["implied_fcf_cagr"] > 0.0

    # intent macro 加密与 CN 分流
    monkeypatch.setattr(open_macro, "crypto_liquidity", lambda: {"source": "defillama", "ok": True, "data": {"regime": "扩张"}})
    monkeypatch.setattr(china_macro, "detect", lambda: (True, "ok"))
    monkeypatch.setattr(china_macro, "cn_macro", lambda: {"source": "china_macro", "ok": True, "data": {"region": "cn"}})
    assert cmd_intent._macro_pipeline("比特币 流动性")["source"] == "defillama"
    assert cmd_intent._macro_pipeline("中国 CPI M2")["source"] == "china_macro"

    # cmd_cn cb 入口
    monkeypatch.setattr(open_macro, "cb_screen", lambda **kw: {"source": "eastmoney_cb", "kind": "cn_cb", "ok": True, "data": {"results": []}})
    assert cmd_cn.run("cb", [], as_json=True) == 0
