#!/usr/bin/env python3
"""FRED 适配器回归测试 — 不联网，mock 两条取数通道。

所有用例走 liquidity(use_cache=False)：本文件测的是「取数通道与口径」，
缓存读写由 test_source_guards.py 单独守卫，避免缓存命中把 mock 短路。
缓存目录隔离由 conftest.py 统一提供（这里不再各文件各写一份）。

背景：intent macro 净流动性 = WALCL − WDTGAL − RRPONTSYD。
单位换算：WALCL/WDTGAL 是百万美元，RRPONTSYD 是十亿美元，统一为十亿。
通道：有 key 走官方 API；无 key 回退 fredgraph.csv（transport=csv）。
"""
from __future__ import annotations

from pathlib import Path

_SCRIPTS = Path(__file__).resolve().parent

import sources.fred as fred  # noqa: E402


def test_net_liquidity_formula() -> None:
    """核心公式：净流动性 = 总资产 − TGA − ON RRP。"""
    assert fred._net_liquidity(7000.0, 500.0, 300.0) == 6200.0
    assert fred._net_liquidity(100.0, 100.0, 0.0) == 0.0


def test_unit_conversion() -> None:
    """WALCL 百万美元 → 十亿美元（÷1000）；RRPONTSYD 已是十亿。"""
    rows = [{"date": "2026-09-02", "value": 6_450_000.0}]  # WALCL 百万
    mult = fred.SERIES["WALCL"]["mult"]
    assert round(rows[0]["value"] * mult, 2) == 6450.0
    assert fred.SERIES["RRPONTSYD"]["mult"] == 1.0


def test_keyless_fallback() -> None:
    """无 key 时回退 fredgraph.csv（transport=csv），不再直接判不可用。"""
    orig_key = fred.load_api_key
    orig_csv = fred._fetch_series_keyless
    fred.load_api_key = lambda: None  # type: ignore[assignment]
    fred._fetch_series_keyless = lambda sid, **kw: ([{"date": "2026-09-16", "value": 100.0}], None)  # type: ignore[assignment]
    try:
        res = fred.liquidity(use_cache=False)
        assert res["ok"] is True
        assert res["data"]["transport"] == "csv"
    finally:
        fred.load_api_key = orig_key  # type: ignore[assignment]
        fred._fetch_series_keyless = orig_csv  # type: ignore[assignment]


def test_both_transports_fail() -> None:
    """两条通道都失败 → ok=False（走 argo 兜底），不抛异常。"""
    orig_key = fred.load_api_key
    orig_csv = fred._fetch_series_keyless
    fred.load_api_key = lambda: None  # type: ignore[assignment]
    fred._fetch_series_keyless = lambda sid, **kw: (None, "FRED CSV 请求失败: timeout")  # type: ignore[assignment]
    try:
        res = fred.liquidity(use_cache=False)
        assert res["ok"] is False and res["data"] is None
    finally:
        fred.load_api_key = orig_key  # type: ignore[assignment]
        fred._fetch_series_keyless = orig_csv  # type: ignore[assignment]


def test_groups_cover_all_series() -> None:
    """每条序列都有分组，每个分组都有序列；分组名与 GROUPS 一一对应。"""
    assert set(fred.GROUPS) == {m["group"] for m in fred.SERIES.values()}
    for sid, meta in fred.SERIES.items():
        assert meta["group"] in fred.GROUPS, sid


def test_groups_field_has_latest_values() -> None:
    """liquidity() 输出 groups：每组给最新值与日期，净流动性公式不变。"""
    orig_key = fred.load_api_key
    orig_csv = fred._fetch_series_keyless
    vals = {"WALCL": 7_000_000.0, "WDTGAL": 500_000.0, "RRPONTSYD": 300.0}
    fred.load_api_key = lambda: None  # type: ignore[assignment]
    fred._fetch_series_keyless = lambda sid, **kw: ([{"date": "2026-12-26", "value": vals.get(sid, 100.0)}], None)  # type: ignore[assignment]
    try:
        res = fred.liquidity(use_cache=False)
    finally:
        fred.load_api_key = orig_key  # type: ignore[assignment]
        fred._fetch_series_keyless = orig_csv  # type: ignore[assignment]
    assert res["ok"] is True
    data = res["data"]
    assert data["net_liquidity"] == 6200.0
    assert set(data["groups"]) == set(fred.GROUPS)
    assert data["groups"]["liquidity"]["series"]["WALCL"]["value"] == 7000.0
    assert data["groups"]["yield_curve"]["series"]["DGS10"]["value"] == 100.0
    assert data["groups"]["yield_curve"]["series"]["DGS10"]["asof"] == "2026-12-26"
    assert data["series_detail"]["DGS10"]["group"] == "yield_curve"


