# 第三阶段 2号（宏观数据与战略层状态感知）实验接口及数据需求说明

版本：**V1.1**｜日期：2026-11-29｜维护：2号 mdy｜分支：`dev/macro-strategic-state`
V1.0（8e47c9f）为接口提案；本版按组长 2026-11-29 口径调整落地，并随 V1.1 提交可运行模块与 2026-11-20 样例。
冻结不变项：资产代码 510300/511010/518880、日期 YYYY-MM-DD、初始资金 100 万、双边 0.03%、信号日=当月最后一个共同交易日、成交日=信号日下一交易日、`data/unified_returns.xlsx` 只读。
共享 schema：`interfaces/stage3_schema.py` 由1号统一维护，**本模块不修改**；对外结构沿用既有 `strategic/status/evidence`。

## 1. 与 V1.0 的差异（按组长口径逐条落地）

| 组长要求 | 本版落地 |
|---|---|
| 1. 宏观内部 CSV / 发布日历 / macro_state / macro_detail / 质量记录可保留 | 全部保留：`data/macro_monthly.xlsx`、`macro_daily.xlsx`、`macro_release_calendar.csv`、`macro_state_stage3.csv`、`macro_data_quality.csv` |
| 2. 不新增并行 `macro` 字段 | 对外只输出 `state_context.strategic`，无 `macro` 键，无并行字段 |
| 3. `strategic` 只含 `status` + `evidence`；status ∈ ok/partial/missing | 严格实现，并有测试断言顶层键与小写枚举 |
| 4. evidence 固定六字段 | `name, value, unit, observation_date, available_date, source`，多一个字段即测试失败 |
| 5. value 必须有限数值，未公布不得为 null | 未公布指标直接不入 evidence；保留其余已公布指标并降 `partial`；无可用证据 → `missing` + 空 `evidence` |
| 6. unit 枚举 | 百分比 `percent`、PMI `index`、利率变化 `bp`、比例 `ratio` |
| 7. source 枚举 | `official / media / synthetic`；本轮全部为 `official`（官方口径），网址与哈希留在发布日历与质量记录 |
| 8. 状态标签不进模型输入 | `macro_state` 及四维、`composite_regime` 只在 `macro_state_stage3.csv` 与 `get_macro_record()` 中，样例 JSON 内不含任何标签 |
| 9. 先给 2026-11-20 样例 + 分支 + 提交号 + 测试报告 | `macro_strategic/examples/strategic_2026-11-20.json`、`macro_strategic/TEST_REPORT.md`（38/38） |
| 10. 核对行数 3236 vs 3237 | 实测矩阵 **3236 行、2013-07-30 起，2013-07-29 不在表内**；宏观侧取消 3237 口径，严格对齐 3236（见 §6） |
| 补充：macro_state 可加 uncertain，核心缺失不得输出"中性" | 已加 `uncertain`，且核心缺失时增长维度直接 `uncertain`（不落"中性"） |
| 补充：release_date = 该行所用指标最大 available_from 且 ≤ date | 已实现并在构建时断言 `release_date ≤ as_of` |
| 补充：CSV 增加 missing 列 | 已加 `missing`，并另加 `stale`、`insufficient_window` 区分三类缺口 |
| 补充：每日整合 JSON 由5号集成脚本生成 | 2号只提供宏观 CSV + 信号日 strategic JSON，不再产出 3236 份整合文件 |
| 补充：宏观中文枚举、市场英文枚举独立命名空间 | 宏观内部 `扩张/中性/收缩/uncertain`，市场侧英文四值，互不复用 |
| 补充：海外指标默认关闭 | `us10y_real`、`dxy` 未纳入，仅留配置位说明 |

## 2. 指标体系（13 个进入 evidence，1 个预留）

