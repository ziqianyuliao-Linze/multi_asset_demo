# 第三阶段单日期 A—D 离线集成

本目录提供第三阶段统一运行入口，将已经合并的模块按冻结接口串联：

1. 2号 `macro_strategic.get_strategic_context` 生成战略层证据；
2. 3号 `baseline_strategies.state_indicators.compute_evidence` 生成战术层证据；
3. 1号 `build_model_input(..., state_context=...)` 校验A—D分组输入；
4. 离线 mock 使用与 `generate_decision` 完全相同的函数签名返回八字段决策；
5. 4号风险模块将风险预算转换成资金权重；
6. 回测账本在下一共同交易日执行调仓，记录持仓、交易、费用和收益。

默认入口不会导入或调用 DeepSeek 客户端，只有调用方显式传入其他
`decision_provider` 才可能改变这一行为。

## Offline 与 Live 模式

- `offline` 是所有入口的默认模式，只使用本地模拟决策，要求元数据明确记录
  `api_called=false`；
- `live` 不会被隐式启用，必须同时指定 `--mode live` 和
  `--allow-live-api` 才会延迟导入真实 `generate_decision`；
- 测试、导入模块以及普通离线命令均不会读取密钥或创建网络请求。

## 运行

```powershell
python -m stage3.run_ad_matrix \
  --signal-date 2026-10-30 \
  --out stage3/out/single_date
```

连续三个月的默认离线闭环：

```powershell
python -m stage3.run_multiperiod \
  --signals 2026-08-31,2026-09-30,2026-10-30 \
  --out stage3/out/multiperiod
```

连续运行器为A—D四组分别维护独立的调仓计划、实际持仓、净值和有效风险预算。
每个信号日的反馈只读取该组截至当日的账本历史；通过的决策在下一共同交易日
执行，并自然进入下一期风险反馈。模型异常、无效八字段或权重求解失败时不交易，
账本明确记录 `hold_previous`，沿用上期实际持仓和有效预算。

输出包括 `summary.json` 和 `group_A.json` 至 `group_D.json`。每组记录均包含：

- 战略层与战术层状态证据及稳定哈希；
- 严格隔离后的模型输入与反馈；
- 八字段模拟决策、平滑后风险预算和资金权重；
- 下一交易日的交易金额、成本、换手、持仓和组合收益；
- fallback、无未来数据和API调用标记。

## 已保存样例

`examples/single_date_2026-10-30/` 是基于冻结收益矩阵实际运行得到的离线样例：

- 信号日：2026-10-30；成交日：2026-11-02；
- A、B、C、D四组均完成并在下一交易日应用决策；
- `api_called=false`，`paid_api_cost=0`；
- 战略层13条证据、战术层5条证据均通过防未来数据校验；
- 交易费率沿用回测引擎冻结值0.0003。

这些结果只证明系统链路和分组隔离有效，不是正式DeepSeek实验结果，也不构成投资建议。

`examples/multiperiod_3m_2026/` 保存2026年8月至10月三个连续月度周期的离线结果，
包含12份组期记录、追加式运行日志和汇总文件。
