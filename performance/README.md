# performance（3 号：七策略统一绩效与绘图）

第三阶段分工：3 号负责把等权、最小方差、风险平价三条传统基准与 A—D 四组大模型策略，
放在**同一区间、同一成本、同一绩效公式**下比较，并产出对比表、标签统计和三张图。

## 统一口径（2026-12-02 组长确认）

| 项 | 取值 |
| --- | --- |
| 评价区间 | 2015-09-01 → 2026-11-20 |
| 信号期 | 2015-08-31 → 2026-10-30，共 135 次月度调仓 |
| 交易成本 | 双边各 0.03%，成交时点、换手、费用口径与 `backtest_engine` 一致 |
| 绩效归一 | 起点日期初净值 = 1.0，首日收益不计成交前市场收益 |
| 年化 | 250 交易日；夏普扣 1.5% 年化无风险利率 |
| CVaR95 | 保留近 250 日反馈口径；另增加全样本口径，尾部厚度按实际样本数 × 5% 计算 |
| 权重约束 | 主实验不设单资产上下限；5%/60% 限仓仅作独立稳健性分析 |

## Mock 与 Formal 模式

- **Mock**：允许用 `synthetic_mock` 曲线补齐缺失模型策略；对比表、运行日志和图表标题
  都会标注 Mock。模拟结果只用于打通流水线，**不得作为正式研究结论**。
- **Formal**：必须提供七种策略真实结果；任一策略缺失立即报错，不自动生成模拟曲线。
  Formal 还执行完整性校验：七策略起止日期与交易日历一致、日期不重复、必要数值字段
  无缺失且为有限值、权重合计为 1、期末净值与扣费后收益率一致。缺失数值不默认填 0。

## 文件

| 文件 | 作用 |
| --- | --- |
| `contract.py` | 七策略注册表、统一结果表字段、口径常量；风险预算 `budget`、风险贡献 `rc`、预算偏差 `dev` 与资金权重 `w` 分列 |
| `metrics.py` | 统一绩效计算：年化收益/波动、夏普、最大回撤、Calmar、两套 CVaR95、冻结口径年化换手、调仓期年化换手补充指标、月度胜率 |
| `validation.py` | Formal 数据完整性校验：2724 交易日 / 135 调仓期、日期日历、重复、缺失、净值-收益一致性 |
| `objective_label.py` | 3 号独立客观分类 `market_state_label`；规则 `objective-rules-v1`，同一信号日七策略一致，**不进入模型输入** |
| `loader.py` | 基准账本 / 5 号 CSV 对齐成同一行结构；缺正式模型结果时用标注 synthetic 的模拟曲线打通流水线 |
| `plotting.py` | 累计净值图、回撤图、核心指标对比柱状图；Mock/Formal 标题显式区分 |
| `statistical_tests.py` | 第五阶段配对 Sharpe / 换手 / 成本差异移动区块 Bootstrap、Holm 校正与确定性检验口径 |
| `analysis_prep.py` | 第五阶段离线绩效分析准备：Sharpe 与交易效率显著性表、分状态表、Bootstrap 置信区间图与状态表现图 |
| `STAGE5_ANALYSIS_PLAN.md` | 3 号第五阶段绩效分析范围、输入、指标、统计口径、结论框架与交接清单 |
| `run_performance.py` | 主入口：读基准账本与（可选）5 号 CSV → 校验 → 指标 → 对比表 → 三张图 |
| `market_environment_analysis.py` | 修订版分市场环境绩效分析：T+1 周期对齐、联合分块 Bootstrap、敏感性块长与冻结数据哈希记录 |
| `build_market_environment_report.py` | 基于修订版分析输出生成报告、规则表、统计表、图表、代码副本和交付清单 |
| `test_performance.py` | 公式、标签、校验、加载与标签回填回归测试 |
| `tests/test_stage5_performance_prep.py` | 第五阶段统计检验、确定性、离线输出文件与分状态边界测试 |
| `tests/test_market_environment_revision.py` | 修订版 T+1 周期归属、锚定收益、Holm 校正与联合 Bootstrap 输出结构回归测试 |

## 统一结果表字段

### `daily_portfolio.csv`

核心账本：`date, strategy, group, beginning_nav, pre_trade_nav, ending_nav,
gross_return, net_return, cost_amount, cost_rate, turnover`。

资产字段按顺序为 `ret_<code>`（资产收益）、`w_<code>`（资金权重）、`budget_<code>`
（有效风险预算）、`rc_<code>`（风险贡献占比）、`dev_<code>`（预算偏差 = RC% − b）。

集中度：`max_rc, max_rc_asset, neff, hhi, concentration_alert`。

状态：`market_state`（模型自主判断，可选）、`market_state_label`（3 号客观标签）。

