"""intraday 子命令：A 股盘中微观结构与资金/两融/分红（类型化 DTO）。

用法:
    invest-cli intraday 600519                         默认三块：盘口 + 逐笔 + 分钟资金流
    invest-cli intraday sh600519 --sections order_book,ticks --limit 10
    invest-cli intraday 601398 --sections daily_flow,margin,dividend
    invest-cli intraday 515080 --sections dividend        ETF 分红（基金分红接口）
    invest-cli intraday 601398 --sections all --json     一次取全部六块

为什么需要它
------------
吸收 cn-market-data 的独家能力，同时补上它缺的契约纪律：
  · 五档盘口：腾讯 qt 响应里本来就有（下标 9..28），旧解析器直接丢弃；
  · 逐笔成交：腾讯分页端点，从**末页**倒取最新成交（cn-market-data 固定 p=0
    拿到的是开盘最早的 70 笔，是实际缺陷）；
  · 分钟资金流：东财 push2 免 key 端点，旧路径只有 westock 的日度 markdown；
  · 日度资金流 / 两融 / 分红：东财免 key 直连优先，westock 兜底并解析成同一
    DTO；markdown 只在终端渲染，JSON 永远是结构化字段。

统一信封（--json 恒为这个形状）:
    {ok, source, as_of, volume_unit, data, error, meta}
  · data 按区块分：order_book / ticks / minute_flow / daily_flow / margin / dividend
  · source 为实际来源（多源用 + 连接）；每块自身也带 source
  · as_of 为抓取时间（ISO 8601，+08:00）；各块数据时间见 meta.data_as_of
  · volume_unit 固定「股」（挂单量与分笔量已由「手」×100 统一）
  · 任一所选区块失败 → 顶层 ok=false、退出码 1，但成功区块仍在 data 中返回；
    失败原因汇总在 error 与 meta.sections[区块].error，不静默吞错
  · 空数据（休市/未开盘/无分红）→ ok=true、空列表、note 说明；不把空当故障，
    也不伪造数据

错误语义:
    无效代码（非沪深 A 股/ETF）→ ok=false，不发起任何网络请求
    双源失败（东财+westock）    → ok=false，error 同时包含两边原因
    单区块失败                  → ok=false（顶层），data 仍保留其余成功区块
"""

from __future__ import annotations

import json
import re
import sys
import time
from typing import Any, Optional

DEFAULT_SECTIONS = ("order_book", "ticks", "minute_flow")
ALL_SECTIONS = ("order_book", "ticks", "minute_flow", "daily_flow", "margin", "dividend")

_SECTION_ALIASES = {
    "order_book": "order_book", "orderbook": "order_book", "book": "order_book",
    "ticks": "ticks", "tick": "ticks",
    "minute_flow": "minute_flow", "flow": "minute_flow",
    "daily_flow": "daily_flow", "daily": "daily_flow", "dailyflow": "daily_flow",
    "margin": "margin", "rzrq": "margin",
    "dividend": "dividend", "etf_dividend": "dividend", "etf-dividend": "dividend",
    "stock_dividend": "dividend",
}
_SECTION_DEFAULT_LIMIT = {
    "order_book": 0, "ticks": 20, "minute_flow": 60,
    "daily_flow": 30, "margin": 7, "dividend": 20,
}
_SECTION_MAX_LIMIT = {
    "ticks": 500, "minute_flow": 1000, "daily_flow": 500,
    "margin": 60, "dividend": 100,
}
# 盘中类 TTL 必须短（行情在变）；日度/结构类可以长一些。
_SECTION_TTL = {
    "order_book": 3.0, "ticks": 5.0, "minute_flow": 15.0,
    "daily_flow": 300.0, "margin": 300.0, "dividend": 3600.0,
}


# ── 入参校验 ──────────────────────────────────────────────────────────────

def _resolve_symbol(raw: str) -> tuple[str, str]:
    """名称/代码 → sh######/sz######；不合法或非沪深标的返回错误原因。"""
    from sources import tencent

    text = str(raw or "").strip()
    if not text:
        return "", "缺少标的代码"
    try:
        resolved = tencent._resolve_one(text)
    except Exception as e:  # 解析通道故障（TencentError）也如实报出
        return "", f"标的解析失败：{e}"
    sym = tencent.normalize_code(resolved)
    if not re.match(r"^(sh|sz)\d{6}$", sym or ""):
        return "", f"intraday 仅支持沪深 A 股/ETF（sh######/sz######），收到：{raw}"
    return sym, ""


