# Stage4 完整离线联调核验报告（收尾修复轮）

- 日期：2026-12-03
- 分支：dev/stage4-backtest（仅本地修改与离线测试，未提交、未推送）
- 运行模式：Offline（真实市场数据 + 离线模拟模型决策；未调用真实 API，零费用）
- 冻结口径：评价区间 2015-09-01 至 2026-11-20，135 期月度调仓，A–D 共 540 次决策

本轮不改变任何策略算法、Prompt、风险预算、反馈机制和冻结实验参数，仅统一
七策略净值锚点与正式绩效口径，并补齐 Formal 门禁的结果文件哈希绑定。

## 一、本轮修复内容

| 项 | 问题 | 修复 |
| --- | --- | --- |
| 1 | 七策略净值锚点不一致 | 全部统一为 `2015-09-01` 首次成交前净值为 1.0；首日 `nav = ending_nav / pre_trade_nav` |
| 2 | 首日收益混入隔夜毛收益 | 新增 `evaluation_return` 字段：首日 `ending_nav/pre_trade_nav - 1`，其后等于账本 `net_return`；`daily_return` 仍严格等于真实账本 `net_return`，`gross_return` / `net_return` 原样保留，不覆盖交易账本 |
| 3 | `benchmark_rows` 预热行导致首日锚点判断错误 | 用显式 `anchored` 标志替代「`rows` 是否为空」判断，预热行不再污染首日分支；新增 `evaluation_return` |
| 4 | 正式绩效指标与 NAV 口径不一致 | `performance/metrics.py` 统一以 `pre_trade_nav` 为锚点、优先使用 `evaluation_return`，保证 `prod(1+evaluation_return) == nav` |
| 5 | Formal 门禁短 signals 触发 `IndexError` | `validate_formal_run` 增加 cycle 边界保护，改为可读门禁错误；新增 `summary.outputs_sha256` 与磁盘文件哈希的绑定校验，拒绝同日期、不同运行批次的 CSV 错配 |
| 6 | 测试未覆盖新口径 | 新增预热行锚点、指标锚点、短 signals、跨批次哈希错配、`evaluation_return` 与 NAV 一致性、checkpoint 重导出等测试 |

### 主要改动文件

- `performance/contract.py`：`evaluation_return` 纳入统一字段与必需数值字段。
- `performance/loader.py`：`benchmark_rows` 锚点修复；`mock_model_rows` 补充 `evaluation_return`。
- `performance/metrics.py`：新增 `_anchored_returns` / `_cumulative_nav`，`nav_series` 与 `compute_metrics` 统一评价收益序列。
- `performance/validation.py`：`evaluation_return` 校验、短 signals 边界保护、`outputs_sha256` 哈希绑定。
- `stage4/reporting.py`：`write_daily_portfolio` 输出 `evaluation_return`，NAV 以成交前净值锚定。
- `stage4/batch.py`：抽取 `_prepare_research` / `_write_results` / `_meta_from_config`，新增 `reexport_run`（复用 checkpoint 重导出，不重跑决策）。
- `stage4/run_batch.py`：新增 `--re-export <run_dir>`。
- 测试：`tests/test_performance_contract.py`、`tests/test_stage4_backtest.py`、`performance/test_performance.py`。

## 二、复用 checkpoint 重新导出（未重跑 540 次决策）

```bash
python -m stage4.run_batch --re-export results/stage4_integration_20261203/offline_A-D_20261203
```

结果：`status=completed`，重新登记 `567` 个输出文件哈希，`reexported_at` 已写入
`summary.json`。决策记录、state、run_log 均来自原 checkpoint，未调用任何 provider。

```bash
python -m performance.run_performance --mode offline \
  --backtest-dir results/baseline_integration_20261203 \
  --daily-dir results/stage4_integration_20261203/offline_A-D_20261203 \
  --out results/performance_reexport_20261203
```

## 三、七策略绩效结果（Offline，统一评价收益口径）

| 策略 | 年化收益 | 年化波动 | 夏普 | 最大回撤 | Calmar | CVaR95(250) | 全区间累计 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 等权 | 6.35% | 8.59% | 0.59 | -18.87% | 0.34 | 2.10% | 95.57% |
| 最小方差 | 3.31% | 2.06% | 0.87 | -4.82% | 0.69 | 0.11% | 42.54% |
| 风险平价 | 4.71% | 2.90% | 1.09 | -4.83% | 0.97 | 0.31% | 65.08% |
| A 无反馈 | 4.54% | 2.82% | 1.06 | -4.73% | 0.96 | 0.29% | 62.18% |
| B 收益反馈 | 4.45% | 2.71% | 1.07 | -4.75% | 0.94 | 0.28% | 60.65% |
| C 整体风险反馈 | 4.20% | 2.51% | 1.06 | -4.72% | 0.89 | 0.24% | 56.59% |
| D 风险归因反馈 | 4.14% | 2.44% | 1.06 | -4.73% | 0.87 | 0.23% | 55.52% |

