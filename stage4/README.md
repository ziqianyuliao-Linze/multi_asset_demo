# Stage 4：正式批量回测与运行管理

本目录在 `stage3/multiperiod.py` 的既有决策/账本循环之上补齐正式批量回测的运行层，不重新实现运行器、风险公式或 A–D 反馈定义。

## 1. 本次实现要点

| 要求 | 实现 |
| --- | --- |
| A–D 初始条件统一 | `config/stage4_backtest.json` 的 `initial_conditions` 是唯一来源；四组使用同一份初始资金权重、有效风险预算、初始净值。预热期不交易，因此四组预热组合历史完全一致，并写入 `summary.json` 的 `warmup_history_sha256`。 |
| 指定起止日期、自动月度信号 | `--start/--end` 或配置项 `backtest.start_date/end_date`；自动取区间内“已完成月末 + T+1 执行仍在区间内”的信号日。 |
| 逐日结果 | `daily_records.csv`：日期、组别、净值、每日收益率、实际持仓权重、有效风险预算、交易成本、换手率等。 |
| 与 3 号/4 号格式对齐 | 每组输出 `nav_/weights_/trades_/ledger_/metrics_`，字段与 `baseline_strategies.backtest` 一致；`holdings.csv` 使用 4 号 `HOLDING_COLUMNS` 精确列序，可直接被 `read_holdings` 读取。 |
| 独立输出目录 | 每次运行写入 `results/stage4/<run_id>/`，`run_id` 含模式、区间、矩阵哈希和配置哈希。 |
| Live/Offline 标识与 API 元数据 | 记录 `mode/api_called/provider/decision_metadata`；汇总 `api_call_count/token_totals/models/paid_api_cost`。Offline 强制 `api_called=False` 且 `paid_api_cost=0`。 |
| 分期保存与恢复 | 每完成一个 `(周期, 组)` 立即写 `cycles/*.json` 并原子更新 `state.json`；`--resume` 重建计划、跳过已完成组合，不重复调用 provider。恢复后重建全套账本并逐条校验 `state_after`。 |
| 反馈隔离/跨期传递/防未来 | 复用既有校验，并在 `summary.json` 输出 `feedback_isolation_ok/carry_forward_ok/all_no_lookahead`。 |

## 2. 配置

默认配置文件：`config/stage4_backtest.json`。所有数值均为可配置项，不是最终研究结论：

- `backtest.start_date/end_date`：由 2 号最终确定。`null` 表示使用冻结矩阵的可用区间，并自动跳过风险历史不足的信号。
- `backtest.weight_bounds`：由 4 号最终确定。`null` 表示主实验 `0 <= w <= 1`。
- `backtest.min_signal_history_observations`：默认 500（D 组需要信号日前 250 日基准日再往前 250 日协方差样本）。
- `initial_conditions.initial_nav`：初始净值，默认 1,000,000。
- `initial_conditions.initial_weights`：四组共用的初始资金权重。
- `initial_conditions.initial_risk_budget`：四组共用的初始有效风险预算（与资金权重分开）。
- `execution.cost_rate_one_way`：冻结为 0.0003，配置成其他值会直接报错。
- `execution.risk_window_days`：冻结为 250。
- `output.*`：输出根目录、是否保存逐日/分组结果、是否逐组 checkpoint。

未定的上游参数只通过上述键暴露，不在代码里写死。

## 3. 运行

### 3.1 Offline（默认，禁止真实 API）

```bash
cd /home/trae/repos/multi_asset_demo_stage4
.venv/bin/python -m stage4.run_batch \
  --config config/stage4_backtest.json \
  --start 2016-01-01 --end 2016-12-31 \
  --out results/stage4
```

不传 `--start/--end` 时使用矩阵可用区间（最早可用信号约为 2015-08-31，实际首个执行日 2015-09-01）。

### 3.2 正式全区间

```bash
.venv/bin/python -m stage4.run_batch --config config/stage4_backtest.json
```

### 3.3 中断后恢复

```bash
.venv/bin/python -m stage4.run_batch --resume results/stage4/<run_id>
```

恢复会优先读取运行目录内的 `run_config.json` 作为冻结配置，因此不需要重复 `--start/--end/--mode`；显式传入的参数仍会与 `state.json` 校验。校验项包括：配置哈希、矩阵 SHA256、信号列表、初始条件、首个执行日、有效结束日、checkpoint 前缀完整性。任何一项变化都会拒绝恢复。

