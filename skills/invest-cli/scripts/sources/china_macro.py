"""中国宏观结构化数据源适配器（免 Key）：9 类指标 + 10 年期国债收益率。

数据通道：
- 东财数据中心公开报表（datacenter-web.eastmoney.com）：GDP、CPI、PPI、PMI、M2、
  工业增加值、固定资产投资、社会消费品零售总额、中债国债收益率曲线。
- 央行官网统计表（www.pbc.gov.cn）：社会融资规模存量（万亿元）与同比增速、
  增量（亿元）。东财无社融报表，央行官网数据最新且口径权威。

全部直连公开 HTTPS 端点，统一过 sources/_http.guarded_open 与 _common 磁盘缓存，
零新增第三方依赖。输出沿用 {source, kind, ok, data, error} 信封。
"""
from __future__ import annotations

import json
import re
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Optional

from ._http import USER_AGENT, ensure_scripts_path, guarded_open, parse_float
from .envelope import fail_envelope

DEFAULT_TIMEOUT = 15
_PROBE_TIMEOUT = 5
_EM_FETCH_LIMIT = 24
_EM_MAX_WORKERS = 6

_EM_DATA_URL = "https://datacenter-web.eastmoney.com/api/data/v1/get"
_EM_HOST = "datacenter-web.eastmoney.com"
_PBC_HOST = "www.pbc.gov.cn"
_PBC_INDEX_URL = "https://www.pbc.gov.cn/diaochatongjisi/116219/116319/index.html"
_CACHE_NS = "china_macro"
_TTL = 6 * 3600


def detect() -> tuple[bool, str]:
    """真实探测：绕过长缓存实时取一条 CPI 观测，避免 6 小时假阳性。"""
    try:
        rows = _em_macro_series("RPT_ECONOMY_CPI", 1, timeout=_PROBE_TIMEOUT, use_cache=False)
    except RuntimeError as e:
        return False, f"探测失败：{e}"
    if not rows or parse_float(rows[0].get("NATIONAL_SAME")) is None:
        return False, "探测失败：CPI 返回无有效观测"
    return True, "免 Key 公开 HTTPS（东财数据中心 + 央行官网）"


def _fetch_json(
    url: str,
    allowed_host: str,
    cache_key: str,
    ttl_seconds: int,
    timeout: float = DEFAULT_TIMEOUT,
    use_cache: bool = True,
) -> Any:
    ensure_scripts_path()
    from _common import cache_get, cache_set

    if use_cache:
        hit = cache_get(_CACHE_NS, cache_key, ttl_seconds)
        if hit is not None:
            return hit
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    try:
        with guarded_open(req, timeout, allowed_host=allowed_host) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
    except (urllib.error.HTTPError, urllib.error.URLError, OSError, ValueError, json.JSONDecodeError) as e:
        raise RuntimeError(f"请求失败（{allowed_host}）：{e}") from e
    if use_cache:
        cache_set(_CACHE_NS, cache_key, data)
    return data


def _fetch_text(
    url: str,
    allowed_host: str,
    cache_key: str,
    ttl_seconds: int,
    encoding: str = "utf-8",
) -> str:
    ensure_scripts_path()
    from _common import cache_get, cache_set

    hit = cache_get(_CACHE_NS, cache_key, ttl_seconds)
    if isinstance(hit, str):
        return hit
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "text/html"})
    try:
        with guarded_open(req, DEFAULT_TIMEOUT, allowed_host=allowed_host) as resp:
            text = resp.read().decode(encoding, errors="replace")
    except (urllib.error.HTTPError, urllib.error.URLError, OSError, ValueError) as e:
        raise RuntimeError(f"请求失败（{allowed_host}）：{e}") from e
    cache_set(_CACHE_NS, cache_key, text)
    return text


_fnum = parse_float


def _em_macro_series(
    report_name: str,
    limit: int,
    sort_column: str = "REPORT_DATE",
    timeout: float = DEFAULT_TIMEOUT,
    use_cache: bool = True,
) -> list[dict[str, Any]]:
    # 缓存键不含 limit：固定拉取上限 _EM_FETCH_LIMIT 期后按需切片，避免不同 limit 重复落盘。
    fetch_size = max(1, min(limit, _EM_FETCH_LIMIT)) if not use_cache else _EM_FETCH_LIMIT
    params = urllib.parse.urlencode({
        "reportName": report_name,
        "columns": "ALL",
        "pageSize": str(fetch_size),
        "sortColumns": sort_column,
        "sortTypes": "-1",
    })
    url = f"{_EM_DATA_URL}?{params}"
    cache_key = f"em_{report_name}_{sort_column}"
    payload = _fetch_json(
        url, _EM_HOST, cache_key, _TTL, timeout=timeout,
    ) if use_cache else _fetch_json_nocache(url, _EM_HOST, timeout=timeout)
    rows = ((payload or {}).get("result") or {}).get("data") or []
    if not rows:
        raise RuntimeError(f"{report_name} 返回空数据")
    return rows[:max(1, min(limit, _EM_FETCH_LIMIT))]


