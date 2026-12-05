"""生成 3 号 Stage5 绩效分析的精简交付包。

精简原则：保留报告、关键汇总 CSV、必要图表和复核哈希；不纳入逐日组合表、
调仓风险明细表、逐期权重明细和原始输入附件。完整结果仍保留在
results/formal_performance 与桌面完整交付文件夹中。
"""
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
DESKTOP = Path(r"C:\Users\lenovo\Desktop")
DEST = DESKTOP / "Stage5_3号绩效分析_精简版_20261204"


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


def copy_file(src: Path, name: str, manifest: list[dict]) -> None:
    DEST.mkdir(parents=True, exist_ok=True)
    target = DEST / name
    shutil.copy2(src, target)
    manifest.append({"file": name, "source": str(src.relative_to(ROOT)),
                     "sha256": sha256(target), "bytes": target.stat().st_size})


def set_font(doc: Document) -> None:
    style = doc.styles["Normal"]
    style.font.name = "Microsoft YaHei"
    style.font.size = Pt(10)
    style._element.rPr.rFonts.set(qn("w:eastAsia"), "Microsoft YaHei")


def add_table(doc: Document, headers: list[str], rows: list[list[str]]) -> None:
    table = doc.add_table(rows=1, cols=len(headers))
    table.style = "Table Grid"
    for i, header in enumerate(headers):
        table.rows[0].cells[i].text = header
    for row in rows:
        cells = table.add_row().cells
        for i, value in enumerate(row):
            cells[i].text = value
    for table in doc.tables:
        for row in table.rows:
            for cell in row.cells:
                for paragraph in cell.paragraphs:
                    for run in paragraph.runs:
                        run.font.size = Pt(9)


def caption(doc: Document, text: str) -> None:
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.add_run(text).font.size = Pt(9)


