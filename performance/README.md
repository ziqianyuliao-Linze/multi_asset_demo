# performance（3 号：七策略统一绩效与绘图）

第三阶段分工：3 号负责把等权、最小方差、风险平价三条传统基准与 A—D 四组大模型策略，
放在**同一区间、同一成本、同一绩效公式**下比较，并产出对比表和三张图。

## 统一口径（2026-12-02 组长确认）

| 项 | 取值 |
| --- | --- |
| 评价区间 | 2015-09-01 → 2026-11-20 |
| 信号期 | 2015-08-31 → 2026-10-30，共 135 次月度调仓 |
| 交易成本 | 双边各 0.03%，成交时点、换手、费用口径与 `backtest_engine` 一致 |
| 绩效归一 | 起点日成交前净值 = 1.0，首日收益不计成交前市场收益 |
| 年化 | 250 交易日；夏普扣 1.5% 年化无风险利率 |
| CVaR95 | 最近 250 日净收益，12 笔全额 + 第 13 笔半额，除以 12.5 |
| 权重约束 | 主实验不设单资产上下限；5%/60% 限仓仅作独立稳健性分析 |

## 文件

| 文件 | 作用 |
| --- | --- |
| `contract.py` | 七策略注册表、统一结果表字段、口径常量（公共接口不变，新增字段只用于输出分析） |
| `metrics.py` | 统一绩效计算：年化收益/波动、夏普、最大回撤、Calmar、CVaR95、换手、月度胜率 |
| `objective_label.py` | 3 号独立客观分类 `market_state_label`；规则 `objective-rules-v1`，同一信号日七策略一致，**不进入模型输入** |
| `loader.py` | 基准账本 ↔ 5 号 `daily_portfolio.csv` 对齐成同一行结构；缺正式模型结果时用标注 synthetic 的模拟曲线打通流水线 |
| `plotting.py` | 累计净值图、回撤图、核心指标对比柱状图 |
| `run_performance.py` | 主入口：读基准账本与（可选）5 号 CSV → 指标 → 对比表 → 三张图 |
| `test_performance.py` | 公式、标签边界、加载、标签回填回归测试 7 例 |

## 用法

```powershell
# 基准账本 + 模拟模型策略，跑通绩效与绘图
python -m performance.run_performance

# 5 号正式 daily_portfolio.csv 就绪后，放进目录再跑一次即可
python -m performance.run_performance --daily-dir results/group_ad

# 测试
python -m pytest performance/test_performance.py -q
```

## 输入与输出

输入约定（与 5 号对齐）：

- `daily_portfolio.csv`：逐日组合结果，字段见 `contract.DAILY_PORTFOLIO_FIELDS`；
- `rebalance_risk.csv`：一次调仓一行，字段见 `contract.REBALANCE_RISK_FIELDS`（4 号风险归因使用）。

输出（默认 `results/performance/`，按 `.gitignore` 不进版本库）：

- `performance_comparison.csv / .json`：七策略核心指标对比；
- `daily_portfolio_all.csv`：七策略统一逐日结果表；
- `objective_labels.csv`：按信号日的客观标签与证据快照；
- `nav_comparison.png`、`drawdown_comparison.png`、`metrics_comparison.png`；
- `run_log.json`：口径参数、数据指纹、策略来源与耗时。

## 边界

- 本模块不读 xlsx、不调优化器、不接大模型；正式结果接入只换输入，不改基准策略；
- `market_state`（模型自主判断）与 `market_state_label`（独立客观分类）严格分开；
- 模拟模型曲线在对比表中标注 `synthetic_mock`，正式结果接入后该标记消失。
