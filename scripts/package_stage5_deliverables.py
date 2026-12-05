"""将 3 号 Stage5 正式绩效分析结果归集到桌面，并生成 Word/Markdown 报告。"""
from __future__ import annotations

import csv
import hashlib
import json
import shutil
from pathlib import Path

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml.ns import qn
from docx.shared import Cm, Pt

ROOT = Path(__file__).resolve().parents[1]
FORMAL = ROOT / "results" / "formal_performance"
SIG = FORMAL / "significance_state"
SUPP = FORMAL / "supplement"
STAGE5 = ROOT / "results" / "stage5_live_2015-2026"
DESKTOP = Path(r"C:\Users\lenovo\Desktop")
DEST = DESKTOP / "Stage5_3号绩效分析_20261204"

INPUTS = {
    "mapping": Path(r"C:\Users\lenovo\Documents\xwechat_files\wxid_tdfcnubow23i12_eaf2\temp\RWTemp\2026-12\c8bb9033314f29aed77bdea086016f72\策略命名映射表.md"),
    "delivery_note": Path(r"C:\Users\lenovo\Documents\xwechat_files\wxid_tdfcnubow23i12_eaf2\temp\RWTemp\2026-12\c8bb9033314f29aed77bdea086016f72\Stage5正式实验交付说明.md"),
    "caliber_doc": Path(r"C:\Users\lenovo\Documents\xwechat_files\wxid_tdfcnubow23i12_eaf2\temp\RWTemp\2026-12\1e889bd70fbf88e8ceb8eae708fe85c4\与3号统一统计口径清单_4号.docx"),
}


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def fnum(x: str) -> float:
    return float(x) if x not in (None, "") else float("nan")


def pct(x: str, digits: int = 2) -> str:
    return f"{fnum(x) * 100:.{digits}f}%"


def num(x: str, digits: int = 4) -> str:
    return f"{fnum(x):.{digits}f}"


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def copy_with_name(src: Path, name: str, manifest: list[dict]) -> None:
    DEST.mkdir(parents=True, exist_ok=True)
    target = DEST / name
    shutil.copy2(src, target)
    manifest.append({"file": name, "source": str(src.relative_to(ROOT)) if src.is_relative_to(ROOT) else str(src),
                      "sha256": sha256(target), "bytes": target.stat().st_size})


def set_word_font(doc: Document) -> None:
    normal = doc.styles["Normal"]
    normal.font.name = "Microsoft YaHei"
    normal.font.size = Pt(10.5)
    normal._element.rPr.rFonts.set(qn("w:eastAsia"), "Microsoft YaHei")


def add_caption(doc: Document, text: str) -> None:
    paragraph = doc.add_paragraph()
    paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = paragraph.add_run(text)
    run.font.size = Pt(9)


def add_table(doc: Document, headers: list[str], rows: list[list[str]]) -> None:
    table = doc.add_table(rows=1, cols=len(headers))
    table.style = "Table Grid"
    for idx, header in enumerate(headers):
        cell = table.rows[0].cells[idx]
        cell.text = header
        for paragraph in cell.paragraphs:
            for run in paragraph.runs:
                run.font.size = Pt(9)
                run.bold = True
    for row in rows:
        cells = table.add_row().cells
        for idx, value in enumerate(row):
            cells[idx].text = value
            for paragraph in cells[idx].paragraphs:
                for run in paragraph.runs:
                    run.font.size = Pt(9)


