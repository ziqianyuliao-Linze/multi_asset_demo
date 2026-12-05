"""风险反馈有效性的推断分析（4 号，第三阶段）。

在 feedback_effectiveness.py 的描述统计之上，补三件事：
  1. 四层预算分解：原始预算 → 平滑预算 → 有效预算 → 实际风险贡献；
  2. 组间配对检验：B−A、C−B、D−C、D−A，按周期分块 bootstrap 给出 95% 区间；
  3. 市场状态与子样本拆分。

方法在运行前冻结（见 FROZEN 区块），不根据离线结果调整。
"""

from __future__ import annotations

import csv
import math
import os
import random
import sys
from typing import Dict, List, Mapping, Sequence, Tuple

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for extra in ("", "risk_metrics"):
    path = os.path.join(ROOT, extra)
    if path and path not in sys.path:
        sys.path.insert(0, path)

import numpy as np

try:
    from . import risk_feedback as rf
except ImportError:
    import risk_feedback as rf          # type: ignore[no-redef]

CODES = ("510300", "511010", "518880")
GROUPS = ("A", "B", "C", "D")
TRADING_DAYS = 250

# ---- 冻结的检验方法（先冻结，后看结果）----
FROZEN = {
    "seed": 20261203,
    "bootstrap_samples": 5000,
    "block_length": 5,          # 以 5 个调仓周期为一块，保留自相关
    "alpha": 0.05,
    "pairs": (("B", "A"), ("C", "B"), ("D", "C"), ("D", "A")),
    "metrics": ("budget_deviation", "max_rc", "risk_neff",
                "cycle_vol", "cycle_cvar", "cycle_mdd", "cycle_return"),
    "layers": ("target", "smoothed", "effective", "actual"),
    "eras": (("2015-09-01", "2018-12-31"), ("2019-01-01", "2022-12-31"),
             ("2023-01-01", "2026-11-20")),
}


def load_matrix(matrix: str) -> List[Tuple[str, List[float]]]:
    try:
        from data_processing.data_loader import load_unified_returns
        df = load_unified_returns(matrix)
        return [(str(i)[:10], list(row)) for i, row in df.iterrows()]
    except Exception:
        import pandas as pd
        df = pd.read_excel(matrix, sheet_name="日收益率矩阵")
        df.columns = ["date", *CODES]
        df["date"] = pd.to_datetime(df["date"])
        return [(str(d)[:10], list(row)) for d, row in df.set_index("date").iterrows()]


def _f(row: Mapping, *names) -> float:
    for n in names:
        v = row.get(n)
        if v not in (None, ""):
            try:
                return float(v)
            except ValueError:
                return float("nan")
    return float("nan")


def neff(values: Sequence[float]) -> float:
    total = sum(v * v for v in values)
    return 1.0 / total if total > 0 else float("nan")


