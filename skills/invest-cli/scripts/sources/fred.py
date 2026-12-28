"""FRED 宏观时序适配器（invest-cli 数据源）。

定位：宏观流动性专项——净流动性 = 美联储总资产 − TGA − ON RRP（invest-macro 核心公式）。

取数双通道（2026-09-18 实测）：
  - 有 FRED_API_KEY：走官方 API（api.stlouisfed.org），key 走环境变量或用户级凭据文件；
  - 无 key：回退 fredgraph.csv 免 key 通道（同源同口径，仅缺 API 元数据能力）。
  免 key 通道偶发超时，已内置重试；长期使用仍建议注册免费 key。

序列口径（2026-12-27 实测，按 invest-macro 维度分组，见 GROUPS）：
  - liquidity    流动性：WALCL 总资产（百万→十亿）、WDTGAL TGA（百万→十亿）、
                 RRPONTSYD ON RRP（十亿）、SOFR（%）、WRESBAL 准备金余额（百万→十亿）
  - yield_curve  收益率曲线：DGS10、DGS2、T10Y2Y（%）
  - credit       信用利差：BAMLH0A0HYM2 美国高收益债利差（%）
  - money        货币供应：M2SL（十亿）
  - inflation    通胀：CPIAUCSL（指数）
  - employment   就业：UNRATE（%）、ICSA 初请失业金人数（人）
  - dollar       美元指数：DTWEXBGS（指数）

净流动性公式只用 liquidity 组的前三条（WALCL − WDTGAL − RRPONTSYD），
其余序列只进 series_detail 与 groups，不参与公式。

YAML 声明在 data-sources.yaml（coverage: [macro]），正常路径走
`intent macro`（fred 先行，argo 按维度引擎检索兜底）。
"""
from __future__ import annotations

import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

from ._http import guarded_open

SOURCE_LABEL = "FRED 宏观序列"
API_BASE = "https://api.stlouisfed.org/fred/series/observations"
GRAPH_CSV_BASE = "https://fred.stlouisfed.org/graph/fredgraph.csv"
ENV_KEY = "FRED_API_KEY"
DEFAULT_TIMEOUT = 20
CSV_RETRIES = 3
MAX_OBS = 6  # 周度/日度序列取最近 6 个观测，够趋势判断
_SERIES_CACHE_NS = "macro_series"
_MONTHLY_SERIES = frozenset({"M2SL", "CPIAUCSL", "UNRATE"})

# 分组 → 中文名（invest-macro 维度；groups 字段按此顺序输出）
GROUPS: dict[str, str] = {
    "liquidity": "流动性",
    "yield_curve": "收益率曲线",
    "credit": "信用利差",
    "money": "货币供应",
    "inflation": "通胀",
    "employment": "就业",
    "dollar": "美元指数",
}

# 序列 → (说明, 单位乘数, 单位, 分组)
SERIES: dict[str, dict[str, Any]] = {
    "WALCL": {"label": "美联储总资产", "mult": 1 / 1000.0, "unit": "十亿美元", "group": "liquidity"},
    "WDTGAL": {"label": "TGA 财政部现金余额", "mult": 1 / 1000.0, "unit": "十亿美元", "group": "liquidity"},
    "RRPONTSYD": {"label": "ON RRP 隔夜逆回购", "mult": 1.0, "unit": "十亿美元", "group": "liquidity"},
    "SOFR": {"label": "SOFR 担保隔夜融资利率", "mult": 1.0, "unit": "%", "group": "liquidity"},
    "WRESBAL": {"label": "银行准备金余额", "mult": 1 / 1000.0, "unit": "十亿美元", "group": "liquidity"},
    "DGS10": {"label": "10 年期美债收益率", "mult": 1.0, "unit": "%", "group": "yield_curve"},
    "DGS2": {"label": "2 年期美债收益率", "mult": 1.0, "unit": "%", "group": "yield_curve"},
    "T10Y2Y": {"label": "10 年减 2 年利差", "mult": 1.0, "unit": "%", "group": "yield_curve"},
    "BAMLH0A0HYM2": {"label": "美国高收益债利差", "mult": 1.0, "unit": "%", "group": "credit"},
    "M2SL": {"label": "M2 货币供应", "mult": 1.0, "unit": "十亿美元", "group": "money"},
    "CPIAUCSL": {"label": "CPI 指数", "mult": 1.0, "unit": "指数", "group": "inflation"},
    "UNRATE": {"label": "失业率", "mult": 1.0, "unit": "%", "group": "employment"},
    "ICSA": {"label": "初请失业金人数", "mult": 1.0, "unit": "人", "group": "employment"},
    "DTWEXBGS": {"label": "美元指数（广义）", "mult": 1.0, "unit": "指数", "group": "dollar"},
}


def credential_files() -> list[Path]:
    cands = [
        Path.home() / ".config" / "invest-cli" / "fred.env",
        Path.home() / "Library" / "Application Support" / "invest-cli" / "fred.env",
    ]
    return [p for p in cands if p.is_file()]


