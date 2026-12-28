---
name: invest-fund
description: |
  invest系列：基金分析。判断单一基金产品是否值得买入或持有。
  覆盖主动基金、ETF、指数基金、QDII。
  触发：「分析这只基金」「基金体检」「基金诊断」「这只基金怎么样」「基金经理靠谱吗」「ETF怎么样」
---

# invest-fund：基金分析

## 哲学锚点

- **巴菲特「成本意识」**：费率差异 2%，30 年差距 50%+ 收益。
- **约翰博格「指数优先」**：大多数主动基金长期跑不赢指数。
- **能力圈**：基金经理的策略你理解吗？能说清他怎么赚钱吗？

## 场景路由

先按场景进细则，再走三问框架：

| 场景 | 适用 | 细则 |
|------|------|------|
| A：标准体检（单只基金深度） | 问单只基金整体怎么样 | `references/scene-a.md` |
| B：同经理多基金选择 | 同一经理多只产品选哪只 | `references/scene-b.md` |
| C：次新基金（成立不足一年） | 数据不全，按可用度降级分析 | `references/scene-c.md` |
| E：ETF（跟踪效率/成本/流动性） | 指数/ETF/场内基金 | `references/scene-e.md` |
| F：多基金横向对比（3-5只跨经理） | 几只放一起比，淘汰明显不该选的 | `references/scene-f.md` |
| G：行业主题（买懂行的人） | 行业/主题基金 | `references/scene-g.md` |
| ETF 深度穿透（持仓/回撤/相关性） | ETF 持仓穿透与风险深挖 | `references/scene-h.md` |

## 数据与协作

- 基金快照：`invest-cli fund <代码> --json`；深度并发（快照 + 三层分类）：`invest-cli bundle fund-deep <代码> --json`；取数口径与降级链见 `references/data-pipeline.md`
- 通用深取：`invest-cli intent deep fund <代码>`（盈米诊断 → 快照链 → 妙想兜底）
- 垂直深取：`invest-cli intent sfg <代码/名称>`（见基行事，**积分制**）——仅用于经理画像、绩效归因、风格漂移、选基排行与组合体检（`sfg portfolio-submit --poll` 实测 300-340s）
- 文档协作（PDF 季报/年报、Excel 持仓表）：`references/doc-processing.md`；单只基金调研元提示词：`references/fund-research-prompt.md`
- 基金经理七维度与行业轮动评估细则（与 `invest-pool` 共用）：`references/manager-and-rotation.md`

## 分析框架

### 三问准入

| 问题 | 核心指标 | 判断标准 |
|------|----------|----------|
| 了解策略吗？ | 投资范围、行业集中度、换手率 | 能向外行说清 |
| 能持续跑赢吗？ | 近 1/3/5 年收益 vs 同类排名 | 前 30% 持续 |
| 成本合理吗？ | 管理费+托管费+申购赎回费 | 同类最低 1/3 |

### 深度维度（按需下钻）

1. **基金经理七维度与行业轮动评估**：详见 `references/manager-and-rotation.md`（35 分制 + 轮动六维）
2. **投资组合**：持仓集中度、行业配置、前十大重仓、换手率
3. **业绩风险与持续性**：最大回撤、夏普比率、滚动 1/3/5 年正收益占比（>70%）、排名稳定性（标准差 <20%）、正超额年份（>60%）；单年爆发警惕均值回归
4. **申赎行为**：份额变化、持有人结构（机构/个人比例）
5. **费率结构**：管理费（指数 0.15-0.5%，主动 0.8-1.2%）+ 托管费（0.05-0.25%）+ C 类销售服务费 + 申赎费（持有 <7 天惩罚性赎回费）

## 输出模板

低/中档直接给结论；高档按需读取：
- 深度分析 → `mx-templates/fund_deep_report.md`
- 快速诊断 → `mx-templates/fund_diagnosis.md`
- 基金经理研究 → `mx-templates/fund_manager_report.md`

## 核心原则

1. **不替决策**：提供框架，决策交还用户
2. **不预测收益**：只评估策略、风险、成本
3. **数据时效**：不用过期数据

---

*invest-fund v3.1 | 方法论层 · 直调 invest-cli · 按需 mx-templates*