| 指标键 | 含义 | 频率 | 单位 | 核心 | 发布规则 |
|---|---|---|---|---|---|
| pmi | 制造业 PMI | 月 | index | 是 | 当月末日 09:30（固定日程） |
| cpi_yoy | CPI 同比 | 月 | percent | 是 | 次月 9–14 日 09:30 |
| ppi_yoy | PPI 同比 | 月 | percent | 否 | 与 CPI 同场发布 |
| industrial_yoy | 规上工业增加值同比 | 月 | percent | 否 | 次月 15–19 日发布会（1–2 月合并） |
| retail_yoy | 社零同比 | 月 | percent | 否 | 同工增发布会 |
| gdp_yoy | GDP 累计同比（初步核算） | 季 | percent | 否 | 季后 15–20 日 |
| m2_yoy | M2 同比 | 月 | percent | 是 | 次月 10–15 日，多为傍晚 |
| sf_flow_12m_yoy | 社融增量 12 个月滚动同比（派生） | 月 | percent | 否 | 随社融发布 |
| lpr_1y | 1 年期 LPR | 日 | percent | 是 | 每月 20 日（节假日顺延）09:00 |
| shibor_3m | 3 个月 SHIBOR | 日 | percent | 否 | 交易日 11:00 |
| fdr007 | 银银间 7 天回购定盘利率 | 日 | percent | 否 | 交易日 11:30 |
| lpr_1y_chg_12m | LPR 近 12 个月变化（派生） | 日 | bp | 派生 | 同上，随报价可得 |
| shibor_3m_chg_60d | SHIBOR 近 60 个交易日变化（派生） | 日 | bp | 派生 | 同上 |
| m2_gdp_ratio | M2 余额 / 滚动四季度 GDP（派生） | 季 | ratio | 派生 | 取 M2 与 GDP 两者较晚可得日 |
| policy_rate | 7 天逆回购操作利率 | — | — | 预留 | **未启用**：无稳定公开历史接口，不以估计值填充 |

说明：
1. `sf_flow_12m_yoy` 用增量滚动同比代理"社融存量同比"，因为公开源只稳定提供月度增量。
2. `policy_rate` 预留未启用，政策维度改用 `lpr_1y` 的 90 天变化表征（LPR 是当期最重要的贷款定价政策利率，数据可得且可核）。
3. 股票/债券/黄金的传导解读（增长→股、通胀与实际利率→金债、政策与流动性→债）作为1号 Prompt 素材，由指标事实承担，不再额外输出状态标签。

## 3. 时点（point-in-time）与发布日历

1. **截断口径**：发布时刻 ≤ 当日 15:00（A 股收盘）且当日为交易日 → 当日可用；否则顺延到下一交易日。傍晚发布的 M2/社融一律顺延。
2. **保守兜底**（未逐期取证时启用，只会推迟不会提前）：
   PMI 当月末日 09:30；CPI/PPI 次月 14 日 09:30；工增/社零 次月 19 日 10:00；GDP 季后次月 21 日 10:00；
   M2/社融 次月 15 日 17:30；LPR 20 日 09:00。均取官方发布窗口的**上界**。
3. **已核实实际发布日**（2026 年官方日程表与官媒带时刻报道，来源见附录B）记为 `verified_actual`，
   其余记 `fallback_rule`，PMI 与日频利率记 `standing_schedule`；逐行标注在发布日历 `rule` 列。
4. **首发布冻结**：每指标×期间只保留一行；构建时若同一期间出现不同取值直接报错，不做静默覆盖。
5. **陈旧阈值**：月度 50 天（略高于"月末→次月中发布"的自然间隔 46 天，避免假阳性）、季度 120 天、日频 15 天（LPR 因每月重新报价放宽到 40 天）。超阈值剔除并记 `stale`，
   绝不把过期值当作当期值喂给模型。
6. **缺口三分类**：`not_started`（指标尚未开始发布，不计 missing）、`insufficient_window`（窗口不够，如 60 个交易日差分）、
   `stale`（有值但过期）、`missing`（应得而完全缺失）。
7. **不插值、不回填、不静默丢弃**；月度/季度值自 `available_from` 起向后填充至交易日，两次发布之间取值恒定。

## 4. 战略层状态识别 v1（内部审计与回测分组，不进模型输入）

输入均为截至 as_of 的点可得 vintage。记 Δ3(x) = 最新期 − 三期前。

- **增长（macro_state，枚举 扩张/中性/收缩/uncertain）**
  c1：PMI ≥ 50.5 → +1；≤ 49.5 → −1；否则 0
  c2：Δ3(PMI) ≥ +0.5 → +1；≤ −0.5 → −1；否则 0
  c3：Δ3(industrial_yoy) ≥ +0.5pp → +1；≤ −0.5pp → −1；否则 0
  s_g = c1+c2+c3；≥2 扩张、≤−2 收缩、其余中性；**PMI 缺失直接 uncertain，不输出"中性"**。
- **通胀（inflation_state）**：Δ3(CPI) ≥ +0.3pp → rising；≤ −0.3pp → falling；否则 stable；CPI 缺失 → uncertain。
  水平标志 cpi_level：≥3% high、<1% low、其余 moderate。
