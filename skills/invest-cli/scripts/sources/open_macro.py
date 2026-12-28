"""免 Key 开放数据源适配器：全市场可转债双低、DefiLlama 稳定币流动性。

中国宏观 9 类指标与 10 年期国债收益率已迁至 sources/china_macro.py（同一东财通道，
覆盖更全）；本源只保留可转债与加密流动性两项能力。

全部直连公开 HTTPS 端点，统一过 sources/_http.guarded_open 与 _common 磁盘缓存，
零新增第三方依赖（参考 AKShare 公开协议与 DefiLlama 开源 API）。
"""
from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from typing import Any, Optional

from ._http import USER_AGENT, ensure_scripts_path, guarded_open, parse_float
from .envelope import fail_envelope

DEFAULT_TIMEOUT = 15

_EM_CB_URL = "https://push2.eastmoney.com/api/qt/clist/get"
_DEFILLAMA_STABLES_URL = "https://stablecoins.llama.fi/stablecoincharts/all"
_STABLES_CACHE_KEY = "defillama_stables_pts_v1"


def detect() -> tuple[bool, str]:
    """免 Key 公开 HTTPS 数据源（可转债双低、DefiLlama 稳定币）。"""
    return True, "免 Key 公开 HTTPS（东财可转债 + DefiLlama）"


def _fetch_json(
    url: str,
    allowed_host: str,
    cache_key: str,
    ttl_seconds: int,
    *,
    write_cache: bool = True,
) -> Any:
    ensure_scripts_path()
    from _common import cache_get, cache_set

    hit = cache_get("open_macro", cache_key, ttl_seconds)
    if hit is not None:
        return hit
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    try:
        with guarded_open(req, DEFAULT_TIMEOUT, allowed_host=allowed_host) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
    except (urllib.error.HTTPError, urllib.error.URLError, OSError, json.JSONDecodeError) as e:
        raise RuntimeError(f"请求失败（{allowed_host}）：{e}") from e
    if write_cache:
        cache_set("open_macro", cache_key, data)
    return data


def _extract_stablecoin_points(rows: Any) -> list[list[Any]]:
    """将 DefiLlama 原始响应压缩为升序 [date, usd_value] 序列（1.5MB → <50KB）。"""
    if not isinstance(rows, list):
        return []
    pts: list[list[Any]] = []
    for r in rows:
        if not isinstance(r, dict):
            continue
        ts = parse_float(r.get("date"))
        circ = ((r.get("totalCirculatingUSD") or {}).get("peggedUSD")
                or (r.get("totalCirculating") or {}).get("peggedUSD"))
        val = parse_float(circ)
        if ts is not None and val is not None and val > 0:
            dt = datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d")
            pts.append([dt, round(val, 2)])
    pts.sort(key=lambda x: x[0])
    return pts


def crypto_liquidity() -> dict[str, Any]:
    """加密市场流动性水位（DefiLlama 全球稳定币总市值，免 Key）。"""
    ensure_scripts_path()
    from _common import cache_get, cache_set

    cached_pts = cache_get("open_macro", _STABLES_CACHE_KEY, 3600)
    if isinstance(cached_pts, list) and len(cached_pts) >= 2:
        pts = [(str(d), float(v)) for d, v in cached_pts]
    else:
        try:
            # 复用 _fetch_json 但不落盘原始 1.5MB 响应，改存压缩后的 [date, value] 序列。
            rows = _fetch_json(
                _DEFILLAMA_STABLES_URL,
                "stablecoins.llama.fi",
                _STABLES_CACHE_KEY,
                3600,
                write_cache=False,
            )
        except RuntimeError as e:
            return fail_envelope("defillama", "crypto_liquidity", str(e))
        if isinstance(rows, list) and rows and isinstance(rows[0], list) and len(rows[0]) == 2:
            compact = [[str(d), float(v)] for d, v in rows]
        else:
            compact = _extract_stablecoin_points(rows)
            if len(compact) < 2:
                return fail_envelope("defillama", "crypto_liquidity", "DefiLlama 稳定币序列为空或无有效点")
            cache_set("open_macro", _STABLES_CACHE_KEY, compact)
        if len(compact) < 2:
            return fail_envelope("defillama", "crypto_liquidity", "DefiLlama 稳定币序列为空或无有效点")
        pts = [(str(d), float(v)) for d, v in compact]
    as_of, latest_val = pts[-1]
    ath_date, ath_val = max(pts, key=lambda x: x[1])

    def _chg(days_back: int) -> Optional[dict[str, float]]:
        if len(pts) <= days_back:
            return None
        prev_val = pts[-1 - days_back][1]
        if prev_val <= 0:
            return None
        diff = latest_val - prev_val
        return {"diff_usd": round(diff, 2), "pct": round(diff / prev_val, 6)}

    chg_7d = _chg(7)
    chg_30d = _chg(30)
    chg_90d = _chg(90)
    dd_ath = round((latest_val - ath_val) / ath_val, 6) if ath_val > 0 else None
    regime = "平稳"
    if chg_30d:
        if chg_30d["pct"] >= 0.02:
            regime = "扩张（增量资金流入）"
        elif chg_30d["pct"] <= -0.02:
            regime = "收缩（资金净流出）"

    return {
        "source": "defillama",
        "kind": "crypto_liquidity",
        "ok": True,
        "data": {
            "as_of": as_of,
            "stablecoin_mcap_usd": round(latest_val, 2),
            "stablecoin_mcap_bn": round(latest_val / 1e9, 2),
            "ath_usd": round(ath_val, 2),
            "ath_date": ath_date,
            "drawdown_from_ath": dd_ath,
            "change_7d": chg_7d,
            "change_30d": chg_30d,
            "change_90d": chg_90d,
            "regime": regime,
            "note": "DefiLlama 全球稳定币总市值（加密市场 M2 代理指标，免 Key 官方 JSON）",
        },
        "error": None,
    }


