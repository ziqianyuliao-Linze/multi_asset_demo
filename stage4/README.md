# Stage 4：正式批量回测与运行管理

本目录在 `stage3/multiperiod.py` 的既有决策/账本循环之上补齐正式批量回测的运行层，不重新实现运行器、风险公式或 A–D 反馈定义。

## 1. 本次实现要点

| 要求 | 实现 |
| --- | --- |
| A–D 初始条件统一 | `config/stage4_backtest.json` 的 `initial_conditions` 是唯一来源；四组使用同一份初始资金权重、有效风险预算、初始净值。预热期不交易，因此四组预热组合历史完全一致，并写入 `summary.json` 的 `warmup_history_sha256`。 |
| 指定起止日期、自动月度信号 | `backtest.start_date/end_date` 定义净值评价区间；`backtest.first_signal_date/last_signal_date` 可独立限定首末信号日（正式区间首个信号 2015-08-31 早于净值起点 2015-09-01）。`expected_signal_count` 用于运行前校验。 |
| 逐日结果 | `daily_portfolio.csv`：日期、组别、净值、每日收益率、实际持仓权重、有效风险预算、交易成本、换手率，以及市场状态两列。 |
| 调仓风险 | `rebalance_risk.csv`：每个 `(周期, 组)` 一行，复用现有决策/账本/反馈字段名，记录调仓日风险反馈、目标权重、生效权重/预算、成本换手等。 |
| 与 3 号/4 号格式对齐 | 每组输出 `nav_/weights_/trades_/ledger_/metrics_`，字段与 `baseline_strategies.backtest` 一致；`holdings.csv` 使用 4 号 `HOLDING_COLUMNS` 精确列序，可直接被 `read_holdings` 读取。 |
| 独立输出目录 | 每次运行写入 `results/stage4/<run_id>/`，`run_id` 含模式、区间、矩阵哈希和配置哈希。 |
| Live/Offline 标识与 API 元数据 | 记录 `mode/api_called/provider/decision_metadata`；汇总 `api_call_count/token_totals/models/paid_api_cost`。Offline 强制 `api_called=False` 且 `paid_api_cost=0`。 |
| 分期保存与恢复 | 每完成一个 `(周期, 组)` 立即写 `cycles/*.json` 并原子更新 `state.json`；`--resume` 重建计划、跳过已完成组合，不重复调用 provider。恢复后重建全套账本并逐条校验 `state_after`。 |
| 反馈隔离/跨期传递/防未来 | 复用既有校验，并在 `summary.json` 输出 `feedback_isolation_ok/carry_forward_ok/all_no_lookahead`。 |

## 2. 配置

默认配置文件：`config/stage4_backtest.json`，已写入正式主实验参数：

- `backtest.start_date/end_date`：净值评价区间，正式为 `2015-09-01` 至 `2026-11-20`。
- `backtest.first_signal_date/last_signal_date`：正式为 `2015-08-31` 至 `2026-10-30`（135 个信号）。
- `backtest.expected_signal_count`：正式为 `135`；解析结果不一致会直接报错。
- `backtest.weight_bounds`：主实验为 `null`，仅约束 `0 <= w <= 1` 且预算和为 1，不设单资产上下限。
- 独立稳健性预设：`config/stage4_robustness_5_60.json`，单资产 `[0.05, 0.60]`，与主实验配置分离，不参与主实验。
- `backtest.min_signal_history_observations`：默认 500（D 组需要信号日前 250 日基准日再往前 250 日协方差样本）。
- `initial_conditions.confirmed`：`true` 表示负责人已确认正式主实验初始条件。
- `initial_conditions.initial_nav`：初始净值，正式为 1,000,000。
- `initial_conditions.initial_weights`：四组共用的初始资金权重，正式为等权 1/3。
- `initial_conditions.initial_risk_budget`：四组共用的初始有效风险预算，正式为等权 1/3（与资金权重分开）。
- 敏感性分析入口：复制 `config/stage4_backtest.json`，只改 `initial_conditions` 块，用 `--config` 传入；无需改代码，正式文件保持不变。
- `execution.cost_rate_one_way`：冻结为 0.0003，配置成其他值会直接报错。
- `execution.risk_window_days`：冻结为 250。
- `output.*`：输出根目录、是否保存逐日/分组结果、是否逐组 checkpoint。

未定的上游参数只通过上述键暴露，不在代码里写死。

## 3. 运行

### 3.1 Offline 正式主实验（默认，禁止真实 API）

```bash
cd /home/trae/repos/multi_asset_demo_stage4
.venv/bin/python -m stage4.run_batch --config config/stage4_backtest.json
```

正式区间、首末信号日和 135 次预期调仓已写入配置文件；`--start/--end/--first-signal/--last-signal` 可显式覆盖，但若改区间，需同时调整（或置空）`expected_signal_count`，否则运行会在解析阶段报错。

### 3.2 独立稳健性预设（5%/60% 权重上下限）

```bash
.venv/bin/python -m stage4.run_batch \
  --config config/stage4_robustness_5_60.json \
  --run-id stage4_robustness_5_60
```

该预设与主实验配置分离；主实验 `weight_bounds` 始终为 `null`。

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

