# 第五阶段 3 号绩效分析准备方案（Performance Analysis Preparation Plan）

## 1. 任务边界（Scope and Boundary）

3 号本阶段只负责绩效层面的分析准备：

- 七策略绩效对比（Performance Comparison）；
- 分客观市场状态表现（Market-State Conditional Performance）；
- 配对 Sharpe 差异统计检验（Paired Sharpe Difference Statistical Significance）；
- 绩效相关图表与研究结论框架（Charts and Performance Conclusion Framework）。

以下内容不归 3 号本轮完成：

- 风险反馈机制是否有效、风险贡献、预算偏差、风险集中度：归 4 号；
- 历史数据可得性、数据来源、时间口径与数据质量：归 2 号；
- 135 期、540 次模型决策执行、费用监控、断点恢复与结果完整性核验：归 5 号；
- Prompt V2.1 小规模 API 测试、正式实验配置确认与最终验收：归 1 号。

本阶段准备工作**不调用付费 API**，不修改已冻结的实验参数、Prompt、数据矩阵、成本口径或客观标签阈值。离线 / Mock 结果只能验证分析链路、字段、图表和统计口径，不能作为真实大模型效果结论。

## 2. 正式实验接入后的输入（Inputs from Member 5）

正式分析只消费 5 号交付的统一结果表：

| 文件 | 用途 |
| --- | --- |
| `daily_portfolio.csv` | 七策略逐日净值、评价收益、成本、换手、权重、客观状态标签 |
| `rebalance_risk.csv` | 调仓日目标 / 实际权重、单边换手、交易成本金额、风险预算、风险贡献、预算偏差与集中度；3 号只读权重、换手、成本和绩效对比所需日期字段 |
| `summary.json` / `run_config.json` | 模式、API 调用状态、配置哈希、矩阵哈希、区间与信号数量等审计信息 |

绩效收益优先使用 `evaluation_return`；缺失时按既有契约回退 `daily_return` / `net_return`，但正式数据接入前应通过 5 号与 2 号的完整性检查确认不存在缺失。

## 3. 绩效指标（Performance Metrics）

复用 `performance/metrics.py` 的统一口径，不另起公式：

- 累计净值与总收益（Cumulative NAV and Total Return）；
- 年化收益（Annualized Return）；
- 年化波动（Annualized Volatility）；
- Sharpe 比率（Sharpe Ratio，无风险利率 1.5%，250 交易日年化）；
- 最大回撤（Maximum Drawdown）；
- Calmar 比率（Calmar Ratio）；
- CVaR95：近 250 日反馈口径与全样本口径并列展示；
- 月度胜率（Monthly Win Rate）；
- 累计换手、冻结口径年化换手（累计换手 × 250 / 交易日数）、调仓期月频年化换手（补充指标，累计换手 × 12 / 调仓期数）、交易成本与调仓次数。

七策略为：

1. `equal_weight`：等权；
2. `min_variance`：最小方差；
3. `risk_parity`：风险平价；
4. `A_no_feedback`：A 无反馈；
5. `B_return_feedback`：B 收益反馈；
6. `C_risk_feedback`：C 整体风险反馈；
7. `D_attribution_feedback`：D 风险归因反馈。

## 4. 分市场状态分析（Market-State Conditional Analysis）

### 4.1 标签口径

`market_state_label` 是 3 号按冻结规则 `objective-rules-v1` 生成的客观分类；同一信号日七策略一致。`market_state` 是模型自主判断，二者严格分开。客观标签**不进入模型输入**。

标签取值：`risk_on`、`risk_off`、`neutral`、`missing`。空标签和 `missing` 不参与正常状态统计。

### 4.2 分析口径

准备脚本复用 `risk_metrics.group_risk_analysis.state_performance_from_daily` 的只读逻辑：

- 按交易日对齐策略收益与客观标签；
- 对每个状态观察后续 20 个交易日窗口；
- 输出窗口数量、平均后续收益、中位数年化波动、平均最大回撤；
- 含 NaN 收益的窗口整体排除，并报告排除数量；
- 缺失标签窗口排除，并报告排除数量。

正式实验后，3 号需要检查：各状态样本量是否足以支持解释；样本量过少的状态只做描述，不做强因果或优劣排序。

## 5. 统计检验（Statistical Inference）

### 5.1 检验对象

预设四项比较，方向均为后一策略 Sharpe 减前一策略 Sharpe：

| 比较 ID | 方向 | 研究含义 |
| --- | --- | --- |
| `B-A` | B_return_feedback − A_no_feedback | 收益反馈的增量绩效 |
| `C-B` | C_risk_feedback − B_return_feedback | 风险反馈相对收益反馈的增量绩效 |
| `D-C` | D_attribution_feedback − C_risk_feedback | 风险归因反馈相对整体风险反馈的增量绩效 |
| `D-A` | D_attribution_feedback − A_no_feedback | 归因反馈组相对无反馈组的总绩效差异 |

传统基准与模型组的整体排名在绩效指标表和图表中描述；显著性检验按上述预设增量链条执行，避免事后挑选最有利比较。

### 5.2 Bootstrap 口径

- 方法：移动区块 Bootstrap（Moving Block Bootstrap）；
- Sharpe 区块长度：20 个交易日；换手 / 成本等调仓期指标区块长度：5 个调仓期；
- 重复次数：5,000；随机种子：`20261204`；
- 配对方式：同一区块索引同时抽取比较双方收益或调仓期指标，保留策略间同期相关性；正式模式严格校验 2724 个交易日和 135 个调仓期，策略日期集合必须完全一致，禁止按日期交集静默排除缺失记录；
- p 值：双侧，`2 * (min(below, above) + 1) / (N + 1)`；两组完全相同、Bootstrap 差值全为 0 时不得判为显著；
- 多重检验：同一指标比较族使用 Holm 方法控制 5% 显著性水平；
- 交易效率预设比较：`D-A`、`D-B`、`D-C`；D 的换手或成本更低时，差值为负。成本 bps 分母口径未与 5 号最终确认前，不把成本金额差异换算成 bps 结论。