def cb_screen(
    limit: int = 20,
    max_price: Optional[float] = None,
    max_premium: Optional[float] = None,
    sort: str = "double_low",
) -> dict[str, Any]:
    """全市场上市可转债实时双低与条款筛选（免 Key，东财公开行情表）。"""
    params = urllib.parse.urlencode({
        "pn": "1",
        "pz": "500",
        "po": "1",
        "np": "1",
        "fltt": "2",
        "invt": "2",
        "fid": "f3",
        "fs": "b:MK0354",
        "fields": "f12,f14,f2,f3,f232,f234,f235,f236,f237",
    })
    url = f"{_EM_CB_URL}?{params}"
    try:
        payload = _fetch_json(url, "push2.eastmoney.com", "em_cb_list", 300)
    except RuntimeError as e:
        return fail_envelope("eastmoney_cb", "cn_cb", str(e))

    data_obj = (payload or {}).get("data") or {}
    diff = data_obj.get("diff") or []
    if not diff:
        return fail_envelope("eastmoney_cb", "cn_cb", "可转债列表返回为空")
    total_reported = data_obj.get("total")
    total_listed = total_reported if isinstance(total_reported, int) and total_reported >= len(diff) else len(diff)
    truncated = total_listed > len(diff)

    rows: list[dict[str, Any]] = []
    for item in diff:
        price = parse_float(item.get("f2"))
        prem = parse_float(item.get("f237"))
        if price is None or price <= 0:
            continue
        if max_price is not None and price > max_price:
            continue
        if max_premium is not None and (prem is None or prem > max_premium):
            continue
        dlow = round(price + prem, 2) if prem is not None else None
        rows.append({
            "code": str(item.get("f12") or ""),
            "name": str(item.get("f14") or ""),
            "price": round(price, 3),
            "change_pct": parse_float(item.get("f3")),
            "stock_code": str(item.get("f232") or ""),
            "stock_name": str(item.get("f234") or ""),
            "convert_price": parse_float(item.get("f235")),
            "convert_value": parse_float(item.get("f236")),
            "premium_pct": round(prem, 2) if prem is not None else None,
            "double_low": dlow,
        })

    sort_key = (sort or "double_low").strip().lower()
    if sort_key == "premium":
        # 显式判断 is None，防止 0.0% 溢价率被 or 误判为缺失而沉底。
        rows.sort(key=lambda r: (r["premium_pct"] is None, 0.0 if r["premium_pct"] is None else r["premium_pct"]))
    elif sort_key == "price":
        rows.sort(key=lambda r: r["price"])
    else:
        rows.sort(key=lambda r: (r["double_low"] is None, 0.0 if r["double_low"] is None else r["double_low"]))
        sort_key = "double_low"

    capped = rows[:max(1, min(limit, 100))]
    return {
        "source": "eastmoney_cb",
        "kind": "cn_cb",
        "ok": True,
        "data": {
            "total_listed": total_listed,
            "truncated": truncated,
            "matched": len(rows),
            "returned": len(capped),
            "sort": sort_key,
            "filters": {"max_price": max_price, "max_premium": max_premium},
            "results": capped,
            "note": "双低值 = 转债现价 + 转股溢价率(%)；免 Key 实时口径，买入前需核验强赎公告与信用评级",
        },
        "error": None,
    }
