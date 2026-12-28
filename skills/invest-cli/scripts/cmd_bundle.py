"""bundle 子命令：单次进程并发聚合多源数据（消除多轮串行查数与重复冷启动）。

定位：企业深度 / 行业研究 / 个股深度 / 基金深度 / 宏观全景原本需要 Agent 串行发起
2-4 次工具调用（每次各自起进程 + 各自等网络）。本命令在单个进程内用线程池并发执行，
每个槽位独立上报 `{ok, source, data, error, elapsed_ms}`，不跨源合并字段、不静默吞错。

用法:
    invest-cli bundle enterprise <代码> [--json]
    invest-cli bundle industry <代码> [--json]
    invest-cli bundle stock-deep <代码> [--json]
    invest-cli bundle fund-deep <代码> [--json]
    invest-cli bundle macro [查询词] [--json]
"""
from __future__ import annotations

import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, Callable

SCENES = ("enterprise", "industry", "stock-deep", "fund-deep", "macro")


def _run_slot(name: str, fn: Callable[[], dict[str, Any]]) -> tuple[str, dict[str, Any]]:
    t0 = time.perf_counter()
    try:
        res = fn()
        if not isinstance(res, dict):
            res = {"ok": False, "source": name, "data": None, "error": "非信封响应"}
    except Exception as exc:
        res = {"ok": False, "source": name, "data": None, "error": str(exc)}
    return name, {
        "ok": bool(res.get("ok")),
        "source": res.get("source"),
        "cached": bool(res.get("cached")),
        "data": res.get("data") if res.get("ok") else None,
        "error": None if res.get("ok") else res.get("error"),
        "elapsed_ms": int((time.perf_counter() - t0) * 1000),
    }


def _fetch_stock(code: str) -> dict[str, Any]:
    from cmd_stock import _looks_like_hk
    from sources.route import fetch

    market = "hk" if _looks_like_hk(code) else "a"
    return fetch("stock", code, market=market)


def _fetch_cn(action: str, code: str, limit: int = 5) -> dict[str, Any]:
    from cmd_cn import fetch_action

    return fetch_action(action, code, limit=limit)


def _fetch_us(code: str) -> dict[str, Any]:
    from sources.route import fetch

    return fetch("us", code)


def _fetch_fmp(code: str) -> dict[str, Any]:
    from sources import fmp as fmp_src

    return fmp_src.deep_snapshot(code)


def _fetch_fund(code: str) -> dict[str, Any]:
    from sources.route import fetch

    return fetch("fund", code)


def _fetch_fund_class(code: str) -> dict[str, Any]:
    from fund_classifier import classify

    return classify(code)


def _fetch_macro(query: str) -> dict[str, Any]:
    from cmd_intent import _macro_pipeline

    return _macro_pipeline(query)


def _fetch_macro_quotes() -> dict[str, Any]:
    from sources import tencent as tc_src

    rows, errs = tc_src.quote_batch(["sh000001", "sz399001", "sz399006"])
    if rows:
        return {"ok": True, "source": "tencent", "data": rows, "error": None}
    return {"ok": False, "source": "tencent", "data": None, "error": "; ".join(errs) or "行情为空"}


def _build_tasks(scene: str, target: str) -> tuple[str, dict[str, Callable[[], dict[str, Any]]]]:
    """返回 (主槽位名, {槽位名: 调用函数})。"""
    from _common import looks_like_us_ticker

    if scene == "enterprise":
        return "snapshot", {
            "snapshot": lambda: _fetch_stock(target),
            "holders": lambda: _fetch_cn("holders", target, limit=5),
            "notice": lambda: _fetch_cn("notice", target, limit=5),
        }
    if scene == "industry":
        return "snapshot", {
            "snapshot": lambda: _fetch_stock(target),
            "report": lambda: _fetch_cn("report", target, limit=5),
        }
    if scene == "stock-deep":
        if looks_like_us_ticker(target):
            return "snapshot", {
                "snapshot": lambda: _fetch_us(target),
                "fmp": lambda: _fetch_fmp(target),
            }
        return "snapshot", {
            "snapshot": lambda: _fetch_stock(target),
            "consensus": lambda: _fetch_cn("consensus", target, limit=5),
            "notice": lambda: _fetch_cn("notice", target, limit=5),
        }
    if scene == "fund-deep":
        return "snapshot", {
            "snapshot": lambda: _fetch_fund(target),
            "classification": lambda: _fetch_fund_class(target),
        }
    if scene == "macro":
        return "macro", {
            "macro": lambda: _fetch_macro(target),
            "indices": _fetch_macro_quotes,
        }
    raise ValueError(f"不支持的 bundle 场景：{scene}（可选：{', '.join(SCENES)}）")


def execute(scene: str, target: str = "") -> dict[str, Any]:
    """并发执行场景内全部槽位，返回统一聚合信封。"""
    scene = (scene or "").strip().lower()
    target = (target or "").strip()
    if scene not in SCENES:
        return {
            "ok": False,
            "source": "bundle",
            "scene": scene,
            "target": target,
            "parts": {},
            "error": f"不支持的 bundle 场景：{scene}（可选：{', '.join(SCENES)}）",
        }
    if scene != "macro" and not target:
        return {
            "ok": False,
            "source": "bundle",
            "scene": scene,
            "target": target,
            "parts": {},
            "error": f"bundle {scene} 需要提供标的代码或名称",
        }

    t0 = time.perf_counter()
    primary, tasks = _build_tasks(scene, target)
    parts: dict[str, dict[str, Any]] = {}
    with ThreadPoolExecutor(max_workers=len(tasks)) as pool:
        futs = {pool.submit(_run_slot, name, fn): name for name, fn in tasks.items()}
        for fut in as_completed(futs):
            name, slot_res = fut.result()
            parts[name] = slot_res

    ordered = {k: parts[k] for k in tasks}
    ok_primary = ordered[primary]["ok"]
    failed_slots = [k for k, v in ordered.items() if not v["ok"]]
    return {
        "ok": ok_primary,
        "source": "bundle",
        "scene": scene,
        "target": target,
        "partial": ok_primary and bool(failed_slots),
        "failed_slots": failed_slots,
        "elapsed_ms": int((time.perf_counter() - t0) * 1000),
        "parts": ordered,
        "error": None if ok_primary else ordered[primary]["error"],
    }


def run(scene: str, target: str = "", as_json: bool = False) -> int:
    res = execute(scene, target)
    if as_json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        status = "OK" if res["ok"] else "FAIL"
        print(f"bundle {res['scene']} {res['target']} [{status}] ({res.get('elapsed_ms', 0)}ms)")
        for name, part in (res.get("parts") or {}).items():
            mark = "OK" if part["ok"] else "ERR"
            src = part.get("source") or "-"
            extra = " (cached)" if part.get("cached") else ""
            err = f" -> {part['error']}" if not part["ok"] and part.get("error") else ""
            print(f"  - {name}: {mark} [{src}]{extra} {part['elapsed_ms']}ms{err}")
        if not res["ok"] and res.get("error"):
            print(f"错误: {res['error']}", file=sys.stderr)
    return 0 if res["ok"] else 1
