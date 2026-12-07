# Stage5 大模型决策机制分析（2号 · 第六阶段补充研究）

基于第五阶段冻结结果包 `stage5_live_2015-2026` 的 540 条真实模型决策，做离线决策机制分析。
**不调用 API、不改冻结数据、不改核心代码**，全部读取包内已完成记录。

> **冻结包必须先解压**。所有脚本只接受解压后的目录，不接受 `.zip`：
> `unzip stage5_live_2015-2026.zip -d stage5_live_2015-2026`（Windows：`Expand-Archive stage5_live_2015-2026.zip -DestinationPath .`）
> 直接把 zip 路径传给 `--package` 会立刻报错并给出解压命令。

## 1. 目录与依赖

```
analysis/stage5_decision_mechanism/
├── decision_mechanism_analysis.py   # 主分析：装载 → 完整性检查 → 表0–表12b
├── make_charts.py                   # 6 张图
├── build_deliverables.py            # xlsx（19 sheet）+ docx 报告（含表13 数字核对）
├── integrity_check.py               # 独立复核：结构/指纹/合计/成本 + 主表 56 列逐字段比对
├── run_all.sh                       # 一键四步 + 归档 + 日志
├── README.md
└── deliverables/                    # 归档：最终 CSV / xlsx / docx / png / 案例 md / 运行日志
```

依赖：Python 3.10+，`pandas`、`numpy`、`scipy`、`openpyxl`、`python-docx`、`matplotlib`。
中文图需要系统字体 `Noto Sans CJK SC`（脚本按字体名匹配，匹配不到会退回默认字体）。

## 2. 复现步骤（先解压，再四步，块内可直接复制）

```bash
# 前置：解压冻结包（脚本不读 zip）
unzip stage5_live_2015-2026.zip -d stage5_live_2015-2026

# 变量：PKG=解压后的冻结包目录，OUT=独立输出目录
PKG=/path/to/stage5_live_2015-2026
OUT=./deliverables

# ① 装载 + 数据完整性检查 + 表0～表12b
python3 decision_mechanism_analysis.py --package "$PKG" --outdir "$OUT"

# ② 独立复核（结构/指纹/合计/成本 + 主表 56 列逐字段；产出表0c/0d）
python3 integrity_check.py --package "$PKG" --dir "$OUT"

# ③ 6 张图（写入 $OUT）
python3 make_charts.py --dir "$OUT"

# ④ 统计表 + 报告（读取 $OUT 的中间产物，输出到 $OUT；xlsx 含表0c）
python3 build_deliverables.py --dir "$OUT" --outdir "$OUT"
```

一键版本：`bash run_all.sh <解压后的冻结包目录> <输出目录>`，四步串行并全程写入 `run_log.txt`。

三个脚本的输入输出全部由参数决定，**不依赖脚本所在目录**：

| 脚本 | 参数 | 含义 |
|---|---|---|
| `decision_mechanism_analysis.py` | `--package` | 解压后的冻结包目录（只读，不接受 zip） |
| | `--outdir` | 中间产物与统计表输出目录 |
| `make_charts.py` | `--dir` | 读取中间产物、写入图片的目录 |
| `build_deliverables.py` | `--dir` | 中间产物所在目录 |
| | `--outdir` | xlsx/docx 输出目录（可与 `--dir` 不同） |
| `integrity_check.py` | `--package` / `--dir` | 解压目录 / 结果目录（同时在此目录查找 `decisions_master.csv`） |

## 3. 完整性检查口径（与代码实际范围一一对应）

`stats_0_完整性检查.csv` 共 **18 项**：

| 类别 | 项数 | 具体内容 |
|---|---|---|
| 样本结构 | 5 | 540 条记录、135 个共同信号日、日期×组无重复、每日期 A–D 齐备、每组 `cycle_index` 为 1–135 连续且唯一 |
| 合计约束 | 3 | raw / eff / 权重三资产逐期合计与 1 的最大偏差（阈值 1e-9） |
| 数据包指纹 | 3 | 文件数 571、文件总字节 35,080,379、**目录树哈希与固定期望值全等** |
| 字段覆盖 | 3 | `fb_vol20` 270 条、`fb_ret20` 405 条、`trade_cost` 540 条 |
| 成本核验 | 4 | A/B/C/D 四组 `Σtrade_cost` 与 `metrics_*.json` 的 `total_cost` 差 ≤1e-6 |

**指纹判定方式**：把解压目录按「相对路径\tSHA-256\t字节」排序成清单求 SHA-256，与冻结数据的固定期望值
`664950cdaebcf91e6b5c8e9ea7ed025d95e6d236447e04aeaed3ca74b6452265` 逐字符全等比对，**不用文件数近似判断**。
任何文件增删或内容改动都会使该值变化并判 FAIL。

