"""风险预算传导机制分析（4 号，第五阶段延伸）。

传导链：
  大模型原始风险预算 → 平滑后预算 → 有效预算 → 优化后目标权重 → 实际风险贡献

回答：各环节改变了多少、平滑是否削弱模型意图、优化器与资产特性如何影响权重、
为什么风险贡献差异显著而资金权重与绩效接近。

口径与 3 号一致：Holm 校正、块长 5 期、5000 次 bootstrap、种子 20261204、alpha 0.05。
"""

from __future__ import annotations

import csv
import math
import os
import random
import sys
from typing import Dict, List, Mapping, Sequence, Tuple

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

CODES = ("510300", "511010", "518880")
NAMES = {"510300": "股票", "511010": "债券", "518880": "黄金"}
STRATEGIES = {
    "A_no_feedback": "A", "B_return_feedback": "B",
    "C_risk_feedback": "C", "D_attribution_feedback": "D",
}
PAIRS = (("B", "A"), ("C", "B"), ("D", "C"), ("D", "A"))
GROUPS = ("A", "B", "C", "D")

ALPHA, BOOTSTRAP, BLOCK, SEED = 0.05, 5000, 5, 20261204

METRICS = (
    ("intent", "模型意图强度"),
    ("smoothing_absorb", "平滑吸收"),
    ("pass_through", "意图传导率"),
    ("solver_residual", "求解残差"),
    ("weight_response", "预算到权重响应"),
)


def _f(row: Mapping, key: str) -> float:
    try:
        return float(row.get(key))
    except (TypeError, ValueError):
        return float("nan")


def l1(a: Sequence[float], b: Sequence[float]) -> float:
    return sum(abs(x - y) for x, y in zip(a, b))


def load(path: str) -> List[Dict]:
    rows = []
    with open(path, newline="", encoding="utf-8-sig") as stream:
        for row in csv.DictReader(stream):
            group = STRATEGIES.get(str(row.get("strategy", "")).strip())
            if group is None:
                continue
            rows.append({
                "group": group,
                "date": str(row.get("signal_date") or row.get("as_of_date"))[:10],
                "target_budget": [_f(row, f"target_budget_{c}") for c in CODES],
                "smoothed_budget": [_f(row, f"smoothed_budget_{c}") for c in CODES],
                "effective": [_f(row, f"budget_{c}") for c in CODES],
                "target_weight": [_f(row, f"target_{c}") for c in CODES],
                "rc": [_f(row, f"rc_{c}") for c in CODES],
                "rc_before": [_f(row, f"rc_before_{c}") for c in CODES],
                "max_rc": _f(row, "max_rc"),
                "risk_neff": _f(row, "risk_neff"),
                "turnover": _f(row, "turnover"),
            })
    rows.sort(key=lambda r: (r["group"], r["date"]))
    return rows


def transmission(rows: Sequence[Mapping]) -> List[Dict]:
    """逐期计算各环节的变化量。"""
    out = []
    for group in GROUPS:
        block = [r for r in rows if r["group"] == group]
        for i, row in enumerate(block):
            prev = block[i - 1] if i > 0 else None
            prev_effective = prev["effective"] if prev else [1 / 3] * 3
            intent = l1(row["target_budget"], prev_effective)
            smooth = l1(row["smoothed_budget"], row["target_budget"])
            effective_gap = l1(row["effective"], row["smoothed_budget"])
            realized = l1(row["effective"], prev_effective)
            residual = l1(row["rc"], row["effective"]) / 2
            weight_move = l1(row["target_weight"], prev["target_weight"] if prev else [1 / 3] * 3)
            out.append({
                "group": group,
                "date": row["date"],
                "intent": intent,
                "smoothing_absorb": smooth,
                "effective_gap": effective_gap,
                "pass_through": (realized / intent) if intent > 1e-9 else float("nan"),
                "solver_residual": residual,
                "weight_move": weight_move,
                "weight_response": (weight_move / realized) if realized > 1e-9 else float("nan"),
                "rc_bond": row["rc"][1],
                "w_bond": row["target_weight"][1],
            })
    return out


