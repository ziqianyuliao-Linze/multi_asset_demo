# 第三阶段 2号（宏观数据与战略层状态感知）实验接口及数据需求说明

版本：V1.0｜日期：2026-11-29（第1天交付）｜维护：2号 mdy
代码基线：main（86d66ca，PR #8 合并后）。对齐文件：5号 `docs/stage3_interface_requirements.md` V1.0 §2.2。
冻结不变项：资产代码 510300/511010/518880、日期 YYYY-MM-DD、初始资金 100 万、双边 0.03%、信号日=当月最后一个共同交易日、成交日=信号日下一交易日、`data/unified_returns.xlsx` 只读。
扩展原则（沿用5号文）：`interfaces/data_schema.py` 已有字段一律不改；新增字段一律 NotRequired；新增字段集中放入新文件 `interfaces/stage3_schema.py`；公共字段变更须1号在 PR 中确认。

## 1. 战略层指标体系与发布规则（已逐条核验，来源见附录B）

| 指标键 | 含义 | 频率 | 来源 | 发布规则（核验后） | 时点可得规则 available_from | 核心 |
|---|---|---|---|---|---|---|
| pmi | 制造业PMI | 月 | 国家统计局 | 当月最后一日 09:30 | 发布日当日（09:30 早于收盘） | 是 |
| cpi_yoy | CPI 同比 | 月 | 国家统计局 | 次月 9–14 日 09:30（按年日程表） | 发布日当日 | 是 |
| ppi_yoy | PPI 同比 | 月 | 国家统计局 | 与 CPI 同场发布 | 发布日当日 | 否 |
| industrial_yoy | 工业增加值同比 | 月 | 国家统计局 | 次月 15–19 日发布会；1–2 月合并于 3 月发布 | 发布日当日；1–2 月合并值两月同值，不插值 | 否 |
| gdp_yoy | GDP 当季同比（初步核算） | 季 | 国家统计局 | 季后 15–20 日发布会 | 发布日当日；只用初步核算，禁用隔年最终核实数 | 否 |
| m2_yoy | M2 同比 | 月 | 中国人民银行 | 次月 10–15 日，不定时、常见傍晚发布 | 发布时刻 ≤15:00 当日可得，否则下一交易日 | 否 |
| sf_yoy | 社融存量同比 | 月 | 中国人民银行 | 与 M2 同场发布 | 同 m2_yoy | 否 |
| policy_rate | 7天逆回购操作利率 | 事件（每日公告） | 央行公开市场业务公告 | 交易日早间公告（约 09:20） | 公告日当日 | 是 |
| lpr_1y | 1年期LPR | 月 | 全国银行间同业拆借中心 | 每月 20 日（节假日顺延）09:00（2024-07-22 起；此前 09:15） | 发布日当日 | 是 |
| shibor_3m | 3个月SHIBOR | 日 | 中国货币网/SHIBOR官网 | 交易日 11:00 | 当日 | 否 |
| fdr007 | 银银间7天回购定盘利率 | 日 | 中国货币网 | 交易日 11:30 | 当日 | 否 |
| dr007 | 存款类机构7天质押回购加权利率 | 日 | 中国货币网 | 当日约 17:00（日报 22:00–22:30 更新） | 下一交易日 | 否 |

可选扩展（默认关闭，第1天讨论决定是否开启）：mlf_1y（操作日不固定，一律按实际公告日入库）、us10y_real 与 dxy（FRED/ICE，T+1 可得，用于黄金海外驱动稳健性对照）。
指标键命名沿用5号示例风格（snake_case）；`macro_indicators` 只放 as_of 当日已公布值，未公布键不出现或置 null 并记 missing（二选一在第1天确认，默认置 null+missing）。

## 2. 时点（point-in-time）与发布日历