def _fetch_json_nocache(url: str, allowed_host: str, timeout: float = DEFAULT_TIMEOUT) -> Any:
    """实时直取（供 detect() 使用），不读也不写磁盘缓存。"""
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    try:
        with guarded_open(req, timeout, allowed_host=allowed_host) as resp:
            return json.loads(resp.read().decode("utf-8", errors="replace"))
    except (urllib.error.HTTPError, urllib.error.URLError, OSError, ValueError, json.JSONDecodeError) as e:
        raise RuntimeError(f"请求失败（{allowed_host}）：{e}") from e


def _clean_cell(cell: str) -> str:
    text = re.sub(r"<[^>]+>", "", cell)
    text = text.replace("&nbsp;", " ").replace("\xa0", " ")
    return re.sub(r"\s+", " ", text).strip()


def _table_rows(html: str) -> list[list[str]]:
    """取页面首个 <table> 的单元格文本矩阵（央行统计表页只有一张数据表）。"""
    tables = re.findall(r"<table.*?</table>", html, re.S | re.I)
    if not tables:
        return []
    rows = re.findall(r"<tr.*?</tr>", tables[0], re.S | re.I)
    out: list[list[str]] = []
    for r in rows:
        cells = re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", r, re.S | re.I)
        if cells:
            out.append([_clean_cell(c) for c in cells])
    return out


def _norm_period(period: str) -> str:
    """把 2026.1 归一化为 2026.01，保证字符串排序与月份顺序一致。"""
    m = re.fullmatch(r"(\d{4})\.(\d{1,2})", period.strip())
    if m:
        return f"{m.group(1)}.{int(m.group(2)):02d}"
    return period.strip()


def _parse_pbc_flow(html: str) -> list[dict[str, Any]]:
    """解析「社会融资规模增量统计表」：首格 YYYY.MM，后 11 列为增量分项（亿元）。"""
    out: list[dict[str, Any]] = []
    for cells in _table_rows(html):
        if len(cells) < 12:
            continue
        period = _norm_period(cells[0])
        if not re.fullmatch(r"\d{4}\.\d{2}", period):
            continue
        nums = [_fnum(c) for c in cells[1:12]]
        if nums[0] is None:
            continue
        out.append({
            "period": period,
            "total_100m_cny": nums[0],
            "rmb_loans_100m_cny": nums[1],
            "fx_loans_100m_cny": nums[2],
            "entrusted_loans_100m_cny": nums[3],
            "trust_loans_100m_cny": nums[4],
            "undiscounted_acceptances_100m_cny": nums[5],
            "corporate_bonds_100m_cny": nums[6],
            "gov_bonds_100m_cny": nums[7],
            "equity_financing_100m_cny": nums[8],
            "abs_100m_cny": nums[9],
            "loan_writeoffs_100m_cny": nums[10],
        })
    out.sort(key=lambda r: r["period"], reverse=True)
    return out


def _parse_pbc_stock(html: str) -> list[dict[str, Any]]:
    """解析「社会融资规模存量统计表」：月份表头 + 存量/增速成对列（万亿元、%）。"""
    rows = _table_rows(html)
    header: list[tuple[int, str]] = []
    for cells in rows:
        found = [
            (i, _norm_period(c))
            for i, c in enumerate(cells)
            if re.fullmatch(r"\d{4}\.\d{1,2}", c.strip())
        ]
        if len(found) >= 2:
            header = found
            break
    if not header:
        raise RuntimeError("社融存量表缺少月份表头")
    for cells in rows:
        if not cells or not cells[0].startswith("社会融资规模存量"):
            continue
        # 标题行也以「社会融资规模存量」开头，但除首格外全是空串；数据行必有数值。
        if all(_fnum(c) is None for c in cells[1:]):
            continue
        # 表头每月一格（列 1..12），数据行每月两格（存量、增速），按月份序号对齐。
        first = header[0][0]
        out: list[dict[str, Any]] = []
        for idx, period in header:
            col = 1 + 2 * (idx - first)
            stock = _fnum(cells[col]) if col < len(cells) else None
            yoy = _fnum(cells[col + 1]) if col + 1 < len(cells) else None
            if stock is None:
                continue
            out.append({"period": period, "stock_trillion_cny": stock, "yoy_pct": yoy})
        out.sort(key=lambda r: r["period"], reverse=True)
        return out
    raise RuntimeError("社融存量表缺少「社会融资规模存量」行")