def summary(trans: Sequence[Mapping]) -> List[Dict]:
    rows = []
    for group in GROUPS:
        block = [r for r in trans if r["group"] == group]
        def mean(key):
            values = [r[key] for r in block if r[key] == r[key]]
            return sum(values) / len(values) if values else float("nan")
        rows.append({
            "group": group,
            "periods": len(block),
            "mean_intent": mean("intent"),
            "mean_smoothing_absorb": mean("smoothing_absorb"),
            "smoothing_share": mean("smoothing_absorb") / mean("intent") if mean("intent") else float("nan"),
            "mean_effective_gap": mean("effective_gap"),
            "mean_pass_through": mean("pass_through"),
            "mean_solver_residual": mean("solver_residual"),
            "mean_weight_move": mean("weight_move"),
            "mean_weight_response": mean("weight_response"),
            "std_rc_bond": _std([r["rc_bond"] for r in block]),
            "std_w_bond": _std([r["w_bond"] for r in block]),
        })
    return rows


def _std(values: Sequence[float]) -> float:
    clean = [v for v in values if v == v]
    if len(clean) < 2:
        return float("nan")
    center = sum(clean) / len(clean)
    return math.sqrt(sum((v - center) ** 2 for v in clean) / (len(clean) - 1))


def block_indices(n: int, block: int, rng: random.Random) -> List[int]:
    starts = list(range(0, n, block))
    picked: List[int] = []
    while len(picked) < n:
        s = rng.choice(starts)
        picked.extend(range(s, min(s + block, n)))
    return picked[:n]


def paired(trans: Sequence[Mapping], left: str, right: str, key: str) -> Dict[str, float]:
    by = {g: {r["date"]: r[key] for r in trans if r["group"] == g} for g in (left, right)}
    dates = sorted(set(by[left]) & set(by[right]))
    diffs = [by[left][d] - by[right][d] for d in dates
             if by[left][d] == by[left][d] and by[right][d] == by[right][d]]
    if len(diffs) < 5:
        return {}
    rng = random.Random(SEED)
    means = []
    for _ in range(BOOTSTRAP):
        idx = block_indices(len(diffs), BLOCK, rng)
        sample = [diffs[i] for i in idx]
        means.append(sum(sample) / len(sample))
    means.sort()
    below = sum(1 for m in means if m <= 0)
    above = sum(1 for m in means if m >= 0)
    return {
        "periods": len(diffs),
        "mean_diff": sum(diffs) / len(diffs),
        "ci_low": means[int(0.025 * len(means))],
        "ci_high": means[int(0.975 * len(means)) - 1],
        "p_value": min(1.0, 2 * min(below + 1, above + 1) / (len(means) + 1)),
    }


def tests(trans: Sequence[Mapping]) -> List[Dict]:
    rows = []
    for left, right in PAIRS:
        for key, label in METRICS:
            result = paired(trans, left, right, key)
            if result:
                rows.append({"contrast": f"{left}-{right}", "metric": label,
                             "metric_key": key, **result})
    for metric in {r["metric"] for r in rows}:
        block = sorted([r for r in rows if r["metric"] == metric], key=lambda r: r["p_value"])
        running = 0.0
        for i, row in enumerate(block):
            running = max(running, min(1.0, (len(block) - i) * row["p_value"]))
            row["p_holm"] = running
            row["significant"] = bool(running < ALPHA)
    return rows


def asset_response(rows: Sequence[Mapping]) -> List[Dict]:
    """单资产响应：Δ权重对 Δ该类资产预算 的 OLS 回归斜率（逐期差分，|Δ预算|>0.1pp）。

    与报告口径一致：用一个斜率概括该资产的响应，避免逐期比值被小分母放大。
    """
    out = []
    for group in GROUPS:
        block = [r for r in rows if r["group"] == group]
        for j, code in enumerate(CODES):
            xs, ys = [], []
            for i in range(1, len(block)):
                db = block[i]["effective"][j] - block[i - 1]["effective"][j]
                dw = block[i]["target_weight"][j] - block[i - 1]["target_weight"][j]
                if abs(db) <= 0.001:
                    continue
                xs.append(db)
                ys.append(dw)
            if len(xs) < 10:
                continue
            mx = sum(xs) / len(xs)
            my = sum(ys) / len(ys)
            cov = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / (len(xs) - 1)
            var = sum((x - mx) ** 2 for x in xs) / (len(xs) - 1)
            out.append({"group": group, "asset": NAMES[code], "n": len(xs),
                        "slope_dw_db": cov / var if var > 0 else float("nan")})
    return out