### `rebalance_risk.csv`

一次调仓一行：`trade_date, signal_date, strategy, group, status`；目标权重
`target_<code>`、成交金额 `amount_<code>`、净值/费用/换手，以及风险预算、风险贡献、
预算偏差和集中度字段。4 号风险归因与 3 号分状态分析都基于这张统一表，不另设计冲突
输入接口。

## CVaR95 两套口径

| 指标 | 样本 | 尾部厚度 | 用途 |
| --- | --- | --- | --- |
| `cvar_95_recent250` | 最近 250 日净收益 | 12 笔全额 + 第 13 笔半额，除以 12.5 | 与第二阶段反馈口径 7.4 保持一致 |
| `cvar_95_full_sample` | 正式区间全部净收益 | 按实际样本数 `n × 5%` 取尾部；完整笔数全额、剩余小数笔按权重计入 | 正式样本尾部质量对比，不替代反馈窗口口径 |

## 客观标签规则

- 参考资产：`510300`（沪深300ETF，股票资产代理）；动量与波动证据均取自该资产。
- `mom_60d`：参考资产近 60 个交易日含现金分红日简单收益连乘累计收益。
- `vol_20d_ann`：参考资产近 20 个交易日日收益样本标准差 × √250 的年化波动。
- `risk_on`：`mom_60d ≥ +5%` 且 `vol_20d_ann < 20%`；
  `risk_off`：`mom_60d ≤ −5%` 或 `vol_20d_ann ≥ 25%`；
  `neutral`：其余；`missing`：证据缺失、非有限值或窗口不足。
- 阈值在正式实验前固定，不根据正式实验结果事后调整；敏感性分析必须独立编号。

## 用法

```powershell
# Mock：基准账本 + 模拟模型策略，跑通绩效与绘图（结果标注 Mock）
py -3.14 -m performance.run_performance --mode mock

# Formal：5 号正式 daily_portfolio.csv / rebalance_risk.csv 就绪后使用
py -3.14 -m performance.run_performance --mode formal --daily-dir results/group_ad

# 三种基准按 2015-09-01 统一起点重跑（保留原策略逻辑，统一成本/执行时点/绩效公式）
py -3.14 -m baseline_strategies.backtest --start 2015-09-01 --out results/baseline

# 第五阶段 3 号离线绩效分析准备（不调用 API，不修改冻结参数）
py -3.14 scripts/run_stage5_performance_prep.py

# 测试
py -3.14 -m pytest performance/test_performance.py tests/test_stage5_performance_prep.py -q
```

## 修订版分市场环境分析运行命令

以下命令必须在**仓库根目录**执行；脚本通过 `--input-dir`、`--analysis-dir`、`--output-dir`
和 `--repo-dir` 指定路径，不依赖个人电脑上的固定绝对路径。

```powershell
# 1. 读取第五阶段正式本地结果，在空输出目录生成修订版周期面板、环境汇总和 Bootstrap 检验表
py -3.14 performance\market_environment_analysis.py `
  --input-dir results/formal_performance `
  --output-dir results/market_environment_revision `
  --data-file data/unified_returns.xlsx

# 2. 基于上一步输出生成报告、图表、规则数据、代码副本和交付清单
py -3.14 performance\build_market_environment_report.py `
  --analysis-dir results/market_environment_revision `
  --output-dir results/market_environment_delivery `
  --repo-dir .

# 3. 修订版回归测试
py -3.14 -m pytest tests/test_market_environment_revision.py -q
```

其中 `--repo-dir .` 表示当前仓库根目录；在其他机器上运行时，只需把仓库切换到根目录，
或传入实际仓库根目录的绝对路径，不需要修改脚本中的个人电脑路径。

## 输出（默认 `results/performance/`，按 `.gitignore` 不进版本库）

- `performance_comparison.csv / .json`：七策略核心指标对比；
- `daily_portfolio_all.csv`：七策略统一逐日结果表；
- `rebalance_risk_all.csv`：七策略统一调仓风险表；
- `objective_labels.csv`：135 期客观标签与证据快照；
- `objective_label_summary.json`：标签规则元数据、各状态数量与占比；
- `nav_comparison.png`、`drawdown_comparison.png`、`metrics_comparison.png`；
- `run_log.json`：模式、口径参数、策略来源、标签统计与耗时。

## 边界

- 本模块不读 xlsx、不调优化器、不接大模型；正式结果接入只换输入，不改基准策略；
- `market_state`（模型自主判断）与 `market_state_label`（独立客观分类）严格分开；
- 公共接口保持不变，新增字段仅用于结果输出和研究分析；
- 模拟模型曲线在对比表中标注 `synthetic_mock`，正式结果接入后该标记消失。
