#!/usr/bin/env python3
"""intraday live 冒烟 — 真实上游（默认排除：`pytest -m live` 且 INVEST_LIVE=1）。

只验证真实通道的契约（成功/结构），不做数值断言（盘中会变）。离线断言在
test_intraday.py；本文件回答的是「端点和解析今天是否真的通」。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

_SCRIPTS = Path(__file__).resolve().parent
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))


def _live_gate() -> None:
    if os.environ.get("INVEST_LIVE") != "1":
        pytest.skip("INVEST_LIVE!=1")


@pytest.mark.live
def test_live_order_book_and_ticks() -> None:
    _live_gate()
    from sources import tencent

    book = tencent.order_book("sh601398")
    assert book["ok"] is True, book.get("error")
    data = book["data"]
    assert len(data["bids"]) == 5 and len(data["asks"]) == 5
    assert data["bids"][0]["price"] > 0 and data["asks"][0]["price"] > 0
    assert data["volume_unit"] == "股"

    ticks = tencent.ticks("sh601398", limit=5)
    assert ticks["ok"] is True, ticks.get("error")
    items = ticks["data"]["items"]
    assert len(items) <= 5
    if items:  # 休市/非交易日允许为空（ok=true + 空列表）
        assert all(it["price"] > 0 and it["volume"] > 0 for it in items)
        assert items == sorted(items, key=lambda it: it["seq"])


@pytest.mark.live
def test_live_eastmoney_margin_and_dividends() -> None:
    _live_gate()
    from sources import eastmoney

    margin = eastmoney.margin("sh601398", limit=3)
    assert margin["ok"] is True, margin.get("error")
    assert margin["data"]["items"], "工商银行应是两融标的"
    assert margin["data"]["items"][0]["trade_date"]

    stock = eastmoney.dividend("sh601398", limit=2)
    assert stock["ok"] is True and stock["data"]["instrument"] == "stock"
    assert stock["data"]["items"] and stock["data"]["items"][0]["cash_per_share"] is not None

    etf = eastmoney.dividend("sh515080", limit=2)
    assert etf["ok"] is True and etf["data"]["instrument"] == "fund"
    assert etf["data"]["items"] and etf["data"]["items"][0]["cash_per_share"] > 0


@pytest.mark.live
def test_live_eastmoney_flows() -> None:
    _live_gate()
    from sources import eastmoney

    daily = eastmoney.daily_flow("sh601398", limit=3)
    assert daily["ok"] is True, daily.get("error")
    assert daily["data"]["items"]

    minute = eastmoney.minute_flow("sh601398", limit=5)
    assert minute["ok"] is True, minute.get("error")
    assert len(minute["data"]["points"]) <= 5


@pytest.mark.live
def test_live_cli_intraday_end_to_end() -> None:
    _live_gate()
    proc = subprocess.run(
        [sys.executable, str(_SCRIPTS / "invest_cli.py"), "intraday", "601398",
         "--sections", "order_book,ticks", "--limit", "5", "--json"],
        capture_output=True, text=True, timeout=60,
    )
    assert proc.returncode == 0, proc.stderr[:300]
    out = json.loads(proc.stdout)
    assert out["ok"] is True
    assert {"ok", "source", "as_of", "volume_unit", "data", "error", "meta"} <= set(out)
    assert set(out["data"]) == {"order_book", "ticks"}


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