以上为离线模拟模型决策结果，仅供系统联调，不作为正式研究结论。

## 四、首日锚点核验（2015-09-01）

| 策略 | 首日 nav | evaluation_return | 账本 net_return |
| --- | ---: | ---: | ---: |
| A_no_feedback | 0.9997278916 | -0.0002721084 | 0.0006646036 |
| B_return_feedback | 0.9997232246 | -0.0002767754 | 0.0006599322 |
| C_risk_feedback | 0.9997119927 | -0.0002880073 | 0.0006486898 |
| D_attribution_feedback | 0.9997081830 | -0.0002918170 | 0.0006448765 |
| equal_weight | 0.9999357619 | -0.0000642381 | 0.0008726687 |
| min_variance | 0.9996214251 | -0.0003785749 | 0.0005580374 |
| risk_parity | 0.9997346350 | -0.0002653650 | 0.0006713533 |

- 七策略 `nav0 == ending_nav / pre_trade_nav`，`evaluation_return0 == nav0 - 1`。
- 首日 `evaluation_return != net_return`，差额正是被排除的隔夜毛收益；后续每日
  `evaluation_return == net_return`。
- 七策略全区间 `prod(1 + evaluation_return) == 末日 nav`，`total_return == end_nav - 1`。

## 五、测试结果

```text
python -m pytest -q
368 passed, 7 subtests passed
```

新增/更新的关键测试：

- 含预热行的 `benchmark_rows` 首日必须锚定 `ending/pre_trade`，不得按 `net_return` 累乘；
- `nav_series` / `compute_metrics` 以成交前净值为锚点，首日排除隔夜毛收益；
- 短 signals 下 Formal 门禁抛出可读 `ValueError`，不抛 `IndexError`；
- 同日期、不同运行批次的 CSV 哈希错配被 Formal 门禁拒绝；
- Stage4 逐日表 `evaluation_return` 锚定且累计等于 `nav`、`metrics_{G}.json`；
- `--re-export` 复用 checkpoint，输出哈希与运行记录重新绑定。

## 六、可复现核验脚本

```bash
python scripts/verify_stage4_integration.py
# 通过 19128 项，失败 0 项
```

脚本只读本地交付目录，覆盖：135 期/540 条决策、`outputs_sha256` 与磁盘哈希一致、
七策略首日锚点、评价收益累计与 NAV 一致、`metrics` 与统一逐日表一致、
基准 nav 末值与绩效对比表一致、Formal 门禁三类拒绝场景。

## 七、剩余问题与说明

1. `daily_return` 按需求保持为真实账本 `net_return`（首日含隔夜毛收益），正式绩效
   统一使用 `evaluation_return`；两者用途已在字段注释与校验中明确区分。
2. 旧版未重导出的 A–D CSV 不含 `evaluation_return`，此时指标计算会按
   `ending_nav/pre_trade_nav - 1` 回退，但 Formal 完整性校验会因字段缺失而拒绝；
   正式交付目录已通过 `--re-export` 补齐该字段。
3. 本轮未调用真实 API、未修改策略与冻结参数、未提交或推送 Git。

---

# 第二轮：Stage4 最终分析联调（提交 PR 前验收）

- 日期：2026-12-03
- 分支：dev/stage4-backtest（仅本地运行与验收，未提交、未推送）
- 输入：直接复用 `results/stage4_integration_20261203/offline_A-D_20261203`、
  `results/baseline_integration_20261203` 与 `results/performance_reexport_20261203`，
  **未重新执行 540 次离线决策**，未调用任何真实 API、零费用
- 所有图表均标注 `[Offline 离线联调结果]`，不作为正式真实模型实验结论

## 八、分析模块联调结果

1. 绩效模块 `python -m performance.run_performance --mode offline`：成功读取七策略
   统一逐日表与调仓风险表，输出 `performance_comparison.csv/.json`、
   `daily_portfolio_all.csv`、`rebalance_risk_all.csv`、客观标签表与三张绩效图。
2. 风险模块 `risk_metrics/group_risk_analysis.py`：成功读取同一套统一结果表，输出
   `group_risk_summary.csv`（A–D 逐期风险归因）与 `group_state_performance.csv`
   （七策略 × risk_on / neutral / risk_off 三状态，135 期标签齐全，无缺失标签计入）。

## 九、图表与数据表清单

输出目录：

- `results/performance_reexport_20261203`：七策略绩效主结果（统一口径）
- `results/stage4_research_20261203`：A–D 风险/预算/状态/成本研究图表
- `results/performance_mock_20261203`：Mock 模式契约验证（仅测试用途）

