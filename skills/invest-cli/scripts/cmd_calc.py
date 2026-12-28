"""calc 子命令：确定性财务排雷（F-Score/杜邦/ROIC）、Reverse DCF 与组合风险体检。

用法:
    invest-cli calc health <代码> [--json]
        # 财务健康排雷：Piotroski F-Score + 杜邦三因素 + ROIC + 现金流质量
    invest-cli calc rdcf <代码> [--wacc 0.10] [--terminal-g 0.03] [--years 10] [--mcap N] [--fcf N] [--json]
        # Reverse DCF：反推当前市值隐含的未来 N 年 FCF 增速 + WACC/永续增速敏感性表
    invest-cli calc risk <代码1,代码2,...> [--weights w1,w2,...] [--days 250] [--rf 0.02] [--json]
        # 组合定量体检：年化收益/波动、最大回撤、夏普、索提诺、历史 VaR/CVaR 与相关性矩阵

全部数学计算由 calc_engine.py（纯标准库）确定性执行，消除 LLM 心算漂移。
"""
from __future__ import annotations

import json
import re
import sys
from typing import Any, Optional

from calc_engine import dupont_and_quality, piotroski_f_score, portfolio_risk, reverse_dcf

_US_SHAPE = re.compile(r"^[A-Za-z][A-Za-z.\-]{0,9}$")


def _extract_us_financials(ticker: str) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    """从 SEC EDGAR（年报序列）+ 腾讯/yfinance（现价市值）抽取两期财务与市值。"""
    from sources import route, sec_edgar

    snap = sec_edgar.snapshot(ticker, forms=["10-K"], limit=1, years=3, quarterly=False)
    if not snap.get("ok"):
        raise RuntimeError(f"SEC 财报取数失败：{snap.get('error')}")
    data = snap["data"]
    metrics = data.get("metrics") or {}
    series = data.get("series") or {}

    curr: dict[str, Any] = {}
    prev: dict[str, Any] = {}
    for k, row in metrics.items():
        if isinstance(row, dict) and row.get("value") is not None:
            curr[k] = row["value"]
    for k, rows in series.items():
        if isinstance(rows, list) and len(rows) >= 2:
            ordered = sorted(rows, key=lambda r: str(r.get("fy") or r.get("end") or ""))
            if ordered[-1].get("value") is not None:
                curr.setdefault(k, ordered[-1]["value"])
            if ordered[-2].get("value") is not None:
                prev[k] = ordered[-2]["value"]

    meta: dict[str, Any] = {
        "ticker": data.get("ticker") or ticker.upper(),
        "name": data.get("name") or ticker.upper(),
        "fiscal_year": data.get("fiscal_year"),
        "unit": "USD",
        "source": "sec_edgar",
        "market_cap": None,
        "market_cap_source": None,
    }
    # 市值取数（仅在有需要时兜底，不阻断纯财报排雷）
    us_res = route.fetch("us", ticker)
    if us_res.get("ok"):
        ud = us_res.get("data") or {}
        mcap = (ud.get("quote") or {}).get("market_cap") or ud.get("market_cap") or ud.get("marketCap")
        if mcap:
            try:
                meta["market_cap"] = float(mcap)
                meta["market_cap_source"] = us_res.get("source")
            except (TypeError, ValueError):
                pass
    return curr, prev, meta


def _extract_cn_financials(code: str) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    """A 股/港股快照字段映射（单期可用字段，缺字段留 None 不伪造）。"""
    from sources import route

    res = route.fetch("stock", code)
    if not res.get("ok"):
        raise RuntimeError(f"个股快照取数失败：{res.get('error')}")
    d = res.get("data") or {}
    curr: dict[str, Any] = {
        "revenue": d.get("revenue"),
        "net_income": d.get("net_profit") or d.get("net_income"),
        "operating_cash_flow": d.get("operating_cash_flow"),
        "free_cash_flow": d.get("free_cash_flow"),
        "assets": d.get("total_assets") or d.get("assets"),
        "equity": d.get("total_equity") or d.get("equity"),
    }
    meta = {
        "ticker": code,
        "name": d.get("name") or code,
        "fiscal_year": d.get("report_date") or d.get("as_of"),
        "unit": "CNY/HKD",
        "source": res.get("source"),
        "market_cap": d.get("market_cap"),
        "market_cap_source": res.get("source") if d.get("market_cap") else None,
    }
    return curr, {}, meta


def _fetch_financials(code: str) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    if _US_SHAPE.match((code or "").strip()):
        return _extract_us_financials(code.strip())
    return _extract_cn_financials(code.strip())


