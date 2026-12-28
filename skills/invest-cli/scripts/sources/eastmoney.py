"""东方财富数据源适配器。

复用 scripts/ 下现有 cmd_stock / cmd_fund 的取数实现，保持 JSON 契约一致。
东财=天天（同一家），本适配器只负责东财；天天官方能力走 ttskill 源（sources/ttskill.py）。

key 读取：环境变量 EASTMONEY_APIKEY 或用户级凭据文件（env_or_file，见 data-sources.yaml）。
"""
from __future__ import annotations

import json
import sys
import urllib.error
from pathlib import Path
from typing import Any, Optional

# 让 scripts/ 下的 cmd_* 模块可导入（无论进程 cwd）
_SCRIPTS = str(Path(__file__).resolve().parent.parent)
if _SCRIPTS not in sys.path:
    sys.path.insert(0, _SCRIPTS)

ENV_KEY = "EASTMONEY_APIKEY"


def detect() -> tuple[bool, str]:
    """可用性判据 = 凭据加载器的判据，逐字一致。

    没有这个函数时，`env_or_file` 型会退到 registry 的通用回退——它**只看文件
    是否存在**，不看文件里有没有 key。实测：`~/.config/invest-cli/eastmoney.env`
    里只写一行注释时
        registry.detect(eastmoney) -> (True, '读到 credentials.env')
        eastmoney.load_api_key()   -> ''
    于是 `invest-cli datasources` 报「东财可用」，而每次 `screen`/港股取数都
    报「未设置 EASTMONEY_APIKEY」——排障时被这个假信号带偏。

    同花顺/Wind/盈米/天天都已在适配器里自带 detect()，东财是唯一的例外；
    补上它，也把「通用文件存在性回退」从生产路径上摘掉。
    """
    if load_api_key():
        return True, f"{ENV_KEY} 已配置"
    paths = credential_files()
    where = "、".join(str(p) for p in paths) if paths else "（无凭据文件）"
    return False, f"缺少 {ENV_KEY} 且凭据文件里没有该键：{where}"


def credential_files() -> list[Path]:
    cands = [
        Path.home() / ".config" / "invest-cli" / "eastmoney.env",
        Path.home() / "Library" / "Application Support" / "invest-cli" / "eastmoney.env",
    ]
    return [p for p in cands if p.is_file()]


def load_api_key() -> str:
    """进程环境/launchctl/shell rc 优先（统一识别器），无则读用户级凭据文件。"""
    from .env import read_credential_file, read_env

    val = read_env(ENV_KEY)
    if val:
        return val
    # 凭据文件走共用解析（正确剥引号），不再内联 split(...,1)[1].strip()
    return read_credential_file(ENV_KEY, credential_files())


# 可用性探测：本模块自带 detect()（见上方），判据与 load_api_key() 逐字一致，
# 「读到 key」与「key 非空」是同一个结论。
# data-sources.yaml 里 eastmoney 声明了 `adapters: [eastmoney]`，registry 的
# env_or_file 分支因此优先 import 本模块的 detect()（registry.py:299-310），
# 那条「只看文件存在」的通用回退（registry.py:315-320）对东财到不了。
# 注意是「到不了」而不是「被删掉」：回退代码仍在 registry 里，靠的是 yaml 的
# adapters 声明走到上面这条分支，改 yaml 时别把该行去掉。


def _wrap(kind: str, snap: Any) -> dict:
    if not isinstance(snap, dict):
        return {"source": "eastmoney", "kind": kind, "ok": False, "data": None,
                "error": "东财返回非对象"}
    payload = snap.get("data")
    if not payload:
        return {"source": "eastmoney", "kind": kind, "ok": False, "data": None,
                "error": f"东财{kind}为空"}
    return {"source": "eastmoney", "kind": kind, "ok": True, "data": snap, "error": None}


def stock(keyword: str) -> dict:
    from cmd_stock import resolve_code, fetch_stock_data

    if not load_api_key():
        return {"source": "eastmoney", "kind": "stock", "ok": False, "data": None,
                "error": "未设置 EASTMONEY_APIKEY（env 或 ~/.config/invest-cli/eastmoney.env）"}
    try:
        snap = fetch_stock_data(resolve_code(keyword))
    except Exception as e:
        return {"source": "eastmoney", "kind": "stock", "ok": False, "data": None, "error": str(e)}
    return _wrap("stock", snap)