1. **首发布冻结**：每个指标×期间只保留首次发布值（vintage），入库后不改；GDP 只取初步核算。严禁用修订值回填历史（5号文硬约束）。
2. **发布日历** `data/macro_release_calendar.csv`：列 `indicator,period,release_datetime,available_from,source_url`。release_datetime 为官网/官媒实际发布时刻；available_from 按 §1 规则换算（≤15:00 当日，否则下一交易日；下一交易日用 `data_processing.get_trading_calendar()`）。
3. **保守兜底规则**（仅当实际发布时刻取证缺失时启用，并在 data_quality 标注 fallback_rule）：CPI/PPI=次月15日；工业=次月20日；GDP=季后20日；M2/社融=次月16日；PMI=当月末日；LPR=20日顺延规则。兜底只会推迟可得时点，不会造成未来数据。
4. **对齐**：月度/季度值自 available_from 起向后填充至交易日（5号文规则），两次发布之间状态分段恒定；as_of 信号日只使用 available_from ≤ as_of 的 vintage。
5. **缺失语义**：不插值、不回填、不静默丢弃；缺失键进 `data_quality.missing`；窗口不足（如 3 个月差分历史不够、20 日均值历史不够）进 `data_quality.insufficient_windows`，与第二阶段 null 语义一致。
6. **采集窗口**：月度/事件 2013-01 起（保证 2013-07 起 3 个月差分可用）；日度 2013-01 起（shibor 全历史；fdr007/dr007 自其实际发布起点，起点前对应明细维度置 null 并记原因，不影响核心状态）。

## 3. 战略层状态识别方法 v1（规则透明、可复算，阈值全部入配置常量）

输入均为截至 as_of 的首发布 vintage。记 Δ3(x) = x 最新期 − x 三期前（月度指标；季度指标不参与差分）。

- **增长合成（决定 macro_state，枚举沿用5号表：扩张/中性/收缩）**
  c1 = +1 若 pmi ≥ 50.5；−1 若 pmi ≤ 49.5；否则 0
  c2 = +1 若 Δ3(pmi) ≥ +0.5；−1 若 ≤ −0.5；否则 0
  c3 = +1 若 Δ3(industrial_yoy) ≥ +0.5pp；−1 若 ≤ −0.5pp；否则 0（industrial 缺失时 c3=0 并记 missing）
  s_g = c1+c2+c3；**macro_state = 扩张（s_g ≥ 2）／收缩（s_g ≤ −2）／中性（其余）**。
  阈值依据：PMI 50 荣枯线 ±0.5 缓冲带避免噪声翻转；0.5pp 为月度景气常见变动量级。第4天做 ±0.25/±0.75 敏感性自检。
- **通胀维度（明细字段 inflation_state）**：Δ3(cpi_yoy) ≥ +0.3pp → rising；≤ −0.3pp → falling；其余 stable。水平标志 cpi_level：≥3% high、<1% low、其余 moderate（供1号 Prompt 描述金/债逻辑）。
- **政策维度（policy_state）**：近 90 天 policy_rate 与 lpr_1y 变动合计（bp）<0 → easing；>0 → tightening；否则 neutral；近 90 天有降准公告 → easing（事件表 `data/macro_events.csv`）。
- **流动性维度（liquidity_state）**：Δ20(shibor_3m)（20 个交易日变化，bp）≤ −20 → ample；≥ +20 → tight；其余 neutral。明细附 spread_fdr007 = mean20(fdr007) − policy_rate（bp，fdr007 可得时）。
- **投资钟复合（明细字段 composite_regime）**：growth_side = 扩张（s_g>0，或 s_g=0 且 pmi≥50）否则收缩；inflation_side = rising（Δ3(cpi_yoy)>0）否则 falling；四象限：复苏/过热/滞胀/衰退。
- **核心缺失语义**：核心指标 = pmi、cpi_yoy、policy_rate、lpr_1y（lpr_1y 自其启动日 2013-10-25 起纳入核心；启动前政策维度仅用 policy_rate 计算，lpr 列空但不记 missing、不判缺失）。任一核心缺失 → `data_quality.sufficient=False` + reasons；**提案**：macro_state 枚举增加 `uncertain`（与3号 market_state 的 uncertain 对齐），待1号/5号第1天确认；确认前的过渡规则：macro_state 输出"中性"但 sufficient=False，1号 Prompt 必须先查 sufficient，缺失核心时不得把该状态当真实中性使用。回测区间内核心数据完整，此分支仅为防御。

## 4. 输出契约（对齐5号 §2.2，新增字段走 stage3_schema）

### 4.1 每日状态表 `data/macro_state_stage3.csv`（2号主交付）
列：`date,macro_state,gdp_yoy,industrial_yoy,pmi,cpi_yoy,ppi_yoy,m2_yoy,sf_yoy,policy_rate,lpr_1y,shibor_3m,fdr007,dr007,release_date,missing`
- date 覆盖 2013-07-29（暖启动日）至矩阵末日 2026-11-20 的全部共同交易日（3237 行，与5号文口径一致）。
- 指标列 = 该日可得的首发布值（未公布/缺失为空），单位：%（PMI 为指数点），利率类为年化%。
- **release_date 定义（提案，待5号确认）**：该行所用各 vintage 的 available_from 的最大值（≤ date），即该行信息截止日；逐指标发布时刻见发布日历 csv 与 JSON 明细。
- missing = 该日应得而缺失的指标键，分号分隔；无缺失为空串。
- 禁止手写改数：csv 由脚本从冻结底稿生成，附 sha256 前12位入质量记录。