def test_keyless_csv_skips_missing_values(monkeypatch) -> None:
    """CSV 里的 "." 缺失值必须跳过，不能当成 0 或抛错；全是 "." 则报无有效观测。"""
    class _Resp:
        def __init__(self, body: str) -> None:
            self._body = body

        def read(self) -> bytes:
            return self._body.encode()

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    body = "observation_date,DGS10\n2026-12-24,4.5\n2026-12-25,.\n2026-12-26,4.6\n"
    monkeypatch.setattr(fred, "guarded_open", lambda *a, **kw: _Resp(body))
    rows, err = fred._fetch_series_keyless("DGS10")
    assert err is None
    assert [r["value"] for r in rows] == [4.6, 4.5]

    monkeypatch.setattr(fred, "guarded_open",
                        lambda *a, **kw: _Resp("observation_date,DGS10\n2026-12-25,.\n2026-12-26,.\n"))
    rows, err = fred._fetch_series_keyless("DGS10")
    assert rows is None and "无有效观测" in (err or "")


def test_missing_series_does_not_pollute_cache(monkeypatch, tmp_path) -> None:
    """新增序列缺失时：其他组照常返回，且不写缓存（半成品不得固定 30 分钟）。"""
    monkeypatch.setenv("INVEST_CLI_CACHE_DIR", str(tmp_path))
    orig_key = fred.load_api_key
    orig_csv = fred._fetch_series_keyless
    fred.load_api_key = lambda: None  # type: ignore[assignment]

    def _flaky(sid, **kw):
        if sid == "DGS10":
            return None, "FRED DGS10 CSV 无有效观测"
        return [{"date": "2026-12-26", "value": 100.0}], None

    fred._fetch_series_keyless = _flaky  # type: ignore[assignment]
    try:
        res = fred.liquidity()
    finally:
        fred.load_api_key = orig_key  # type: ignore[assignment]
        fred._fetch_series_keyless = orig_csv  # type: ignore[assignment]
    assert res["ok"] is True
    data = res["data"]
    assert data["net_liquidity"] is not None
    assert any("DGS10" in e for e in data["series_errors"])
    assert data["groups"]["yield_curve"]["series"]["DGS10"]["value"] is None
    assert data["groups"]["yield_curve"]["series"]["DGS2"]["value"] == 100.0
    assert list((tmp_path / "macro").glob("*.json")) == [], "部分失败的结果被缓存了"


def test_keyless_csv_uses_cosd_and_falls_back_when_short(monkeypatch) -> None:
    """免 key 通道先带 cosd；若窗口观测不足 MAX_OBS，回退全量 URL。"""
    seen_urls: list[str] = []

    def _fake_body(url: str, retries: int):
        seen_urls.append(url)
        if "cosd=" in url:
            return "observation_date,DGS10\n2026-12-26,4.6\n", None
        lines = ["observation_date,DGS10"] + [f"2026-01-0{i},{4.0 + i * 0.1:.1f}" for i in range(1, 8)]
        return "\n".join(lines), None

    monkeypatch.setattr(fred, "_fetch_csv_body", _fake_body)
    rows, err = fred._fetch_series_keyless("DGS10")
    assert err is None
    assert len(rows) == fred.MAX_OBS
    assert len(seen_urls) == 2
    assert "cosd=" in seen_urls[0] and "cosd=" not in seen_urls[1]


def test_per_series_cache_avoids_refetching_good_series(monkeypatch, tmp_path) -> None:
    """单条失败时，其余成功序列写入 macro_series，下次仅重试失败项。"""
    monkeypatch.setenv("INVEST_CLI_CACHE_DIR", str(tmp_path))
    monkeypatch.setattr(fred, "load_api_key", lambda: None)
    calls: dict[str, int] = {}
    fail_dgs10 = {"flag": True}

    def _flaky(sid, **kw):
        calls[sid] = calls.get(sid, 0) + 1
        if sid == "DGS10" and fail_dgs10["flag"]:
            return None, "timeout"
        return [{"date": "2026-12-26", "value": 100.0}], None

    monkeypatch.setattr(fred, "_fetch_series_keyless", _flaky)
    res1 = fred.liquidity()
    assert res1["ok"] is True
    assert list((tmp_path / "macro").glob("*.json")) == []
    assert calls["WALCL"] == 1 and calls["DGS10"] == 1

    fail_dgs10["flag"] = False
    res2 = fred.liquidity()
    assert res2["ok"] is True and res2["data"]["series_errors"] == []
    assert calls["WALCL"] == 1, "已缓存的成功序列不应重取"
    assert calls["DGS10"] == 2, "上次失败序列应被重试"
    assert list((tmp_path / "macro").glob("*.json")), "全成功后应写聚合缓存"


if __name__ == "__main__":
    test_net_liquidity_formula()
    test_unit_conversion()
    test_keyless_fallback()
    test_both_transports_fail()
    test_groups_cover_all_series()
    test_groups_field_has_latest_values()
    print("test_fred: OK")