- **政策（policy_state）**：LPR 近 90 天变化 <0 → easing；>0 → tightening；=0 → neutral；缺失 → uncertain。
- **流动性（liquidity_state）**：Δ20(SHIBOR 3M) ≤ −20bp → ample；≥ +20bp → tight；否则 neutral；缺失 → uncertain。
- **投资钟复合（composite_regime）**：增长侧（s_g>0，或 s_g=0 且 PMI≥50）与通胀侧（Δ3(CPI)>0）交叉得 复苏/过热/滞胀/衰退；
  任一侧 uncertain 则整体 uncertain。
- 阈值（±0.5、±0.3pp、±20bp、90 天）为 v1 先验值，第4天做 ±0.25/±0.75 敏感性自检后升 v1.1。

## 5. 输出契约

### 5.1 每日状态表 `data/macro_state_stage3.csv`（2号主交付）
列：`as_of_date, macro_state, inflation_state, policy_state, liquidity_state, composite_regime, release_date, missing, stale, insufficient_window, strategic_status, evidence_count, growth_score, quality_flag`

- 行数 **3236**，`as_of_date` 与矩阵 3236 个交易日逐日同序（2013-07-30 ~ 2026-11-20）。
- 首列由 V1.0 的 `date` 更名为 `as_of_date`，与5号 schema 字段名一致，请集成脚本按此读取。
- `release_date` = 该行所用指标中最大 `available_from`，构建时断言 `≤ as_of_date`。
- `missing/stale/insufficient_window` 分号分隔，空表示无；三类互斥。
- `strategic_status` 与 JSON 的 `status` 完全一致；`quality_flag ∈ {verified, fallback_rule}` 表示行内是否含兜底发布规则。
- 禁止手写改数：由 `python -m macro_strategic.build_dataset` 从 `data/raw` 生成，内容哈希见质量记录。

### 5.2 信号日 strategic JSON（2号交付，模型唯一可见的宏观部分）
```json
{
  "as_of_date": "2026-11-20",
  "state_context": {
    "strategic": {
      "status": "ok",
      "evidence": [
        {"name": "pmi", "value": 49.3, "unit": "index",
         "observation_date": "2026-10-31", "available_date": "2026-11-02", "source": "official"}
      ]
    }
  },
  "macro_data_quality": {"release_date": "2026-11-20", "missing": [], "stale": ["sf_flow_12m_yoy"], "...": "..."}
}
```
- 模型只读 `state_context.strategic`；`macro_data_quality` 是给1号/5号做数据质量提示的元信息，不含状态标签。
- 每日整合 `MarketDataInput` JSON 由5号集成脚本统一生成（2号只出宏观 CSV + 信号日 JSON）。

### 5.3 函数接口（`macro_strategic/`）
- `get_strategic_context(as_of: str) -> {"strategic": {...}}`：唯一对外入口，as_of 严格 `YYYY-MM-DD` 且须为共同交易日。
- `get_macro_record(as_of) -> dict`：内部审计记录（四维状态、composite_regime、release_date、missing/stale、明细）。
- `strategic_json(as_of) -> dict`：上面 5.2 的完整文档。
- `get_state_table() / get_release_calendar() / get_quality()`：底稿读取。
- 命令行：`python -m macro_strategic.macro_interface --as-of 2026-11-20 --out <path>`。

## 6. 与回测时间轴对接

- 信号日 E（当月最后一个共同交易日）只用 `available_from ≤ E` 的 vintage；E 日收盘后决策、E+1 成交。
- **行数澄清（组长第 10 条）**：冻结矩阵实测 3236 行、2013-07-30 起，`2013-07-29` 不在表内；
  V1.0 写的"2013-07-29 暖启动行、3237 行"作废。宏观序列不设暖启动行，一律对齐 3236 个交易日；
  差分与均线所需的历史窗口通过保留 2012 年起的观测实现（不占矩阵行数）。若5号仍需暖启动行，请以其冻结口径为准再对齐。
- 首个正式信号日 2014-11-28：所需 3 个月差分与 60 日变化均已满足（2012 起保留历史）。
- 防未来：构建期逐行断言 + 测试期 3236 日逐条断言 `available_date ≤ as_of` 且 `observation_date ≤ available_date`。

## 7. 数据底稿与质量检查