### 4.2 信号日 JSON（参照 data_processing/examples 格式）
每个信号日一份 `data_processing/examples/macro_state_<as_of>.json`，五字段与5号表逐字一致：
`as_of_date, macro_state, macro_indicators{...}, release_date, data_quality{missing, source, insufficient_windows, sufficient, reasons, fallback_rule, sha256_12}`
另附可选明细块 `macro_detail`（见 4.3），含各维度状态、composite_regime、s_g 分量、indicator_vintages{indicator: {period, release_datetime, available_from}}。
**每日整合 MarketDataInput JSON 的分工（提案，待5号确认）**：2号提供 macro csv＋信号日 macro JSON；每日"market+macro"整合 JSON 由5号集成脚本统一生成（避免 3237 份重复文件与双源不一致）。若组内决定由2号生成，2号以脚本批量产出，接口不变。

### 4.3 新增 schema 提案 `interfaces/stage3_schema.py`（全部 NotRequired 挂载，待1号 PR 确认）
- `MacroDetail(TypedDict)`：inflation_state: str；cpi_level: str；policy_state: str；liquidity_state: str；composite_regime: str；growth_score: int；spread_fdr007: float | None；indicator_vintages: dict
- `MacroBlock(TypedDict)`：macro_state: str；macro_indicators: dict；release_date: str；macro_data_quality: dict；macro_detail: NotRequired[MacroDetail]
- 挂载点：`MarketDataInput` 与 `ModelInput` 增加 `macro: NotRequired[MacroBlock]`（以扩展 TypedDict 继承方式实现，不改原文件已有字段）。
- 枚举值：macro_state ∈ {扩张, 中性, 收缩, (uncertain 待确认)}；明细维度枚举见 §3（英文小写，与3号 market_state 命名空间分离，互不混用）。

### 4.4 函数接口（2号模块 `macro_strategic/`，第2天实现）
- `get_macro_state(as_of_date, path=None) -> dict`：§4.2 五字段＋macro_detail；as_of 严格 YYYY-MM-DD 且须为共同交易日（复用第二阶段校验语义）。
- `get_macro_dataset(path=None) -> DataFrame`：每日状态表内存版。
- `get_release_calendar(path=None) -> DataFrame`；`get_macro_events(path=None) -> DataFrame`。
- 命令行：`python -m macro_strategic.macro_interface --as-of 2026-10-30` 生成信号日 JSON 示例。

## 5. 数据底稿文件与质量检查

| 文件 | 内容 |
|---|---|
| data/macro_monthly.xlsx | 期间×指标首发布值（含 period、release_datetime 列来源日历关联） |
| data/macro_daily.xlsx | shibor_3m、fdr007、dr007 日度序列 |
| data/macro_events.csv | policy_rate/lpr_1y/降准 变动事件：announce_date, effective_date, indicator, old, new, source_url |
| data/macro_release_calendar.csv | §2.2 列结构 |
| data/macro_state_stage3.csv | §4.1 每日状态表（生成物） |

质量检查（脚本自动，记录入 TEST_REPORT）：期间连续性（1–2 月合并标记）、release_datetime 单调与 ≤ 对应 available_from、available_from ≤ 使用日（防未来）、vintage 首发布冻结哈希、缺失/不足标记完整、csv 与底稿逐格一致、利率单位与量纲（bp/% 换算单测）。
取证要求：每条 release_datetime 附 source_url（官网发布页或官媒带时刻转载）；取证缺失才允许兜底规则并打标。

## 6. 与回测时间轴对接

- 信号日 E（月末最后共同交易日）：macro_state(E) 仅用 available_from ≤ E 的 vintage；E 日收盘后决策、E+1 成交，宏观信息不晚于 E 日收盘可得（傍晚发布的 M2 等已按下一交易日规则顺延，不会泄漏）。
- 首个正式信号日 2014-11-28：所需 3 个月差分自 2013-01 采集即可满足；2013-07-29 暖启动行 macro 仅作存档，不参与决策。
- 防未来测试（第2天）：构造"把某 vintage 的 release_datetime 改晚/改早"的合成用例（synthetic_test 标记），断言状态与 csv 行随之变化/不变；全区间逐日断言 release_date ≤ date。

## 7. 第1天 18:00 需组内确认的清单