def _file_has_key(path: Path) -> bool:
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.startswith(f"{ENV_KEY}=") and line.split("=", 1)[1].strip():
                return True
    except OSError:
        return False
    return False


def load_api_key() -> Optional[str]:
    from .env import read_credential_file, read_env

    val = read_env(ENV_KEY)
    if val:
        return val
    # 与 eastmoney 共用同一解析（剥引号），见 env.read_credential_file 注释
    return read_credential_file(ENV_KEY, credential_files()) or None


def detect() -> tuple[bool, str]:
    if load_api_key():
        return True, f"{ENV_KEY} 已配置（官方 API）"
    return True, "未配置 key，走 fredgraph.csv 免 key 回退（建议免费注册以用官方 API）"


def _fetch_series(series_id: str, api_key: str) -> tuple[Optional[list[dict[str, Any]]], Optional[str]]:
    qs = urllib.parse.urlencode(
        {"series_id": series_id, "api_key": api_key, "file_type": "json", "sort_order": "desc", "limit": MAX_OBS}
    )
    url = f"{API_BASE}?{qs}"
    try:
        with guarded_open(url, DEFAULT_TIMEOUT, allowed_host="api.stlouisfed.org") as resp:
            body = resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as e:
        return None, f"FRED HTTP {e.code}: {e.reason}"
    except (urllib.error.URLError, OSError) as e:
        return None, f"FRED 请求失败: {e}"
    import json

    try:
        payload = json.loads(body)
    except json.JSONDecodeError:
        return None, "FRED 返回非 JSON"
    obs = (payload or {}).get("observations") or []
    rows = []
    for o in obs:
        val = (o or {}).get("value")
        try:
            num = float(val)
        except (TypeError, ValueError):
            continue
        rows.append({"date": (o or {}).get("date", ""), "value": num})
    if not rows:
        return None, f"FRED {series_id} 无有效观测"
    return rows, None


def _parse_csv_rows(body: str) -> list[dict[str, Any]]:
    lines = [ln for ln in body.strip().splitlines() if ln.strip()]
    if len(lines) < 2:
        return []
    rows: list[dict[str, Any]] = []
    for ln in lines[1:]:
        parts = ln.split(",")
        if len(parts) < 2:
            continue
        try:
            num = float(parts[1])
        except (TypeError, ValueError):
            continue  # "." 或空值
        rows.append({"date": parts[0].strip(), "value": num})
    if not rows:
        return []
    rows = rows[-MAX_OBS:]
    rows.reverse()
    return rows


def _fetch_csv_body(url: str, retries: int) -> tuple[str, Optional[str]]:
    last_err = ""
    for attempt in range(max(1, retries)):
        try:
            with guarded_open(url, DEFAULT_TIMEOUT, allowed_host="fred.stlouisfed.org") as resp:
                return resp.read().decode("utf-8", errors="replace"), None
        except urllib.error.HTTPError as e:
            return "", f"FRED CSV HTTP {e.code}: {e.reason}"
        except (urllib.error.URLError, OSError) as e:
            last_err = str(e)
            if attempt + 1 < max(1, retries):
                time.sleep(1.0 * (attempt + 1))
    return "", f"FRED CSV 请求失败: {last_err or '超时'}"


def _fetch_series_keyless(
    series_id: str, retries: int = CSV_RETRIES
) -> tuple[Optional[list[dict[str, Any]]], Optional[str]]:
    """免 key 通道：fredgraph.csv（与 API 同源同口径）。

    使用官方 cosd 起始日期参数截断响应（实测 DGS10 从 270KB 降至 <1KB）；
    若窗口内有效观测不足 MAX_OBS，再回退全量 URL 一次。CSV 缺失值 "." 跳过。
    """
    lookback_days = 450 if series_id in _MONTHLY_SERIES else 90
    cosd = (datetime.now(timezone.utc) - timedelta(days=lookback_days)).strftime("%Y-%m-%d")
    window_url = f"{GRAPH_CSV_BASE}?id={series_id}&cosd={cosd}"
    body, err = _fetch_csv_body(window_url, retries)
    if err:
        return None, err
    if len([ln for ln in body.strip().splitlines() if ln.strip()]) < 2:
        return None, f"FRED {series_id} CSV 无数据"
    rows = _parse_csv_rows(body)
    if len(rows) < MAX_OBS and "cosd=" in window_url:
        full_body, full_err = _fetch_csv_body(f"{GRAPH_CSV_BASE}?id={series_id}", retries)
        if not full_err and full_body:
            full_rows = _parse_csv_rows(full_body)
            if len(full_rows) > len(rows):
                rows = full_rows
    if not rows:
        return None, f"FRED {series_id} CSV 无有效观测"
    return rows, None


def _net_liquidity(walcl: float, tga: float, onrrp: float) -> float:
    """净流动性 = 美联储总资产 − TGA − ON RRP（invest-macro 核心公式，十亿美元）。"""
    return walcl - tga - onrrp


