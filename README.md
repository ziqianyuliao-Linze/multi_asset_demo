
# Multi-Asset Allocation Research

## 1. Project Overview

面向多资产配置的大语言模型风险反馈与自适应决策研究。

本项目研究大语言模型在多资产配置中的决策能力，以及收益反馈、整体风险反馈和风险归因反馈对动态配置策略的影响。

## 2. Development Environment

- Python 3.11
- NumPy
- Pandas
- SciPy
- OpenPyXL
- Requests
- Python-dotenv
- Matplotlib

## 3. Project Structure

- data: 统一研究数据
- interfaces: 公共数据接口
- config: 实验参数
- data_processing: 数据处理模块（2号）
- baseline_strategies: 传统量化策略（3号）
- risk_metrics: 风险计算与归因（4号）
- llm_decision: 大模型决策（1号）
- backtest_engine: 回测引擎（5号）
- tests: 模块测试
- results: 实验结果

## 4. Unified Research Settings

- Assets: 510300, 511010, 518880
- Initial Capital: 1,000,000 CNY
- Buy Transaction Cost: 0.03%
- Sell Transaction Cost: 0.03%
- Risk Window: 250 trading days
- Rebalancing: Monthly
- Python Version: 3.11

All experimental settings follow the approved First-Stage Experimental Design.

## 5. Development Rules

1. Each member develops within their assigned module.
2. All modules must follow interfaces/data_schema.py.
3. Do not independently modify the frozen dataset or experiment parameters.
4. Each module must include independent tests.
5. API keys and environment secrets must not be committed.

## 6. Project Workflow

Stage 1: Research Design and Feasibility Validation

Stage 2: Basic Module Development

Stage 3: Risk Feedback Loop Integration

Stage 4: Complete Backtesting and Comparison

Stage 5: Results Analysis and Research Improvement

Stage 6: Paper Writing and Finalization

## 7. Stage 4 Offline Integration and Verification

```bash
# 1. 完整 135 期离线回测（A–D，Offline 模式，不调用真实 API）
python -m stage4.run_batch --config config/stage4_backtest.json --mode offline

# 2. 复用 checkpoint 重新导出七策略结果（不重跑决策）
python -m stage4.run_batch --re-export results/stage4_integration_20261203/offline_A-D_20261203

# 3. 七策略统一绩效与三张绩效图（Offline）
python -m performance.run_performance --mode offline \
  --backtest-dir results/baseline_integration_20261203 \
  --daily-dir results/stage4_integration_20261203/offline_A-D_20261203 \
  --out results/performance_reexport_20261203

# 4. A–D 权重/预算/风险贡献/状态/成本研究图表
python scripts/run_stage4_research_analysis.py

# 5. 只读核验与测试
python scripts/verify_stage4_integration.py
python -m pytest -q
```

Offline 结果与图表仅用于系统联调，标题统一标注 `[Offline 离线联调结果]`，不得作为
正式真实模型实验结论。正式结果需使用 `--mode formal` 并通过 Formal 完整性门禁。