| 需求 | 图表 | 数据表 |
| --- | --- | --- |
| 七策略累计净值曲线 | `nav_comparison.png` | `daily_portfolio_all.csv` |
| 七策略最大回撤曲线 | `drawdown_comparison.png` | `daily_portfolio_all.csv` |
| 年化收益/波动/夏普/Calmar/CVaR | `metrics_comparison.png` | `performance_comparison.csv` |
| A–D 资产配置权重变化 | `weights_AD.png` | `weights_AD.csv` |
| A–D 风险预算变化 | `risk_budget_AD.png` | `risk_budget_AD.csv` |
| A–D 调仓前后风险贡献对比 | `risk_contribution_before_after_AD.png` | `risk_contribution_compare_AD.csv` |
| A–D 预算偏差及风险集中度 | `budget_deviation_concentration_AD.png` | `budget_concentration_AD.csv` |
| 不同客观市场状态表现 | `market_state_performance.png` | `market_state_performance.csv` |
| 换手率与交易成本 | `turnover_cost.png` | `turnover_cost.csv` |

图表检查：中文正常渲染，标题均带 `[Offline 离线联调结果]` 前缀；累计净值图的
七条曲线、回撤图的七条曲线、指标柱状图的 7 组 8 项指标均与指标表数值一致。

## 十、口径核验

- 绩效：`performance/metrics.py` 统一以 `evaluation_return` 计算年化、波动、夏普、
  Calmar、CVaR、最大回撤与净值序列；`prod(1 + evaluation_return) == nav` 已于
  逐策略核验通过。`daily_return` 仍严格等于账本 `net_return`，两者用途区分明确。
- 风险：`rebalance_risk_all.csv` 中 `rc_before_*` 为信号日收盘（成交前）持仓、
  `rc_*` 为成交后持仓，二者使用同一信号日协方差；`dev_* = rc_* − budget_*`；
  `budget_deviation`、`risk_neff`、`max_rc` 来自重算结果。分析模块只认新字段，
  未把旧的 `feedback.risk_contribution` 充当 `rc`。
- 状态表现：`group_risk_analysis` 的日收益别名优先 `evaluation_return`，避免把首日
  隔夜毛收益计入状态表现。

## 十一、门禁、重导出与 Mock 检查

- Formal 门禁：`validate_formal_run` 新增 `daily_csv` / `rebalance_csv` 实参绑定，
  在比对 `summary.outputs_sha256` 之外，再校验实际传入分析模块的 CSV 哈希；
  运行目录正确但分析数据来自另一批次时拒绝通过（已有对应测试）。
- `--re-export`：验证 `state.completed` 数量、`state.signals` 与 `run_config.resolved`
  一致、`config_hash` 一致、checkpoint 的 `cycle_index`/`group`/`signal_date`/`mode`
  身份一致，并再次确认加载记录数等于 135×4；篡改 checkpoint 会抛出
  `signal_date mismatch`，不会被重新登记哈希（已有对应测试）。
- Mock：`python -m performance.run_performance --mode mock` 正常运行；四个模型策略
  首日实测 `nav = 1.0`、`evaluation_return = 0.0`，后续 `nav = prod(1 + evaluation_return)`，
  非首日 `evaluation_return == net_return`，输出标注 `synthetic_mock` 与 `[Mock]`。

## 十二、测试与可复现核验

```text
python -m pytest -q
372 passed, 7 subtests passed

python scripts/verify_stage4_integration.py
通过 19128 项，失败 0 项
```

## 十三、Git 与交付卫生

- `results/*` 已被 `.gitignore` 忽略，仅 `results/.gitkeep` 被跟踪；大型回测结果、
  图表与缓存均未进入版本库。
- `git ls-files` 未发现 `__pycache__`、`.pyc`、`.log`、`.env`。
- 密钥扫描：`*.py` 无 `sk-` 形式的 API Key，`config/` 无 `api_key` / `API_KEY` / `token`。
- 未跟踪文件仅为本项目交付物：`docs/Stage4完整离线联调核验报告.md`、`scripts/`、
  `stage4/research_risk.py`、`tests/test_performance_contract.py`。

## 十四、遗留问题与 PR 条件

1. `daily_return`（账本净收益，首日含隔夜毛收益）与 `evaluation_return`（正式绩效口径）
   在首日存在差异，属预期设计，已在字段契约、校验与图表说明中明确区分。
2. 若使用未重导出的旧 A–D CSV（缺 `evaluation_return`），指标会回退计算，但 Formal
   完整性校验会拒绝；正式交付目录已通过 `--re-export` 补齐。
3. 除上述说明外，本轮未发现阻断问题：七策略结果、图表、门禁、Mock 与离线口径均通过，
   具备提交 PR 条件。提交前仍需由负责人确认后再执行 Git 提交与推送。
