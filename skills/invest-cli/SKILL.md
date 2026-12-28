---
name: invest-cli
description: |
  投资分析 CLI（工种：取数员，只拉数不下判断）。dual-mode 运行：显式说「/cli、用cli分析、终端查一下」或需要真实结构化数字时走这里。
  何时不用我：只要判断框架不要数字时走 invest 系列对应子技能；只要成文报告走 invest-analyst；只要行情闲聊且已有价格时不必重拉。
  与最近邻的区别：与 mx-data 同在数据层，但 mx-data 是薄封装场景入口，我是底层多源 CLI 真入口；与 invest-* 方法论技能同题时，我只负责把数拉对并标源，判断交回子技能。
  触发：「/cli」「用cli分析」「终端查一下」「命令行看看」；命令入口：`invest-cli stock 600519`（PATH 无时兜底 `"$HOME/.local/bin/invest-cli"`）
---

# invest-cli — 投资分析 CLI

## 定位

invest 系列 skill 定义"怎么想"（分析框架），invest-cli 负责"怎么取"（数据获取）。两者不是替代关系：明确说「/cli」或要终端取数时走 invest-cli，否则走 invest 系列（路由见 `invest/SKILL.md`）。

**入口约定**：优先 `invest-cli` 命令（PATH，wrapper 在 `~/.local/bin/`）；PATH 无该命令时用 `"$HOME/.local/bin/invest-cli"` 兜底。不要绕过 wrapper 直接 `python3` 裸跑系统解释器——那样会丢掉 venv 里的 yfinance，美股路径从全量快照依次降级为腾讯行情 → Tiingo EOD → Bitget rToken。

## 路由逻辑

1. 识别标的类型（股票/基金/美股/选股）
2. 调用对应子命令，`--json` 获取结构化数据
3. 将 JSON 数据传给 invest 系列分析框架
4. 输出完整分析报告

不带 `--json` 直接跑同一条命令 = 终端模式，输出表格快照（样例见文末「终端直接运行示例」）。

## 输出契约（给 agent）

- **默认 `--json` 保持各命令原形状**（历史原因有 6+ 种：裸载荷 / `{ok,source,data,error}` / `{data}` / 源名字典）。
  要「一种形状解析」时加 **`--envelope`**（写在子命令前后都行），恒得
  `{ok, source, data, error, meta}`；失败原因取 stderr 尾部，而不是只剩退出码。
- **大结果用窄口**：`sec --brief`（去掉 5 年 series）、`us <代码> --history --brief`
  （去掉逐日 bars）、`screen --limit N`（默认 20，`--all` 全量）。
  这几个开关只影响载荷体积，不改变口径；终端表格仍按原样渲染。
- 为什么要窄口：agent 工具对单次输出有字符上限，`sec`（28.5k）与
  `us --history`（59.9k）默认会被截断——截断的 JSON 无法解析
- 交付给上层时保留来源：结论引用的每个数字应能追到本次命令的信封 `source` 与 `as_of`；命令未返回的字段由上层标「未提及」，本层不补数、不估算。

## 子命令

## 子命令速览（常驻索引）

每条命令一句话；参数与口径细则按需读 `references/commands-detail.md` 对应小节，不要整份预读。
完整参数以 `invest-cli --help` 与各子命令 `--help` 为准；命令清单真源是 `command_registry.py`（`test_command_surface.py` 钉住 parser 与 dispatch 双射）。

| 命令 | 一句话 | 何时用 |
|------|--------|--------|
| `stock` | A股/港股快照（基本面 + 行情） | 个股基本面问题 |
| `fund` | 公募基金快照（净值/费率/经理/重仓） | 单只基金体检 |
| `us` | 美股快照；`--history` 走 Tiingo EOD 历史 | 美股基本面 / 历史 |
| `quote` | 免鉴权多标的实时行情（一次请求跨市场） | 只问价格涨跌 |
| `sec` | SEC EDGAR 六动作：快照/检索/全市场扫描/内部人/事件/13F | 美股财报原文与错配扫描 |
| `fmp` | FMP 深取：三表/TTM 比率/评级/预测 | 美股加工好比率 |
| `cn` | 公告/一致预期/股东/披露日历/研报/可转债双低 | A股市场结构与转债筛选 |
| `calc` | 确定性量化计算：财务排雷/Reverse DCF/组合风险与相关性 | 排雷、估值反推、组合体检 |
| `screen` | 自然语言选股（只筛股票） | 条件选股 |
| `fund-class` | 基金三层分类事实（不做评价） | 筛选前置分类 |
| `tenure` | 经理任职期复盘（分年业绩/回撤 vs 基准） | 看经理历史 |
| `watchlist` | 本地自选股 add/remove/list | 自选管理 |
| `kline` | K线（分钟级转 westock，日线原生） | 走势序列 |
| `intraday` | 盘口/逐笔/分钟资金流（可加日度资金/两融/分红） | 盘中微观结构与资金 |
| `westock` | 腾讯微证券透传 40+ 子命令 | 长尾：筹码/龙虎榜/资金流 |
| `report` | 基金定期报告 PDF 下载 | 季报/年报原文 |
| `info` | 财经检索/资讯/舆情（argo） | 资讯背景，省结构化配额 |
| `wind` / `yingmi` / `ttskill` / `htbr` / `sfg` | 垂直源透传直调（各用官方凭据） | 垂直深取专用 |
| `capabilities` | 能力发现（官方有什么、收敛到哪） | 不确定入口时先查 |
| `intent` | 意图收敛入口：deep/screen/portfolio/plan/macro/present/mxds/sfg | 默认首选，场景路由已在代码内 |
| `bundle` | 单次并发聚合：enterprise/industry/stock-deep/fund-deep/macro | 多源组合一次拿齐 |
| `research` | 长程管线：fund-rank 主题排行 / etf-rank 指数横评 | 批量排行横评 |
| `datasources` | 数据源探测 + 默认链自报 | 排查为什么没数据 |
| `doctor` | 六面健康自检（源/账本/缓存/解释器/软链/DSH 副本） | 运行面异常时 |