def _collect_series(api_key: Optional[str], use_cache: bool = True) -> tuple[dict[str, Any], list[str]]:
    """并发取全部序列，返回 (series, errors)。

    use_cache=True 时按单条序列缓存到 macro_series：任一序列瞬时失败只重取失败项，
    不会让另外 13 条好数据一起作废；use_cache=False 时完全不碰缓存。
    """
    transport = "api" if api_key else "csv"

    def one(sid: str) -> tuple[str, Optional[list[dict[str, Any]]], Optional[str]]:
        if use_cache:
            try:
                from _common import CACHE_TTL_MACRO, cache_get

                hit = cache_get(_SERIES_CACHE_NS, f"{transport}|{sid}", CACHE_TTL_MACRO)
                if isinstance(hit, list) and hit:
                    return sid, hit, None
            except Exception:
                pass
        rows, err = (_fetch_series(sid, api_key) if api_key else _fetch_series_keyless(sid))
        if use_cache and rows and not err:
            try:
                from _common import cache_set

                cache_set(_SERIES_CACHE_NS, f"{transport}|{sid}", rows)
            except Exception:
                pass
        return sid, rows, err

    series: dict[str, Any] = {}
    errors: list[str] = []
    with ThreadPoolExecutor(max_workers=len(SERIES)) as pool:
        for sid, rows, err in pool.map(one, list(SERIES)):
            if err:
                errors.append(f"{sid}: {err}")
                continue
            meta = SERIES[sid]
            series[sid] = {
                "label": meta["label"],
                "unit": meta["unit"],
                "group": meta["group"],
                "obs": [{"date": r["date"], "value": round(r["value"] * meta["mult"], 2)} for r in rows],
            }
    return series, errors


def liquidity(use_cache: bool = True) -> dict[str, Any]:
    """净流动性 + 分组宏观序列。返回 envelope（route 风格 {source,kind,ok,data,error}）。

    有 key 走官方 API；无 key 走 fredgraph.csv 免 key 回退。两者取数结果同源同口径。
    结果按 CACHE_TTL_MACRO 落盘缓存：FRED 序列是周度/日度口径，30 分钟内不可能变。

    use_cache=False 供测试/强制刷新用：**完全不碰缓存**（不读也不写）——
    只绕过读而仍然写，会让测试的 mock 数据落进生产缓存（实测污染过
    ~/Library/Caches/invest-cli/macro，之后的真实查询会拿到 mock 值）。
    """
    api_key = load_api_key()
    transport = "api" if api_key else "csv"
    cache_key = f"liquidity|{transport}"
    if use_cache:
        try:
            from _common import CACHE_TTL_MACRO, cache_get

            hit = cache_get("macro", cache_key, CACHE_TTL_MACRO)
        except Exception:
            hit = None
        if isinstance(hit, dict) and hit.get("ok"):
            return {**hit, "cached": True}

    series, errors = _collect_series(api_key, use_cache=use_cache)
    if not series:
        return {"source": "fred", "kind": "macro", "ok": False, "data": None,
                "error": "; ".join(errors) or "FRED 无任何序列"}

    def latest(sid: str) -> tuple[Optional[float], str]:
        obs = (series.get(sid) or {}).get("obs") or []
        if not obs:
            return None, ""
        return obs[0]["value"], obs[0]["date"]

    walcl, d1 = latest("WALCL")
    tga, d2 = latest("WDTGAL")
    onrrp, d3 = latest("RRPONTSYD")
    net = None
    if walcl is not None and tga is not None and onrrp is not None:
        net = round(_net_liquidity(walcl, tga, onrrp), 2)
    # 按分组给最新值与日期；某条序列失败时 value 为 None，不阻断其他组
    groups: dict[str, Any] = {}
    for gid, glabel in GROUPS.items():
        members: dict[str, Any] = {}
        for sid, meta in SERIES.items():
            if meta["group"] != gid:
                continue
            val, asof = latest(sid)
            members[sid] = {"label": meta["label"], "value": val, "asof": asof, "unit": meta["unit"]}
        if members:
            groups[gid] = {"label": glabel, "series": members}
    data = {
        "formula": "净流动性 = 美联储总资产 − TGA − ON RRP",
        "unit": "十亿美元（USD bn）",
        "transport": transport,
        "net_liquidity": net,
        "net_asof": (d1 or d2 or d3 or ""),
        "components": {
            "walcl": {"value": walcl, "asof": d1, "label": "美联储总资产"},
            "tga": {"value": tga, "asof": d2, "label": "TGA"},
            "on_rrp": {"value": onrrp, "asof": d3, "label": "ON RRP"},
        },
        "groups": groups,
        "series_detail": series,
        "series_errors": errors,
    }
    res = {"source": "fred", "kind": "macro", "ok": True, "data": data, "error": None}
    # 只在**完整**结果上写缓存：任一序列失败时，缓存会把「缺一条」的
    # 半成品固定 30 分钟（净流动性可能因此算不出或口径不全）。
    if use_cache and not errors:
        try:
            from _common import cache_set

            cache_set("macro", cache_key, res)
        except Exception:
            pass
    return res


if __name__ == "__main__":  # 快速自检：在 scripts/ 目录下 python3 -m sources.fred
    import json

    print(json.dumps(liquidity(), ensure_ascii=False, indent=2, default=str)[:2000])