`stats_0c_主表核对.csv` / `stats_0d_主表核对汇总.json`：独立复核脚本对 `decisions_master.csv` 的 **全部 56 列 × 540 行 = 30,240 个单元格**逐格比对冻结包重算结果，
覆盖标识与日期（`signal_date`、`trade_date`、`cycle_index`、`group`）、模型状态与置信度（`model_state`、`system_label`、`confidence`）、
反馈字段（`fb_dd`、`fb_mdd`、`fb_vol20`、`fb_ret20`、`trig_dd/vol/corr`）、交易成本（`trade_turnover`、`trade_cost`），
以及预算、权重、偏差、风险贡献、环比调整等全部数值列。

## 4. 口径（必读）

- **样本**：540 条 = 135 个共同信号日 × A/B/C/D 四组。四组同日面对同一市场信息，**非独立观测**；组间比较按配对处理（有效独立观测 135 期、环比 134 期），合并样本相关系数（n=540）只作描述、不报 p 值。
- **raw / eff / weights**：`raw = decision.risk_budget`（0.01 网格）；`eff = smoothed_risk_budget = 0.5×上期生效 + 0.5×本期 raw`（源码 `risk_integration.py decision_to_weights`）；`weights = target_weights`（求解器输出）。
- **两个调整幅度指标**：指标A「原始预算环比」`Σ|raw_t − raw_{t−1}|`；指标B「模型意图强度」`Σ|raw_t − eff_{t−1}|`。由于 0.5 平滑，恒有 `Δeff_L1 = 0.5 × 意图强度`。报告统一用指标A，表10 同时列指标B。
- **战略/战术状态**：包内无原生分类标签（`state_context` 只有 `status=ok` + 证据数值），报告用代理条件（PMI≥50、LPR12月变动<0、SHIBOR60日变动<0、动量>0 且价>120日均线、年化波动≥25%），是分析口径而非模型原生输出。
- **反馈回撤**：`current_drawdown/max_drawdown` 基于含预热期的全历史 NAV（台账自 2013-07-30），与评估期（2015-09-01 起）口径不同，引用不可混用。
- **字段修正**：`fb_vol20 = feedback.portfolio_volatility.d20`（仅 C/D，270 条）；`trade_cost = trade.cost_amount`（540 条）。四组成本合计与 `metrics_*.json` 的 `total_cost` 逐一吻合。
- **统计口径**：块 bootstrap 块长 12 期（≈一年，与 3 号换手成本检验同口径），表12b 给出 6/12/24 期敏感性；Wilcoxon 假设样本独立，本数据为时间序列、未处理自相关，仅作方向一致性辅助参考，区间与 p 值以块 bootstrap 为准。

## 5. 产出清单

| 文件 | 内容 |
|---|---|
| `stats_0_完整性检查.csv` | 18 项结构/指纹/合计/字段/成本检查 |
| `stats_0b_包指纹.json` | 目录树哈希、文件数、字节数（目录口径） |
| `stats_0c_主表核对.csv` | 主表 56 列逐列核对（比对条数、不一致条数、最大差、首个不一致位置） |
| `stats_0d_主表核对汇总.json` | 主表核对汇总（行×列、总单元格、不一致数、字段覆盖清单、结论） |
| `decisions_master.csv` | 540×56 决策主表（含修正后的 fb_vol20 / trade_cost） |
| `stats_1`–`stats_12` | 表1–表12（状态、交叉、代理、相关、逐期差异、调整幅度、触发响应、三环节、意图强度、D组距离、配对检验） |
| `stats_12b_块长敏感性.csv` | 块长 6/12/24 期的稳健性 |
| `stats_13_报告数字核对.csv` | 报告硬编码数字 vs 最新计算（101 项，全 PASS 才出报告） |
| `2号_决策差异统计表_20261205.xlsx` | 19 个 sheet（说明 + 表0 + 表0c + 主表 + 表1–12b + 表13） |
| `2号_大模型决策机制分析报告_20261205.docx` | 报告正文（9 表、6 图） |
| `fig1`–`fig6*.png` | 6 张图 |
| `典型决策案例.md` | 5 个案例（数值可回指 cycle JSON） |
| `run_log.txt` | 一次独立目录运行的完整日志（环境、命令、退出码、哈希） |

## 6. 已运行的验收记录

- 独立输出目录完整跑通一次，四步均 exit 0，日志见 `deliverables/run_log.txt`。
- 完整性检查 18/18 PASS；主表核对 30,240 个单元格 0 不一致；报告数字核对 101/101 PASS。
- 目录树哈希 `664950cd…2265`（571 文件 / 35,080,379 B），与冻结数据固定期望值整体一致。

## 7. 边界

- 本目录只做只读分析，不改 `stage5_live_2015-2026` 内任何文件，不写回仓库其他模块。
- 绩效类数字（年化、Sharpe、换手、成本、最大风险贡献）引自 3/4 号《第五阶段结项报告》，本分析不独立重算绩效。
- 战略层是否具有独立贡献需消融实验，本报告不作因果推断。