## 数据源接入（统一门闩）

数据源声明真源为 `data-sources.yaml`（源清单与数量以该文件为准，不在文档里写死），可用性与覆盖范围由 `invest-cli datasources` 运行时探测——表格不在此复述（曾经列过 11 源的表，永远追不上 yaml，2026-10-25 删除）。启用条件（各源所需 env / 凭据路径）见下节「环境要求」；能力矩阵与字段口径见 `docs/data-sources.md`。取数与降级：单一场景优先最高优先级源，整单失败才降级，禁止跨源合并字段。

三条行为约定（表格时代就在、仍然成立）：

- **探测负缓存**：http 型（如 yfinance 的端点可达性）探测失败的源 120s 内不重探（`INVEST_CLI_PROBE_TTL_FAIL` 可覆盖）；adapter 型（同花顺/Wind/盈米/天天等凭据型）失败**也落盘**，但用短 TTL（默认 60s，`INVEST_CLI_PROBE_TTL_FAIL` 可覆盖；排障设 0 立即失效）——补凭据是秒级恢复，窗口必须短到下一分钟就能看到新结论。
- **argo 透传**：引擎名原样传给 argo（250+ 个，传错即报错、不静默换源）；清单见 argo `search.py --list-engines`。
- **免 Key 源开箱即用**：腾讯行情 / SEC EDGAR / FRED / yfinance / Bitget 无需任何配置。

## 环境要求

- `HITHINK_FINANCE_API_KEY` 或 `~/Library/Application Support/hithink-finance/credentials.env`：同花顺官方源（A 股/公募优先）
- `EASTMONEY_APIKEY`：东方财富 API Key（港股、自然语言选股、以及同花顺失败时的回退）
- `yfinance`：Python 包（us 全量快照推荐；缺省按链序回退 FMP → 腾讯 → Tiingo）
- `TIINGO_API_KEY` 或 `~/.config/invest-cli/tiingo.env`：Tiingo 美股 EOD（us 链兜底位 + `us --history` 专项；免费注册 https://www.tiingo.com）
- `FMP_API_KEY` 或 `~/.config/invest-cli/fmp.env`：FMP 美股深取（`invest-cli fmp`；免费注册 https://site.financialmodelingprep.com）
- `~/.htbr/credentials.json`：华泰柏瑞 ETF 事实查询（`invest-cli htbr`；Key 在 etf-skill 官网自助获取后 `config.py save-key` 保存，**不读** `HTBR_API_KEY` 环境变量；需内网/VPN 可达 htbr 服务端点）
- `SFG_MCP_TOKEN` 或 `~/.config/invest-cli/sfg.env`：见基行事基金 MCP（`invest-cli sfg`）
- Python 3.9+（兼容下限，公开仓承诺）。本机运行时统一 skill 自带 venv（版本由
  `invest-cli doctor` 自报）：
  mx-data 被任意解释器启动时会自动 exec 进 venv（`MX_DATA_NO_REEXEC=1` 可关），
  系统 3.9 已 EOL（2025-10）不再进热路径。改动仍不得引入 3.10+ 语法
  （如 `zip(strict=True)`、`match`）——venv 缺失时任意 3.9+ 解释器都是合法兜底，
  两套门禁（`test_py39_compat` / `test_static_imports`）钉住这一点。

## 核心原则

1. **不替决策**：本命令只交付数据与结构化事实，买不买的判断由方法论层在交还用户的前提下给出，不构成投资建议。