def bond_panel(rows: Sequence[Mapping]) -> List[Dict]:
    """逐期债券权重与风险贡献，用于计算弹性与效应量。"""
    out = []
    for group in GROUPS:
        block = [r for r in rows if r["group"] == group]
        for i, row in enumerate(block):
            prev = block[i - 1] if i > 0 else None
            dw = row["target_weight"][1] - (prev["target_weight"][1] if prev else 1 / 3)
            drc = row["rc"][1] - (prev["rc"][1] if prev else 1 / 3)
            out.append({"group": group, "date": row["date"], "dw_bond": dw, "drc_bond": drc,
                        "w_bond": row["target_weight"][1], "rc_bond": row["rc"][1],
                        "asset_w": row["target_weight"], "asset_rc": row["rc"],
                        "max_rc": row["max_rc"], "risk_neff": row["risk_neff"],
                        "turnover": row["turnover"]})
    return out


def effect_sizes(panel: Sequence[Mapping], daily: Mapping[str, Sequence[Mapping]] = None) -> List[Dict]:
    """配对效应量：比较“权重差异”“风险贡献差异”“日收益差异”的标准化大小。"""
    import statistics
    rows = []

    def add(contrast, metric, diffs):
        mean = sum(diffs) / len(diffs)
        std = statistics.stdev(diffs) if len(diffs) > 1 else float("nan")
        rows.append({"contrast": contrast, "metric": metric, "n": len(diffs),
                     "mean_diff": mean, "std_diff": std,
                     "cohen_d": mean / std if std else float("nan")})

    for left, right in PAIRS:
        a = {r["date"]: r for r in panel if r["group"] == left}
        b = {r["date"]: r for r in panel if r["group"] == right}
        dates = sorted(set(a) & set(b))
        for j, code in enumerate(CODES):
            add(f"{left}-{right}", f"w_{NAMES[code]}_level",
                [a[d]["asset_w"][j] - b[d]["asset_w"][j] for d in dates])
            add(f"{left}-{right}", f"rc_{NAMES[code]}_level",
                [a[d]["asset_rc"][j] - b[d]["asset_rc"][j] for d in dates])
        for key, label in (("max_rc", "max_rc_level"), ("risk_neff", "risk_neff_level"),
                           ("turnover", "turnover_level")):
            add(f"{left}-{right}", label, [a[d][key] - b[d][key] for d in dates])
        if daily:
            da = {r["date"]: r["net_return"] for r in daily.get(left, [])}
            db = {r["date"]: r["net_return"] for r in daily.get(right, [])}
            common = sorted(set(da) & set(db))
            add(f"{left}-{right}", "daily_return", [da[d] - db[d] for d in common])
    return rows


def sensitivity(rows: Sequence[Mapping]) -> List[Dict]:
    """ΔRC 对 Δ权重 的单资产回归斜率（与单资产响应同口径，仅因变量不同）。"""
    out = []
    for group in GROUPS:
        block = [r for r in rows if r["group"] == group]
        for j, code in enumerate(CODES):
            xs, ys = [], []
            for i in range(1, len(block)):
                dw = block[i]["target_weight"][j] - block[i - 1]["target_weight"][j]
                drc = block[i]["rc"][j] - block[i - 1]["rc"][j]
                if abs(dw) <= 1e-5:
                    continue
                xs.append(dw); ys.append(drc)
            if len(xs) < 10:
                continue
            mx = sum(xs) / len(xs); my = sum(ys) / len(ys)
            cov = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / (len(xs) - 1)
            var = sum((x - mx) ** 2 for x in xs) / (len(xs) - 1)
            out.append({"group": group, "asset": NAMES[code], "n": len(xs),
                        "slope_drc_dw": cov / var if var > 0 else float("nan"),
                        "std_rc": _std([r["rc"][j] for r in block]),
                        "std_w": _std([r["target_weight"][j] for r in block])})
    return out


def write_csv(rows: Sequence[Mapping], path: str) -> str:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    return path


def funnel_chart(summary_rows: Sequence[Mapping], path: str) -> str:
    W, H = 900, 520
    stages = [("mean_intent", "模型意图"), ("mean_smoothing_absorb", "平滑吸收"),
              ("mean_solver_residual", "求解残差"), ("mean_weight_move", "权重变动")]
    left, top, width, height = 120, 90, 700, 300
    mx = max(float(r[k]) for r in summary_rows for k, _ in stages) or 1.0
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" font-family="Hiragino Sans GB, PingFang SC, sans-serif">',
             f'<rect width="{W}" height="{H}" fill="white"/>',
             '<text x="40" y="40" font-size="20" fill="#141414">传导链各环节平均变动幅度（占组合比例）</text>']
    colors = {"A": "#1c52a0", "B": "#3f8f4f", "C": "#c6581c", "D": "#8a3fa0"}
    for s, (key, label) in enumerate(stages):
        x = left + s * (width / len(stages))
        for i, row in enumerate(summary_rows):
            value = float(row[key])
            h = max(2.0, value / mx * height)
            bw = width / len(stages) / (len(summary_rows) + 1)
            bx = x + i * bw
            parts.append(f'<rect x="{bx:.1f}" y="{top+height-h:.1f}" width="{bw*0.9:.1f}" height="{h:.1f}" fill="{colors[row["group"]]}"/>')
        parts.append(f'<text x="{x + 10:.1f}" y="{top+height+26}" font-size="15" fill="#141414">{label}</text>')
    legend_x = left
    for group in GROUPS:
        parts.append(f'<rect x="{legend_x}" y="{H-50}" width="12" height="12" fill="{colors[group]}"/>')
        parts.append(f'<text x="{legend_x+18}" y="{H-39}" font-size="14" fill="#333">{group} 组</text>')
        legend_x += 90
    parts.append("</svg>")
    with open(path, "w", encoding="utf-8") as stream:
        stream.write("\n".join(parts))
    return path