def fund(keyword: str) -> dict:
    from cmd_fund import resolve_fund_code, fetch_fund_data

    if not load_api_key():
        return {"source": "eastmoney", "kind": "fund", "ok": False, "data": None,
                "error": "未设置 EASTMONEY_APIKEY（env 或 ~/.config/invest-cli/eastmoney.env）"}
    try:
        snap = fetch_fund_data(resolve_fund_code(keyword))
    except Exception as e:
        return {"source": "eastmoney", "kind": "fund", "ok": False, "data": None, "error": str(e)}
    return _wrap("fund", snap)


# 选股回包体积说明（2026-09-21 实测，**不裁剪**，仅记录）：
#   同一条件整包 34.3KB（pretty 打印后 58KB），其中
#     partialResults 2.5KB —— markdown，**只有前 10 行**（pageSize 20 时仍截断）
#     allResults.result.columns 10.8KB —— 21 列 × 每列约 20 个版式字段（多为 null）
#     allResults.result.dataList 17.7KB —— **全部 17 行**，键是东财字段码
# 两者行集不同（10 vs 17），因此不是可安全互删的重复。唯一无损的精简是
# 去掉 columns 里那些恒为 null/false 的版式字段（约省 8.8KB / 26%），
# 收益有限而动了原样透传的契约，故本轮不改，只在此留证。


def screen(condition: str, page_size: int = 20) -> dict:
    api_key = load_api_key()
    if not api_key:
        return {"source": "eastmoney", "kind": "screen", "ok": False, "data": None,
                "error": "未设置 EASTMONEY_APIKEY（env 或 ~/.config/invest-cli/eastmoney.env）"}
    url = "https://mkapi2.dfcfs.com/finskillshub/api/claw/stock-screen"
    try:
        from ._http import guarded_request

        status, body, _headers = guarded_request(
            url,
            headers={"apikey": api_key, "Content-Type": "application/json"},
            json_body={"keyword": condition, "pageNo": 1, "pageSize": page_size},
            timeout=30,
            allowed_host="mkapi2.dfcfs.com",
        )
    except (ValueError, OSError, urllib.error.URLError) as e:
        return {"source": "eastmoney", "kind": "screen", "ok": False, "data": None, "error": f"东财选股失败: {e}"}
    if status < 200 or status >= 300:
        snippet = body[:200].decode("utf-8", errors="replace").replace("\n", " ")
        return {"source": "eastmoney", "kind": "screen", "ok": False, "data": None,
                "error": f"东财选股 HTTP {status}: {snippet}"}
    try:
        payload = json.loads(body.decode("utf-8", errors="replace"))
    except (ValueError, UnicodeDecodeError) as e:
        return {"source": "eastmoney", "kind": "screen", "ok": False, "data": None,
                "error": f"东财选股返回非 JSON: {e}"}
    return {"source": "eastmoney", "kind": "screen", "ok": True, "data": payload, "error": None}


# ── 免 key 直连端点（盘中微观结构 + 资金/两融/分红 DTO） ─────────────────────
#
# 为什么与上面的 keyed API 共存：东财公开行情与数据中心接口（push2 / push2his /
# datacenter-web / datacenter）不需要 API Key，也不进 route 快照链。它们此前的
# 问题不是「没接入」而是「没有类型化契约」——同类数据只能经 westock CLI 透传成
# markdown 表格。这里把解析做成纯函数（离线 fixture 可测），JSON 输出永远是
# DTO；终端渲染只在 cmd_intraday。
#
# 安全出口：全部走 sources/_http.guarded_open（https + host 白名单 + 公网 DNS +
# 禁重定向），与仓内其它适配器同一道闸。

_EM_HTTP_TIMEOUT = 10.0
_EM_HTTP_RETRY = 2
_EM_UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
          "(KHTML, like Gecko) Chrome/120.0 Safari/537.36")
