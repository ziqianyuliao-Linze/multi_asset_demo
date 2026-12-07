"""分市场环境绩效分析修订版报告与交付清单生成入口。

只读上一步分析输出，不调用 API，不修改第五阶段正式实验数据。
输入、输出目录均通过命令行指定，避免依赖个人电脑绝对路径。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
from datetime import datetime
from pathlib import Path
from typing import Dict, Iterable, List, Optional

import pandas as pd
from docx import Document
from docx.enum.section import WD_SECTION
from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT, WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

FIGURE_FILES = [
    ("图1_分环境平均周期收益.png", "图 1　分客观市场状态：各策略平均周期收益"),
    ("图2_分环境波动与回撤.png", "图 2　分客观市场状态：周期年化波动与最大回撤"),
    ("图3_分环境换手与成本.png", "图 3　分客观市场状态：单边换手与交易成本金额"),
    ("图4_分环境风险贡献与分散度.png", "图 4　分客观市场状态：风险预算偏差、最大风险贡献与风险有效分散数"),
    ("图5_分环境反馈组相对A的配对差异区间.png", "图 5　反馈组相对 A 的配对差异 95% Bootstrap 区间（主块长 5 期）"),
]

STATE_ORDER = ["risk_on", "neutral", "risk_off", "missing"]
STATE_CN = {"risk_on": "偏多 Risk-on", "neutral": "中性 Neutral", "risk_off": "偏空 Risk-off", "missing": "缺失 Missing"}


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def set_cell_shading(cell, fill: str) -> None:
    tc_pr = cell._tc.get_or_add_tcPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:fill"), fill)
    tc_pr.append(shd)


def set_run_font(run, size: float = 12, bold: bool = False, color: str = "252525") -> None:
    run.font.name = "Times New Roman"
    run._element.rPr.rFonts.set(qn("w:eastAsia"), "宋体")
    run.font.size = Pt(size)
    run.font.bold = bold
    run.font.color.rgb = RGBColor.from_string(color)


def add_paragraph(doc: Document, text: str, size: float = 12, bold: bool = False,
                  align: Optional[WD_ALIGN_PARAGRAPH] = None, indent: bool = True) -> None:
    p = doc.add_paragraph()
    if align is not None:
        p.alignment = align
    pf = p.paragraph_format
    pf.line_spacing = 1.5
    pf.first_line_indent = Pt(24) if indent else Pt(0)
    pf.space_before = Pt(0)
    pf.space_after = Pt(0)
    run = p.add_run(text)
    set_run_font(run, size=size, bold=bold)
    return p


def add_heading(doc: Document, text: str, level: int = 1) -> None:
    p = doc.add_heading(level=level)
    p.alignment = WD_ALIGN_PARAGRAPH.LEFT
    run = p.add_run(text)
    size = 16 if level == 1 else 14 if level == 2 else 12
    set_run_font(run, size=size, bold=True, color="000000")
    return p


def add_table(doc: Document, frame: pd.DataFrame, columns: List[str], headers: List[str],
              numeric_cols: Iterable[str] = (), widths: Optional[List[float]] = None) -> None:
    table = doc.add_table(rows=1, cols=len(columns))
    table.style = "Table Grid"
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    table.autofit = True
    hdr = table.rows[0].cells
    for idx, header in enumerate(headers):
        hdr[idx].text = ""
        p = hdr[idx].paragraphs[0]
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        run = p.add_run(header)
        set_run_font(run, size=10.5, bold=True)
        set_cell_shading(hdr[idx], "F2F2F2")
        hdr[idx].vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
    for _, row in frame.iterrows():
        cells = table.add_row().cells
        for idx, col in enumerate(columns):
            value = row.get(col)
            if pd.isna(value) or value == "":
                text = "—"
            elif col in numeric_cols:
                number = float(value)
                text = str(int(round(number))) if abs(number - round(number)) < 1e-9 else f"{number:.4f}"
            else:
                text = str(value)
            cells[idx].text = ""
            p = cells[idx].paragraphs[0]
            p.alignment = WD_ALIGN_PARAGRAPH.RIGHT if col in numeric_cols else WD_ALIGN_PARAGRAPH.LEFT
            run = p.add_run(text)
            set_run_font(run, size=10.5)
            cells[idx].vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
    if widths:
        for row in table.rows:
            for idx, width in enumerate(widths):
                row.cells[idx].width = Cm(width)


def pct(value: Optional[float]) -> str:
    if pd.isna(value):
        return "—"
    return f"{float(value) * 100:.2f}%"


def num(value: Optional[float]) -> str:
    if pd.isna(value):
        return "—"
    return f"{float(value):.4f}"


def main() -> None:
    parser = argparse.ArgumentParser(description="生成分市场环境绩效分析修订版报告和交付清单")
    parser.add_argument("--analysis-dir", default="results/market_environment_revision")
    parser.add_argument("--output-dir", default="results/market_environment_delivery")
    parser.add_argument("--repo-dir", default=".")
    parser.add_argument("--analysis-script", default="performance/market_environment_analysis.py")
    parser.add_argument("--test-file", default="tests/test_market_environment_revision.py")
    args = parser.parse_args()

    analysis_dir = Path(args.analysis_dir).resolve()
    out_dir = Path(args.output_dir).resolve()
    repo_dir = Path(args.repo_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    summary = json.loads((analysis_dir / "analysis_summary.json").read_text(encoding="utf-8"))
    panel = pd.read_csv(analysis_dir / "tables" / "environment_period_panel.csv")
    env_summary = pd.read_csv(analysis_dir / "tables" / "environment_strategy_summary.csv")
    tests = pd.read_csv(analysis_dir / "tables" / "environment_pairwise_tests.csv")
    rules = json.loads((analysis_dir / "rules" / "market_environment_rules.json").read_text(encoding="utf-8"))

    significant = tests[tests["significant_at_5pct_main"]].copy()
    audit = summary["audit"]
    frozen = summary["frozen_data"]
    bootstrap = summary["bootstrap"]

    copied: List[Path] = []

    # 表格与规则数据按扁平命名复制，避免交付包目录层级过多。
    table_map = {
        "表1_分环境策略绩效汇总.csv": analysis_dir / "tables" / "environment_strategy_summary.csv",
        "表2_周期面板明细_T1对齐.csv": analysis_dir / "tables" / "environment_period_panel.csv",
        "表3_分环境配对Bootstrap检验.csv": analysis_dir / "tables" / "environment_pairwise_tests.csv",
        "规则_市场环境划分规则.json": analysis_dir / "rules" / "market_environment_rules.json",
        "规则_市场环境标签与证据.csv": analysis_dir / "rules" / "objective_market_state_labels.csv",
        "口径_analysis_summary.json": analysis_dir / "analysis_summary.json",
    }
    for target_name, source in table_map.items():
        target = out_dir / target_name
        shutil.copy2(source, target)
        copied.append(target)

    for figure_name, caption in FIGURE_FILES:
        source = analysis_dir / "charts" / figure_name
        target = out_dir / figure_name
        shutil.copy2(source, target)
        copied.append(target)

    analysis_script = repo_dir / args.analysis_script
    report_script = Path(__file__).resolve()
    test_script = repo_dir / args.test_file
    shutil.copy2(analysis_script, out_dir / "代码_market_environment_analysis.py")
    shutil.copy2(report_script, out_dir / "代码_build_market_environment_report.py")
    shutil.copy2(test_script, out_dir / "代码_test_market_environment_revision.py")
    copied.extend([
        out_dir / "代码_market_environment_analysis.py",
        out_dir / "代码_build_market_environment_report.py",
        out_dir / "代码_test_market_environment_revision.py",
    ])

    # Markdown 报告。
    md_lines: List[str] = []
    md_lines.append("# 分市场环境绩效分析修订版报告（Market Environment Performance Analysis）")
    md_lines.append("")
    md_lines.append(f"生成时间：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}；数据来源：第五阶段正式本地绩效结果，本次未调用付费 API，未修改冻结实验数据。")
    md_lines.append("")
    md_lines.append("## 一、核心结论（Core Findings）")
    md_lines.append("")
    md_lines.append(f"本次修订按实际 T+1 执行日（T+1 execution-date alignment）切分 135 个月度周期；共修正 {audit['reassigned_signal_dates']} 个月末信号日对应的日收益归属，其中 {audit['label_changed_trade_signal_dates']} 个日期涉及市场环境标签切换。修正后样本为偏多 {summary['sample_counts'].get('risk_on', 0)} 期、中性 {summary['sample_counts'].get('neutral', 0)} 期、偏空 {summary['sample_counts'].get('risk_off', 0)} 期、缺失 {summary['sample_counts'].get('missing', 0)} 期。")
    md_lines.append("")
    md_lines.append(f"统计检验采用完整月度时间序列上的联合分块 Bootstrap（joint block bootstrap）：环境标签与配对差值同步重抽样，并在零假设下中心化（null centering）。主块长 {bootstrap['main_block_length']} 期，{bootstrap['sensitivity_block_lengths'][0]} 期和 {bootstrap['sensitivity_block_lengths'][1]} 期为敏感性检验；主 Holm 校正（Holm correction）范围是每个市场环境 × 指标内 B-A、C-A、D-A 三个比较。主检验族中共有 {len(significant)} 个比较达到 5% 显著性水平。")
    md_lines.append("")
    md_lines.append("结论边界：上述结果只能解释为同一市场环境内部某反馈组相对 A 的配对差异；本报告没有检验反馈效果在不同市场环境之间是否存在显著差异，也不能推断风险反馈机制在偏多、中性或偏空环境下“更有效”。传统基准仅作描述性对照，不参与反馈因果检验。")
    md_lines.append("")

    md_lines.append("## 二、周期口径修正（Period Alignment Correction）")
    md_lines.append("")
    md_lines.append("周期按调仓表中的实际 T+1 `trade_date` 归属：第 i 个周期覆盖满足 `trade_date_i <= date < trade_date_{i+1}` 的交易日。周期首日以成交前净值 `pre_trade_nav` 为锚，首日评价收益使用 `evaluation_return`；最大回撤基于该锚点归一后的周期 NAV 序列计算，不再把每个周期财富序列重置为 1 后直接连乘日频净收益。")
    md_lines.append("")
    md_lines.append("对齐审计：")
    md_lines.append(f"- 被提前归入新周期的月末信号日：{audit['reassigned_signal_dates']} 个日期，对应 {audit['rows_reassigned_to_previous_period']} 条策略日频记录。")
    md_lines.append(f"- 其中市场环境标签发生切换：{audit['label_changed_trade_signal_dates']} 个日期，对应 {audit['rows_label_changed_after_alignment']} 条策略日频记录。")
    md_lines.append(f"- 交易日数量：{audit['trading_days']}；月度周期数量：{audit['periods']}。")
    md_lines.append("")

    md_lines.append("## 三、统计检验口径（Bootstrap and Holm Caliber）")
    md_lines.append("")
    md_lines.append(f"Bootstrap 重复次数 {bootstrap['repeats']}，随机种子 {bootstrap['seed']}。主块长选择依据：5 期约对应一个季度的月度调仓记忆；3 期和 8 期分别检验较短和较长依赖窗口，只作为敏感性参考。Holm 校正不跨市场环境合并，也不把收益、波动、回撤、换手、成本和风险配置指标混在同一个比较族中。")
    md_lines.append("")
    md_lines.append("中性环境判定条件统一写为“其余情形”：不满足偏多条件，且不满足偏空条件时归入中性；证据缺失、非有限值或窗口不足才归入缺失。")
    md_lines.append("")

    if len(significant):
        md_lines.append("## 四、环境内部显著比较（Significant Within-State Comparisons）")
        md_lines.append("")
        for _, row in significant.sort_values(["market_state_label", "metric_field", "comparison_label"]).iterrows():
            md_lines.append(f"- {STATE_CN[row['market_state_label']]}：{row['comparison_label']}，{row['metric_label']}，观测均值差 {num(row['observed_mean_diff'])}，Holm p={num(row['p_value_holm_main'])}，95% 区间 [{num(row['ci_low_main'])}, {num(row['ci_high_main'])}]。")
        md_lines.append("")

    md_lines.append("## 五、复现记录（Reproducibility Record）")
    md_lines.append("")
    md_lines.append(f"冻结统一收益矩阵 SHA256：`{frozen['unified_returns_actual_sha256'] or frozen['unified_returns_expected_sha256']}`")
    md_lines.append("")
    md_lines.append("输入表 SHA256：")
    for name, hash_value in frozen["input_file_sha256"].items():
        md_lines.append(f"- `{name}`：`{hash_value}`")
    md_lines.append("")
    md_lines.append("复现命令（在仓库根目录执行）：")
    md_lines.append("```powershell")
    md_lines.append("py -3.14 performance\\market_environment_analysis.py --input-dir results/formal_performance --output-dir results/market_environment_revision --data-file data/unified_returns.xlsx")
    md_lines.append("py -3.14 performance\\build_market_environment_report.py --analysis-dir results/market_environment_revision --output-dir results/market_environment_delivery --repo-dir .")
    md_lines.append("py -3.14 -m pytest tests/test_market_environment_revision.py -q")
    md_lines.append("```")
    md_lines.append("")
    md_lines.append("## 六、交付文件清单")
    md_lines.append("")
    md_lines.append("文件清单与 SHA256 见 `交付清单_manifest.json`。")
    md_text = "\n".join(md_lines)
    (out_dir / "报告_分市场环境绩效分析修订版.md").write_text(md_text, encoding="utf-8")
    copied.append(out_dir / "报告_分市场环境绩效分析修订版.md")

    # Word 报告。
    doc = Document()
    section = doc.sections[0]
    section.top_margin = Cm(2.5)
    section.bottom_margin = Cm(2.5)
    section.left_margin = Cm(2.5)
    section.right_margin = Cm(2.5)

    title = doc.add_paragraph()
    title.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = title.add_run("分市场环境绩效分析修订版报告")
    set_run_font(run, size=18, bold=True)
    add_paragraph(doc, "Market Environment Performance Analysis；T+1 周期对齐、联合分块 Bootstrap 与可复现交付口径", size=12, align=WD_ALIGN_PARAGRAPH.CENTER, indent=False)
    add_paragraph(doc, f"生成时间：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}；本次未调用付费 API，未修改第五阶段正式实验数据。", size=10.5, indent=False)

    add_heading(doc, "1. 核心结论与边界", 1)
    add_paragraph(doc, f"本次修订按实际 T+1 执行日（T+1 execution-date alignment）切分 135 个月度周期；共修正 {audit['reassigned_signal_dates']} 个月末信号日对应的日收益归属，其中 {audit['label_changed_trade_signal_dates']} 个日期涉及市场环境标签切换。修正后样本为偏多 {summary['sample_counts'].get('risk_on', 0)} 期、中性 {summary['sample_counts'].get('neutral', 0)} 期、偏空 {summary['sample_counts'].get('risk_off', 0)} 期、缺失 {summary['sample_counts'].get('missing', 0)} 期。")
    add_paragraph(doc, f"统计检验采用完整月度时间序列上的联合分块 Bootstrap（joint block bootstrap）：环境标签与配对差值同步重抽样，并在零假设下中心化（null centering）。主块长 {bootstrap['main_block_length']} 期，{bootstrap['sensitivity_block_lengths'][0]} 期和 {bootstrap['sensitivity_block_lengths'][1]} 期为敏感性检验；主 Holm 校正（Holm correction）范围是每个市场环境 × 指标内 B-A、C-A、D-A 三个比较。主检验族中共有 {len(significant)} 个比较达到 5% 显著性水平。")
    add_paragraph(doc, "结论边界：上述结果只能解释为同一市场环境内部某反馈组相对 A 的配对差异；本报告没有检验反馈效果在不同市场环境之间是否存在显著差异，也不能推断风险反馈机制在偏多、中性或偏空环境下“更有效”。传统基准仅作描述性对照，不参与反馈因果检验。")

    add_heading(doc, "2. 周期口径修正", 1)
    add_paragraph(doc, "周期按调仓表中的实际 T+1 trade_date 归属：第 i 个周期覆盖满足 trade_date_i <= date < trade_date_{i+1} 的交易日。周期首日以成交前净值 pre_trade_nav 为锚，首日评价收益使用 evaluation_return；最大回撤基于该锚点归一后的周期 NAV 序列计算，不再把每个周期财富序列重置为 1 后直接连乘日频净收益。")
    align_frame = pd.DataFrame([
        {"审计项目": "被提前归入新周期的月末信号日", "日期数": audit["reassigned_signal_dates"], "策略记录数": audit["rows_reassigned_to_previous_period"]},
        {"审计项目": "其中市场环境标签切换", "日期数": audit["label_changed_trade_signal_dates"], "策略记录数": audit["rows_label_changed_after_alignment"]},
        {"审计项目": "交易日数量", "日期数": audit["trading_days"], "策略记录数": ""},
        {"审计项目": "月度周期数量", "日期数": audit["periods"], "策略记录数": ""},
    ])
    add_table(doc, align_frame, ["审计项目", "日期数", "策略记录数"], ["审计项目", "日期数", "策略记录数"], numeric_cols=["日期数", "策略记录数"])

    add_heading(doc, "3. 市场环境规则与样本", 1)
    add_paragraph(doc, "市场环境划分在查看分组绩效结果前冻结，标签只用于事后分组，不进入模型输入。偏多条件为 mom_60d ≥ +5% 且 vol_20d_ann < 20%；偏空条件为 mom_60d ≤ −5% 或 vol_20d_ann ≥ 25%；中性环境判定条件统一为“其余情形”；证据缺失、非有限值或窗口不足归入缺失。")
    rule_frame = pd.DataFrame([
        {"环境": STATE_CN[k], "样本期数": summary["sample_counts"].get(k, 0), "判定条件": rules["classification"].get(k, "")}
        for k in STATE_ORDER if summary["sample_counts"].get(k, 0) > 0
    ])
    add_table(doc, rule_frame, ["环境", "样本期数", "判定条件"], ["环境", "样本期数", "判定条件"], numeric_cols=["样本期数"])

    add_heading(doc, "4. 分环境绩效描述", 1)
    desc_cols = ["state_label", "strategy_label", "n_periods", "mean_period_return", "mean_period_vol_ann", "mean_period_max_drawdown", "mean_turnover", "mean_cost_amount", "mean_budget_deviation", "mean_max_rc", "mean_risk_neff"]
    desc_headers = ["环境", "策略", "期数", "平均周期收益", "年化波动", "最大回撤", "单边换手", "成本金额", "预算偏差", "最大风险贡献", "风险Neff"]
    desc = env_summary[desc_cols].copy()
    add_table(doc, desc, desc_cols, desc_headers, numeric_cols=[c for c in desc_cols if c not in ["state_label", "strategy_label"]])

    add_heading(doc, "5. 环境内部配对检验结果", 1)
    if len(significant):
        add_paragraph(doc, "下表列示主块长 5 期、Holm 校正后达到 5% 显著性水平的环境内部比较。未列示比较不代表两组完全相同，只表示在当前样本、块长和多重检验校正下未达到显著水平。")
        sig_cols = ["state_label", "comparison_label", "metric_label", "observed_mean_diff", "ci_low_main", "ci_high_main", "p_value_holm_main", "p_value_raw_block3", "p_value_raw_block8"]
        sig_headers = ["环境", "比较", "指标", "均值差", "CI下限", "CI上限", "Holm p(主)", "p(3期)", "p(8期)"]
        add_table(doc, significant.sort_values(["market_state_label", "metric_field", "comparison_label"]), sig_cols, sig_headers, numeric_cols=sig_cols[3:])
    else:
        add_paragraph(doc, "主块长 5 期、Holm 校正后没有达到 5% 显著性水平的环境内部比较。")

    add_heading(doc, "6. 图表", 1)
    for figure_name, caption in FIGURE_FILES:
        image_path = out_dir / figure_name
        doc.add_picture(str(image_path), width=Cm(15.5))
        last = doc.paragraphs[-1]
        last.alignment = WD_ALIGN_PARAGRAPH.CENTER
        add_paragraph(doc, caption, size=10.5, align=WD_ALIGN_PARAGRAPH.CENTER, indent=False)
        add_paragraph(doc, "数据来源：第五阶段正式本地绩效结果；统计口径见 `表3_分环境配对Bootstrap检验.csv` 与 `analysis_summary.json`。", size=10.5, indent=False)

    add_heading(doc, "7. 复现记录与限制", 1)
    add_paragraph(doc, f"冻结统一收益矩阵 SHA256：{frozen['unified_returns_actual_sha256'] or frozen['unified_returns_expected_sha256']}。输入表 SHA256 已写入 `analysis_summary.json` 和交付清单，用于核对本次分析是否基于冻结正式结果。")
    add_paragraph(doc, "统计局限：月度周期样本量有限，偏多环境仅 25 期；Bootstrap 分块只能缓解序列依赖，不能把有限样本扩展为独立重复实验。风险贡献、预算偏差、集中度和反馈有效性的完整归因归 4 号风险分析，本报告只把相关指标作为背景描述。")
    add_paragraph(doc, "复现命令：在仓库根目录先运行 `py -3.14 performance\\market_environment_analysis.py --input-dir results/formal_performance --output-dir results/market_environment_revision --data-file data/unified_returns.xlsx`，再运行报告生成脚本；输入和输出目录均可通过命令行参数指定，不依赖个人电脑固定路径。")

    docx_path = out_dir / "报告_分市场环境绩效分析修订版.docx"
    doc.save(docx_path)
    copied.append(docx_path)

    # Manifest: include report and copied tables/charts/code; hash after all files written.
    manifest: Dict[str, object] = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "analysis_input_dir": str(analysis_dir),
        "repo_dir": str(repo_dir),
        "frozen_data": frozen,
        "audit": audit,
        "sample_counts": summary["sample_counts"],
        "bootstrap": bootstrap,
        "boundary": summary["boundary"],
        "files": [],
    }
    for path in sorted(copied):
        if not path.exists():
            continue
        manifest["files"].append({
            "file": path.name,
            "size_bytes": path.stat().st_size,
            "sha256": sha256_file(path),
        })
    manifest_path = out_dir / "交付清单_manifest.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")

    # Rewrite manifest entry with its own hash after writing manifest.
    manifest["self_sha256"] = sha256_file(manifest_path)
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Delivery completed: {out_dir}")
    print(f"Files: {len(manifest['files']) + 1}; significant tests: {len(significant)}")


if __name__ == "__main__":
    main()