def build_samples(matrix_path: str, rebalance_path: str) -> List[Dict]:
    """每个调仓周期×组一行，含四层预算与实际风险贡献。"""
    records = load_matrix(matrix_path)
    positions = {d: i for i, (d, _) in enumerate(records)}
    out: List[Dict] = []
    with open(rebalance_path, newline="", encoding="utf-8-sig") as stream:
        for row in csv.DictReader(stream):
            group = str(row["group"]).strip()
            signal_date = str(row.get("signal_date") or row.get("as_of_date"))[:10]
            idx = positions.get(signal_date)
            if idx is None or idx < TRADING_DAYS:
                continue
            window = [r for _, r in records[idx - TRADING_DAYS + 1: idx + 1]]
            cov = rf.checked_covariance(rf.covariance(window))
            if not rf.positive_definite(cov):
                cov, _ = rf.ledoit_wolf(window)
            weights = [_f(row, f"w_{c}") for c in CODES]
            if any(~np.isfinite(weights)) or sum(weights) <= 0:
                continue
            rc = np.asarray(rf.risk_contributions(weights, [list(map(float, r)) for r in cov]),
                            dtype=float)
            layers = {
                "target": [_f(row, f"target_budget_{c}") for c in CODES],
                "smoothed": [_f(row, f"smoothed_budget_{c}") for c in CODES],
                "effective": [_f(row, f"budget_{c}") for c in CODES],
                "actual": list(map(float, rc)),
            }
            if any(x != x for x in layers["effective"]):
                continue
            eff = np.asarray(layers["effective"], dtype=float)
            out.append({
                "cycle": int(row.get("cycle_index") or 0),
                "group": group,
                "signal_date": signal_date,
                "trade_date": str(row.get("trade_date") or signal_date)[:10],
                "state": str(row.get("market_state_label") or ""),
                "layers": layers,
                "budget_deviation": float(np.max(np.abs(rc - eff))),
                "smoothing_drift": float(np.max(np.abs(
                    np.asarray(layers["smoothed"], dtype=float) - np.asarray(layers["target"], dtype=float)))),
                "max_rc": float(np.max(rc)),
                "risk_neff": neff(rc),
                "max_weight": max(weights),
                "funding_neff": neff(weights),
                "layer_neff": {k: neff(v) for k, v in layers.items()},
            })
    out.sort(key=lambda r: (r["cycle"], r["group"]))
    return out


def load_daily(path: str) -> Dict[str, List[Tuple[str, float]]]:
    grouped: Dict[str, List[Tuple[str, float]]] = {g: [] for g in GROUPS}
    with open(path, newline="", encoding="utf-8-sig") as stream:
        for row in csv.DictReader(stream):
            group = str(row.get("group", "")).strip()
            ret = _f(row, "net_return", "daily_return", "ret")
            if group in grouped and ret == ret:
                grouped[group].append((str(row["date"])[:10], ret))
    for rows in grouped.values():
        rows.sort()
    return grouped


def attach_cycle_metrics(samples: Sequence[Dict], daily: Mapping[str, Sequence[Tuple[str, float]]]) -> None:
    """为每个调仓周期补充该持有期的波动、CVaR、最大回撤与累计收益。"""
    for group in GROUPS:
        block = sorted([s for s in samples if s["group"] == group], key=lambda s: s["cycle"])
        series = list(daily.get(group, []))
        for i, sample in enumerate(block):
            start = sample["trade_date"] if "trade_date" in sample else sample["signal_date"]
            end = block[i + 1]["signal_date"] if i + 1 < len(block) else "9999-12-31"
            window = [r for d, r in series if start <= d < end]
            if len(window) < 5:
                sample.update(cycle_vol=float("nan"), cycle_cvar=float("nan"),
                              cycle_mdd=float("nan"), cycle_return=float("nan"))
                continue
            nav, peak, worst = 1.0, 1.0, 0.0
            for r in window:
                nav *= (1 + r)
                peak = max(peak, nav)
                worst = min(worst, nav / peak - 1)
            center = sum(window) / len(window)
            variance = sum((x - center) ** 2 for x in window) / (len(window) - 1)
            losses = sorted((-r for r in window), reverse=True)[: max(1, math.ceil(0.05 * len(window)))]
            sample.update(
                cycle_vol=math.sqrt(variance * 250),
                cycle_cvar=sum(losses) / len(losses),
                cycle_mdd=worst,
                cycle_return=nav - 1,
            )


def mock_budget_check(samples: Sequence[Mapping]) -> List[Dict]:
    """核对离线 mock 决策器的预设预算，判断组间差异是否由固定夹具决定。"""
    try:
        from stage3.mock_decision import MOCK_BUDGETS
    except Exception:
        return []
    rows = []
    for group, budget in MOCK_BUDGETS.items():
        values = [budget[c] for c in CODES]
        observed = [s for s in samples if s["group"] == group]
        rows.append({
            "group": group,
            "mock_budget": "/".join(f"{v:.2f}" for v in values),
            "mock_neff": neff(values),
            "observed_neff_target": (sum(s["layer_neff"]["target"] for s in observed) / len(observed)
                                     if observed else float("nan")),
        })
    return rows


