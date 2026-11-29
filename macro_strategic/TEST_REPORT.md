# 宏观与战略层模块测试报告（第三阶段 2号）

日期：2026-11-29　负责人：2号 mdy　模块版本：v1.1.0　分支：`dev/macro-strategic-state`
环境：Windows / Python 3.13.18 / pandas 3.1.1 / openpyxl 3.1.5（另在云主机 Python 3.12.11 复跑通过）
命令：仓库根目录 `python tests/test_macro_strategic.py`
结果：**Ran 38 tests — OK（38/38 通过，0 失败 0 错误），耗时约 7 秒**

## 一、用例覆盖

| 组 | 用例 | 核验点 |
|---|---|---|
| TestCalendarAlignment | 3 | 交易日历=矩阵 3236 行、2013-07-30~2026-11-20、**不含 2013-07-29**；状态表与矩阵逐日同序同值、无重复；全行 `release_date ≤ as_of_date` |
| TestStrategicContract | 9 | 顶层只有 `strategic` 且只含 `status/evidence`；中文状态标签与 `macro_state` 等键**未泄漏**进 payload；status 枚举；evidence 恰为六字段；名字已登记且唯一、顺序固定；`value` 为有限数值且非 bool；`unit/source` 枚举；`unit` 与配置一致；日期严格 `YYYY-MM-DD` 且是合法日历日 |
| TestNoLookahead | 6 | **全区间 3236 个交易日逐日断言** `available_date ≤ as_of` 且 `observation_date ≤ available_date`；CPI 11-09 发布切换点（11-06 用 9 月 / 11-09 用 10 月）；M2 傍晚发布顺延（11-13 用 9 月 / 11-16 用 10 月）；PMI 月末遇周末顺延（10-30 用 9 月 / 11-02 用 10 月）；LPR 09:00 当日可得；`release_date` = 该行 evidence 的最大 `available_date` |
| TestStatusSemantics | 4 | 2013-07-30（LPR 未启动）为 `partial` 且仍有证据；样例为 `ok`；`strategic_status` 纯函数三分支（[]→missing、仅 pmi→partial、全核心→ok）；空面板 → `missing` + 空 evidence |
| TestStaleAndWindow | 3 | 社融 2026-04 后按陈旧剔除（进 `stale`、不进 evidence）；2013-07-30 的 `shibor_3m_chg_60d` 记 `insufficient_window` 而非 `missing`；LPR 两次报价之间（11-09、11-13）不得判陈旧 |
| TestStrictDate | 2 | 13 类非法 as_of（含空格、斜杠、非补零、全角数字、int、None、date 对象）抛 ValueError；非交易日（2026-11-21、2013-07-29、2013-07-28）抛 ValueError |
| TestDerivedMath | 5 | LPR 12 个月变化、SHIBOR 60 个交易日变化用独立公式复算（误差 <1e-9）；M2/滚动四季度 GDP 由原始表逐季复算（误差 <1e-4）；社融 12 个月滚动同比由原始增量复算；M2/GDP 量纲自检（1.5~3.5，防亿元与万亿元混用） |
| TestFilesAndFrozenSample | 5 | 发布日历列齐全、`available_from ≥ observation_date`、rule 取值合法；质量记录覆盖全部启用指标；`.json` 样例与接口输出逐字节一致；样例可 `allow_nan=False` 序列化；`interfaces/stage3_schema.py` 未被本模块改写（不存在或不含本模块引用） |

## 二、2026-11-20 样例（`macro_strategic/examples/strategic_2026-11-20.json`）

`status = ok`，13 条 evidence，`release_date = 2026-11-20`，`stale = [sf_flow_12m_yoy]`，`missing = []`：

| name | value | unit | observation_date | available_date |
|---|---|---|---|---|
| pmi | 49.3 | index | 2026-10-31 | 2026-11-02 |
| cpi_yoy | 0.7 | percent | 2026-10-31 | 2026-11-09 |
| ppi_yoy | 5.7 | percent | 2026-10-31 | 2026-11-09 |
| industrial_yoy | 4.8 | percent | 2026-10-31 | 2026-11-16 |
| retail_yoy | 0.4 | percent | 2026-10-31 | 2026-11-16 |
| gdp_yoy | 4.6 | percent | 2026-09-30 | 2026-10-20 |
| m2_yoy | 7.1 | percent | 2026-10-31 | 2026-11-16 |
| lpr_1y | 3.0 | percent | 2026-11-20 | 2026-11-20 |
| shibor_3m | 1.4 | percent | 2026-11-20 | 2026-11-20 |
| fdr007 | 1.37 | percent | 2026-11-20 | 2026-11-20 |
| lpr_1y_chg_12m | 0.0 | bp | 2026-11-20 | 2026-11-20 |
| shibor_3m_chg_60d | -3.0 | bp | 2026-11-20 | 2026-11-20 |
| m2_gdp_ratio | 2.4649 | ratio | 2026-09-30 | 2026-10-20 |

