"""确定性财务排雷、Reverse DCF 与组合风险计算引擎（纯标准库，零外部依赖）。

定位：把 LLM 容易心算漂移的三类核心量化指标收敛为确定性、自明性数学函数：
  1. 财务排雷与质量（Piotroski F-Score / 杜邦三因素 / ROIC / 现金转化率）
  2. Reverse DCF（二分求解当前市值隐含的未来 N 年 FCF 年化增速 + 敏感性矩阵）
  3. 组合风险与相关性（年化收益/波动、最大回撤、夏普、索提诺、历史 VaR/CVaR、相关性矩阵）

纪律：缺字段返回 None 并显式标注原因，绝不静默补 0 掩盖缺数。
"""
from __future__ import annotations

import math
from typing import Any, Optional


def _safe_div(a: Optional[float], b: Optional[float]) -> Optional[float]:
    if a is None or b is None or b == 0:
        return None
    return a / b


def _num(d: dict[str, Any], key: str) -> Optional[float]:
    v = d.get(key)
    if v is None or isinstance(v, bool):
        return None
    try:
        f = float(v)
        return None if (math.isnan(f) or math.isinf(f)) else f
    except (TypeError, ValueError):
        return None


def piotroski_f_score(
    curr: dict[str, Any],
    prev: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    """计算 Piotroski F-Score（最多 9 项，缺失字段不计入分母，不静默判 0）。"""
    prev = prev or {}
    items: list[dict[str, Any]] = []

    def _add(item_id: str, label: str, passed: Optional[bool], detail: str) -> None:
        items.append({"id": item_id, "label": label, "passed": passed, "detail": detail})

    ni = _num(curr, "net_income")
    ocf = _num(curr, "operating_cash_flow")
    assets = _num(curr, "assets")
    rev = _num(curr, "revenue")
    gp = _num(curr, "gross_profit")
    lt_debt = _num(curr, "long_term_debt")
    cash = _num(curr, "cash")
    liab = _num(curr, "liabilities")
    shares = _num(curr, "shares")

    p_ni = _num(prev, "net_income")
    p_assets = _num(prev, "assets")
    p_rev = _num(prev, "revenue")
    p_gp = _num(prev, "gross_profit")
    p_lt_debt = _num(prev, "long_term_debt")
    p_cash = _num(prev, "cash")
    p_liab = _num(prev, "liabilities")
    p_shares = _num(prev, "shares")

    # 1. ROA > 0
    roa = _safe_div(ni, assets)
    _add(
        "roa_positive", "ROA 为正",
        (roa > 0) if roa is not None else None,
        f"ROA={roa:.2%}" if roa is not None else "缺净利润或总资产",
    )
    # 2. OCF > 0
    _add(
        "ocf_positive", "经营现金流为正",
        (ocf > 0) if ocf is not None else None,
        f"OCF={ocf:,.0f}" if ocf is not None else "缺经营现金流",
    )
    # 3. ΔROA > 0
    p_roa = _safe_div(p_ni, p_assets)
    if roa is not None and p_roa is not None:
        _add("roa_improving", "ROA 同比提升", roa > p_roa, f"{p_roa:.2%} → {roa:.2%}")
    else:
        _add("roa_improving", "ROA 同比提升", None, "缺上年 ROA")
    # 4. OCF > Net Income（应计质量）
    if ocf is not None and ni is not None:
        _add("accrual_quality", "经营现金流 > 净利润", ocf > ni, f"OCF/NI={_safe_div(ocf, ni):.2f}" if ni else f"OCF={ocf:,.0f}")
    else:
        _add("accrual_quality", "经营现金流 > 净利润", None, "缺经营现金流或净利润")
    # 5. 长期杠杆率下降
    lev = _safe_div(lt_debt, assets)
    p_lev = _safe_div(p_lt_debt, p_assets)
    if lev is not None and p_lev is not None:
        _add("leverage_down", "长期负债/总资产下降", lev <= p_lev, f"{p_lev:.2%} → {lev:.2%}")
    else:
        _add("leverage_down", "长期负债/总资产下降", None, "缺长期债务或上年总资产")
    # 6. 现金/总负债比提升（当无流动资产/流动负债时使用现金覆盖代理，明确标注口径）
    cash_cov = _safe_div(cash, liab)
    p_cash_cov = _safe_div(p_cash, p_liab)
    if cash_cov is not None and p_cash_cov is not None:
        _add("liquidity_up", "现金/总负债比提升（流动性代理）", cash_cov >= p_cash_cov,
             f"{p_cash_cov:.2%} → {cash_cov:.2%}")
    else:
        _add("liquidity_up", "现金/总负债比提升（流动性代理）", None, "缺现金或总负债")
    # 7. 未摊薄增发（允许 0.5% 以内常规股权激励波动）
    if shares is not None and p_shares is not None and p_shares > 0:
        chg = (shares - p_shares) / p_shares
        _add("no_dilution", "股本未显著摊薄（≤0.5%）", chg <= 0.005, f"股本变动 {chg:+.2%}")
    else:
        _add("no_dilution", "股本未显著摊薄（≤0.5%）", None, "缺两期流通股数")
    # 8. 毛利率提升
    gm = _safe_div(gp, rev)
    p_gm = _safe_div(p_gp, p_rev)
    if gm is not None and p_gm is not None:
        _add("gross_margin_up", "毛利率同比提升", gm > p_gm, f"{p_gm:.2%} → {gm:.2%}")
    else:
        _add("gross_margin_up", "毛利率同比提升", None, "缺两期毛利或营收")
    # 9. 资产周转率提升
    at = _safe_div(rev, assets)
    p_at = _safe_div(p_rev, p_assets)
    if at is not None and p_at is not None:
        _add("asset_turnover_up", "总资产周转率提升", at > p_at, f"{p_at:.2f} → {at:.2f}")
    else:
        _add("asset_turnover_up", "总资产周转率提升", None, "缺两期营收或总资产")

    evaluated = [x for x in items if x["passed"] is not None]
    score = sum(1 for x in evaluated if x["passed"])
    return {
        "score": score,
        "evaluated": len(evaluated),
        "total_criteria": len(items),
        "items": items,
    }


def dupont_and_quality(curr: dict[str, Any]) -> dict[str, Any]:
    """杜邦三因素拆解 + ROIC + 现金流质量。"""
    rev = _num(curr, "revenue")
    ni = _num(curr, "net_income")
    op_inc = _num(curr, "operating_income")
    tax = _num(curr, "income_tax")
    ocf = _num(curr, "operating_cash_flow")
    fcf = _num(curr, "free_cash_flow")
    assets = _num(curr, "assets")
    equity = _num(curr, "equity")
    lt_debt = _num(curr, "long_term_debt")
    cash = _num(curr, "cash")

    net_margin = _safe_div(ni, rev)
    asset_turnover = _safe_div(rev, assets)
    equity_mult = _safe_div(assets, equity) if (equity is not None and equity > 0) else None
    roe_dupont = (
        net_margin * asset_turnover * equity_mult
        if None not in (net_margin, asset_turnover, equity_mult)
        else None
    )
    cash_conv = _safe_div(ocf, ni) if (ni is not None and ni > 0) else None
    fcf_margin = _safe_div(fcf, rev)

    # ROIC = 营业利润 * (1 - 有效税率) / (股东权益 + 长期债务 - 现金)
    roic = None
    roic_note = "缺营业利润或投入资本字段"
    if op_inc is not None and equity is not None:
        eff_tax = 0.21
        tax_note = "默认21%"
        if tax is not None and op_inc > 0:
            raw_tax = tax / op_inc
            if 0.0 <= raw_tax <= 0.50:
                eff_tax = raw_tax
                tax_note = f"实际{eff_tax:.1%}"
        invested = equity + (lt_debt or 0.0) - (cash or 0.0)
        if invested > 0:
            roic = (op_inc * (1.0 - eff_tax)) / invested
            roic_note = f"税率口径={tax_note}；投入资本=权益+长债-现金"
        else:
            roic_note = "投入资本≤0（净现金超过权益，ROIC 无意义）"

    return {
        "net_margin": round(net_margin, 6) if net_margin is not None else None,
        "asset_turnover": round(asset_turnover, 6) if asset_turnover is not None else None,
        "equity_multiplier": round(equity_mult, 6) if equity_mult is not None else None,
        "roe_dupont": round(roe_dupont, 6) if roe_dupont is not None else None,
        "cash_conversion": round(cash_conv, 4) if cash_conv is not None else None,
        "fcf_margin": round(fcf_margin, 6) if fcf_margin is not None else None,
        "roic": round(roic, 6) if roic is not None else None,
        "roic_note": roic_note,
    }


def _dcf_pv(fcf: float, growth: float, wacc: float, terminal_g: float, years: int) -> float:
    """给定显式期年化增速 g，计算两阶段 DCF 现值。"""
    pv = 0.0
    cf = fcf
    for t in range(1, years + 1):
        cf *= (1.0 + growth)
        pv += cf / ((1.0 + wacc) ** t)
    tv = (cf * (1.0 + terminal_g)) / (wacc - terminal_g)
    pv += tv / ((1.0 + wacc) ** years)
    return pv


def reverse_dcf(
    market_cap: float,
    fcf: float,
    wacc: float = 0.10,
    terminal_g: float = 0.03,
    years: int = 10,
) -> dict[str, Any]:
    """Reverse DCF：反推当前市值隐含的未来 N 年自由现金流年化增速。"""
    if market_cap <= 0:
        raise ValueError(f"市值必须大于 0（收到 {market_cap}）")
    if fcf <= 0:
        raise ValueError(f"自由现金流 FCF 必须大于 0 才能做 Reverse DCF（收到 {fcf}）")
    if years < 1 or years > 30:
        raise ValueError(f"预测年数须在 1~30 之间（收到 {years}）")
    if wacc <= terminal_g:
        raise ValueError(f"折现率 WACC（{wacc:.2%}）必须大于永续增速（{terminal_g:.2%}）")

    def _solve(w: float, tg: float) -> Optional[float]:
        if w <= tg:
            return None
        lo, hi = -0.50, 2.00
        if _dcf_pv(fcf, lo, w, tg, years) > market_cap:
            return None
        if _dcf_pv(fcf, hi, w, tg, years) < market_cap:
            return None
        for _ in range(70):
            mid = (lo + hi) / 2.0
            if _dcf_pv(fcf, mid, w, tg, years) < market_cap:
                lo = mid
            else:
                hi = mid
        return (lo + hi) / 2.0

    implied = _solve(wacc, terminal_g)
    wacc_grid = [round(w, 4) for w in (wacc - 0.02, wacc, wacc + 0.02) if w > 0.02]
    tg_grid = [round(g, 4) for g in (max(0.0, terminal_g - 0.01), terminal_g, terminal_g + 0.01)]
    sensitivity: list[dict[str, Any]] = []
    for w in wacc_grid:
        row: dict[str, Any] = {"wacc": w, "cases": {}}
        for tg in tg_grid:
            g_val = _solve(w, tg)
            row["cases"][f"{tg:.1%}"] = round(g_val, 6) if g_val is not None else None
        sensitivity.append(row)

    return {
        "market_cap": market_cap,
        "fcf": fcf,
        "fcf_yield": round(fcf / market_cap, 6),
        "p_fcf": round(market_cap / fcf, 2),
        "wacc": wacc,
        "terminal_g": terminal_g,
        "years": years,
        "implied_fcf_cagr": round(implied, 6) if implied is not None else None,
        "sensitivity": sensitivity,
        "formula": "PV = Σ[FCF*(1+g)^t/(1+WACC)^t] + [FCF_N*(1+g_term)/(WACC-g_term)]/(1+WACC)^N = MarketCap",
    }


def _series_metrics(returns: list[float], dates: list[str], rf: float, trading_days: int) -> dict[str, Any]:
    n = len(returns)
    equity = 1.0
    peak = 1.0
    peak_date = dates[0]
    max_dd = 0.0
    dd_peak_date = dates[0]
    dd_trough_date = dates[0]
    for r, dt in zip(returns, dates):
        equity *= (1.0 + r)
        if equity > peak:
            peak = equity
            peak_date = dt
        dd = (equity - peak) / peak
        if dd < max_dd:
            max_dd = dd
            dd_peak_date = peak_date
            dd_trough_date = dt

    cum_ret = equity - 1.0
    ann_ret = (equity ** (trading_days / n) - 1.0) if equity > 0 else -1.0
    mean_r = sum(returns) / n
    var = sum((r - mean_r) ** 2 for r in returns) / max(1, n - 1)
    ann_vol = math.sqrt(var) * math.sqrt(trading_days)
    rf_daily = rf / trading_days
    downside = [min(0.0, r - rf_daily) for r in returns]
    down_var = sum(d * d for d in downside) / max(1, n - 1)
    down_vol = math.sqrt(down_var) * math.sqrt(trading_days)

    sharpe = (ann_ret - rf) / ann_vol if ann_vol > 0 else None
    sortino = (ann_ret - rf) / down_vol if down_vol > 0 else None

    sorted_r = sorted(returns)
    idx_5 = max(0, int(math.floor(0.05 * n)) - 1)
    var_95 = sorted_r[idx_5]
    tail = [r for r in sorted_r if r <= var_95]
    cvar_95 = sum(tail) / len(tail) if tail else var_95

    return {
        "cumulative_return": round(cum_ret, 6),
        "annualized_return": round(ann_ret, 6),
        "annualized_volatility": round(ann_vol, 6),
        "max_drawdown": round(max_dd, 6),
        "max_drawdown_window": f"{dd_peak_date} ~ {dd_trough_date}",
        "sharpe": round(sharpe, 4) if sharpe is not None else None,
        "sortino": round(sortino, 4) if sortino is not None else None,
        "daily_var_95": round(var_95, 6),
        "daily_cvar_95": round(cvar_95, 6),
    }


def _pearson(xs: list[float], ys: list[float]) -> Optional[float]:
    n = len(xs)
    if n < 2:
        return None
    mx = sum(xs) / n
    my = sum(ys) / n
    num = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    dx = math.sqrt(sum((x - mx) ** 2 for x in xs))
    dy = math.sqrt(sum((y - my) ** 2 for y in ys))
    if dx == 0 or dy == 0:
        return None
    return num / (dx * dy)


def portfolio_risk(
    price_series: dict[str, list[tuple[str, float]]],
    weights: Optional[dict[str, float]] = None,
    rf: float = 0.02,
    trading_days: int = 252,
) -> dict[str, Any]:
    """基于收盘价序列计算组合风险度量、单资产表现与相关性矩阵。"""
    codes = list(price_series.keys())
    if not codes:
        raise ValueError("至少需要 1 个标的的价格序列")

    by_code_date: dict[str, dict[str, float]] = {}
    for code, rows in price_series.items():
        clean = {dt: float(px) for dt, px in rows if px is not None and float(px) > 0}
        if len(clean) < 6:
            raise ValueError(f"标的 {code} 有效价格点数不足（{len(clean)} < 6）")
        by_code_date[code] = clean

    common_dates = sorted(set.intersection(*(set(m.keys()) for m in by_code_date.values())))
    if len(common_dates) < 6:
        raise ValueError(f"标的间重叠交易日不足（仅 {len(common_dates)} 天，至少需要 6 天）")

    ret_dates = common_dates[1:]
    asset_returns: dict[str, list[float]] = {}
    for code in codes:
        m = by_code_date[code]
        asset_returns[code] = [
            (m[common_dates[i]] - m[common_dates[i - 1]]) / m[common_dates[i - 1]]
            for i in range(1, len(common_dates))
        ]

    if weights:
        raw_w = {c: float(weights.get(c, 0.0)) for c in codes}
        total_w = sum(raw_w.values())
        if total_w <= 0:
            raise ValueError("权重之和必须大于 0")
        norm_w = {c: raw_w[c] / total_w for c in codes}
    else:
        norm_w = {c: 1.0 / len(codes) for c in codes}

    port_returns = [
        sum(norm_w[c] * asset_returns[c][i] for c in codes)
        for i in range(len(ret_dates))
    ]
    port_metrics = _series_metrics(port_returns, ret_dates, rf, trading_days)
    per_asset = {
        c: {
            "weight": round(norm_w[c], 4),
            **_series_metrics(asset_returns[c], ret_dates, rf, trading_days),
        }
        for c in codes
    }
    corr: dict[str, dict[str, Optional[float]]] = {}
    for a in codes:
        corr[a] = {}
        for b in codes:
            v = 1.0 if a == b else _pearson(asset_returns[a], asset_returns[b])
            corr[a][b] = round(v, 4) if v is not None else None

    return {
        "codes": codes,
        "weights": {c: round(norm_w[c], 4) for c in codes},
        "start_date": common_dates[0],
        "end_date": common_dates[-1],
        "observations": len(ret_dates),
        "risk_free_rate": rf,
        "portfolio": port_metrics,
        "assets": per_asset,
        "correlation": corr,
    }