def _pbc_social_financing(limit: int) -> tuple[list[dict[str, Any]], list[str]]:
    """抓央行官网最新年度社融统计表，合并存量（万亿元）与增量（亿元）。"""
    errors: list[str] = []
    index_html = _fetch_text(_PBC_INDEX_URL, _PBC_HOST, "pbc_index", _TTL)
    years = sorted({int(y) for y in re.findall(r"(\d{4})ntjsj/shrzgm/index\.html", index_html)}, reverse=True)
    if not years:
        raise RuntimeError("央行社融索引未找到年度入口")
    # 年初可能已建当年目录但尚未发布统计表，按年份降序找到首个含 .htm 的年度。
    urls: list[str] = []
    for year in years[:2]:
        year_url = (
            f"https://www.pbc.gov.cn/diaochatongjisi/116219/116319/{year}ntjsj/shrzgm/index.html"
        )
        year_html = _fetch_text(year_url, _PBC_HOST, f"pbc_shrzgm_{year}", _TTL)
        base = f"https://www.pbc.gov.cn/diaochatongjisi/116219/116319/{year}ntjsj/shrzgm/"
        for link in re.findall(r"href=['\"]([^'\"]+\.htm)['\"]", year_html):
            if link.startswith("http"):
                url = link
            elif link.startswith("/"):
                url = "https://www.pbc.gov.cn" + link
            else:
                url = base + link
            if url not in urls:
                urls.append(url)
        if urls:
            break
    if not urls:
        raise RuntimeError("央行社融年度索引未找到统计表链接")

    flow_by_period: dict[str, dict[str, Any]] = {}
    stock_by_period: dict[str, dict[str, Any]] = {}
    for url in urls:
        name = url.rsplit("/", 1)[-1]
        cache_key = "pbc_" + re.sub(r"[^0-9A-Za-z]+", "_", name)
        try:
            html = _fetch_text(url, _PBC_HOST, cache_key, _TTL, encoding="gbk")
            if "社会融资规模增量统计表" in html:
                for row in _parse_pbc_flow(html):
                    flow_by_period[row["period"]] = row
            elif "社会融资规模存量统计表" in html:
                for row in _parse_pbc_stock(html):
                    stock_by_period[row["period"]] = row
            else:
                errors.append(f"社融表类型未识别：{name}")
        except RuntimeError as e:
            errors.append(f"社融表抓取失败：{e}")

    merged: dict[str, dict[str, Any]] = {}
    for period, row in stock_by_period.items():
        merged[period] = {
            "period": period,
            "stock_trillion_cny": row["stock_trillion_cny"],
            "yoy_pct": row["yoy_pct"],
        }
    for period, row in flow_by_period.items():
        item = merged.setdefault(period, {"period": period})
        item["flow_100m_cny"] = row["total_100m_cny"]
        item["gov_bonds_100m_cny"] = row["gov_bonds_100m_cny"]
        item["rmb_loans_100m_cny"] = row["rmb_loans_100m_cny"]

    series = [merged[p] for p in sorted(merged, reverse=True)][:max(1, limit)]
    if not series:
        raise RuntimeError("；".join(errors) or "央行社融表无有效数据")
    return series, errors