| 文件 | 内容 |
|---|---|
| `data/raw/*.csv` + `raw_manifest.csv` | 原始快照（接口名、行数、抓取时间、sha256），只增不改 |
| `data/macro_monthly.xlsx` | 月度/季度首发布值：period、observation_date、publish_datetime、available_from、rule、unit、source |
| `data/macro_daily.xlsx` | 日频利率与派生变化量 |
| `data/macro_release_calendar.csv` | 逐期间发布日 + 规则类型 + 官方发布页 |
| `data/macro_state_stage3.csv` | §5.1 每日状态表（生成物） |
| `data/macro_data_quality.csv` | 指标覆盖区间、规则分布、内容哈希 |

自动质量检查（已实现，见 TEST_REPORT）：`available_from ≥ observation_date`；`release_date ≤ as_of`；
无重复期间、无空值、无未登记指标；枚举合法；`value` 有限；M2/GDP 量纲区间自检；两次重建哈希一致。

## 8. 采集方案与风险

- 主来源：国家统计局发布页与年度日程表、央行金融统计数据、中国货币网 LPR/SHIBOR/回购定盘；
  经 AKShare 镜像取数并留原始快照，网址见发布日历 `source_url`。
- 风险与对策：
  1. 历史月份发布时刻取证成本高 → 官方窗口上界兜底 + `rule` 标注，只会推迟不会提前；
  2. 源表缺 1–2 月合并值 → 该期按陈旧剔除并记 `stale`，不插值；
  3. 社融源滞后 → 超阈值剔除，非核心指标不影响 `status`；
  4. FDR007 起点 2025-11 → 之前 `not_started`，不计 missing；
  5. 官方改版/反爬 → 原始快照 + 清单哈希留痕，重抓后重跑构建即可复现。
- 合成数据只用于测试，标 `synthetic`，不入正式底稿。

## 9. 遗留问题与后续建议

1. 与5号最终确认 3236 行口径（本版已按 3236 实现；若5号仍保留 3237 暖启动行，需明确该行来源，不得凭空构造）。
2. `policy_rate` 若后续拿到稳定公开序列（如央行公开市场操作公告抓取），可启用并加入核心指标。
3. 阈值敏感性（第4天）：±0.25/±0.75、±0.15/±0.45pp、±10/±30bp，输出稳健性表供论文附录。
4. 海外指标（`us10y_real`、`dxy`）默认关闭，稳健性实验再开（T+1 可得，需另建发布日历）。
5. 建议5号 run_log 记录 `macro_state_stage3.csv` 与发布日历的内容哈希，保证宏观链条可追溯。

## 附录A：交付自检（对照统一交付要求）

1. **可运行代码**：`macro_strategic/`（sources / build_dataset / macro_loader / macro_state / macro_interface）+ `tests/test_macro_strategic.py`。
2. **输入输出字段及接口说明**：§2、§5、`macro_strategic/README.md`。
3. **测试结果**：38/38 通过，见 `macro_strategic/TEST_REPORT.md`。
4. **实验数据及结果文件**：`data/raw`、`data/macro_monthly.xlsx`、`macro_daily.xlsx`、`macro_release_calendar.csv`、`macro_state_stage3.csv`、`macro_data_quality.csv`、`examples/strategic_2026-11-20.json`。
5. **尚未解决的问题及建议**：§9。

## 附录B：发布规则核验来源

- 国家统计局 2026 年发布日程表（CPI 9–14 日、国民经济运行 15–19 日）：https://www.stats.gov.cn/sj/fbrc/bnxxfb/
- PMI 当月末日 09:30 实例：https://www.stats.gov.cn/sj/zxfbhjd/202608/t20260831_1965154.html 、https://www.stats.gov.cn/zwfwck/sjfb/202609/t20260930_1965449.html
- CPI/PPI 次月 9 日 09:30 实例：https://www.stats.gov.cn/sj/sjjd/202611/t20261109_1965796.html
- GDP 初步核算季后 15 日左右、最终核实隔年：https://www.stats.gov.cn/sj/zxfb/202610/t20261020_1965658.html
- LPR 每月 20 日、2024-07-22 起 09:00（此前 09:15）：https://www.gov.cn/lianbo/bumen/202407/content_6963922.htm 、https://www.chinamoney.org.cn/chinese/bklpr/
- M2/社融 次月 10–15 日且常见傍晚：https://www2.xinhuanet.com/fortune/20260914/06447ad39fda407a8da93deb2a607b64/c.html 、https://www.gov.cn/yaowen/liebiao/202610/content_7083276.htm
- SHIBOR 11:00：https://www.chinamoney.com.cn/chinese/bkshibor/ ；回购定盘 11:30：https://www.chinamoney.com.cn/english/bmkfrr/