def group_means(samples: Sequence[Mapping]) -> List[Dict]:
    rows = []
    for group in GROUPS:
        block = [s for s in samples if s["group"] == group]
        if not block:
            continue
        row = {"group": group, "cycles": len(block)}
        for key in ("budget_deviation", "smoothing_drift", "max_rc", "risk_neff",
                    "max_weight", "funding_neff", "cycle_vol", "cycle_cvar",
                    "cycle_mdd", "cycle_return"):
            values = [s[key] for s in block if key in s and s[key] == s[key]]
            row[f"mean_{key}"] = sum(values) / len(values) if values else float("nan")
        for layer in FROZEN["layers"]:
            row[f"neff_{layer}"] = sum(s["layer_neff"][layer] for s in block) / len(block)
        rows.append(row)
    return rows


def block_bootstrap_ci(values: Sequence[float], seed: int) -> Tuple[float, float, float]:
    """按固定块长重抽样，返回均值的 95% 区间。"""
    n = len(values)
    if n < 10:
        return float("nan"), float("nan"), float("nan")
    rng = random.Random(seed)
    block = FROZEN["block_length"]
    blocks = [values[i: i + block] for i in range(0, n, block)]
    means = []
    for _ in range(FROZEN["bootstrap_samples"]):
        picked = [rng.choice(blocks) for _ in blocks]
        pooled = [v for b in picked for v in b]
        means.append(sum(pooled) / len(pooled))
    means.sort()
    lo = means[int(0.025 * len(means))]
    hi = means[int(0.975 * len(means)) - 1]
    n = len(means)
    below = sum(1 for m in means if m <= 0)
    above = sum(1 for m in means if m >= 0)
    # +1 校正：避免 0/5000 这类无法解读的 p 值；分辨率约为 2/(N+1)
    p_value = min(1.0, 2 * min(below + 1, above + 1) / (n + 1))
    return lo, hi, p_value


def holm(rows: List[Dict]) -> None:
    """同一指标内的 Holm 多重比较校正（就地写入 p_holm 与 significant_holm）。"""
    metrics = sorted({r["metric"] for r in rows})
    for metric in metrics:
        block = [r for r in rows if r["metric"] == metric and r["p_value"] == r["p_value"]]
        block.sort(key=lambda r: r["p_value"])
        m = len(block)
        running = 0.0
        for i, row in enumerate(block):
            adjusted = min(1.0, (m - i) * row["p_value"])
            running = max(running, adjusted)
            row["p_holm"] = running
            row["significant_holm"] = bool(running < FROZEN["alpha"])


def pairwise(samples: Sequence[Mapping]) -> List[Dict]:
    by_cycle: Dict[Tuple[int, str], Dict] = {}
    for s in samples:
        by_cycle[(s["cycle"], s["group"])] = s
    cycles = sorted({s["cycle"] for s in samples})
    rows = []
    for left, right in FROZEN["pairs"]:
        for metric in FROZEN["metrics"]:
            diffs = []
            for c in cycles:
                a, b = by_cycle.get((c, left)), by_cycle.get((c, right))
                if a is None or b is None:
                    continue
                va, vb = a.get(metric), b.get(metric)
                if va is None or vb is None or va != va or vb != vb:
                    continue
                diffs.append(va - vb)
            if not diffs:
                continue
            lo, hi, p_value = block_bootstrap_ci(diffs, FROZEN["seed"])
            rows.append({
                "contrast": f"{left}-{right}",
                "metric": metric,
                "cycles": len(diffs),
                "mean_diff": sum(diffs) / len(diffs),
                "ci_low": lo,
                "ci_high": hi,
                "p_value": p_value,
                "p_resolution": 2.0 / (FROZEN["bootstrap_samples"] + 1),
                "bootstrap_samples": FROZEN["bootstrap_samples"],
                "block_length": FROZEN["block_length"],
                "excludes_zero": bool(lo > 0 or hi < 0),
            })
    holm(rows)
    return rows