def parse_sections(raw: str) -> tuple[list[str], str]:
    """--sections → 规范化区块列表（去重、别名归一、保持用户顺序）。"""
    text = str(raw or "").strip().lower()
    if not text:
        return list(DEFAULT_SECTIONS), ""
    if text in ("all", "全部"):
        return list(ALL_SECTIONS), ""
    picked: list[str] = []
    for token in re.split(r"[,\s]+", text):
        key = token.strip().replace("-", "_")
        if not key:
            continue
        name = _SECTION_ALIASES.get(key)
        if not name:
            return [], f"未知区块：{token}（可选：{', '.join(ALL_SECTIONS)}，或 all）"
        if name not in picked:
            picked.append(name)
    if not picked:
        return [], "未指定任何区块"
    return picked, ""


# ── westock 兜底：markdown 表格 → 同一 DTO ─────────────────────────────────

def _md_rows(output: str) -> tuple[list[dict], list[str]]:
    """westock 输出的 markdown 首张表 → (rows, notes)；解析失败 fail-open 返回空。"""
    from md_parse import parse as parse_md

    try:
        parsed = parse_md(output or "")
    except Exception:
        return [], []
    tables = parsed.get("tables") or []
    rows = tables[0].get("rows") if tables and isinstance(tables[0], dict) else []
    return (rows if isinstance(rows, list) else []), list(parsed.get("notes") or [])


def _f(value: Any) -> Optional[float]:
    try:
        return float(str(value).replace(",", ""))
    except (TypeError, ValueError):
        return None


def _ymd(value: Any) -> Optional[str]:
    text = str(value or "").strip()
    if not text or text in ("--", "None"):
        return None
    if len(text) == 8 and text.isdigit():
        return f"{text[:4]}-{text[4:6]}-{text[6:8]}"
    if len(text) >= 10 and text[4] == "-":
        return text[:10]
    return text


def _fail(kind: str, error: str, source: str = "eastmoney+westock") -> dict:
    return {"source": source, "kind": kind, "ok": False, "data": None, "error": error}


def _westock_daily_flow(sym: str, limit: int, start: str = "", end: str = "") -> dict:
    """westock `fund flow` 兜底 → 与东财日度资金流同一 DTO。"""
    from sources import westock

    res = westock.call(["fund", "flow", sym])
    if not res.get("ok"):
        return _fail("daily_flow", str(res.get("error")), source="westock")
    rows, _notes = _md_rows(res["data"].get("output", ""))
    items: list[dict] = []
    mapping = (
        ("main_net_inflow", "MainNetFlow"),
        ("super_net_inflow", "JumboNetFlow"),
        ("large_net_inflow", "BlockNetFlow"),
        ("medium_net_inflow", "MidNetFlow"),
        ("small_net_inflow", "SmallNetFlow"),
        ("main_net_inflow_5d", "MainNetFlow5D"),
        ("main_net_inflow_10d", "MainNetFlow10D"),
        ("main_net_inflow_20d", "MainNetFlow20D"),
    )
    for row in rows:
        if not isinstance(row, dict):
            continue
        item: dict[str, Any] = {"date": str(row.get("EndDate") or "")[:10]}
        for key, col in mapping:
            val = _f(row.get(col))
            if val is not None:
                item[key] = val
        items.append(item)
    items = [
        it for it in items
        if (not start or it["date"] >= start) and (not end or it["date"] <= end)
    ][-limit:]
    data: dict[str, Any] = {
        "symbol": sym, "items": items, "count": len(items),
        "source_format": "westock_markdown_parsed",
    }
    if not items:
        data["note"] = "westock 未返回资金流数据行"
    return {"source": "westock", "kind": "daily_flow", "ok": True, "data": data, "error": None}


