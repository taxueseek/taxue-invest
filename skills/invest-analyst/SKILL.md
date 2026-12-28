---
name: invest-analyst
description: |
  全能证券分析师工作台——机构级内容交付。
  覆盖：IC研报、行业深度、首次覆盖、业绩点评、事件驱动、市场日报。
  触发：「出一份茅台的IC报告」「写一份XX的行业深度」「XX业绩点评」「怎么看待XX政策」「出个日报」
  与invest系列区别：invest-stock/fund做「买不买」的判断，invest-analyst做「怎么写/怎么产出」的机构级内容交付。
---

# invest-analyst：全能分析师工作台

## 定位

机构级内容交付。invest-stock/fund 做「买不买」的判断，invest-analyst 做「怎么写/怎么产出」的报告。

## 六大场景

| 场景 | 触发词 | 输出模板 |
|---|---|---|
| IC 研报 | 「IC报告」「投资备忘录」 | `mx-templates/ic_memo.md` |
| 行业深度 | 「行业深度」「行业研究报告」 | `mx-templates/industry_report.md` |
| 首次覆盖 | 「首次覆盖」「深度报告」 | `mx-templates/ic_report.md` |
| 业绩点评 | 「业绩点评」「财报分析」 | `mx-templates/earnings_review.md` |
| 事件驱动 | 「怎么看待XX政策/并购」 | 结构化分析 + 影响评估 |
| 市场日报 | 「日报」「晨报」「今天市场怎么样」 | 市场快照 + 异动解读 |

## 数据获取

**直调 `invest-cli`**（多接口场景用 `bundle` 单次并发）：

```bash
# 行业研究（并发：行情快照 + 研报列表）
invest-cli bundle industry <代码> --json

# 企业深度（并发：行情快照 + 十大股东 + 公告列表）
invest-cli bundle enterprise <代码> --json

# 宏观/行业背景检索
invest-cli info "<行业或事件关键词>" --json
```

## 估值交叉验证规则

估值方法矩阵（DCF / PE / PB / EV/EBITDA / DDM / PS / NAV）见 `../invest-stock/SKILL.md` 第三关；机构产出硬约束：
- 至少用 2 种方法交叉验证；估值差异 > 30% 时必须解释原因；安全边际以估值高于市价 20%+ 为基准参考。

---

## 产业链分析框架

### 产业链结构

| 层级 | 分析内容 | 核心问题 |
|------|---------|---------|
| 上游 | 原材料/设备/技术 | 集中度？议价能力？ |
| 中游 | 制造/加工 | 产能利用率？竞争格局？ |
| 下游 | 品牌/渠道/终端 | 需求稳定性？议价能力？ |

### 利润池分析

- 产业链利润分布：哪个环节利润率最高？
- 利润转移趋势：利润在上下游间如何流动？
- 价值驱动因素：技术/品牌/规模/渠道哪个是核心价值来源？

### 产业链投资逻辑

| 逻辑 | 核心问题 | 判断标准 |
|------|---------|---------|
| 上游垄断 | 上游是否高度集中？ | CR3 > 70% → 上游优先 |
| 下游品牌 | 下游是否有定价权？ | 毛利率 > 40% → 下游优先 |
| 中游制造 | 中游是否有规模效应？ | 成本领先 > 15% → 中游可投 |
| 产业链整合 | 是否有企业向上下游延伸？ | 整合成功 → 竞争优势提升 |

---

## 场景细则（按需读取，不预读）

六大场景的完整工作流在 `references/` 下，按场景只读对应一份（共享引擎与文档适配见下表末行）：

| 场景/主题 | 细则文件 |
|------|------|
| IC 研报全流程 | `references/ic-report.md` |
| 行业深度 / 主题策略 | `references/thematic-strategy.md` |
| 事件驱动 | `references/event-driven.md` |
| 一致预期梳理 | `references/consensus.md` |
| 可比公司速览 | `references/comps-quick.md` |
| 阅读卡 / 速读 | `references/reading-card.md` |
| 市场日报 | `references/market-daily.md` |
| 共享引擎与文档适配 | `references/_engine.md`、`references/_adapter-annual.md`、`references/_adapter-quarterly.md`、`references/_adapter-prospectus.md`、`references/_adapter-research.md`、`references/_adapter-generic.md`（适配器按文档类型取其一） |

行业背景与竞争格局无独立技能承接时，用 `invest-cli info` 检索 + 本技能「产业链分析框架」自建，不再指向外部行业技能。

---

## 报告写作原则

1. **数据驱动**：每个结论有数据支撑，不编造
2. **逻辑清晰**：投资要点 → 分析 → 结论 → 风险
3. **专业术语**：用机构语言，不用口语
4. **风险提示**：必须包含，不构成投资建议
5. **先夺框架**：成文前先出框架稿并删改定稿（模块、问题、所需数据，复用 `references/_engine.md` 五层），定稿后再逐模块填数；框架不外包给模型默认套路
6. **缺数标注**：材料没有写「未提及」并列待补数据；关键数字标出处；末尾附「你可能遗漏的 3 个问题」

## 核心原则

1. **不替决策**：提供分析，决策交还用户
2. **不预测股价**：只评估基本面与逻辑
3. **数据时效**：不用过期数据

---

*invest-analyst v3.0 | 方法论层 · 数据走 mx-data · 报告走 mx-templates*