def state_breakdown(samples: Sequence[Mapping]) -> List[Dict]:
    rows = []
    states = sorted({s["state"] for s in samples if s["state"]})
    for state in states:
        for group in GROUPS:
            block = [s for s in samples if s["group"] == group and s["state"] == state]
            if not block:
                continue
            rows.append({
                "state": state, "group": group, "cycles": len(block),
                "mean_budget_deviation": sum(s["budget_deviation"] for s in block) / len(block),
                "mean_max_rc": sum(s["max_rc"] for s in block) / len(block),
                "mean_risk_neff": sum(s["risk_neff"] for s in block) / len(block),
            })
    return rows


def subsample(samples: Sequence[Mapping]) -> List[Dict]:
    rows = []
    for start, end in FROZEN["eras"]:
        block = [s for s in samples if start <= s["signal_date"] <= end]
        by_cycle: Dict[Tuple[int, str], Dict] = {(s["cycle"], s["group"]): s for s in block}
        cycles = sorted({s["cycle"] for s in block})
        for left, right in FROZEN["pairs"]:
            diffs = []
            for c in cycles:
                a, b = by_cycle.get((c, left)), by_cycle.get((c, right))
                if a and b:
                    diffs.append(a["max_rc"] - b["max_rc"])
            if len(diffs) < 5:
                continue
            rows.append({
                "era": f"{start[:4]}-{end[:4]}", "contrast": f"{left}-{right}",
                "cycles": len(diffs), "mean_diff_max_rc": sum(diffs) / len(diffs),
            })
    return rows


def write_csv(rows: Sequence[Mapping], path: str) -> str:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    return path


def draw_forest(pairwise_rows: Sequence[Mapping], path: str) -> str:
    """max_rc 的组间差异森林图。"""
    rows = [r for r in pairwise_rows if r["metric"] == "max_rc"]
    W, H = 1000, 120 + 46 * len(rows)
    lo_all = min(r["ci_low"] for r in rows)
    hi_all = max(r["ci_high"] for r in rows)
    span = max(abs(lo_all), abs(hi_all), 1e-9) * 1.2
    zero_x = 60 + (W - 120) * (0 - (-span)) / (2 * span)
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" font-family="Hiragino Sans GB, PingFang SC, sans-serif">',
             f'<rect width="{W}" height="{H}" fill="white"/>',
             '<text x="40" y="36" font-size="20" fill="#141414">组间最大风险贡献差异（95% 分块 bootstrap 区间）</text>',
             f'<line x1="{zero_x:.1f}" y1="60" x2="{zero_x:.1f}" y2="{H-30}" stroke="#999" stroke-dasharray="4 4"/>']
    for i, r in enumerate(rows):
        y = 90 + i * 46
        x1 = 60 + (W - 120) * (r["ci_low"] + span) / (2 * span)
        x2 = 60 + (W - 120) * (r["ci_high"] + span) / (2 * span)
        color = "#1c52a0" if r["excludes_zero"] else "#999999"
        parts.append(f'<text x="40" y="{y}" font-size="15" fill="#141414">{r["contrast"]}</text>')
        parts.append(f'<line x1="{x1:.1f}" y1="{y-5}" x2="{x2:.1f}" y2="{y-5}" stroke="{color}" stroke-width="4"/>')
        parts.append(f'<text x="{x2+8:.1f}" y="{y}" font-size="13" fill="{color}">{r["mean_diff"]:+.1%}</text>')
    parts.append("</svg>")
    with open(path, "w", encoding="utf-8") as stream:
        stream.write("\n".join(parts))
    return path


