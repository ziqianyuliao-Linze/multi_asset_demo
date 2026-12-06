# Stage 5 决策机制分析（2号 · 第六阶段补充研究）

基于第五阶段冻结结果包 `stage5_live_2015-2026`（571 文件，SHA-256 `989c1944…745`）中的
540 条真实模型决策（135 个共同信号日 × A/B/C/D 四组），对"战略/战术状态—风险预算—决策差异"
开展离线分析。**不调用 API、不重跑实验、不修改任何冻结文件或核心代码。**

## 复现

```bash
python3 analysis/stage5_decision_mechanism/decision_mechanism_analysis.py \
    --package <解压后的 stage5_live_2015-2026 目录> --outdir <输出目录>
python3 analysis/stage5_decision_mechanism/make_charts.py    --dir <输出目录>
python3 analysis/stage5_decision_mechanism/build_deliverables.py   # 需在输出目录下存在前两步产物
```

依赖：pandas、numpy、matplotlib（中文字体 Noto Sans CJK SC）、openpyxl、python-docx、scipy。

产出：`decisions_master.csv`（540 行）、`stats_1..12_*.csv`、`fig1..6_*.png`、
`2号_决策差异统计表_*.xlsx`、`2号_大模型决策机制分析报告_*.docx`。

## 关键口径（不可省略）

1. **样本独立性**：540 条记录对应 135 个共同信号日，四组共享同一市场信息，非独立观测。
   组间比较按配对处理（有效 n=135/134）；四组合并的相关系数（n=540）仅作描述，不报 p 值。
2. **战略/战术无原生状态标签**：`state_context` 仅含 `status="ok"` 与证据数值，
   分析所用 PMI≥50、LPR12月变动<0、动量>0且价>120日均线等为**代理条件**（分析口径），
   非模型或系统原生输出；战略层独立贡献须待消融实验验证。
3. **反馈回撤含预热期**：C/D 组 `current_drawdown`/`max_drawdown` 基于 2013-07-30 起全历史 NAV，
   与评估期（2015-09-01 起）口径不同，已用 ledger 净收益复算至 1e-15。
4. **两个调整幅度指标**：
   - 指标A 原始预算环比 `Σ|raw_t − raw_{t−1}|`
   - 指标B 模型意图强度 `Σ|raw_t − eff_{t−1}|`
   由于 `eff = 0.5·eff_{t−1} + 0.5·raw`，恒有 `Δeff_L1 = 0.5 × 意图强度`（实测 0.5000）。
   与 4 号对齐时须明确采用哪一个。

## 主要结果

| 结论 | 数值 | 是否做检验 |
|---|---|---|
| 股票预算与战术趋势指标关联更强（均线缺口 / 动量 ρ） | 0.741 / 0.706（PMI 0.363） | 否，描述性 |
| 四组状态判断完全一致 | 88/135 期（65.2%） | 否 |
| 四组原始预算完全相同 | 4 期 | 否 |
| 组间差异两级衰减：平滑 / 求解 / 总压缩 | 1.34–1.53× / 4.18–4.35× / 5.60–6.61× | 否 |
| D 组调整幅度更小（环比 L1） | 0.0831 vs 0.152–0.157 | **是**，块 bootstrap + Wilcoxon，p<0.001 |
| D 组新预算到实际风险贡献距离缩小占比 | 股票 56.0% / 债券 51.5% / 黄金 48.5% | 否，接近随机，不构成收敛证据 |

## 字段口径

- `fb_vol20` = `feedback.portfolio_volatility.d20`（组合 20 日年化波动率，仅 C/D 组有，270 条）
- `trade_cost` = `trade.cost_amount`（元）；四组合计 1759.316 / 1779.142 / 1784.685 / 1447.734，
  与 `metrics_A~D.json` 的 `total_cost` 逐一吻合
