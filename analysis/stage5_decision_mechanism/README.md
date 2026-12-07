# Stage5 大模型决策机制分析（2号 · 第六阶段补充研究）

基于第五阶段冻结结果包 `stage5_live_2015-2026` 的 540 条真实模型决策，做离线决策机制分析。
**不调用 API、不改冻结数据、不改核心代码**，全部读取包内已完成记录。

## 1. 目录与依赖

```
analysis/stage5_decision_mechanism/
├── decision_mechanism_analysis.py   # 主分析：装载 → 完整性检查 → 表0–表12b
├── make_charts.py                   # 6 张图
├── build_deliverables.py            # xlsx（18 sheet）+ docx 报告（含表13 数字核对）
├── integrity_check.py               # 可选的独立完整性复核
├── README.md
└── deliverables/                    # 归档：最终 CSV / xlsx / docx / png / 案例 md / 运行日志
```

依赖：Python 3.10+，`pandas`、`numpy`、`scipy`、`openpyxl`、`python-docx`、`matplotlib`。
中文图需要系统字体 `Noto Sans CJK SC`（脚本按字体名匹配，匹配不到会退回默认字体）。

## 2. 复现步骤（四步，块内可直接复制）

```bash
# 变量：PKG=冻结包目录（或 zip），OUT=独立输出目录
PKG=/path/to/stage5_live_2015-2026
OUT=./deliverables

# ① 装载 + 数据完整性检查 + 表0～表12b
python3 decision_mechanism_analysis.py --package "$PKG" --outdir "$OUT"

# ② 6 张图（写入 $OUT）
python3 make_charts.py --dir "$OUT"

# ③ 统计表 + 报告（读取 $OUT 的中间产物，输出到 $OUT）
python3 build_deliverables.py --dir "$OUT" --outdir "$OUT"

# ④ 可选：独立完整性复核（不产出结论，只查结构/指纹/合计/字段/成本）
python3 integrity_check.py --package "$PKG" --dir "$OUT"
```

三个脚本的输入输出全部由参数决定，**不依赖脚本所在目录**：

| 脚本 | 参数 | 含义 |
|---|---|---|
| `decision_mechanism_analysis.py` | `--package` | 冻结包目录或 zip（只读） |
| | `--outdir` | 中间产物与统计表输出目录 |
| `make_charts.py` | `--dir` | 读取中间产物、写入图片的目录 |
| `build_deliverables.py` | `--dir` | 中间产物所在目录 |
| | `--outdir` | xlsx/docx 输出目录（可与 `--dir` 不同） |
| `integrity_check.py` | `--package` / `--dir` | 复核对象 / 结果目录 |

## 3. 口径（必读）

- **样本**：540 条 = 135 个共同信号日 × A/B/C/D 四组。四组同日面对同一市场信息，**非独立观测**；组间比较按配对处理（有效独立观测 135 期、环比 134 期），合并样本相关系数（n=540）只作描述、不报 p 值。
- **raw / eff / weights**：`raw = decision.risk_budget`（0.01 网格）；`eff = smoothed_risk_budget = 0.5×上期生效 + 0.5×本期 raw`（源码 `risk_integration.py decision_to_weights`）；`weights = target_weights`（求解器输出）。
- **两个调整幅度指标**：指标A「原始预算环比」`Σ|raw_t − raw_{t−1}|`；指标B「模型意图强度」`Σ|raw_t − eff_{t−1}|`。由于 0.5 平滑，恒有 `Δeff_L1 = 0.5 × 意图强度`。报告统一用指标A，表10 同时列指标B。
- **战略/战术状态**：包内无原生分类标签（`state_context` 只有 `status=ok` + 证据数值），报告用代理条件（PMI≥50、LPR12月变动<0、SHIBOR60日变动<0、动量>0 且价>120日均线、年化波动≥25%），是分析口径而非模型原生输出。
- **反馈回撤**：`current_drawdown/max_drawdown` 基于含预热期的全历史 NAV（台账自 2013-07-30），与评估期（2015-09-01 起）口径不同，引用不可混用。
- **字段修正**：`fb_vol20 = feedback.portfolio_volatility.d20`（仅 C/D，270 条）；`trade_cost = trade.cost_amount`（540 条）。四组成本合计与 `metrics_*.json` 的 `total_cost` 逐一吻合。
- **数据包指纹**：zip 形态 SHA-256 = `989c19442657295e4336e98729912c62e333c4c881dbc5155701cf8c17cea745`（6,402,172 B）；目录形态记录 571 文件与「相对路径+SHA-256+字节」清单哈希，见 `stats_0b_包指纹.json`。两种口径不可互换引用。

## 4. 产出清单

| 文件 | 内容 |
|---|---|
| `stats_0_完整性检查.csv` | 17 项结构/指纹/合计/字段/成本检查 |
| `stats_0b_包指纹.json` | 数据包指纹（zip 或目录树） |
| `decisions_master.csv` | 540×56 决策主表（含修正后的 fb_vol20 / trade_cost） |
| `stats_1`–`stats_12` | 表1–表12（状态、交叉、代理、相关、逐期差异、调整幅度、触发响应、三环节、意图强度、D组距离、配对检验） |
| `stats_12b_块长敏感性.csv` | 块长 6/12/24 期的稳健性 |
| `stats_13_报告数字核对.csv` | 报告硬编码数字 vs 最新计算（101 项，全 PASS 才出报告） |
| `2号_决策差异统计表_20261205.xlsx` | 18 个 sheet（说明 + 表0 + 主表 + 表1–12b + 表13） |
| `2号_大模型决策机制分析报告_20261205.docx` | 报告正文（9 表、6 图） |
| `fig1`–`fig6*.png` | 6 张图 |
| `典型决策案例.md` | 5 个案例（数值可回指 cycle JSON） |
| `run_log.txt` | 一次独立目录运行的完整日志（环境、命令、退出码、哈希） |

## 5. 已运行的验收记录

- 独立输出目录完整跑通一次，四步均 exit 0，日志见 `deliverables/run_log.txt`。
- 完整性检查 17/17 PASS；报告数字核对 101/101 PASS。
- 数据源包 SHA-256（zip）：`989c1944…745`；目录树哈希与文件数见 `stats_0b_包指纹.json`。

## 6. 边界

- 本目录只做只读分析，不改 `stage5_live_2015-2026` 内任何文件，不写回仓库其他模块。
- 绩效类数字（年化、Sharpe、换手、成本、最大风险贡献）引自 3/4 号《第五阶段结项报告》，本分析不独立重算绩效。
- 战略层是否具有独立贡献需消融实验，本报告不作因果推断。