def main() -> int:
    DEST.mkdir(parents=True, exist_ok=True)
    manifest: list[dict] = []

    performance = read_csv(FORMAL / "performance_comparison.csv")
    bootstrap = read_csv(SIG / "sharpe_bootstrap_comparison.csv")
    state = read_csv(SIG / "market_state_performance.csv")
    weight = read_csv(SUPP / "weight_divergence_summary.csv")
    event = read_csv(SUPP / "event_20161215_sensitivity.csv")
    efficiency = read_csv(SIG / "trading_efficiency_bootstrap.csv")
    run_log = json.loads((FORMAL / "run_log.json").read_text(encoding="utf-8"))
    prep_summary = json.loads((SIG / "preparation_summary.json").read_text(encoding="utf-8"))
    stage_summary = json.loads((STAGE5 / "summary.json").read_text(encoding="utf-8"))
    run_config = json.loads((STAGE5 / "run_config.json").read_text(encoding="utf-8"))
    budget = json.loads((STAGE5 / "budget_ledger.json").read_text(encoding="utf-8"))

    copy_with_name(FORMAL / "performance_comparison.csv", "01_七策略绩效对比.csv", manifest)
    copy_with_name(SIG / "sharpe_bootstrap_comparison.csv", "02_Sharpe配对Bootstrap检验.csv", manifest)
    copy_with_name(SIG / "market_state_performance.csv", "03_分市场状态表现.csv", manifest)
    copy_with_name(SUPP / "weight_divergence_summary.csv", "04_权重分化检验.csv", manifest)
    copy_with_name(SUPP / "weight_divergence_panel.csv", "04b_权重分化逐期明细.csv", manifest)
    copy_with_name(SUPP / "event_20161215_sensitivity.csv", "05_2016-12-15事件敏感性.csv", manifest)
    copy_with_name(SIG / "trading_efficiency_bootstrap.csv", "06_换手与成本效率Bootstrap检验.csv", manifest)
    copy_with_name(FORMAL / "daily_portfolio_all.csv", "附_统一逐日组合表.csv", manifest)
    copy_with_name(FORMAL / "rebalance_risk_all.csv", "附_统一调仓风险表.csv", manifest)

    charts = [
        (FORMAL / "nav_comparison.png", "图1_累计净值对比.png", "图 1　七策略累计净值对比（NAV Comparison）"),
        (FORMAL / "drawdown_comparison.png", "图2_回撤对比.png", "图 2　七策略回撤对比（Drawdown Comparison）"),
        (FORMAL / "metrics_comparison.png", "图3_核心绩效指标对比.png", "图 3　核心收益风险指标对比（Core Metrics Comparison）"),
        (SIG / "sharpe_bootstrap_ci.png", "图4_Sharpe差异Bootstrap置信区间.png", "图 4　A–D 配对 Sharpe 差异 Bootstrap 置信区间"),
        (SIG / "market_state_performance.png", "图5_分市场状态表现.png", "图 5　分市场状态前瞻表现（Market State Performance）"),
        (SUPP / "weight_divergence_l1.png", "图6_目标权重L1距离.png", "图 6　A–D 目标权重 L1 距离（Weight L1 Divergence）"),
        (SIG / "turnover_efficiency_ci.png", "图7_换手效率Bootstrap置信区间.png", "图 7　D 相对其他组换手差异置信区间"),
        (SIG / "transaction_cost_efficiency_ci.png", "图8_交易成本效率Bootstrap置信区间.png", "图 8　D 相对其他组成本金额差异置信区间"),
    ]
    for src, name, _ in charts:
        copy_with_name(src, name, manifest)

    for key, src in INPUTS.items():
        if src.exists():
            copy_with_name(src, f"输入附件_{src.name}", manifest)

    model_strategies = {"A_no_feedback", "B_return_feedback", "C_risk_feedback", "D_attribution_feedback"}
    perf_rows = [[
        r["label"], r["group"], pct(r["annual_return"]), pct(r["annual_vol"]),
        num(r["sharpe"]), pct(r["max_drawdown"]), num(r["calmar"]),
        pct(r["monthly_win_rate"]), pct(r["annual_turnover"]),
        pct(r["annual_turnover_by_rebalance"]), f"{fnum(r['total_cost']):.2f}",
    ] for r in performance]
    boot_rows = [[
        r["comparison_id"], num(r["sharpe_a"]), num(r["sharpe_b"]),
        num(r["observed_sharpe_diff"]), f"[{num(r['ci_low_95'])}, {num(r['ci_high_95'])}]",
        num(r["p_value"]), num(r["holm_adjusted_p"]), "是" if r["significant_at_5pct"] == "True" else "否",
    ] for r in bootstrap]
    eff_rows = [[
        r["metric_label"], r["comparison_id"], num(r["observed_mean_diff"]),
        f"[{num(r['ci_low_95'])}, {num(r['ci_high_95'])}]",
        num(r["p_value"]), num(r["holm_adjusted_p"]),
        "是" if r["significant_at_5pct"] == "True" else "否",
    ] for r in efficiency]
    weight_rows = [[
        r["pair"], r["signal_count"], pct(r["mean_l1"], 3), pct(r["median_l1"], 3),
        pct(r["max_l1"], 3), r["max_l1_date"], pct(r["near_identical_share"], 2),
        pct(r["l1_below_1pct_share"], 2), pct(r["l1_below_2pct_share"], 2),
        pct(r["l1_below_5pct_share"], 2),
    ] for r in weight]
    event_rows = [[
        r["label"], pct(r["event_net_return"]), num(r["original_sharpe"]),
        num(r["sensitivity_sharpe"]), pct(r["original_max_drawdown"]),
        pct(r["sensitivity_max_drawdown"]), r["sharpe_rank_original"], r["sharpe_rank_sensitivity"],
    ] for r in event if r["strategy"] in model_strategies]
    state_rows = [[
        r["strategy"], r["state"], r["windows"], pct(r["mean_forward_return"], 3),
        pct(r["median_forward_vol"], 3), pct(r["mean_max_drawdown"], 3),
    ] for r in state if r["strategy"] in model_strategies]

    doc = Document()
    set_word_font(doc)

    title = doc.add_paragraph()
    title.alignment = WD_ALIGN_PARAGRAPH.CENTER
    title.add_run("Stage 5 正式实验绩效分析报告（Performance Analysis Report）").bold = True
    subtitle = doc.add_paragraph()
    subtitle.alignment = WD_ALIGN_PARAGRAPH.CENTER
    subtitle.add_run("3 号成员：樊谷浩｜分析日期：2026-12-04｜评价区间：2015-09-01 至 2026-11-20")

    doc.add_heading("一、执行摘要（Executive Summary）", level=1)
    doc.add_paragraph(
        "本报告基于 5 号交付的 stage5_live_2015-2026 真实大模型决策结果，以及本地生成的等权、最小方差、风险平价三套传统基准。"
        "样本包含 135 次月度调仓、A–D 四组共 540 次模型决策；分析过程未新调用付费 API，也未修改冻结实验参数。"
    )
    doc.add_paragraph(
        "核心判断：A–D 四组收益风险表现高度接近，配对 Sharpe 比率（Sharpe Ratio）差异经移动区块 Bootstrap（Block Bootstrap）检验未检出统计显著差异。"
        "四组权重并非完全相同：135 期六组配对的平均 L1 距离为 1.34%–2.26%，在 1e-6 阈值下没有一期被判为“决策相同”。"
        "因此，绩效接近只能说明样本期风险调整后收益没有被统计检验区分出来，不能直接写成“四组没有差异”或“反馈机制没有作用”。"
    )
    doc.add_paragraph(
        "描述性排序中，D 组 Sharpe 为 1.0484，在 A–D 中居首；B、A、C 依次为 1.0453、1.0448、1.0405。"
        "传统基准中风险平价（Risk Parity）Sharpe 为 1.0863，样本期风险调整后收益最高；等权（Equal Weight）年化收益最高但波动和最大回撤也最大。"
    )
    doc.add_paragraph(
        "交易效率：D 相对 A/B/C 的单边换手和成本金额均更低；配对 Bootstrap 95% 置信区间均低于 0，Holm 校正后 5% 显著。成本只报告成本金额差异，不换算 bps，因为 bps 分母口径尚未由 5 号最终确认。"
    )
    doc.add_paragraph(
        "2016-12-15 当日损失约占 A–D 最大回撤的 33.3%–34.3%；其余约 3.05–3.20pp 来自 2016-11-09 起的累计回撤，不能表述为“回撤主要由事件当日构成”。"
        "事件日债券期初权重区间为 81.7%–83.8%。剔除当日后，A–D 最大回撤由 -4.64% 至 -4.80% 收窄至 -3.10% 至 -3.25%，Sharpe 排序仍为 D > B > A > C。限制：30 条逐句数值一致性抽样尚未闭环；反馈机制是否改善风险贡献、预算偏差或集中度，属于 4 号风险分析范围，本报告不作因果判断。"
    )

    doc.add_heading("二、分析口径与样本边界（Scope and Caliber）", level=1)
    doc.add_paragraph(
        "数据口径：绩效分析使用统一 daily_portfolio.csv 的日频净收益，不直接按日期 join nav_*.csv；后者首行是成交前锚点行，与首日同日期但不是真实交易起点。"
        "策略名已归一到统一键：A_no_feedback、B_return_feedback、C_risk_feedback、D_attribution_feedback；传统基准为 equal_weight、min_variance、risk_parity。"
    )
    add_table(doc, ["项目", "口径 / 数值"], [
        ["运行标识 Run ID", stage_summary["run_id"]],
        ["模型 Model", "deepseek-flash；temperature=0.1；max_tokens=4096；thinking=disabled"],
        ["Prompt 版本", run_config["prompt_version"]],
        ["模型决策次数", f"{budget['attempts']} 次；中断恢复 {budget['recovered_interruptions']} 次；API 支出 ¥{budget['spent_cny']:.8f}"],
        ["样本区间", "2015-09-01 至 2026-11-20；信号日 2015-08-31 至 2026-10-30；135 次调仓"],
        ["收益与年化", "净收益；几何年化 NAV^(250/n)-1；年化波动为日收益样本标准差 ddof=1 × √250；Sharpe 无风险利率 1.5%"],
        ["显著性检验", "Sharpe 日频配对、区块长度 20 个交易日；换手 / 成本按调仓期配对、区块长度 5 个调仓期；Bootstrap 重复 5,000 次；随机种子 20261204；Holm 校正 5%"],
        ["Stage5 结果包", "stage5_live_2015-2026.zip；6,402,172 字节；SHA256 989c19442657295e4336e98729912c62e333c4c881dbc5155701cf8c17cea745"],
        ["数据矩阵", f"{run_config['matrix']['path']}，SHA256 {run_config['matrix']['sha256']}"],
        ["代码事实链", "summary git_commit=c7a9ef7；实际运行代码为该提交加补丁包；补丁 SHA256 b3fc72f86b106d5e23e4229b685b81cf04d27332793e742fc7b6c73e8785893c；补提交 3f5c1a8432340e983ae6133c549e4eb5808ca346"],
    ])
    doc.add_paragraph(
        "口径说明：本报告与 4 号清单统一为 Holm 多重比较、种子 20261204；Sharpe 使用 20 个交易日区块，换手 / 成本使用 5 个调仓期区块。"
        "风险反馈有效性、风险块长和风险贡献归 4 号分析范围。"
    )

    doc.add_heading("三、七策略收益风险对比（Risk-Return Comparison）", level=1)
    doc.add_paragraph(
        "大白话：年化收益看组合一年大约涨多少，波动看净值上下摆动幅度，Sharpe 看承担每单位波动换来的超额收益，最大回撤看从高点跌到低点最多亏多少。"
        "下表同时报告收益和风险两端，避免只看收益排序。"
    )
    add_table(doc, ["策略", "组别", "年化收益", "年化波动", "Sharpe", "最大回撤", "Calmar", "月度胜率", "冻结年化换手", "调仓期年化换手(补充)", "总成本"], perf_rows)
    add_caption(doc, "数据来源：results/formal_performance/performance_comparison.csv；口径：2015-09-01 至 2026-11-20，净收益扣费后计算。")
    for _, name, caption in charts[:3]:
        doc.add_picture(str(DEST / name), width=Cm(14))
        add_caption(doc, caption)
        add_caption(doc, "数据来源：3 号绩效流水线 formal 输出；图表仅作同口径比较。")

    doc.add_heading("四、A–D 组间 Sharpe 差异与权重分化", level=1)
    doc.add_paragraph(
        "显著性检验（Significance Test）先回答“样本里观察到的 Sharpe 差，是否大到不能用随机波动解释”。配对日期对齐后，Bootstrap 对同一对策略的日收益序列做有放回区块重抽样，"
        "再重建 Sharpe 差异分布。置信区间包含 0，或校正后 p 值不低于 0.05，表示在本样本和本口径下未检出显著差异。"
    )
    add_table(doc, ["比较", "Sharpe A", "Sharpe B", "观察差值", "95% 置信区间", "p 值", "Holm 校正 p", "5% 显著"], boot_rows)
    add_caption(doc, "数据来源：results/formal_performance/significance_state/sharpe_bootstrap_comparison.csv。")
    doc.add_picture(str(DEST / charts[3][1]), width=Cm(14))
    add_caption(doc, charts[3][2])
    add_table(doc, ["指标", "比较", "均值差", "95% 置信区间", "p 值", "Holm 校正 p", "5% 显著"], eff_rows)
    add_caption(doc, "数据来源：results/formal_performance/significance_state/trading_efficiency_bootstrap.csv；成本指标为成本金额，未换算 bps。")
    doc.add_picture(str(DEST / charts[6][1]), width=Cm(14))
    add_caption(doc, charts[6][2])
    doc.add_picture(str(DEST / charts[7][1]), width=Cm(14))
    add_caption(doc, charts[7][2])
    doc.add_paragraph(
        "权重分化（Weight Divergence）按 4 号建议使用目标权重 target_*，L1 = Σ|w_X − w_Y|，不除以 2；“数值相同”阈值为 1e-6，"
        "并补充 L1 低于 1%、2%、5% 的期数占比作为描述性相近口径。"
        "结果显示 A–D 每期都存在可测量的权重差异，但平均 L1 不高，说明四组决策不是完全复制，只是差异幅度在样本期内没有转化为统计上可检出的 Sharpe 优势。"
    )
    add_table(doc, ["配对", "信号期数", "平均 L1", "中位 L1", "最大 L1", "最大 L1 日期", "数值相同占比",
                    "L1<1%占比", "L1<2%占比", "L1<5%占比"], weight_rows)
    add_caption(doc, "数据来源：results/formal_performance/supplement/weight_divergence_summary.csv；权重字段为调仓目标权重。")
    doc.add_picture(str(DEST / charts[5][1]), width=Cm(14))
    add_caption(doc, charts[5][2])

    doc.add_heading("五、分市场状态表现（Market-State Performance）", level=1)
    doc.add_paragraph(
        "市场状态标签由 objective-rules-v1 客观规则生成，标签不进入模型输入。下表为信号日后 20 个交易日的描述性前瞻表现；窗口存在重叠，未在状态层面做多重比较显著性检验。"
    )
    add_table(doc, ["策略", "状态", "窗口数", "平均前瞻收益", "中位前瞻波动", "平均前瞻回撤"], state_rows)
    add_caption(doc, "数据来源：results/formal_performance/significance_state/market_state_performance.csv；完整七策略结果见 CSV。")
    doc.add_picture(str(DEST / charts[4][1]), width=Cm(14))
    add_caption(doc, charts[4][2])
    doc.add_paragraph(
        "描述性结果：A–D 在 risk_off 状态的 20 日平均前瞻收益为 0.420%–0.429%，neutral 为 0.308%–0.312%，risk_on 为 0.354%–0.363%。"
        "D 组在 risk_off 和 neutral 下略高，但 risk_on 下略低于其他三组；该差异是否稳定，需要更长样本或状态层面的配对检验支持。"
    )

    doc.add_heading("六、2016-12-15 事件敏感性（Event Sensitivity）", level=1)
    doc.add_paragraph(
        "主口径保留事件日；敏感性口径仅把 2016-12-15 的 evaluation_return、net_return、daily_return 置零后重算 NAV、波动、Sharpe 和回撤，不调整换手与成本字段。"
        "该分析用于披露国债 ETF 流动性折价对回撤结论的影响，不替代正式主结果。"
    )
    add_table(doc, ["策略", "事件日净收益", "原始 Sharpe", "敏感性 Sharpe", "原始最大回撤", "敏感性最大回撤", "原始 Sharpe 排名", "敏感性排名"], event_rows)
    add_caption(doc, "数据来源：results/formal_performance/supplement/event_20161215_sensitivity.csv；完整七策略结果见 CSV。")
    doc.add_paragraph(
        "事件日 A–D 债券期初权重区间为 81.7%–83.8%。剔除当日后，A–D Sharpe 均上升约 0.071，但组间排序未变；敏感性结果只披露事件日对回撤和 Sharpe 测算的影响，不代表该风险在未来不存在。"
    )

    doc.add_heading("七、结论与交接清单（Conclusions and Handoff）", level=1)
    doc.add_paragraph("1. 样本期内 A–D 年化收益为 4.40%–4.43%，年化波动为 2.74%–2.76%，Sharpe 为 1.040–1.048，最大回撤为 -4.64% 至 -4.80%。")
    doc.add_paragraph("2. 四项配对 Sharpe 差异的 95% 置信区间均包含 0，Holm 校正后仍未检出 5% 显著差异；应表述为“未检出统计显著差异”，不表述为“四组无差异”或“反馈无效”。")
    doc.add_paragraph("3. D 相对 A/B/C 的单边换手和成本金额均更低，配对 Bootstrap 95% 置信区间均低于 0，Holm 校正后 5% 显著；成本只比较金额，未换算 bps。")
    doc.add_paragraph("4. 权重分化检验显示四组每期均有目标权重差异，但平均 L1 较小；绩效结论不能替代决策一致性、风险贡献、预算偏差和集中度分析。")
    doc.add_paragraph("5. 传统基准比较中，风险平价 Sharpe 最高，等权收益最高但回撤最大，最小方差波动最低但年化收益也最低；A–D 与基准的差距属于样本内描述性结果。")
    doc.add_paragraph("6. 2016-12-15 当日损失约占 A–D 最大回撤的三分之一左右，其余来自此前累计回撤；事件未改变 Sharpe 排序，报告和正式图表应保留该事件披露。")
    doc.add_paragraph("待闭环事项：30 条逐句数值一致性抽样；成本 bps 分母口径待 5 号确认；风险反馈有效性、风险块长、预算偏差和集中度由 4 号收口；数据来源、时间口径和质量复核由 2 号收口。")

    doc.add_paragraph("附：本文件夹包含完整 CSV、图表、输入附件、运行摘要和文件清单，可追溯至 results/formal_performance 与 results/stage5_live_2015-2026。")
    doc.save(DEST / "Stage5_3号绩效分析报告.docx")

    md = []
    md.append("# Stage 5 正式实验绩效分析报告（Performance Analysis Report）\n")
    md.append("3 号成员：樊谷浩｜分析日期：2026-12-04｜评价区间：2015-09-01 至 2026-11-20\n")
    md.append("## 一、执行摘要\n")
    md.append("本报告基于 stage5_live_2015-2026 真实大模型决策结果和本地三套传统基准。A–D 四组收益风险表现高度接近，配对 Sharpe 差异未检出统计显著差异；D 相对 A/B/C 的单边换手和成本金额均更低，Holm 校正后 5% 显著。四组权重每期均有可测量差异，但平均 L1 为 1.34%–2.26%。风险平价样本期 Sharpe 最高；2016-12-15 事件只解释当日损失约占最大回撤的三分之一左右，不改变 A–D 的 Sharpe 排序。\n")
    md.append("## 二、七策略绩效数据\n")
    md.append("见 `01_七策略绩效对比.csv`；图表见 `图1_累计净值对比.png`、`图2_回撤对比.png`、`图3_核心绩效指标对比.png`。\n")
    md.append("## 三、显著性、交易效率与权重分化\n")
    md.append("见 `02_Sharpe配对Bootstrap检验.csv`、`06_换手与成本效率Bootstrap检验.csv`、`04_权重分化检验.csv` 和 `图4_Sharpe差异Bootstrap置信区间.png`、`图6_目标权重L1距离.png`、`图7_换手效率Bootstrap置信区间.png`、`图8_交易成本效率Bootstrap置信区间.png`。结论：未检出 A–D Sharpe 显著差异；D 交易成本金额和换手更低；不能写成“四组无差异”。\n")
    md.append("## 四、分市场状态与事件敏感性\n")
    md.append("见 `03_分市场状态表现.csv`、`05_2016-12-15事件敏感性.csv` 和 `图5_分市场状态表现.png`。剔除 2016-12-15 当日后，A–D 最大回撤降至 -3.10% 至 -3.25%，Sharpe 排序仍为 D > B > A > C。\n")
    md.append("## 五、限制与交接\n")
    md.append("30 条逐句数值一致性抽样尚未闭环；反馈机制有效性归 4 号风险分析，数据来源与质量归 2 号，正式实验执行与完整性归 5 号。本分析未新调用付费 API。\n")
    (DEST / "Stage5_3号绩效分析报告.md").write_text("\n".join(md), encoding="utf-8")

    (DEST / "文件清单与哈希.json").write_text(json.dumps({
        "destination": str(DEST),
        "formal_output_root": str(FORMAL),
        "stage5_input_root": str(STAGE5),
        "files": manifest,
        "frozen_statistics": prep_summary["frozen_statistics"],
    }, ensure_ascii=False, indent=2), encoding="utf-8")

    print(json.dumps({"destination": str(DEST), "files": len(manifest)}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