`llm_decision/client.py` 的请求参数从 `config/llm_params.json` 读取（`temperature=0.1`、`max_tokens=4096`、关闭思考模式）；该文件当前标注 `PENDING_PRE_EXPERIMENT`，待 36 次预实验确认模型标识与思考模式行为后再冻结。Live 模式下 provider 异常会直接失败而不是 fallback，避免把真实 API 故障静默混入结果。

## 4. 输出

```
results/stage4/<run_id>/
  run_config.json          冻结配置、矩阵哈希、区间、版本、git commit
  state.json               运行状态与已完成 checkpoint 清单
  run_log.jsonl            全部决策/账本记录（审计）
  cycles/                  逐组、逐周期 checkpoint
  summary.json             汇总、API 元数据、三类机制校验、输出哈希
  daily_portfolio.csv      逐日组合结果（正式净值评价区间）
  rebalance_risk.csv       逐次调仓风险结果（每周期每组一行）
  holdings.csv             4 号 HOLDING_COLUMNS 精确格式（含预热期）
  nav_<group>.csv          与 baseline nav_<strategy>.csv 同列
  weights_<group>.csv      与 baseline weights_<strategy>.csv 同列
  trades_<group>.csv       与 baseline trades_<strategy>.csv 同列
  ledger_<group>.jsonl     BacktestRecord 全历史
  metrics_<group>.json     baseline 指标 + stage4 运行元数据
  metrics_comparison.csv   A–D 对比
```

`daily_portfolio.csv` 主要列（在旧 `daily_records.csv` 字段后追加两列）：

`date, group, beginning_nav, pre_trade_nav, ending_nav, nav, gross_return, net_return, cost_amount, cost_rate, turnover, w_510300, w_511010, w_518880, budget_510300, budget_511010, budget_518880, signal_date, fallback_status, market_state, market_state_label`

- `nav`：以正式首个执行日的盘前净值为 1.0 归一化。
- `w_*`：当日收益发生前的实际持仓权重（与 `BacktestRecord.actual_weights` 一致）。
- `budget_*`：当日生效的风险预算。
- `cost_amount/cost_rate/turnover`：交易成本与换手率。
- `market_state`：模型八字段决策中的自主市场判断，按最近一次有效决策向后延续。
- `market_state_label`：3 号客观市场分类占位；规则未到，当前一律为空字符串，且不会进入模型输入。

`rebalance_risk.csv` 每个 `(周期, 组)` 一行（正式区间 135 × 4 = 540 行），列名全部复用现有记录/反馈字段：标识与状态、目标权重 `target_*`、成交后权重 `w_*`、生效预算 `budget_*`、成本换手、组别风险反馈扁平列（如 `portfolio_volatility_d20`、`cvar_95`、`drawdown_attribution_*`）、`covariance_shrinkage`、`no_lookahead`，以及 `market_state/market_state_label`。字段规范尚未统一下发，当前按现有字段超集输出，待规范到达后再对齐列名与顺序。

正式区间的完整离线运行产物位于 `results/stage4/<run_id>/`；仓库内另保留一份紧凑样例 `stage4/examples/formal_2015_2026/`（两张新表 + summary + metrics_comparison + run_config）。

## 5. 效率

全区间 2015-09-01 → 2026-11-20（135 个信号、540 次决策）Offline 实测约 **80 秒**（`summary.elapsed_seconds`），未出现 fallback。已采取的降重措施：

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

当前结果：stage4 共 16 项测试通过；全量 **307 passed, 7 subtests passed**。

覆盖点：已确认的等权初始条件与敏感性切换入口、统一初始条件、正式参数与 135 个信号解析、主实验/稳健性权重约束分离、反馈隔离、逐日/调仓风险字段、`market_state_label` 不进入模型输入、holdings 与 4 号解析器兼容、baseline 列对齐、中断恢复不重复调用 provider、恢复参数变更拒绝、冻结费率/窗口校验、信号区间校验、Offline fallback 记录。

## 7. 需要说明的上游边界修复

`risk_metrics/risk_feedback.py` 的 `drawdown_attribution` 在“截止日净值恰好等于历史峰值”时会生成 `start == end` 的空回撤区间，被 1 号 `validate_drawdown_attribution` 拒收，导致全区间正式回测在 2021-07-30 的 D 组中断。本分支做了最小边界修复：此时 `start=None`（无回撤），未修改任何回撤/贡献度计算公式。若 4 号希望保留原实现，可回退这一处两行修改，但全区间回测需要另行约定该边界。

## 8. 尚未解决 / 待上游确认

1. 正式区间、主实验权重约束与初始条件已落地：净值评价 `2015-09-01..2026-11-20`、信号 `2015-08-31..2026-10-30`（135 次），主实验 `weight_bounds=null`；`initial_conditions.confirmed=true`，初始净值 1,000,000、四组资金权重与有效风险预算均等权 1/3；`[0.05, 0.60]` 仅在 `config/stage4_robustness_5_60.json` 中作为独立稳健性预设。
2. `market_state_label` 的 3 号客观分类规则尚未下发，当前两表均输出空字符串占位；字段统一规范到达后再对齐列名与顺序。
3. Offline 使用 `llm_decision/mock_decision.py`，不代表真实模型行为；Live 运行需要 API Key 与费用确认。
4. 2 号/3 号模块每次调用重读 Excel 的性能问题已记录，未跨模块修改。