def _westock_margin(sym: str, limit: int) -> dict:
    """westock `fund margin` 兜底 → 与东财两融同一 DTO。"""
    from sources import westock

    res = westock.call(["fund", "margin", sym])
    if not res.get("ok"):
        return _fail("margin", str(res.get("error")), source="westock")
    rows, notes = _md_rows(res["data"].get("output", ""))
    mapping = (
        ("close_price", "closePrice"),
        ("change_pct", "changePct"),
        ("financing_balance", "FinanceValue"),
        ("securities_lending_balance", "SecurityValue"),
        ("financing_buy_amount", "FinanceBuyValue"),
        ("financing_repay_amount", "FinanceRefundValue"),
        ("margin_balance", "TradingValue"),
        ("margin_balance_change", "TradingValueDif"),
        ("financing_balance_dod_pct", "FinanceValueDOD"),
        ("securities_lending_dod_pct", "SecurityValueDOD"),
    )
    items: list[dict] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        item: dict[str, Any] = {
            "code": sym[2:],
            "name": str(row.get("name") or ""),
            "trade_date": _ymd(row.get("date")) or "",
        }
        for key, col in mapping:
            val = _f(row.get(col))
            if val is not None:
                item[key] = val
        items.append(item)
    items = items[:limit]
    data: dict[str, Any] = {
        "symbol": sym, "items": items, "count": len(items),
        "source_format": "westock_markdown_parsed",
    }
    if notes:
        data["note"] = notes[0]
    return {"source": "westock", "kind": "margin", "ok": True, "data": data, "error": None}


def _westock_dividend(sym: str, limit: int) -> dict:
    """westock `dividend` 兜底（个股）→ 与东财分红同一 DTO。"""
    from sources import westock

    res = westock.call(["dividend", sym])
    if not res.get("ok"):
        return _fail("dividend", str(res.get("error")), source="westock")
    rows, _notes = _md_rows(res["data"].get("output", ""))
    items: list[dict] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        plan = str(row.get("dividendPlan") or "").strip()
        if not plan:
            continue
        cash: Optional[float] = None
        m = re.search(r"10\s*派\s*([0-9.]+)\s*元", plan)
        if m:
            cash = round(float(m.group(1)) / 10, 6)
        else:
            raw_cash = _f(row.get("cashDiviRMB"))
            if raw_cash is not None:
                cash = round(raw_cash / 10, 6)
        items.append({
            "report_date": _ymd(row.get("reportEndDate")),
            "notice_date": None,
            "plan": plan,
            "ex_dividend_date": _ymd(row.get("exDiviDate")),
            "record_date": _ymd(row.get("rightRegDate")),
            "pay_date": None,
            "cash_per_share": cash,
            "progress": str(row.get("procedure") or "") or None,
        })
    items = items[:limit]
    data: dict[str, Any] = {
        "symbol": sym, "code": sym[2:], "instrument": "stock",
        "items": items, "count": len(items),
        "source_format": "westock_markdown_parsed",
        "note": "westock 兜底口径：每股派息优先按方案原文「10派X元」换算",
    }
    return {"source": "westock", "kind": "dividend", "ok": True, "data": data, "error": None}


# ── 区块取数（东财优先 → westock 兜底） ────────────────────────────────────

def _fetch_section(section: str, sym: str, limit: int) -> dict:
    from sources import eastmoney, tencent

    if section == "order_book":
        return tencent.order_book(sym)
    if section == "ticks":
        return tencent.ticks(sym, limit=limit)
    if section == "minute_flow":
        return eastmoney.minute_flow(sym, limit=limit)
    if section == "daily_flow":
        res = eastmoney.daily_flow(sym, limit=limit)
        if res.get("ok"):
            return res
        fb = _westock_daily_flow(sym, limit)
        if fb.get("ok"):
            fb["data"]["fallback_from"] = "eastmoney"
            fb["data"]["fallback_error"] = res.get("error")
            return fb
        return _fail("daily_flow", f"东财: {res.get('error')}；westock: {fb.get('error')}")
    if section == "margin":
        res = eastmoney.margin(sym, limit=limit)
        if res.get("ok"):
            return res
        fb = _westock_margin(sym, limit)
        if fb.get("ok"):
            fb["data"]["fallback_from"] = "eastmoney"
            fb["data"]["fallback_error"] = res.get("error")
            return fb
        return _fail("margin", f"东财: {res.get('error')}；westock: {fb.get('error')}")
    if section == "dividend":
        res = eastmoney.dividend(sym, limit=limit)
        if res.get("ok"):
            return res
        fb = _westock_dividend(sym, limit)
        if fb.get("ok"):
            fb["data"]["fallback_from"] = "eastmoney"
            fb["data"]["fallback_error"] = res.get("error")
            return fb
        return _fail("dividend", f"东财: {res.get('error')}；westock: {fb.get('error')}")
    return _fail(section, f"未知区块：{section}", source="invest-cli")