要点：10 月 CPI/PPI 于 11-09 09:30 发布、10 月工增与社零于 11-16 发布、10 月 M2 因傍晚发布顺延至 11-16、
11-20 当日 09:00 的 LPR 与 11:30 的 FDR007 当日可用，全部落在 as_of 之前，无未来数据。
社融仅到 2026-04（距 as_of 200 天）按陈旧剔除，因此不在 evidence 内，`status` 仍为 `ok`（社融非核心）。

## 三、全区间自检结果

| 项目 | 结果 |
|---|---|
| 每日状态表行数 | 3236（2013-07-30 ~ 2026-11-20，与矩阵逐日同序） |
| `strategic_status` 分布 | ok 3180（98.3%）、partial 56（1.7%）、missing 0 |
| 内部 `macro_state` 分布 | 中性 2108、扩张 601、收缩 527、uncertain 0 |
| 内部四维分布 | 通胀 rising 1172 / falling 1120 / stable 944；政策 neutral 1980 / easing 981 / tightening 156 / uncertain 119；流动性 neutral 2483 / ample 386 / tight 347 / uncertain 20 |
| `composite_regime` 分布 | 过热 900、复苏 845、衰退 753、滞胀 738 |
| 防未来 | 3236 日 × 全部 evidence 逐条断言通过，0 例泄漏 |
| 内容哈希（可跨机器复现） | 月度底稿 `17e126ad4e97`、日频底稿 `bd471040123d`、状态表 `d7bf760dbb1f`、发布日历 `0ee1cb72e1c7` |
| 连续两次重建 | 四项哈希完全一致（xlsx 按规范化 CSV 内容计算哈希，规避压缩包时间戳） |

`partial` 的 56 天全部落在 2013-07-30 ~ 2013-10-24：LPR 当时尚未启动（`not_started`），核心指标不全但 PMI/CPI/M2 等证据齐备，
因此按 `partial` 输出，不伪造 LPR 值。2013-10-25 LPR 启动后全区间 `ok`。
月度陈旧阈值取 50 天而非 45 天：月末值到次月中发布自然间隔约 46 天，45 天会在每次 M2 发布前产生 1–2 天假阳性
（实测 60 天/年量级），改 50 天后这类假阳性消失，真正缺月（年龄 ≥60 天）仍会被剔除。

## 四、行数分歧的澄清（组长第 10 条）

- 冻结矩阵 `data/unified_returns.xlsx`「日收益率矩阵」实测 **3236 行、2013-07-30 ~ 2026-11-20**，
  且 `2013-07-29` **不在该表中**（脚本断言 `assertNotIn(2013-07-29)`）。
- 因此 V1.0 说明中的"2013-07-29 暖启动行 / 3237 行"**不成立**：宏观侧不再设 3237 行，也不存在进入整合的暖启动行；
  所有宏观序列一律对齐这 3236 个交易日。
- 差分/均线所需的历史窗口通过保留 2012 年起的观测实现（`keep_from = 2012-01-01`），不占用矩阵行数。

## 五、已知缺口与处理

1. 工业增加值/社零 1–2 月合并期源表缺 `02月份` 值，每年 1–3 月按陈旧剔除（`stale`），不影响核心状态。
2. 社融仅到 2026-04；2026-05 起按陈旧剔除，待源更新后重跑 `sources` + `build_dataset` 即可。
3. FDR007 自 2025-11-27 起才有数据，此前为 `not_started`（不计 missing）。
4. 历史月份发布日多为保守兜底（官方窗口上界），仅 2026 年逐期核实为 `verified_actual`；
   兜底只会推迟可得时点，不会提前，因此不影响防未来结论，但会低估信息可得速度。
5. 原始 `industrial.csv` 的 `发布时间` 列与期间错位一位，未采用。
6. `policy_rate`（7 天逆回购）无稳定公开历史接口，保留配置位但未启用，不以估计值填充。

## 六、复跑方式

```bash
python -m macro_strategic.sources        # 仅在需要更新原始数据时（联网）
python -m macro_strategic.build_dataset  # 离线重建底稿与状态表
python -m macro_strategic.macro_interface --as-of 2026-11-20 --out macro_strategic/examples/strategic_2026-11-20.json
python tests/test_macro_strategic.py
```
