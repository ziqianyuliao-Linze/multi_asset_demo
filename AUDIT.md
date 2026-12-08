# ADAPT-AI V1.0 第一轮仓库审计与 P0 交付

日期：2026-12-08  
分支：`dev/stage7-streamlit`  
基线：`17d9b06`

## 结论

现有仓库已经具备可复用的冻结数据接口、A-D 离线集成、风险预算到资金权重的链路、T+1 账本和三种基准策略实现。第一轮新增的是只读 Streamlit/Plotly 工作台与本地归档适配层，没有重写原算法，也没有调用 DeepSeek。

## 已核实的真实归档数字

以下数字来自仓库内文件，而不是 UI 硬编码：

| 项目 | 证据 | 结论 |
|---|---|---|
| 收益矩阵 | `data/unified_returns.xlsx`、`audit/macro_coverage/coverage_audit.json` | 3236 行，2013-07-30 至 2026-11-20，SHA 前 12 位 `c8ae2dad3039` |
| 正式历史窗口 | `audit/macro_coverage/coverage_audit.json` | 首个可行信号 2015-08-31，首个成交 2015-09-01，末信号 2026-10-30，评估至 2026-11-20，共 135 个信号 |
| P0 离线样例 | `stage3/examples/multiperiod_3m_2026/summary.json` | 3 个周期 × 4 组 = 12 条决策，`api_called=false`、付费成本 0、无未来数据 |

## 已找到并接入的完整回放归档

完整的 135 期逐期记录已在工作区归档中找到，并复制到开发分支的
`stage3/examples/formal_2015_2026/cycles/`，共 540 个 JSON 文件：

- A/B/C：`stage5_ablation_2015-2026`，405 条（S0/S1/S2 组）；
- D：`stage5_live_2015-2026`，135 条（S3 复用正式 D 组）；
- 组合后每个信号日均有 A-D 四组，135 × 4 = 540；
- 归档记录 `all_no_lookahead=true`、`carry_forward_ok=true`、`feedback_isolation_ok=true`；
- UI 在每条记录上保留 `archive_batch`，不会把 A-C 消融批次和 D 复用批次混称为同一来源。
| T+1 | `stage3/examples/multiperiod_3m_2026/cycle_*_*.json` | 记录中信号日与成交日分离，工作台只读回放该链路 |

## 未核实或不可冒充的内容

- 当前 `results/` 未发现可读取的基准策略 `metrics_*.json` 正式产物；七策略比较页把等权、最小方差、风险平价的正式数值标为未知。
- 当前仓库未发现明确命名的修订批次或消融批次；UI 单独标为未知，不把正式/离线样例混称。
- 540 次正式真实决策：已由上述两个带 run_config/summary 的归档组合核实；展示时保留 A-C 消融与 D 复用的批次边界。
- README 中的历史基准结果属于说明文字，不作为 P0 运行时数据源。

## 复用清单

- 数据：`data_processing.data_interface`、`data_processing.data_loader`、`data/unified_returns.xlsx`。
- 决策与隔离：`llm_decision.validator`、`llm_decision.fallback`、`stage3.multiperiod`。
- 风险与执行：`risk_metrics`、`backtest_engine`、`stage3` 已有输出字段。
- 基准：`baseline_strategies` 保留既有等权、最小方差、风险平价入口。

## 依赖与运行

新增 `streamlit` 与 `plotly`；原有 NumPy/Pandas/SciPy/OpenPyXL/Requests/dotenv/OpenAI 依赖保持不变。运行：

```powershell
streamlit run app.py
```

默认打开离线模式。实时入口只有用户显式确认并点击后才会检查密钥；第一轮未发起付费请求。