def main(argv=None) -> int:
    import argparse
    parser = argparse.ArgumentParser(description="风险预算传导机制分析")
    parser.add_argument("--rebalance", required=True)
    parser.add_argument("--daily", default=None, help="daily_portfolio.csv（可选，用于收益效应量）")
    parser.add_argument("--out", default="results/stage5_transmission")
    args = parser.parse_args(argv)

    rows = load(args.rebalance)
    trans = transmission(rows)
    summary_rows = summary(trans)
    test_rows = tests(trans)
    sens = sensitivity(rows)
    panel = bond_panel(rows)
    responses = asset_response(rows)
    response_summary = responses
    daily = {}
    if args.daily and os.path.exists(args.daily):
        with open(args.daily, newline="", encoding="utf-8-sig") as stream:
            for row in csv.DictReader(stream):
                group = str(row.get("group", "")).strip()
                if group in GROUPS:
                    daily.setdefault(group, []).append(
                        {"date": str(row["date"])[:10], "net_return": _f(row, "net_return")})
    effects = effect_sizes(panel, daily)

    print("=== 各环节平均变动（占组合比例）===")
    for r in summary_rows:
        print(f"  {r['group']} 组 意图 {r['mean_intent']:.4f} 平滑吸收 {r['mean_smoothing_absorb']:.4f} "
              f"({r['smoothing_share']:.1%}) 传导率 {r['mean_pass_through']:.2f} "
              f"求解残差 {r['mean_solver_residual']:.4f} 权重响应 {r['mean_weight_response']:.2f}")
    print("\n=== 组间差异（Holm）===")
    for r in test_rows:
        if r["metric_key"] in ("pass_through", "solver_residual", "smoothing_absorb"):
            print(f"  {r['contrast']:<5} {r['metric']:<8} {r['mean_diff']:+.4f} "
                  f"[{r['ci_low']:+.4f},{r['ci_high']:+.4f}] p_holm={r['p_holm']:.4f} "
                  f"{'显著' if r['significant'] else '未检出'}")
    print("\n=== 单资产响应（Δ权重 / Δ预算）===")
    for r in response_summary:
        print(f"  {r['group']} 组 {r['asset']} 回归斜率 {r['slope_dw_db']:+.3f} (n={r['n']})")
    print("\n=== 配对效应量（均值/标准差）===")
    for r in effects:
        print(f"  {r['contrast']:<5} {r['metric']:<10} 均值 {r['mean_diff']:+.4f} "
              f"std {r['std_diff']:.4f} d={r['cohen_d']:+.2f}")
    print("\n=== 权重与风险贡献敏感度 ===")
    for r in sens:
        print(f"  {r['group']} 组 {r['asset']} ΔRC/Δw 斜率 {r['slope_drc_dw']:+.3f} "
              f"std(RC) {r['std_rc']:.4f} std(w) {r['std_w']:.4f}")

    write_csv(summary_rows, os.path.join(args.out, "transmission_summary.csv"))
    write_csv(test_rows, os.path.join(args.out, "transmission_tests.csv"))
    write_csv(sens, os.path.join(args.out, "transmission_sensitivity.csv"))
    write_csv(trans, os.path.join(args.out, "transmission_panel.csv"))
    write_csv(panel, os.path.join(args.out, "transmission_bond_panel.csv"))
    write_csv(effects, os.path.join(args.out, "transmission_effect_sizes.csv"))
    write_csv(response_summary, os.path.join(args.out, "transmission_asset_response.csv"))
    print("图:", funnel_chart(summary_rows, os.path.join(args.out, "transmission_funnel.svg")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