_EM_HOSTS = ("push2.eastmoney.com", "push2his.eastmoney.com",
             "datacenter-web.eastmoney.com", "datacenter.eastmoney.com")


class EastmoneyHTTPError(RuntimeError):
    """东财免 key 端点传输/解析失败（不降级成空结果）。"""


def _envelope(kind: str, ok: bool, data: Any = None, error: Optional[str] = None) -> dict:
    from .envelope import envelope

    return envelope("eastmoney", kind, ok, data=data, error=error)


def _fetch_json(url: str, timeout: float = _EM_HTTP_TIMEOUT) -> Any:
    """带一次重试的 JSON GET；失败抛 EastmoneyHTTPError。"""
    import time
    import urllib.request

    from ._http import guarded_open

    last: Any = None
    for attempt in range(_EM_HTTP_RETRY):
        try:
            req = urllib.request.Request(url, headers={
                "User-Agent": _EM_UA,
                "Referer": "https://quote.eastmoney.com/",
                "Accept": "application/json, text/plain, */*",
            })
            with guarded_open(req, timeout, allowed_host=_EM_HOSTS) as resp:
                body = resp.read().decode("utf-8", "replace")
            return json.loads(body)
        except (OSError, ValueError) as e:
            last = e
            if attempt < _EM_HTTP_RETRY - 1:
                time.sleep(0.3)
    raise EastmoneyHTTPError(f"东财请求失败（可能限流或网络异常）: {last}")


def _symbol(code: str) -> str:
    """归一为 sh######/sz######；非沪深代码抛 ValueError（调用方转 ok=False）。"""
    from . import tencent

    sym = tencent.normalize_code(str(code or "").strip())
    if not sym or len(sym) != 8 or sym[:2] not in ("sh", "sz") or not sym[2:].isdigit():
        raise ValueError(f"仅支持沪深 A 股/ETF 代码（sh######/sz######），收到：{code}")
    return sym


def _secid(sym: str) -> str:
    return ("1." if sym.startswith("sh") else "0.") + sym[2:]


def _num_or_none(raw: Any) -> Optional[float]:
    try:
        return float(raw)
    except (TypeError, ValueError):
        return None


def _date10(value: Any) -> Optional[str]:
    text = str(value or "").strip()
    if not text or text in ("--", "None", "null"):
        return None
    return text[:10] if len(text) >= 10 and text[4] == "-" else text


# ── 分钟资金流（push2 fflow kline，klt=1） ───────────────────────────────────
# f51 时间, f52 主力净流入, f53 小单, f54 中单, f55 大单, f56 超大单（单位：元）。
_MINUTE_FLOW_URL = (
    "https://push2.eastmoney.com/api/qt/stock/fflow/kline/get"
    "?lmt=0&klt=1&fields1=f1,f2,f3,f7"
    "&fields2=f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61,f62,f63,f64,f65"
    "&secid={secid}"
)


def parse_minute_flow(payload: Any, symbol: str) -> dict:
    """分钟资金流载荷 → {code, name, points}；结构不符抛 ValueError。"""
    data = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(data, dict):
        raise ValueError("东财未返回分钟资金流数据（data 为空）")
    lines = data.get("klines")
    if not isinstance(lines, list):
        raise ValueError("东财分钟资金流响应缺少 klines")
    points: list[dict] = []
    for line in lines:
        parts = str(line).split(",")
        if len(parts) < 6:
            continue
        vals = [_num_or_none(x) for x in parts[1:6]]
        if any(v is None for v in vals):
            continue
        points.append({
            "time": parts[0],
            "main_net_inflow": vals[0],
            "small_net_inflow": vals[1],
            "medium_net_inflow": vals[2],
            "large_net_inflow": vals[3],
            "super_net_inflow": vals[4],
        })
    return {
        "code": str(data.get("code") or symbol[2:]),
        "name": str(data.get("name") or ""),
        "points": points,
    }