def _cached_section(section: str, sym: str, limit: int) -> tuple[dict, bool]:
    """短 TTL 缓存取单区块；只缓存成功结果（失败下次立即重试）。"""
    try:
        from _common import cache_get, cache_set
    except Exception:  # 缓存不可用不该影响取数
        cache_get = cache_set = None  # type: ignore[assignment]
    ttl = _SECTION_TTL.get(section, 0.0)
    key = f"{sym}|{limit}"
    if cache_get and ttl > 0:
        hit = cache_get(f"intraday_{section}", key, ttl)
        if isinstance(hit, dict) and hit.get("ok"):
            return hit, True
    res = _fetch_section(section, sym, limit)
    if cache_set and ttl > 0 and res.get("ok"):
        try:
            cache_set(f"intraday_{section}", key, res)
        except Exception:
            pass
    return res, False


def _block_time(section: str, block: dict) -> Optional[str]:
    """从区块数据里提取数据时间（供 meta.data_as_of）。"""
    if not isinstance(block, dict):
        return None
    if section == "order_book":
        return block.get("time") or None
    if section == "ticks":
        items = block.get("items") or []
        return items[-1].get("time") if items else None
    if section == "minute_flow":
        points = block.get("points") or []
        return points[-1].get("time") if points else None
    if section in ("daily_flow",):
        items = block.get("items") or []
        dates = [it.get("date") for it in items if it.get("date")]
        return max(dates) if dates else None
    if section == "margin":
        items = block.get("items") or []
        return items[0].get("trade_date") if items else None
    if section == "dividend":
        items = block.get("items") or []
        dates = [
            it.get("notice_date") or it.get("ex_dividend_date") or it.get("report_date")
            for it in items
        ]
        dates = [d for d in dates if d]
        return max(dates) if dates else None
    return None


# ── 组装与输出 ────────────────────────────────────────────────────────────

def _now_iso() -> str:
    from datetime import datetime, timedelta, timezone

    return datetime.now(timezone(timedelta(hours=8))).isoformat(timespec="seconds")


def _local_failure(msg: str, sym: str, started: float) -> dict:
    return {
        "ok": False,
        "source": "invest-cli",
        "as_of": _now_iso(),
        "volume_unit": "股",
        "data": {},
        "error": msg,
        "meta": {
            "code": sym,
            "sections": {},
            "data_as_of": {},
            "elapsed_ms": int((time.perf_counter() - started) * 1000),
        },
    }


def run(code: str, sections: str = "", limit: int = 0, as_json: bool = False) -> int:
    started = time.perf_counter()
    sym, err = _resolve_symbol(code)
    if err:
        return _emit(_local_failure(err, sym, started), as_json)
    picked, err = parse_sections(sections)
    if err:
        return _emit(_local_failure(err, sym, started), as_json)
    if limit:
        if limit < 1:
            return _emit(_local_failure("--limit 必须为正整数", sym, started), as_json)
        if limit > 1000:
            return _emit(_local_failure("--limit 上限 1000", sym, started), as_json)

    limits: dict[str, int] = {}
    for sec in picked:
        base = limit or _SECTION_DEFAULT_LIMIT.get(sec, 0)
        cap = _SECTION_MAX_LIMIT.get(sec, 0)
        limits[sec] = min(base, cap) if cap else base

    results: dict[str, tuple[dict, bool]] = {}
    if len(picked) == 1:
        results[picked[0]] = _cached_section(picked[0], sym, limits[picked[0]])
    else:
        from concurrent.futures import ThreadPoolExecutor

        with ThreadPoolExecutor(max_workers=min(3, len(picked))) as pool:
            futures = {pool.submit(_cached_section, sec, sym, limits[sec]): sec for sec in picked}
            for fut, sec in futures.items():
                try:
                    results[sec] = fut.result()
                except Exception as e:  # 单块异常不能带走整条命令
                    results[sec] = (_fail(sec, f"执行异常: {e}", source="invest-cli"), False)

    data: dict[str, Any] = {}
    meta_sections: dict[str, Any] = {}
    data_as_of: dict[str, str] = {}
    sources: list[str] = []
    errors: list[str] = []
    ok_count = 0
    for sec in picked:
        res, cached = results.get(sec, (_fail(sec, "未执行", source="invest-cli"), False))
        ok = bool(res.get("ok"))
        src = str(res.get("source") or "")
        for part in src.split("+"):
            if part and part not in sources:
                sources.append(part)
        block = res.get("data") if ok else None
        if isinstance(block, dict):
            block = dict(block)
            block.setdefault("source", src)
            data[sec] = block
            ts = _block_time(sec, block)
            if ts:
                data_as_of[sec] = str(ts)
        elif ok:
            data[sec] = block
        meta_sections[sec] = {
            "ok": ok,
            "source": src,
            "cached": cached,
            "error": None if ok else res.get("error"),
        }
        if ok:
            ok_count += 1
        else:
            errors.append(f"{sec}: {res.get('error')}")

    overall_ok = ok_count == len(picked)
    payload = {
        "ok": overall_ok,
        "source": "+".join(sources) if sources else "invest-cli",
        "as_of": _now_iso(),
        "volume_unit": "股",
        "data": data,
        "error": None if overall_ok else "；".join(errors),
        "meta": {
            "code": sym,
            "sections": meta_sections,
            "data_as_of": data_as_of,
            "elapsed_ms": int((time.perf_counter() - started) * 1000),
        },
    }
    return _emit(payload, as_json)