### 3.4 Live（双重门禁）

```bash
DEEPSEEK_API_KEY=... .venv/bin/python -m stage4.run_batch \
  --mode live --allow-live-api --start ... --end ...
```

`llm_decision/client.py` 的 DeepSeek 模型配置未改动。Live 模式下 provider 异常会直接失败而不是 fallback，避免把真实 API 故障静默混入结果。

## 4. 输出

```
results/stage4/<run_id>/
  run_config.json          冻结配置、矩阵哈希、区间、版本、git commit
  state.json               运行状态与已完成 checkpoint 清单
  run_log.jsonl            全部决策/账本记录（审计）
  cycles/                  逐组、逐周期 checkpoint
  summary.json             汇总、API 元数据、三类机制校验、输出哈希
  daily_records.csv        逐日合并结果（正式回测区间）
  holdings.csv             4 号 HOLDING_COLUMNS 精确格式（含预热期）
  nav_<group>.csv          与 baseline nav_<strategy>.csv 同列
  weights_<group>.csv      与 baseline weights_<strategy>.csv 同列
  trades_<group>.csv       与 baseline trades_<strategy>.csv 同列
  ledger_<group>.jsonl     BacktestRecord 全历史
  metrics_<group>.json     baseline 指标 + stage4 运行元数据
  metrics_comparison.csv   A–D 对比
```

`daily_records.csv` 主要列：

`date, group, beginning_nav, pre_trade_nav, ending_nav, nav, gross_return, net_return, cost_amount, cost_rate, turnover, w_510300, w_511010, w_518880, budget_510300, budget_511010, budget_518880, signal_date, fallback_status`

- `nav`：以正式首个执行日的盘前净值为 1.0 归一化。
- `w_*`：当日收益发生前的实际持仓权重（与 `BacktestRecord.actual_weights` 一致）。
- `budget_*`：当日生效的风险预算。
- `cost_amount/cost_rate/turnover`：交易成本与换手率。

## 5. 效率

全区间 2015-09-01 → 2026-11-20（135 个信号、540 次决策）Offline 实测约 **56 秒**（`summary.elapsed_seconds`），未出现 fallback。已采取的降重措施：

- 矩阵只解析一次；交易日索引只建一次；不再每个周期重新加载交易日历。
- 每个信号日的市场数据、战术证据、协方差各只计算一次。
- 第 1 周期的预热账本只算一次并复用。
- 已完成的整个周期直接跳过，不加载市场数据/证据。
- 最终逐日输出每组只重放一次账本。

当前主要剩余开销是 2 号 `get_market_data_input` 和 3 号 `compute_evidence` 每次调用都会重新读取 Excel；这属于其他成员模块，未在本分支改动。若后续需要进一步提速，可在数据层增加只读缓存。

## 6. 测试

```bash
.venv/bin/python -m pytest tests/test_stage4_backtest.py -q
.venv/bin/python -m pytest -q
```

当前结果：stage4 新增 11 项测试通过；全量 **302 passed, 7 subtests passed**。

覆盖点：统一初始条件、反馈隔离、逐日字段、holdings 与 4 号解析器兼容、baseline 列对齐、中断恢复不重复调用 provider、恢复参数变更拒绝、冻结费率/窗口校验、信号区间校验、Offline fallback 记录。

## 7. 需要说明的上游边界修复

`risk_metrics/risk_feedback.py` 的 `drawdown_attribution` 在“截止日净值恰好等于历史峰值”时会生成 `start == end` 的空回撤区间，被 1 号 `validate_drawdown_attribution` 拒收，导致全区间正式回测在 2021-07-30 的 D 组中断。本分支做了最小边界修复：此时 `start=None`（无回撤），未修改任何回撤/贡献度计算公式。若 4 号希望保留原实现，可回退这一处两行修改，但全区间回测需要另行约定该边界。

## 8. 尚未解决 / 待上游确认

1. 正式回测起止日期（2 号）和权重约束（4 号）仍是配置项；当前样例使用等权初始条件与 `0<=w<=1`。
2. `start_date=None` 时自动从“首个风险历史足够的月末信号”开始，因此最早正式执行日为 2015-09-01；若 2 号要求更早，需要同步调整 D 组基准日历史口径。
3. Offline 使用 `llm_decision/mock_decision.py`，不代表真实模型行为；Live 运行需要 API Key 与费用确认。
4. 2 号/3 号模块每次调用重读 Excel 的性能问题已记录，未跨模块修改。