def _fmt_pct(v: Optional[float]) -> str:
    return "-" if v is None else f"{v:.2%}"


def _fmt_health_terminal(data: dict[str, Any]) -> str:
    m = data["meta"]
    fs = data["f_score"]
    dp = data["dupont_quality"]
    lines = [
        "=" * 66,
        f"  财务排雷与质量 · {m['name']}（{m['ticker']}）",
        f"  财年：{m.get('fiscal_year') or '-'}   来源：{m.get('source')}",
        "=" * 66,
        f"  Piotroski F-Score：{fs['score']} / {fs['evaluated']}（总 9 项，未评估项因缺两期字段跳过）",
    ]
    for it in fs["items"]:
        mark = "✓" if it["passed"] is True else ("✗" if it["passed"] is False else "-")
        lines.append(f"    [{mark}] {it['label']}：{it['detail']}")
    lines.extend([
        "",
        "  杜邦三因素与现金流质量：",
        f"    净利率：{_fmt_pct(dp['net_margin'])}   "
        f"资产周转率：{dp['asset_turnover'] if dp['asset_turnover'] is not None else '-'}   "
        f"权益乘数：{dp['equity_multiplier'] if dp['equity_multiplier'] is not None else '-'}",
        f"    杜邦 ROE：{_fmt_pct(dp['roe_dupont'])}   "
        f"ROIC：{_fmt_pct(dp['roic'])}（{dp['roic_note']}）",
        f"    现金转化率(OCF/NI)：{dp['cash_conversion'] if dp['cash_conversion'] is not None else '-'}   "
        f"自由现金流率(FCF/Rev)：{_fmt_pct(dp['fcf_margin'])}",
    ])
    return "\n".join(lines)


def _fmt_rdcf_terminal(data: dict[str, Any]) -> str:
    m = data["meta"]
    r = data["rdcf"]
    imp = _fmt_pct(r["implied_fcf_cagr"])
    lines = [
        "=" * 66,
        f"  Reverse DCF 隐含增速 · {m['name']}（{m['ticker']}）",
        f"  市值：{r['market_cap']:,.0f}（{m.get('market_cap_source') or '手工指定'}）  "
        f"FCF：{r['fcf']:,.0f}（{m.get('source') or '手工指定'}）",
        f"  P/FCF：{r['p_fcf']}x   FCF 收益率：{_fmt_pct(r['fcf_yield'])}",
        "=" * 66,
        f"  基准假设（WACC={r['wacc']:.1%}，永续={r['terminal_g']:.1%}，显式期={r['years']}年）：",
        f"  → 当前股价隐含未来 {r['years']} 年 FCF 年化增速：{imp}",
        "",
        "  敏感性矩阵（隐含 FCF 年化增速，行=WACC，列=永续增速）：",
    ]
    if r["sensitivity"]:
        cols = list(r["sensitivity"][0]["cases"].keys())
        lines.append("    " + f"{'WACC':<10}" + "".join(f"{c:>12}" for c in cols))
        for row in r["sensitivity"]:
            cells = "".join(f"{_fmt_pct(row['cases'][c]):>12}" for c in cols)
            lines.append(f"    {row['wacc']:<10.1%}{cells}")
    lines.append(f"\n  公式：{r['formula']}")
    return "\n".join(lines)


def _fmt_risk_terminal(data: dict[str, Any]) -> str:
    p = data["portfolio"]
    lines = [
        "=" * 68,
        f"  组合定量体检 · {', '.join(data['codes'])}",
        f"  区间：{data['start_date']} ~ {data['end_date']}（{data['observations']} 个交易日，无风险利率 {data['risk_free_rate']:.1%}）",
        "=" * 68,
        f"  组合累计收益：{_fmt_pct(p['cumulative_return'])}   年化收益：{_fmt_pct(p['annualized_return'])}   年化波动：{_fmt_pct(p['annualized_volatility'])}",
        f"  最大回撤：{_fmt_pct(p['max_drawdown'])}（{p['max_drawdown_window']}）",
        f"  夏普比率：{p['sharpe'] if p['sharpe'] is not None else '-'}   索提诺比率：{p['sortino'] if p['sortino'] is not None else '-'}",
        f"  日度 95% VaR：{_fmt_pct(p['daily_var_95'])}   日度 95% CVaR：{_fmt_pct(p['daily_cvar_95'])}",
        "",
        "  单资产分解：",
    ]
    for code, a in data["assets"].items():
        lines.append(
            f"    {code:<10} 权重 {a['weight']:.1%}  年化 {_fmt_pct(a['annualized_return'])}  "
            f"波动 {_fmt_pct(a['annualized_volatility'])}  回撤 {_fmt_pct(a['max_drawdown'])}  夏普 {a['sharpe']}"
        )
    if len(data["codes"]) > 1:
        lines.append("\n  相关性矩阵：")
        header = "    " + f"{'':<10}" + "".join(f"{c:>10}" for c in data["codes"])
        lines.append(header)
        for a in data["codes"]:
            row_cells = []
            for b in data["codes"]:
                val = data["correlation"][a][b]
                row_cells.append(f"{val:>10.2f}" if val is not None else f"{'-':>10}")
            lines.append(f"    {a:<10}" + "".join(row_cells))
    return "\n".join(lines)


