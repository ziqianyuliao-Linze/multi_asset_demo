# macro_strategic｜宏观数据与战略层状态感知（2号）

第三阶段模块。把国家统计局/央行/中国货币网的宏观数据整理成**逐日点可得（point-in-time）**面板，
再向1号决策模块输出统一的双层状态接口 `state_context.strategic`。

## 1. 给1号/5号调用的接口

```python
from macro_strategic import get_strategic_context, get_macro_record, strategic_json

get_strategic_context("2026-11-20")
# {"strategic": {"status": "ok", "evidence": [
#     {"name": "pmi", "value": 49.3, "unit": "index",
#      "observation_date": "2026-10-31", "available_date": "2026-11-02",
#      "source": "official"}, ...]}}
```

- 顶层只有 `strategic`，**不新增并行 `macro` 字段**；`strategic` 只有 `status` 与 `evidence`。
- `status ∈ {ok, partial, missing}`：核心指标（pmi、cpi_yoy、m2_yoy、lpr_1y）齐全为 `ok`；
  有证据但核心不全为 `partial`；完全无可用证据为 `missing` + 空 `evidence`。
- 每条 evidence 固定六字段；`value` 一定是有限数值，**不出现 null**；
  `unit ∈ {percent, index, bp, ratio}`，`source ∈ {official, media, synthetic}`。
- `get_macro_record(as_of)` 返回内部审计记录（四维状态、composite_regime、release_date、missing/stale），
  **仅用于审计与回测分组，不得进入模型输入**。
- `as_of` 严格 `YYYY-MM-DD` 且必须是 `data/unified_returns.xlsx` 的共同交易日，否则抛 `ValueError`。

命令行生成信号日 JSON：

```bash
python -m macro_strategic.macro_interface --as-of 2026-11-20 \
  --out macro_strategic/examples/strategic_2026-11-20.json
```

## 2. 复现流程（离线，不联网）

```bash
python -m macro_strategic.sources        # 仅首次/更新数据时：抓原始快照到 data/raw（联网）
python -m macro_strategic.build_dataset  # 由 data/raw 构建底稿与每日状态表（离线可复现）
python tests/test_macro_strategic.py     # 38 个用例
```

`data/raw/raw_manifest.csv` 记录每个原始文件的接口名、行数、抓取时间与 sha256，回测只读 `data/raw` 与 `data/*.xlsx`。

## 3. 文件与字段

| 文件 | 内容 |
|---|---|
| `data/raw/*.csv` + `raw_manifest.csv` | 原始快照（akshare 镜像的官方数据），只增不改 |
| `data/macro_monthly.xlsx`（工作表"月度指标"） | 月度/季度指标首发布值：`indicator, period, freq, observation_date, value, unit, publish_datetime, available_from, rule, source` |
| `data/macro_daily.xlsx`（工作表"日频指标"） | 日频利率与派生变化量，字段同上 |
| `data/macro_release_calendar.csv` | 发布日历：逐期间 `publish_datetime`、`available_from`、`rule`（verified_actual / fallback_rule / standing_schedule）、`source_url` |
| `data/macro_state_stage3.csv` | **3236 行**每日状态表（见下） |
| `data/macro_data_quality.csv` | 指标级覆盖区间、规则分布、内容哈希 |

`macro_state_stage3.csv` 列：
`as_of_date, macro_state, inflation_state, policy_state, liquidity_state, composite_regime,
release_date, missing, stale, insufficient_window, strategic_status, evidence_count, growth_score, quality_flag`

- `as_of_date` 与矩阵 3236 个交易日逐日同序（2013-07-30 ~ 2026-11-20，**不含 2013-07-29**）。
- `release_date` = 该行所用指标中最大的 `available_from`，且恒 `≤ as_of_date`。
- `missing` / `stale` / `insufficient_window` 分号分隔，空表示无；三类互斥：
  该指标尚未开始发布 / 有值但超出陈旧阈值 / 窗口不够（如 60 个交易日差分不足）。
- `macro_state` 等状态标签只用于审计与回测分组，**不进入模型输入**。

## 4. 指标（13 个进入 evidence，1 个预留）

| 指标键 | 单位 | 频率 | 口径要点 |
|---|---|---|---|
| `pmi` | index | 月 | 制造业 PMI，当月末日 09:30 发布 |
| `cpi_yoy` / `ppi_yoy` | percent | 月 | 同比，次月 9–14 日 09:30 |
| `industrial_yoy` / `retail_yoy` | percent | 月 | 同比，次月 15–19 日发布会；1–2 月合并发布 |
| `gdp_yoy` | percent | 季 | 累计同比（初步核算），季后 15–20 日 |
| `m2_yoy` | percent | 月 | 同比，次月 10–15 日，常为傍晚发布 |
| `sf_flow_12m_yoy` | percent | 月 | 社融增量 12 个月滚动同比（源仅有增量，无存量） |
| `lpr_1y` | percent | 日 | 1 年期 LPR，20 日（节假日顺延）09:00 |
| `shibor_3m` | percent | 日 | 3 个月 SHIBOR，交易日 11:00 |
| `fdr007` | percent | 日 | 银银间 7 天回购定盘利率，交易日 11:30；源自 2025-11 起 |
| `lpr_1y_chg_12m` | bp | 日 | 近 12 个月变化（派生） |
| `shibor_3m_chg_60d` | bp | 日 | 近 60 个交易日变化（派生） |
| `m2_gdp_ratio` | ratio | 季 | M2 余额 / 滚动四季度 GDP（派生） |
| `policy_rate` | — | — | **预留未启用**：7 天逆回购无稳定公开历史接口，不以估计值填充 |

## 5. 防未来（look-ahead）实现要点

1. 每个观测都带 `publish_datetime` 与 `available_from`；`available_from` = 发布时刻 ≤ 当日 15:00（A 股收盘）
   且当日为交易日则当日，否则顺延到下一交易日。
2. 查询一律 `available_from ≤ as_of` 二分取最新 vintage；同日发布但 15:00 之后的（如傍晚公布的 M2）当日不可用。
3. 月度/季度值自 `available_from` 起向后填充，不插值、不回填。
4. 陈旧阈值：月度 50 天（略高于"月末→次月中发布"的自然间隔 46 天）、季度 120 天、日频 15 天（LPR 因每月重新报价放宽到 40 天），超阈值剔除并记 `stale`。
5. 全区间逐日断言 `available_date ≤ as_of`（见 `TestNoLookahead`）。

## 6. 已知数据缺口（不虚构、不插值）

- **工业增加值/社零 1–2 月合并期**：源表 `02月份` 为 NaN 且无 `01月份` 行，每年 1–3 月这两个指标按陈旧剔除，
  期间 `stale` 列出、`strategic_status` 不受影响（二者非核心）。
- **社融仅到 2026-04**（源滞后约半年）：2026-05 之后按陈旧剔除，列在 `stale`，不影响核心状态。
- **FDR007 自 2025-11-27 起**才有数据：此前列入 `not_started`，不计 `missing`。
- **历史月份的发布日多为保守兜底**（官方窗口上界，只会推迟不会提前）；2026 年逐期核实过的发布日记为
  `verified_actual`，其来源见 `docs/stage3_macro_interface_requirements.md` 附录B。
- `industrial.csv` 原始表自带 `发布时间` 列与期间错位一位（如 10 月数据标 10-01），**未采用**，发布时点一律按规则计算。