def minute_flow(code: str, limit: int = 60) -> dict:
    """分钟资金流（东财免 key）。空序列 ok=True + points=[] + note。"""
    try:
        sym = _symbol(code)
    except ValueError as e:
        return _envelope("minute_flow", False, error=str(e))
    limit = max(1, min(int(limit or 60), 1000))
    try:
        payload = _fetch_json(_MINUTE_FLOW_URL.format(secid=_secid(sym)))
        parsed = parse_minute_flow(payload, sym)
    except (EastmoneyHTTPError, ValueError) as e:
        return _envelope("minute_flow", False, error=str(e))
    points = parsed["points"][-limit:]
    data: dict[str, Any] = {
        "symbol": sym, "code": parsed["code"], "name": parsed["name"],
        "points": points, "count": len(points),
    }
    if not points:
        data["note"] = "东财返回空分钟资金流序列（可能非交易时段或尚无数据）"
    return _envelope("minute_flow", True, data=data)


# ── 日度资金流（push2his fflow daykline，klt=101） ──────────────────────────
# f51 日期, f52 主力净流入, f53 小单, f54 中单, f55 大单, f56 超大单,
# f57..f61 分别对应 主力/小单/中单/大单/超大单 净占比（单位：%）。
_DAILY_FLOW_URL = (
    "https://push2his.eastmoney.com/api/qt/stock/fflow/daykline/get"
    "?lmt=0&klt=101&fields1=f1,f2,f3,f7"
    "&fields2=f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61"
    "&secid={secid}"
)
_DAILY_FLOW_RATIOS = (
    ("main_net_ratio", 0), ("small_net_ratio", 1), ("medium_net_ratio", 2),
    ("large_net_ratio", 3), ("super_net_ratio", 4),
)


def parse_daily_flow(payload: Any, symbol: str) -> dict:
    """日度资金流载荷 → {code, name, items}；结构不符抛 ValueError。"""
    data = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(data, dict):
        raise ValueError("东财未返回日度资金流数据（data 为空）")
    lines = data.get("klines")
    if not isinstance(lines, list):
        raise ValueError("东财日度资金流响应缺少 klines")
    items: list[dict] = []
    for line in lines:
        parts = str(line).split(",")
        if len(parts) < 6:
            continue
        vals = [_num_or_none(x) for x in parts[1:6]]
        if any(v is None for v in vals):
            continue
        item: dict[str, Any] = {
            "date": parts[0],
            "main_net_inflow": vals[0],
            "small_net_inflow": vals[1],
            "medium_net_inflow": vals[2],
            "large_net_inflow": vals[3],
            "super_net_inflow": vals[4],
        }
        ratios = [_num_or_none(x) for x in parts[6:11]] if len(parts) >= 11 else []
        for key, idx in _DAILY_FLOW_RATIOS:
            if idx < len(ratios) and ratios[idx] is not None:
                item[key] = ratios[idx]
        items.append(item)
    return {
        "code": str(data.get("code") or symbol[2:]),
        "name": str(data.get("name") or ""),
        "items": items,
    }


def daily_flow(code: str, limit: int = 30, start: str = "", end: str = "") -> dict:
    """日度资金流（东财免 key，支持 YYYY-MM-DD 起止过滤）。"""
    try:
        sym = _symbol(code)
    except ValueError as e:
        return _envelope("daily_flow", False, error=str(e))
    limit = max(1, min(int(limit or 30), 500))
    try:
        parsed = parse_daily_flow(_fetch_json(_DAILY_FLOW_URL.format(secid=_secid(sym))), sym)
    except (EastmoneyHTTPError, ValueError) as e:
        return _envelope("daily_flow", False, error=str(e))
    items = [
        it for it in parsed["items"]
        if (not start or it["date"] >= start) and (not end or it["date"] <= end)
    ][-limit:]
    data: dict[str, Any] = {
        "symbol": sym, "code": parsed["code"], "name": parsed["name"],
        "items": items, "count": len(items),
    }
    if not items:
        data["note"] = "东财返回空日度资金流（该标的可能无数据或日期区间无匹配）"
    return _envelope("daily_flow", True, data=data)


