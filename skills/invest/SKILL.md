---
name: invest
description: |
  invest系列主入口。识别标的类型，路由到专业分析工具。
  触发：「分析一下」「看看这个」「值得买吗」「这只怎么样」「资产配置」「大师怎么看」「债券」「流动性」「市场环境」「比特币抄底」
triggers:
  - 分析一下
  - 看看这个
  - 值得买吗
  - 这只怎么样
  - 基金
  - ETF
  - 基金经理
  - 股票
  - 护城河
  - 资产配置
  - 大师怎么看
  - 圆桌
  - 会诊
  - 债券
  - 可转债
  - 黄金
  - 流动性
  - 市场环境
  - 比特币
  - 投委会
  - IC报告
  - 研报
  - 行业深度
  - 市场日报
  - 再平衡
  - 组合
  - 港股
  - 美股
  - 大宗商品
  - REITs
  - 分派率
  - 债市
  - 美联储
  - 缩表
  - 企业分析
  - 企业信用
---

# invest：主入口路由

> 只做路由，不做分析。识别标的与意图后立即进入对应子技能，不中断、不反问。

## 路由逻辑

| 关键词 | 路由 |
|--------|------|
| 「基金」「ETF」「基金经理」「基金管理人」 | invest-fund |
| 「股票」「公司」「护城河」「PE」「ROE」「美股」「Apple」「TSLA」「NVDA」「港股」「南下」「北上」「深度分析」「DCF」「机构视角」「IC」「季报」「财报」 | invest-stock（A股/港股/美股+机构深度） |
| 「转债」「可转债」「转股」「溢价率」「债底」「下修」 | invest-asset（可转债） |
| 「黄金」「白银」「原油」「商品」「大宗商品」 | invest-asset（商品，黄金叠加十维度） |
| 「REIT」「REITs」「公募REIT」「分派率」 | invest-asset（REITs） |
| 「债券」「国债」「利率债」「信用债」「城投」「债市」「利差」「久期」 | invest-asset（债券） |
| 「资产配置」「组合」「股债比例」「再平衡」 | invest-allocation |
| 「基金池」「选基」「基金组合」「关注池」「基金池构建」「基金池更新」 | invest-pool |
| 「风险管理」「风险认知」「本金安全」「杠杆」「仓位管理」「风险系统」「投资纪律」「现金管理」「安全垫」 | invest-risk |
| 「大师怎么看」「圆桌」「巴菲特和芒格」「会诊」「多几个角度」「上会」「投委会」「重仓前再看看」 | invest-discuss |
| 「流动性」「美联储」「缩表」「SOFR」「MOVE」「市场环境」「美股情绪」「NAAIM」「市场过热」「比特币抄底」「MVRV」「钱紧不紧」 | invest-macro |
| 「出一份IC报告」「研报」「电话会」「业绩会」「纪要」「一致预期」「主题策略」「行业深度」「产业链」「市场日报」「晨报」「事件驱动」「投资论点」 | invest-analyst（机构级内容产出） |
| 「企业分析」「企业深度」「企业信用」「企业一页纸」「这家企业怎么样」 | invest-enterprise |
| 「复盘卡片」「行情卡片」「复盘图」「今天的行情图」 | invest-recap-card（直达出图） |

**消歧与通用开场白**：
- 「用机构视角看 XX」/「IC 怎么样」→ `invest-stock`；「出 IC 报告 / 写研报」→ `invest-analyst`；「仓位管理」→ `invest-risk`；「深度分析」默认 `invest-stock`，企业主体语境走 `invest-enterprise`。
- 仅有「分析一下 / 看看这个 / 值得买吗 / 这只怎么样」时，直接按标的形态判定（6 位 A 股/基金、5 位港股、字母美股），找不到标的线索才追问。
- 「能不能买 / 该不该买 / 值不值得」命中时，先把问题降级为「你的买入逻辑有哪三条、每条有什么证据」再路由到对应子技能逐条验，不直接给买卖结论。
- 用户只有模糊担忧、无代码无材料（如「感觉现金流有点怪」「看看这只股」且不给标的）时，先反向提 5 个澄清问题再路由；已给代码或已传材料时跳过提问直接开工。可复用问法见 `references/delegation-book.md`。

## 数据源门闩（场景 → invest-cli 取数映射）

取数统一走 `invest-cli`（不在分析 skill 里猜源；源优先级真值在 `invest-cli/data-sources.yaml`，运行时链以 `invest-cli datasources` 为准）。多接口组合优先用 `invest-cli bundle` 单次并发取数。

| 场景 | 命令 | 说明 |
|------|------|------|
| A股快照 | `invest-cli stock <代码>` | A 股基本面/行情快照 |
| 盘口/逐笔/资金流/两融/分红 | `invest-cli intraday <代码>` | 五档盘口/逐笔/分钟与日度资金/两融/分红（统一 DTO） |
| 港股快照 | `invest-cli stock <代码>` | 同命令，市场自动识别 |
| 美股快照 | `invest-cli us <代码>` | 美股全量快照 |
| 美股历史 | `invest-cli us <代码> --history --brief` | EOD 历史专项 |
| 基金快照 | `invest-cli fund <代码>` | 公募基金快照 |
| 基金诊断/组合/配置 | `invest-cli intent deep/screen/portfolio/plan` | 组合建议与规划 |
| 债券 | `invest-cli intent deep bond <代码>` | 可转债/利率债 |
| 资讯/舆情/宏观 | `invest-cli info` / `invest-cli intent macro` | 检索与时序 |
| 美股原文级 | `invest-cli sec <代码> --brief` | 财报原文（XBRL） |
| 美股深取 | `invest-cli fmp <代码>` | 三表/比率/评级/预测 |
| 多源并发聚合 | `invest-cli bundle <enterprise\|industry\|stock-deep\|fund-deep\|macro> [代码]` | 单次进程并发取数 |
| 指数/行业/宏观直调 | `invest-cli wind` / `invest-cli westock` | 深取透传 |
| 基金事实/经理画像 | `invest-cli htbr` / `invest-cli sfg` / `invest-cli intent sfg` | 垂直深取，不进快照链 |

运行时解析约定见 `invest/references/cli-runtime.md`。

## 已归档路由

| 旧名 | 归入（已归档） | 查看方式 |
|------|---------------|---------|
| invest-bond | invest-asset（已归档） | `invest-cli intent deep bond` |
| invest-commodity | invest-asset（已归档） | `invest-cli intent deep commodity` |
| invest-reit | invest-asset（已归档） | invest-asset |
| invest-us | invest-stock（已归档） | `invest-cli us` |
| invest-report | invest-analyst（已归档） | `invest-cli cn report` |
| fund-investment-guide | invest-fund（已归档） | `invest-cli fund` |

## 推理档位与输出原则

- **默认低档**（≤ 2 次取数，1-5 行核心指标 + 判断，不默认出报告，**无需每轮预读 `mode.yaml`**）；用户说「详细 / 全面 / 对比」→ 中档（≤ 4 次取数，要点列表）；说「报告 / IC / 深度分析 / 研报」→ 高档（按需读取 `mx-templates` 完整渲染）。
- **核心护栏**：不替用户做买卖决策、不预测股价、不用过期数据；只做路由不做分析。
- **统一收尾契约**（子技能交付时遵守，低档只保留前两句）：① 取不到的数据写「未提及」并单列待补数据，不估算填充；② 关键数字注明来源与时点（信封的 `source` 与 `as_of`，或命令加源名）；③ 末尾附「你可能遗漏的 3 个问题」，只列问题不替用户作答；中低档三问可合并为一行。