1. 1号：macro_state 是否加 `uncertain`；stage3_schema 三个 TypedDict 与挂载点；Prompt 中宏观块格式（建议：macro_state＋四维明细＋composite_regime＋不超过 6 条 key_evidence 式指标摘录）。
2. 5号：release_date 单值定义（§4.1 提案）；csv 增加 missing 列；每日整合 JSON 的生成方（§4.2 提案）；3237 行含暖启动日确认。
3. 3号：macro 与 market_state 枚举命名空间分离确认（中文宏观三/四值 vs 英文市场四值）。
4. 全体：可选海外指标块（us10y_real、dxy）是否开启（默认关闭，仅稳健性对照）。
未确认项不阻塞2号第2天开发：按本文默认提案实现，确认后仅改配置/枚举映射。

## 8. 采集方案与风险

- 主来源：国家统计局官网发布页与年度日程表、央行官网金融统计/公开市场公告、中国货币网 LPR/Shibor/定盘/回购日报；官媒带时刻转载作佐证。
- 加速器候选：AKShare 宏观接口（函数名与字段第2天逐一核验后才允许入库；未核验前不得作为来源）。
- 风险与对策：央行发布时刻不规则→一律实际时刻入库＋兜底打标；fdr007/dr007 历史起点晚于回测起点→明细维度 null+原因，核心状态不受影响；官网反爬/改版→官媒佐证＋人工取证留痕；5天周期内采集量大→第2天先完成 2013–2016 与 2024–2026 两端＋中间抽样校验，第3天补全。
- 合成数据仅用于测试，文件名/字段标 synthetic_test，不入正式底稿（沿用协作规范）。

## 9. 尚未解决的问题及后续建议

1. macro_state 核心缺失时的枚举语义待确认（§3 过渡规则已定义，不阻塞）。
2. 阈值（±0.5、±0.3pp、±20bp、90 天）为 v1 先验值，第4天敏感性自检后出 v1.1；建议论文中报告阈值稳健性表。
3. 投资钟复合状态仅作假设生成器供1号 Prompt 使用，不直接决定权重；避免规则层与模型层职责混淆。
4. 宏观状态对资产的传导解释（增长→股、通胀/实际利率→金/债、政策/流动性→债）写入1号 Prompt 素材，由2号提供指标说明文档（第2天交付）。
5. 建议5号 run_log 记录 macro csv 与发布日历的 sha256_12，保证宏观链条可追溯（与第二阶段矩阵哈希同机制）。

## 附录A：第1天交付自检（对照统一交付要求）

1. 可运行代码：第1天节点为接口与数据需求说明（本文）＋ schema 提案；可运行模块第2天 20:00 前交付（节点要求）。
2. 输入输出字段及接口说明：§1/§4。
3. 测试/运行记录：第2天随模块提交；本文 §6 给出测试设计。
4. 实验数据及结果文件：底稿文件结构 §5，数据第2–3天入库。
5. 尚未解决的问题及建议：§9。

## 附录B：发布规则核验来源

- 国家统计局 2026 年发布日程表：https://www.stats.gov.cn/sj/fbrc/bnxxfb/ （CPI 行 9–14 日、国民经济运行 15–19 日）
- PMI 当月末日 09:30 实例：https://www.stats.gov.cn/sj/zxfbhjd/202608/t20260831_1965154.html 、https://www.stats.gov.cn/zwfwck/sjfb/202609/t20260930_1965449.html
- CPI/PPI 次月 9 日 09:30 实例：https://www.stats.gov.cn/sj/sjjd/202611/t20261109_1965796.html
- GDP 初步核算季后 15 日左右、最终核实隔年：https://www.stats.gov.cn/sj/zxfb/202610/t20261020_1965658.html
- LPR 20 日 09:00（2024-07-22 起由 09:15 调整）：https://www.gov.cn/lianbo/bumen/202407/content_6963922.htm 、https://www.chinamoney.org.cn/chinese/bklpr/
- M2/社融 次月 10–15 日且常见傍晚：https://www2.xinhuanet.com/fortune/20260914/06447ad39fda407a8da93deb2a607b64/c.html 、https://www.gov.cn/yaowen/liebiao/202610/content_7083276.htm
- SHIBOR 11:00：https://www.chinamoney.com.cn/chinese/bkshibor/ ；定盘 11:30：https://www.chinamoney.com.cn/english/bmkfrr/ ；DR007 约 17:00/日报 22:00：https://www.chinamoney.org.cn/chinese/mtdexdaily/?tab=2