# ── 融资融券（datacenter-web RPTA_WEB_RZRQ_GGMX） ────────────────────────────
_MARGIN_URL = "https://datacenter-web.eastmoney.com/api/data/v1/get?{query}"
_MARGIN_FIELDS = (
    ("financing_balance", "RZYE"),
    ("financing_buy_amount", "RZMRE"),
    ("financing_repay_amount", "RZCHE"),
    ("financing_net_buy_amount", "RZJME"),
    ("financing_balance_ratio", "RZYEZB"),
    ("securities_lending_volume", "RQYL"),
    ("securities_lending_balance", "RQYE"),
    ("securities_lending_sell_volume", "RQMCL"),
    ("securities_lending_repay_volume", "RQCHL"),
    ("securities_lending_net_sell_volume", "RQJMG"),
    ("margin_balance", "RZRQYE"),
    ("close_price", "SPJ"),
    ("change_pct", "ZDF"),
    ("circulating_market_value", "SZ"),
    ("financing_balance_growth_rate", "FIN_BALANCE_GR"),
)


def _urlencode(params: dict) -> str:
    import urllib.parse

    return urllib.parse.urlencode(params)


def _margin_url(raw6: str, limit: int) -> str:
    return _MARGIN_URL.format(query=_urlencode({
        "columns": "ALL",
        "filter": f'(SCODE="{raw6}")',
        "pageNumber": "1",
        "pageSize": str(limit),
        "reportName": "RPTA_WEB_RZRQ_GGMX",
        "sortColumns": "DATE",
        "sortTypes": "-1",
        "source": "WEB",
        "client": "WEB",
    }))


def parse_margin(payload: Any, symbol: str) -> dict:
    """融资融券载荷 → {items}。result 为空视为空列表（非传输错误）。"""
    if not isinstance(payload, dict):
        raise ValueError("东财两融响应格式异常")
    result = payload.get("result")
    rows = result.get("data") if isinstance(result, dict) else None
    if not isinstance(rows, list):
        return {"items": []}
    items: list[dict] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        item: dict[str, Any] = {
            "code": symbol[2:],
            "name": str(row.get("SECNAME") or ""),
            "trade_date": _date10(row.get("DATE")) or "",
        }
        for key, col in _MARGIN_FIELDS:
            val = _num_or_none(row.get(col))
            if val is not None:
                item[key] = val
        items.append(item)
    return {"items": items}


def margin(code: str, limit: int = 7) -> dict:
    """融资融券（东财免 key）。"""
    try:
        sym = _symbol(code)
    except ValueError as e:
        return _envelope("margin", False, error=str(e))
    limit = max(1, min(int(limit or 7), 60))
    try:
        parsed = parse_margin(_fetch_json(_margin_url(sym[2:], limit)), sym)
    except (EastmoneyHTTPError, ValueError) as e:
        return _envelope("margin", False, error=str(e))
    items = parsed["items"][:limit]
    data: dict[str, Any] = {
        "symbol": sym, "code": sym[2:], "items": items, "count": len(items),
    }
    if not items:
        data["note"] = "东财未返回融资融券记录（该标的可能不是两融标的）"
    return _envelope("margin", True, data=data)


# ── 现金分红（个股 RPT_SHAREBONUS_DET；ETF/基金 RPT_F10_FUND_DIVIDEND） ──────
_STOCK_DIVIDEND_URL = "https://datacenter-web.eastmoney.com/api/data/v1/get?{query}"
_FUND_DIVIDEND_URL = "https://datacenter.eastmoney.com/securities/api/data/v1/get?{query}"


def _stock_dividend_url(raw6: str, page_size: int) -> str:
    return _STOCK_DIVIDEND_URL.format(query=_urlencode({
        "columns": "ALL",
        "filter": f'(SECURITY_CODE="{raw6}")',
        "pageNumber": "1",
        "pageSize": str(page_size),
        "reportName": "RPT_SHAREBONUS_DET",
        "sortColumns": "REPORT_DATE",
        "sortTypes": "-1",
        "source": "WEB",
        "client": "WEB",
    }))