def _emit(payload: dict, as_json: bool) -> int:
    if as_json:
        print(json.dumps(payload, ensure_ascii=False, indent=2, default=str))
    else:
        print(_format_terminal(payload))
        if not payload.get("ok"):
            print(f"错误: {payload.get('error')}", file=sys.stderr)
    return 0 if payload.get("ok") else 1


# ── 终端渲染（markdown 表格只在这里出现；JSON 永远是 DTO） ──────────────────

def _wan(v: Any) -> str:
    val = _f(v)
    if val is None:
        return "-"
    if abs(val) >= 1e8:
        return f"{val / 1e8:.2f}亿"
    if abs(val) >= 1e4:
        return f"{val / 1e4:.0f}万"
    return f"{val:.0f}"


def _fmt_order_book(block: dict) -> list[str]:
    lines = [f"  [五档盘口 · {block.get('source', '')} · {block.get('time', '')}]"]
    lines.append(f"  {'档位':<6}{'卖价':>10}{'卖量(股)':>14}{'买价':>10}{'买量(股)':>14}")
    asks = block.get("asks") or []
    bids = block.get("bids") or []
    for i in range(4, -1, -1):
        ask = asks[i] if i < len(asks) else {}
        bid = bids[i] if i < len(bids) else {}
        lines.append(
            f"  {'卖' + str(ask.get('level', i + 1)):<6}{str(ask.get('price', '-')):>10}"
            f"{str(ask.get('volume', '-')):>14}{str(bid.get('price', '-')):>10}"
            f"{str(bid.get('volume', '-')):>14}"
        )
    return lines


def _fmt_ticks(block: dict) -> list[str]:
    items = block.get("items") or []
    lines = [f"  [逐笔成交 · {block.get('source', '')} · 最新 {len(items)} 笔]"]
    if not items:
        lines.append(f"  （空）{block.get('note', '')}")
        return lines
    lines.append(f"  {'时间':<10}{'价格':>8}{'手数':>8}{'方向':>5}{'成交额':>12}")
    for it in items[-30:]:
        vol = _f(it.get("volume"))
        lots = int(round(vol / 100)) if vol is not None else None
        lines.append(
            f"  {str(it.get('time', '')):<10}{str(it.get('price', '-')):>8}"
            f"{str(lots if lots is not None else '-'):>8}{str(it.get('side', '-')):>5}"
            f"{_wan(it.get('amount')):>12}"
        )
    if len(items) > 30:
        lines.append(f"  …（共 {len(items)} 笔，仅显示最新 30 笔；--json 看全量）")
    return lines


def _fmt_minute_flow(block: dict) -> list[str]:
    points = block.get("points") or []
    lines = [f"  [分钟资金流 · {block.get('source', '')} · {len(points)} 点]"]
    if not points:
        lines.append(f"  （空）{block.get('note', '')}")
        return lines
    lines.append(f"  {'时间':<18}{'主力净流入':>12}{'超大单':>12}{'大单':>12}{'中单':>12}{'小单':>12}")
    for pt in points[-15:]:
        lines.append(
            f"  {str(pt.get('time', '')):<18}{_wan(pt.get('main_net_inflow')):>12}"
            f"{_wan(pt.get('super_net_inflow')):>12}{_wan(pt.get('large_net_inflow')):>12}"
            f"{_wan(pt.get('medium_net_inflow')):>12}{_wan(pt.get('small_net_inflow')):>12}"
        )
    if len(points) > 15:
        lines.append(f"  …（共 {len(points)} 点，仅显示最新 15 点；--json 看全量）")
    return lines