def _fetch_kline_closes(code: str, days: int) -> list[tuple[str, float]]:
    """统一通过腾讯前复权日 K 拉取跨市场收盘价序列（A 股/港股/美股/ETF）。"""
    from sources import tencent

    res = tencent.kline(code, period="day", limit=max(days + 5, 30))
    if not res.get("ok"):
        raise RuntimeError(f"{code} K 线取数失败：{res.get('error')}")
    rows = (res.get("data") or {}).get("rows") or []
    return [(str(r["date"]), float(r["close"])) for r in rows if r.get("date") and r.get("close")]


def run(action: str, target: str = "", wacc: float = 0.10, terminal_g: float = 0.03,
        years: int = 10, mcap: float = 0.0, fcf: float = 0.0, weights: str = "",
        days: int = 250, rf: float = 0.02, as_json: bool = False) -> int:
    act = (action or "").strip().lower()
    if act not in ("health", "rdcf", "risk"):
        print(f"错误: 未知 calc 动作 {action!r}（可选：health / rdcf / risk）", file=sys.stderr)
        return 1

    try:
        if act == "health":
            if not target.strip():
                raise ValueError("calc health 需要提供标的代码（如 AAPL 或 600519）")
            curr, prev, meta = _fetch_financials(target)
            payload = {
                "meta": meta,
                "f_score": piotroski_f_score(curr, prev),
                "dupont_quality": dupont_and_quality(curr),
            }
            kind = "calc_health"
        elif act == "rdcf":
            meta = {"ticker": target.strip() or "MANUAL", "name": target.strip() or "手工输入",
                    "source": "manual", "market_cap_source": "manual"}
            eff_mcap, eff_fcf = mcap, fcf
            if target.strip() and (eff_mcap <= 0 or eff_fcf <= 0):
                curr, _, fetched_meta = _fetch_financials(target)
                meta = fetched_meta
                if eff_mcap <= 0 and meta.get("market_cap"):
                    eff_mcap = float(meta["market_cap"])
                if eff_fcf <= 0 and curr.get("free_cash_flow"):
                    eff_fcf = float(curr["free_cash_flow"])
            if eff_mcap <= 0 or eff_fcf <= 0:
                raise ValueError(
                    f"缺少有效市值({eff_mcap})或 FCF({eff_fcf})；可用 --mcap 与 --fcf 显式指定"
                )
            payload = {
                "meta": meta,
                "rdcf": reverse_dcf(eff_mcap, eff_fcf, wacc=wacc, terminal_g=terminal_g, years=years),
            }
            kind = "calc_rdcf"
        else:  # risk
            codes = [c.strip() for c in target.replace(" ", ",").split(",") if c.strip()]
            if not codes:
                raise ValueError("calc risk 需要逗号分隔的标的代码（如 600519,510300,518880 或 AAPL,SPY）")
            w_map: Optional[dict[str, float]] = None
            if weights.strip():
                w_vals = [float(x.strip()) for x in weights.split(",") if x.strip()]
                if len(w_vals) != len(codes):
                    raise ValueError(f"权重数量（{len(w_vals)}）与标的数量（{len(codes)}）不一致")
                w_map = dict(zip(codes, w_vals))
            series = {c: _fetch_kline_closes(c, days=days) for c in codes}
            payload = portfolio_risk(series, weights=w_map, rf=rf)
            kind = "calc_risk"
    except (ValueError, RuntimeError) as e:
        res = {"source": "calc_engine", "kind": f"calc_{act}", "ok": False, "data": None, "error": str(e)}
        if as_json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            print(f"calc 错误: {e}", file=sys.stderr)
        return 1

    res = {"source": "calc_engine", "kind": kind, "ok": True, "data": payload, "error": None}
    if as_json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0
    if kind == "calc_health":
        print(_fmt_health_terminal(payload))
    elif kind == "calc_rdcf":
        print(_fmt_rdcf_terminal(payload))
    else:
        print(_fmt_risk_terminal(payload))
    return 0