def _fund_dividend_url(raw6: str, page_size: int) -> str:
    return _FUND_DIVIDEND_URL.format(query=_urlencode({
        "reportName": "RPT_F10_FUND_DIVIDEND",
        "columns": "ALL",
        "filter": f'(SECURITY_CODE="{raw6}")',
        "pageNumber": "1",
        "pageSize": str(page_size),
        "sortTypes": "-1",
        "sortColumns": "NOTICE_DATE",
        "source": "HSF10",
        "client": "PC",
    }))


def _is_non_distribution(plan: str) -> bool:
    return ("不分配" in plan) or ("不派" in plan)


def parse_stock_dividends(payload: Any, symbol: str) -> dict:
    """个股分红载荷 → {items}。剔除「不分配/不派」方案，税前每股 = 每10股派息/10。"""
    if not isinstance(payload, dict):
        raise ValueError("东财个股分红响应格式异常")
    result = payload.get("result")
    rows = result.get("data") if isinstance(result, dict) else None
    if not isinstance(rows, list):
        return {"items": []}
    items: list[dict] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        plan = str(row.get("IMPL_PLAN_PROFILE") or "").strip()
        if not plan or _is_non_distribution(plan):
            continue
        pretax10 = _num_or_none(row.get("PRETAX_BONUS_RMB"))
        items.append({
            "report_date": _date10(row.get("REPORT_DATE")),
            "notice_date": _date10(row.get("NOTICE_DATE")),
            "plan": plan,
            "ex_dividend_date": _date10(row.get("EX_DIVIDEND_DATE")),
            "record_date": _date10(row.get("EQUITY_RECORD_DATE")),
            "pay_date": None,
            "cash_per_share": None if pretax10 is None else round(pretax10 / 10, 6),
            "progress": str(row.get("ASSIGN_PROGRESS") or "") or None,
        })
    return {"items": items}


def parse_fund_dividends(payload: Any, symbol: str) -> dict:
    """ETF/基金分红载荷 → {items}。每份现金 = DIVIDEND（元，含税口径）。"""
    if not isinstance(payload, dict):
        raise ValueError("东财基金分红响应格式异常")
    result = payload.get("result")
    rows = result.get("data") if isinstance(result, dict) else None
    if not isinstance(rows, list):
        return {"items": []}
    items: list[dict] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        per_unit = _num_or_none(row.get("DIVIDEND"))
        if per_unit is None:
            continue
        unit_text = str(row.get("UNIT_DIVIDEND") or "").strip()
        items.append({
            "report_date": None,
            "notice_date": _date10(row.get("NOTICE_DATE")),
            "plan": unit_text or f"每份派{per_unit}元",
            "ex_dividend_date": _date10(row.get("EXCHANGE_EXDIVIDENDDATE")),
            "record_date": _date10(row.get("RECORD_DATE_YY")),
            "pay_date": _date10(row.get("EXCHANGE_PAYDATE")),
            "cash_per_share": per_unit,
            "progress": None,
        })
    return {"items": items}


def dividend(code: str, limit: int = 20) -> dict:
    """现金分红（ETF/基金优先查基金分红；个股优先查送转分红，空则查基金）。"""
    from _common import kind_from_code

    try:
        sym = _symbol(code)
    except ValueError as e:
        return _envelope("dividend", False, error=str(e))
    limit = max(1, min(int(limit or 20), 100))
    try:
        if kind_from_code(sym[2:]) == "fund":
            order = ("fund", "stock")
        else:
            order = ("stock", "fund")
        items: list[dict] = []
        instrument = order[0]
        for which in order:
            if which == "fund":
                parsed = parse_fund_dividends(_fetch_json(_fund_dividend_url(sym[2:], limit)), sym)
            else:
                parsed = parse_stock_dividends(_fetch_json(_stock_dividend_url(sym[2:], limit)), sym)
            if parsed["items"]:
                items, instrument = parsed["items"], which
                break
    except (EastmoneyHTTPError, ValueError) as e:
        return _envelope("dividend", False, error=str(e))
    items = items[:limit]
    data: dict[str, Any] = {
        "symbol": sym, "code": sym[2:], "instrument": instrument,
        "items": items, "count": len(items),
    }
    if not items:
        data["note"] = "东财未返回分红记录（该标的可能从未分红）"
    return _envelope("dividend", True, data=data)