def _fmt_daily_flow(block: dict) -> list[str]:
    items = block.get("items") or []
    lines = [f"  [日度资金流 · {block.get('source', '')} · {len(items)} 条]"]
    if not items:
        lines.append(f"  （空）{block.get('note', '')}")
        return lines
    lines.append(f"  {'日期':<12}{'主力净流入':>12}{'主力占比':>10}{'超大单':>12}{'大单':>12}{'中单':>12}{'小单':>12}")
    for it in items[-10:]:
        ratio = it.get("main_net_ratio")
        lines.append(
            f"  {str(it.get('date', '')):<12}{_wan(it.get('main_net_inflow')):>12}"
            f"{(f'{ratio:.2f}%' if ratio is not None else '-'):>10}"
            f"{_wan(it.get('super_net_inflow')):>12}{_wan(it.get('large_net_inflow')):>12}"
            f"{_wan(it.get('medium_net_inflow')):>12}{_wan(it.get('small_net_inflow')):>12}"
        )
    if block.get("fallback_from"):
        lines.append(f"  注: {block['fallback_from']} 不可用，已回退 {block.get('source')}（{str(block.get('fallback_error') or '')[:60]}）")
    return lines


def _fmt_margin(block: dict) -> list[str]:
    items = block.get("items") or []
    lines = [f"  [融资融券 · {block.get('source', '')} · {len(items)} 条]"]
    if not items:
        lines.append(f"  （空）{block.get('note', '')}")
        return lines
    lines.append(f"  {'日期':<12}{'融资余额':>14}{'融券余额':>14}{'两融余额':>14}{'收盘':>8}{'涨跌%':>9}")
    for it in items[:10]:
        lines.append(
            f"  {str(it.get('trade_date', '')):<12}{_wan(it.get('financing_balance')):>14}"
            f"{_wan(it.get('securities_lending_balance')):>14}{_wan(it.get('margin_balance')):>14}"
            f"{str(it.get('close_price', '-')):>8}{str(it.get('change_pct', '-')):>9}"
        )
    if block.get("fallback_from"):
        lines.append(f"  注: {block['fallback_from']} 不可用，已回退 {block.get('source')}")
    return lines


def _fmt_dividend(block: dict) -> list[str]:
    items = block.get("items") or []
    lines = [f"  [现金分红 · {block.get('source', '')} · {block.get('instrument', '')} · {len(items)} 条]"]
    if not items:
        lines.append(f"  （空）{block.get('note', '')}")
        return lines
    lines.append(f"  {'公告日':<12}{'方案':<36}{'除权除息日':<12}{'每股(元)':>10}")
    for it in items[:10]:
        lines.append(
            f"  {str(it.get('notice_date') or it.get('report_date') or '-'):<12}"
            f"{str(it.get('plan', ''))[:34]:<36}{str(it.get('ex_dividend_date') or '-'):<12}"
            f"{str(it.get('cash_per_share') if it.get('cash_per_share') is not None else '-'):>10}"
        )
    if block.get("fallback_from"):
        lines.append(f"  注: {block['fallback_from']} 不可用，已回退 {block.get('source')}")
    return lines


_FORMATTERS = {
    "order_book": _fmt_order_book,
    "ticks": _fmt_ticks,
    "minute_flow": _fmt_minute_flow,
    "daily_flow": _fmt_daily_flow,
    "margin": _fmt_margin,
    "dividend": _fmt_dividend,
}


def _format_terminal(payload: dict) -> str:
    meta = payload.get("meta") or {}
    lines = ["", "=" * 78,
             f"  盘中微观结构 {meta.get('code', '')}（来源：{payload.get('source', '')}，抓取 {payload.get('as_of', '')}）",
             "=" * 78]
    data = payload.get("data") or {}
    for sec in ALL_SECTIONS:
        if sec in data and isinstance(data[sec], dict):
            lines.append("")
            lines.extend(_FORMATTERS[sec](data[sec]))
    sections_meta = meta.get("sections") or {}
    failed = [f"{sec}（{info.get('error')}）" for sec, info in sections_meta.items() if not info.get("ok")]
    if failed:
        lines.append("")
        lines.append("  失败区块: " + "；".join(failed))
    if not data and not failed:
        lines.append("")
        lines.append(f"  {payload.get('error') or '无数据'}")
    return "\n".join(lines)