def main() -> int:
    if DEST.exists():
        shutil.rmtree(DEST)
    DEST.mkdir(parents=True)
    manifest: list[dict] = []

    performance = read_csv(FORMAL / "performance_comparison.csv")
    bootstrap = read_csv(SIG / "sharpe_bootstrap_comparison.csv")
    state = read_csv(SIG / "market_state_performance.csv")
    weight = read_csv(SUPP / "weight_divergence_summary.csv")
    event = read_csv(SUPP / "event_20161215_sensitivity.csv")
    efficiency = read_csv(SIG / "trading_efficiency_bootstrap.csv")

    copy_file(FORMAL / "performance_comparison.csv", "01_七策略绩效对比.csv", manifest)
    copy_file(SIG / "sharpe_bootstrap_comparison.csv", "02_Sharpe配对Bootstrap检验.csv", manifest)
    copy_file(SIG / "market_state_performance.csv", "03_分市场状态表现.csv", manifest)
    copy_file(SUPP / "weight_divergence_summary.csv", "04_权重分化检验.csv", manifest)
    copy_file(SUPP / "event_20161215_sensitivity.csv", "05_2016-12-15事件敏感性.csv", manifest)
    copy_file(SIG / "trading_efficiency_bootstrap.csv", "06_换手与成本效率Bootstrap检验.csv", manifest)

    charts = [
        (FORMAL / "nav_comparison.png", "图1_累计净值对比.png", "图 1　七策略累计净值对比"),
        (FORMAL / "drawdown_comparison.png", "图2_回撤对比.png", "图 2　七策略回撤对比"),
        (SIG / "sharpe_bootstrap_ci.png", "图3_Sharpe差异Bootstrap置信区间.png", "图 3　A–D Sharpe 差异置信区间"),
        (SIG / "market_state_performance.png", "图4_分市场状态表现.png", "图 4　分市场状态前瞻表现"),
        (SUPP / "weight_divergence_l1.png", "图5_目标权重L1距离.png", "图 5　A–D 目标权重 L1 距离"),
        (SIG / "turnover_efficiency_ci.png", "图6_换手效率Bootstrap置信区间.png", "图 6　D 相对其他组的换手差异置信区间"),
        (SIG / "transaction_cost_efficiency_ci.png", "图7_交易成本效率Bootstrap置信区间.png", "图 7　D 相对其他组的成本金额差异置信区间"),
    ]
    for src, name, _ in charts:
        copy_file(src, name, manifest)

    perf_rows = [[
        r["label"], pct(r["annual_return"]), pct(r["annual_vol"]), num(r["sharpe"]),
        pct(r["max_drawdown"]), pct(r["annual_turnover"]),
        pct(r["annual_turnover_by_rebalance"]),
    ] for r in performance]
    boot_rows = [[
        r["comparison_id"], num(r["observed_sharpe_diff"]),
        f"[{num(r['ci_low_95'])}, {num(r['ci_high_95'])}]",
        num(r["p_value"]), num(r["holm_adjusted_p"]), "否" if r["significant_at_5pct"] == "False" else "是",
    ] for r in bootstrap]
    eff_rows = [[
        r["metric_label"], r["comparison_id"], num(r["observed_mean_diff"]),
        f"[{num(r['ci_low_95'])}, {num(r['ci_high_95'])}]",
        num(r["p_value"]), num(r["holm_adjusted_p"]),
        "否" if r["significant_at_5pct"] == "False" else "是",
    ] for r in efficiency]
    weight_rows = [[
        r["pair"], pct(r["mean_l1"], 3), pct(r["max_l1"], 3), r["max_l1_date"],
        pct(r["near_identical_share"], 2),
        pct(r["l1_below_1pct_share"], 2), pct(r["l1_below_2pct_share"], 2),
        pct(r["l1_below_5pct_share"], 2),
    ] for r in weight]
    model_strategies = {"A_no_feedback", "B_return_feedback", "C_risk_feedback", "D_attribution_feedback"}
    state_rows = [[
        r["strategy"], r["state"], pct(r["mean_forward_return"], 3),
        pct(r["median_forward_vol"], 3), pct(r["mean_max_drawdown"], 3),
    ] for r in state if r["strategy"] in model_strategies]
    event_rows = [[
        r["label"], pct(r["original_max_drawdown"]), pct(r["sensitivity_max_drawdown"]),
        num(r["original_sharpe"]), num(r["sensitivity_sharpe"]),
    ] for r in event if r["strategy"] in model_strategies]

    doc = Document()
    set_font(doc)
    title = doc.add_paragraph()
    title.alignment = WD_ALIGN_PARAGRAPH.CENTER
    title.add_run("Stage 5 绩效分析精简版（Performance Summary）").bold = True
    caption(doc, "3 号：樊谷浩｜2015-09-01 至 2026-11-20｜135 次调仓、540 次模型决策")

    doc.add_heading("结论", level=1)
    doc.add_paragraph(
        "A–D 四组绩效高度接近；配对 Sharpe 差异未检出统计显著差异。实测 Sharpe 排序为 D 1.0484 > B 1.0453 > A 1.0448 > C 1.0405，"
        "D 在 A–D 中描述性排序第一，但未统计显著优于其他组；样本期内风险平价 Sharpe 最高。四组权重每期均有差异，平均 L1 为 1.34%–2.26%，因此不能写成“四组无差异”。"
    )
    doc.add_paragraph(
        "交易效率：D 相对 A/B/C 的单边换手和成本金额均更低，配对 Bootstrap 95% 置信区间均低于 0，Holm 校正后 5% 显著；成本金额未换算 bps，分母口径待 5 号确认。"
    )
    doc.add_paragraph(
        "2016-12-15 当日损失约占 A–D 最大回撤的 33.3%–34.3%；其余约 3.05–3.20pp 来自 2016-11-09 起的累计回撤，不能表述为“回撤主要由事件当日构成”。"
        "事件日债券期初权重区间为 81.7%–83.8%；剔除当日后最大回撤改善，Sharpe 排序不变。限制：30 条逐句数值一致性抽样尚未闭环；反馈机制有效性归 4 号风险分析。"
    )

    doc.add_heading("关键绩效", level=1)
    add_table(doc, ["策略", "年化收益", "年化波动", "Sharpe", "最大回撤",
                    "冻结年化换手", "调仓期年化换手(补充)"], perf_rows)
    doc.add_picture(str(DEST / charts[0][1]), width=Cm(13.5))
    caption(doc, charts[0][2])
    doc.add_picture(str(DEST / charts[1][1]), width=Cm(13.5))
    caption(doc, charts[1][2])

    doc.add_heading("显著性、交易效率与权重分化", level=1)
    add_table(doc, ["比较", "Sharpe 差", "95% 置信区间", "p 值", "Holm p", "5% 显著"], boot_rows)
    doc.add_picture(str(DEST / charts[2][1]), width=Cm(13.5))
    caption(doc, charts[2][2])
    add_table(doc, ["指标", "比较", "均值差", "95% 置信区间", "p 值", "Holm p", "5% 显著"], eff_rows)
    doc.add_picture(str(DEST / charts[5][1]), width=Cm(13.5))
    caption(doc, charts[5][2])
    doc.add_picture(str(DEST / charts[6][1]), width=Cm(13.5))
    caption(doc, charts[6][2])
    add_table(doc, ["配对", "平均 L1", "最大 L1", "最大 L1 日期", "数值相同占比",
                    "L1<1%占比", "L1<2%占比", "L1<5%占比"], weight_rows)
    doc.add_picture(str(DEST / charts[4][1]), width=Cm(13.5))
    caption(doc, charts[4][2])

    doc.add_heading("状态表现与事件敏感性", level=1)
    add_table(doc, ["策略", "状态", "平均前瞻收益", "中位前瞻波动", "平均前瞻回撤"], state_rows)
    doc.add_picture(str(DEST / charts[3][1]), width=Cm(13.5))
    caption(doc, charts[3][2])
    add_table(doc, ["策略", "原始最大回撤", "敏感性最大回撤", "原始 Sharpe", "敏感性 Sharpe"], event_rows)
    doc.add_paragraph(
        "口径：日频净收益；几何年化；Sharpe 无风险利率 1.5%；Sharpe 区块长度 20 个交易日，换手 / 成本区块长度 5 个调仓期；"
        "Bootstrap 5,000 次；种子 20261204；Holm 校正 5%。精简版未纳入逐日明细、调仓风险明细、逐期权重明细和原始输入附件；完整复核材料见 results/formal_performance。"
    )
    doc.save(DEST / "Stage5_3号绩效分析报告_精简版.docx")

    md = """# Stage 5 绩效分析精简版（Performance Summary）

3 号：樊谷浩｜2015-09-01 至 2026-11-20｜135 次调仓、540 次模型决策

## 结论

A–D 四组绩效高度接近；配对 Sharpe 差异未检出统计显著差异。实测 Sharpe 排序为 D 1.0484 > B 1.0453 > A 1.0448 > C 1.0405，D 在 A–D 中描述性第一；样本期内风险平价 Sharpe 最高。四组权重每期均有差异，平均 L1 为 1.34%–2.26%，因此不能写成“四组无差异”。

D 相对 A/B/C 的单边换手和成本金额均更低，配对 Bootstrap 95% 置信区间均低于 0，Holm 校正后 5% 显著；成本金额未换算 bps，分母口径待 5 号确认。

2016-12-15 当日损失约占 A–D 最大回撤的 33.3%–34.3%；其余约 3.05–3.20pp 来自 2016-11-09 起的累计回撤，不能表述为“回撤主要由事件当日构成”。事件日债券期初权重区间为 81.7%–83.8%；剔除当日后最大回撤改善，Sharpe 排序不变。限制：30 条逐句数值一致性抽样尚未闭环；反馈机制有效性归 4 号风险分析。

## 交付文件

- `01_七策略绩效对比.csv`
- `02_Sharpe配对Bootstrap检验.csv`
- `03_分市场状态表现.csv`
- `04_权重分化检验.csv`
- `05_2016-12-15事件敏感性.csv`
- `06_换手与成本效率Bootstrap检验.csv`
- 图 1–7：净值、回撤、Sharpe 置信区间、市场状态、权重 L1 距离、换手效率、成本效率

口径：日频净收益；几何年化；Sharpe 无风险利率 1.5%；Sharpe 区块长度 20 个交易日，换手 / 成本区块长度 5 个调仓期；Bootstrap 5,000 次；种子 20261204；Holm 校正 5%。
"""
    (DEST / "Stage5_3号绩效分析报告_精简版.md").write_text(md, encoding="utf-8")

    manifest.append({"file": "Stage5_3号绩效分析报告_精简版.docx", "sha256": sha256(DEST / "Stage5_3号绩效分析报告_精简版.docx"),
                      "bytes": (DEST / "Stage5_3号绩效分析报告_精简版.docx").stat().st_size})
    manifest.append({"file": "Stage5_3号绩效分析报告_精简版.md", "sha256": sha256(DEST / "Stage5_3号绩效分析报告_精简版.md"),
                      "bytes": (DEST / "Stage5_3号绩效分析报告_精简版.md").stat().st_size})
    (DEST / "文件清单与哈希.json").write_text(json.dumps({
        "destination": str(DEST),
        "note": "Lite delivery: summary CSVs and retained charts only; daily/rebalance/weight panel details remain in results/formal_performance.",
        "files": manifest,
    }, ensure_ascii=False, indent=2), encoding="utf-8")

    archive = shutil.make_archive(str(DESKTOP / "Stage5_3号绩效分析_精简版_20261204"), "zip", DEST)
    print(json.dumps({"destination": str(DEST), "archive": archive, "files": len(manifest),
                      "bytes": sum(item["bytes"] for item in manifest)}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