## 6. 图表交付（Chart Deliverables）

正式结果接入后，3 号交付：

- 累计净值对比图（NAV Comparison）；
- 回撤对比图（Drawdown Comparison）；
- 核心绩效指标柱状图（Core Metrics Bar Chart）；
- 分市场状态后续表现图（Market-State Performance Chart）；
- Sharpe 差异 Bootstrap 置信区间图（Sharpe Difference Bootstrap CI Chart）。

离线 / Mock 标题必须显式标注离线或模拟；正式图标题使用 Formal 标识。

## 7. 结论框架（Conclusion Framework）

正式结论按以下顺序组织：

1. **整体绩效**：七策略年化收益、波动、Sharpe、回撤、Calmar、CVaR、换手与成本；
2. **增量链条**：依次解释 B−A、C−B、D−C、D−A 的 Sharpe 差异、置信区间和 Holm 校正后显著性；
3. **交易效率**：报告 D 相对 A/B/C 的单边换手和成本金额差异、置信区间与 Holm 校正后显著性；
4. **状态条件表现**：各策略在 `risk_on`、`neutral`、`risk_off` 下的后续收益、波动和回撤；
5. **样本与稳健性限制**：状态样本量、区间长度、极端市场窗口、换手成本、离线与正式结果差异；
6. **绩效层面结论**：只陈述收益、风险调整绩效和交易效率，不替代 4 号对风险反馈有效性的判断。

### 7.1 本次正式复核口径修正

- Sharpe 实测排序为 `D 1.0484 > B 1.0453 > A 1.0448 > C 1.0405`，D 是 A—D 中最高的一组；报告不得写成 `B>D>A>C` 或“B 组风险调整后最好”。
- 2016-12-15 事件日债券期初权重复测区间为 `81.7%–83.8%`（四组期初权重分别为 82.47%、81.68%、83.79%、81.96%）。
- 2016-12-15 当日净收益约占最大回撤幅度的 34.3%；其余约 3.1pp 来自 2016-11-09 起的累计回撤。报告不得表述为“回撤主要由事件当日构成”。
- 若报告只引用原始最大回撤数值（`-4.64%～-4.80%`），MDD 数值本身不需要因上述归因修正而改动。

显著性不等于因果；置信区间包含 0 时，只能表述为“未观察到统计上可拒绝的差异”，不能表述为两组策略无差异。

## 8. 正式数据接入检查清单（Handoff Checklist）

正式实验结束后，3号在分析前确认：

- [ ] `daily_portfolio.csv` 包含七策略；
- [ ] 七策略交易日日期一致、无重复、无缺失；
- [ ] 评价收益字段可追溯到同一锚点口径；
- [ ] 客观标签规则版本为 `objective-rules-v1`，且同一信号日七策略一致；
- [ ] `missing` 与空标签未被当作正常市场状态；
- [ ] 统计检验所需收益、换手和成本金额全部为有限值；
- [ ] Sharpe 排序、债券权重区间和事件归因表述与正式结果表一致；
- [ ] 成本 bps 分母口径未经 5 号确认前，不输出成本 bps 显著性结论；
- [ ] 输出图表标题与数据模式一致；
- [ ] 风险贡献、预算偏差、集中度结论留给 4 号，3 号不重复下风险反馈有效性结论。

## 9. 准备阶段命令（Offline Preparation Commands）

```powershell
cd D:\code\multi_asset_demo

# 运行 3 号绩效分析准备脚本（离线样例，不调用 API）
py -3.14 scripts/run_stage5_performance_prep.py

# 运行本阶段离线测试
py -3.14 -m pytest tests/test_stage5_performance_prep.py -q
```

默认输出目录：`results/stage5_performance_prep/`。该目录按 `.gitignore` 不进版本库；代码、测试、分析方案和脚本进入版本库。

## 10. 正式结果补充分析（Formal Supplement Analysis）

正式结果接入后，3 号在既有 Bootstrap 与分状态结果之外补充两类只读分析：

- 权重分化（Weight Divergence）：基于调仓目标权重 `target_*` 计算 A–D 两两 L1 距离 `Σ|w_X − w_Y|`（不除以 2）；除 `<1e-6` 的数值相同期数外，补充 L1 低于 1%、2%、5% 的期数占比作为描述性相近口径；该指标用于判断“绩效接近是否对应决策/权重完全一致”，不替代 4 号的风险贡献与预算偏差分析。
- 事件敏感性（Event Sensitivity）：主口径保留 2016-12-15 国债 ETF 流动性折价；敏感性口径仅将当日评价收益、净收益和日收益置零，重算 NAV、波动、Sharpe 与最大回撤，换手和成本字段不重算。

```powershell
cd D:\code\multi_asset_demo

py -3.14 scripts/run_formal_supplement.py `
  --daily results/formal_performance/daily_portfolio_all.csv `
  --rebalance results/formal_performance/rebalance_risk_all.csv `
  --out results/formal_performance/supplement

py -3.14 scripts/package_stage5_deliverables.py
```

补充分析不调用付费 API，不修改冻结实验参数；生成结果位于 `results/formal_performance/supplement/`，按 `.gitignore` 不进版本库，代码、测试和打包脚本进入版本库。