def main(argv=None) -> int:
    import argparse
    parser = argparse.ArgumentParser(description="风险反馈有效性推断分析")
    parser.add_argument("--run-dir", default="results/stage4_verify/offline_verify")
    parser.add_argument("--matrix", default="data/unified_returns.xlsx")
    parser.add_argument("--out", default="results/stage3_risk")
    parser.add_argument("--bootstrap-samples", type=int, default=None,
                        help="重抽样次数（默认沿用冻结值，仅在与 3 号统一口径时修改）")
    parser.add_argument("--block-length", type=int, default=None)
    parser.add_argument("--seed", type=int, default=None)
    parser.add_argument("--correction", choices=("holm", "none"), default="holm")
    args = parser.parse_args(argv)
    if args.bootstrap_samples:
        FROZEN["bootstrap_samples"] = args.bootstrap_samples
    if args.block_length:
        FROZEN["block_length"] = args.block_length
    if args.seed is not None:
        FROZEN["seed"] = args.seed
    if args.correction == "none":
        for row in ():
            pass

    samples = build_samples(args.matrix, os.path.join(args.run_dir, "rebalance_risk.csv"))
    daily = load_daily(os.path.join(args.run_dir, "daily_portfolio.csv"))
    attach_cycle_metrics(samples, daily)
    groups = group_means(samples)
    mock_rows = mock_budget_check(samples)
    pairs = pairwise(samples)
    if args.correction == "none":
        for row in pairs:
            row["p_holm"] = row["p_value"]
            row["significant_holm"] = bool(row["p_value"] < FROZEN["alpha"])
    states = state_breakdown(samples)
    eras = subsample(samples)

    print(f"样本：{len({s['cycle'] for s in samples})} 个周期 × 4 组 = {len(samples)} 条决策")
    print("\n四层预算的有效分散数（3 为完全均分）：")
    for row in groups:
        print(f"  {row['group']} 组  原始 {row['neff_target']:.2f} → 平滑 {row['neff_smoothed']:.2f}"
              f" → 有效 {row['neff_effective']:.2f} → 实际 {row['neff_actual']:.2f}")
    print("\nMock 决策器预设预算核对：")
    for r in mock_rows:
        print(f"  {r['group']} 组 预设 {r['mock_budget']}  预设N_eff {r['mock_neff']:.2f}"
              f"  实测目标N_eff {r['observed_neff_target']:.2f}")

    print("\n组间差异（最大风险贡献，正值表示前者更集中）：")
    for r in pairs:
        if r["metric"] != "max_rc":
            continue
        flag = "显著" if r.get("significant_holm") else "未检出差异"
        print(f"  {r['contrast']}: {r['mean_diff']:+.2%}  "
              f"[{r['ci_low']:+.2%}, {r['ci_high']:+.2%}]  p={r['p_value']:.4f}"
              f" p_holm={r.get('p_holm', float('nan')):.4f}  {flag}")
    print("  说明：未检出差异不等于作用为零，只表示在当前样本量下无统计证据。")

    print("\n风险总量（周期平均）：")
    for row in groups:
        print(f"  {row['group']} 组 波动 {row['mean_cycle_vol']:.2%}  CVaR {row['mean_cycle_cvar']:.2%}"
              f"  最大回撤 {row['mean_cycle_mdd']:.2%}  周期收益 {row['mean_cycle_return']:.2%}")

    print("\n状态分组（最大风险贡献）：")
    for r in states:
        print(f"  {r['state']:<9} {r['group']} 组 {r['mean_max_rc']:.1%} (n={r['cycles']})")

    for name, rows in (("feedback_layers.csv", groups), ("feedback_pairwise.csv", pairs),
                       ("feedback_state.csv", states), ("feedback_subsample.csv", eras),
                       ("feedback_mock_check.csv", mock_rows)):
        print("写入", write_csv(rows, os.path.join(args.out, name)))
    print("图:", draw_forest(pairs, os.path.join(args.out, "feedback_pairwise.svg")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
