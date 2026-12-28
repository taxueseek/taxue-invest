#!/usr/bin/env python3
"""回归测试：bundle 并发聚合、commodity 降级链、route._emit_usage 记账修正。"""
from __future__ import annotations

import sys
from pathlib import Path

_SCRIPTS = Path(__file__).resolve().parent
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))


def test_bundle_rejects_unknown_scene_and_missing_target() -> None:
    import cmd_bundle

    r1 = cmd_bundle.execute("unknown", "600519")
    assert r1["ok"] is False
    assert "不支持" in (r1["error"] or "")

    r2 = cmd_bundle.execute("enterprise", "")
    assert r2["ok"] is False
    assert "需要提供" in (r2["error"] or "")


def test_bundle_enterprise_aggregates_concurrently_and_reports_partial(monkeypatch) -> None:
    import cmd_bundle

    monkeypatch.setattr(cmd_bundle, "_fetch_stock", lambda c: {"ok": True, "source": "hithink", "data": {"code": c}})
    monkeypatch.setattr(cmd_bundle, "_fetch_cn", lambda act, c, limit=5: (
        {"ok": True, "source": "westock", "data": {"act": act}}
        if act == "holders"
        else {"ok": False, "source": "westock", "data": None, "error": "timeout"}
    ))

    res = cmd_bundle.execute("enterprise", "600519")
    assert res["ok"] is True
    assert res["partial"] is True
    assert res["failed_slots"] == ["notice"]
    assert res["parts"]["snapshot"]["data"] == {"code": "600519"}
    assert res["parts"]["holders"]["ok"] is True
    assert res["parts"]["notice"]["ok"] is False
    assert res["parts"]["notice"]["error"] == "timeout"


def test_bundle_stock_deep_routes_us_vs_cn(monkeypatch) -> None:
    import cmd_bundle

    monkeypatch.setattr(cmd_bundle, "_fetch_us", lambda c: {"ok": True, "source": "yfinance", "data": {"sym": c}})
    monkeypatch.setattr(cmd_bundle, "_fetch_fmp", lambda c: {"ok": True, "source": "fmp", "data": {"pe": 30}})

    res = cmd_bundle.execute("stock-deep", "AAPL")
    assert res["ok"] is True
    assert res["partial"] is False
    assert set(res["parts"].keys()) == {"snapshot", "fmp"}
    assert res["parts"]["snapshot"]["source"] == "yfinance"


def test_commodity_falls_back_when_ttskill_unavailable(monkeypatch) -> None:
    import cmd_intent
    from sources import registry as reg_mod
    from sources import yfinance as yf_mod

    monkeypatch.setattr(
        cmd_intent,
        "_commodity_symbol",
        lambda t: ("GC=F", "COMEX 黄金期货"),
    )
    monkeypatch.setattr(
        reg_mod,
        "detect",
        lambda conf: (False, "登录已过期") if conf.get("id") == "ttskill" else (True, "ok"),
    )
    monkeypatch.setattr(
        yf_mod,
        "us",
        lambda sym: {"ok": True, "source": "yfinance", "data": {"symbol": sym, "price": 2650.0}},
    )

    res = cmd_intent._commodity_with_fallback("gold")
    assert res["ok"] is True
    assert res["source"] == "yfinance"
    assert res["fallback_from"] == "ttskill"
    assert res["data"]["symbol"] == "GC=F"


def test_route_emit_usage_ok_record_has_no_error_fields(monkeypatch) -> None:
    import time
    from sources import route
    import _common

    captured: list[dict] = []
    monkeypatch.setattr(_common, "usage_emit", lambda rec: captured.append(rec))
    monkeypatch.delenv("INVEST_CLI_DISABLE_SOURCES", raising=False)

    route._emit_usage(
        "stock",
        "600519",
        "a",
        {"ok": True, "source": "hithink", "data": {"code": "600519"}},
        time.perf_counter(),
    )
    assert len(captured) == 1
    rec = captured[0]
    assert rec["ok"] is True
    assert rec["source"] == "hithink"
    assert "tried" not in rec
    assert "error" not in rec
    assert "errors" not in rec