def _clean_series(parsed: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """丢弃全空观测（缺失值不得当成 0 或空壳期次）。"""
    return [
        row for row in parsed
        if any(v is not None for k, v in row.items() if k != "period")
    ]


def cn_macro(limit: int = 6) -> dict[str, Any]:
    """中国宏观 9 类指标 + 10 年期国债收益率，各返回最近 limit 期观测与 as_of。"""
    specs = (
        ("gdp", "RPT_ECONOMY_GDP", "REPORT_DATE", lambda r: {
            "period": r.get("TIME"),
            "gdp_100m_cny": _fnum(r.get("DOMESTICL_PRODUCT_BASE")),
            "yoy_pct": _fnum(r.get("SUM_SAME")),
        }),
        ("cpi", "RPT_ECONOMY_CPI", "REPORT_DATE", lambda r: {
            "period": r.get("TIME"),
            "yoy_pct": _fnum(r.get("NATIONAL_SAME")),
            "mom_pct": _fnum(r.get("NATIONAL_SEQUENTIAL")),
        }),
        ("ppi", "RPT_ECONOMY_PPI", "REPORT_DATE", lambda r: {
            "period": r.get("TIME"),
            "yoy_pct": _fnum(r.get("BASE_SAME")),
        }),
        ("pmi", "RPT_ECONOMY_PMI", "REPORT_DATE", lambda r: {
            "period": r.get("TIME"),
            "manufacturing": _fnum(r.get("MAKE_INDEX")),
            "non_manufacturing": _fnum(r.get("NMAKE_INDEX")),
        }),
        ("m2", "RPT_ECONOMY_CURRENCY_SUPPLY", "REPORT_DATE", lambda r: {
            "period": r.get("TIME"),
            "balance_100m_cny": _fnum(r.get("BASIC_CURRENCY")),
            "yoy_pct": _fnum(r.get("BASIC_CURRENCY_SAME")),
        }),
        ("industrial_output", "RPT_ECONOMY_INDUS_GROW", "REPORT_DATE", lambda r: {
            "period": r.get("TIME"),
            "yoy_pct": _fnum(r.get("BASE_SAME")),
            "accumulated_yoy_pct": _fnum(r.get("BASE_ACCUMULATE")),
        }),
        ("fixed_asset_investment", "RPT_ECONOMY_ASSET_INVEST", "REPORT_DATE", lambda r: {
            "period": r.get("TIME"),
            "monthly_100m_cny": _fnum(r.get("BASE")),
            "yoy_pct": _fnum(r.get("BASE_SAME")),
            "accumulated_100m_cny": _fnum(r.get("BASE_ACCUMULATE")),
        }),
        ("retail_sales", "RPT_ECONOMY_TOTAL_RETAIL", "REPORT_DATE", lambda r: {
            "period": r.get("TIME"),
            "monthly_100m_cny": _fnum(r.get("RETAIL_TOTAL")),
            "yoy_pct": _fnum(r.get("RETAIL_TOTAL_SAME")),
            "accumulated_100m_cny": _fnum(r.get("RETAIL_TOTAL_ACCUMULATE")),
            "accumulated_yoy_pct": _fnum(r.get("RETAIL_ACCUMULATE_SAME")),
        }),
        ("bond_yield_10y", "RPTA_WEB_TREASURYYIELD", "SOLAR_DATE", lambda r: {
            "period": str(r.get("SOLAR_DATE") or "")[:10],
            "yield_10y_pct": _fnum(r.get("EMM00166466")),
            "yield_2y_pct": _fnum(r.get("EMM00588704")),
            "yield_5y_pct": _fnum(r.get("EMM00166462")),
            "yield_30y_pct": _fnum(r.get("EMM00166469")),
            "spread_10y_2y_pct": _fnum(r.get("EMM01276014")),
        }),
    )

    series: dict[str, Any] = {}
    latest: dict[str, Any] = {}
    as_of: dict[str, str] = {}
    errors: list[str] = []

    def _fetch_em_spec(spec: tuple[str, str, str, Any]) -> tuple[str, Optional[list[dict[str, Any]]], Optional[str]]:
        key, report, sort_column, parser = spec
        try:
            raw = _em_macro_series(report, limit, sort_column=sort_column)
            parsed = _clean_series([parser(r) for r in raw])
            if not parsed:
                raise RuntimeError(f"{report} 无有效观测")
            return key, parsed, None
        except RuntimeError as e:
            return key, None, f"{key}: {e}"

    def _fetch_sf() -> tuple[Optional[list[dict[str, Any]]], list[str]]:
        try:
            return _pbc_social_financing(limit)
        except RuntimeError as e:
            return None, [f"social_financing: {e}"]

    # 9 个东财端点与央行社融互不依赖，并发请求（上限 _EM_MAX_WORKERS 防限流）。
    with ThreadPoolExecutor(max_workers=_EM_MAX_WORKERS) as pool:
        sf_future = pool.submit(_fetch_sf)
        em_results = list(pool.map(_fetch_em_spec, specs))
        sf_series, sf_errors = sf_future.result()

    for key, parsed, err in em_results:
        if err or not parsed:
            if err:
                errors.append(err)
            continue
        series[key] = parsed
        latest[key] = parsed[0]
        as_of[key] = str(parsed[0].get("period") or "")

    errors.extend(sf_errors)
    if sf_series:
        series["social_financing"] = sf_series
        latest["social_financing"] = sf_series[0]
        as_of["social_financing"] = str(sf_series[0].get("period") or "")

    if not latest:
        return fail_envelope("china_macro", "cn_macro", "；".join(errors) or "中国宏观取数失败")
    return {
        "source": "china_macro",
        "kind": "cn_macro",
        "ok": True,
        "data": {
            "region": "cn",
            "as_of": as_of,
            "latest": latest,
            "series": series,
            "errors": errors,
            "note": (
                "国家统计局/央行公开口径（东财数据中心 + 央行官网统计表，免 Key 直连）；"
                "社融为存量（万亿元）与同比增速，增量（亿元）同列；"
                "国债收益率为中债估值（%），spread_10y_2y_pct 为 10Y−2Y 利差"
            ),
        },
        "error": None,
    }
