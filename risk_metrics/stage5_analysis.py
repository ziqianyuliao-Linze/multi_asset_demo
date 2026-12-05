"""Stage-5 正式实验风险与决策分析（4 号）。

回答两个问题：
  1. 四组绩效高度接近（年化 4.40%–4.43%），是“策略真的没差别”，还是“模型决策趋同”？
  2. 2016-12-15 国债 ETF 流动性折价（-1.68%）在风险归因中如何处理？

数据源（统一口径）：
  daily_portfolio.csv   日频净值、权重、收益、风险贡献
  rebalance_risk.csv    调仓时点预算、目标权重、成交后权重、换手与成本
不使用 nav_*.csv（首行为成交前锚点，按日期直接 join 会错位）。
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
GROUPS = ("A", "B", "C", "D")
PAIRS = (("B", "A"), ("C", "B"), ("D", "C"), ("D", "A"))
EVENT_DATE = "2016-12-15"
SEED = 20261204
BOOTSTRAP = 5000
BLOCK = 20
ALPHA = 0.05


def _f(row: Mapping, key: str) -> float:
    value = row.get(key)
    try:
        return float(value)
    except (TypeError, ValueError):
        return float("nan")


def load_daily(path: str) -> Dict[str, List[Dict]]:
    grouped: Dict[str, List[Dict]] = {g: [] for g in GROUPS}
    with open(path, newline="", encoding="utf-8-sig") as stream:
        for row in csv.DictReader(stream):
            group = str(row.get("group", "")).strip()
            if group not in grouped:
                continue
            grouped[group].append({
                "date": str(row["date"])[:10],
                "net_return": _f(row, "net_return"),
                "nav": _f(row, "nav"),
                "w_begin": [_f(row, f"w_begin_{c}") for c in CODES],
                "w": [_f(row, f"w_{c}") for c in CODES],
                "rc": [_f(row, f"rc_{c}") for c in CODES],
                "budget": [_f(row, f"budget_{c}") for c in CODES],
                "turnover": _f(row, "turnover"),
                "cost": _f(row, "cost_amount"),
                "is_rebalance": str(row.get("is_rebalance", "")).lower() in ("true", "1", "yes"),
            })
    for rows in grouped.values():
        rows.sort(key=lambda r: r["date"])
    return grouped


def load_rebalance(path: str) -> List[Dict]:
    rows = []
    with open(path, newline="", encoding="utf-8-sig") as stream:
        for row in csv.DictReader(stream):
            rows.append({
                "cycle": int(row.get("cycle_index") or 0),
                "group": str(row["group"]).strip(),
                "signal_date": str(row.get("signal_date") or row.get("as_of_date"))[:10],
                "trade_date": str(row.get("trade_date"))[:10],
                "target": [_f(row, f"target_{c}") for c in CODES],
                "budget": [_f(row, f"budget_{c}") for c in CODES],
                "smoothed": [_f(row, f"smoothed_budget_{c}") for c in CODES],
                "w": [_f(row, f"w_{c}") for c in CODES],
                "rc": [_f(row, f"rc_{c}") for c in CODES],
                "deviation": _f(row, "budget_deviation"),
                "max_rc": _f(row, "max_rc"),
                "risk_neff": _f(row, "risk_neff"),
                "weight_neff": _f(row, "weight_neff"),
                "max_weight": _f(row, "max_weight"),
                "turnover": _f(row, "turnover"),
                "cost": _f(row, "cost_amount"),
                "state": str(row.get("market_state_label") or ""),
            })
    rows.sort(key=lambda r: (r["cycle"], r["group"]))
    return rows


def l1(a: Sequence[float], b: Sequence[float]) -> float:
    return sum(abs(x - y) for x, y in zip(a, b))


def weights_by_cycle(rebalances: Sequence[Mapping], field: str = "target") -> Dict[Tuple[int, str], List[float]]:
    return {(r["cycle"], r["group"]): r[field] for r in rebalances}


def convergence(weights: Mapping[Tuple[int, str], Sequence[float]]) -> List[Dict]:
    cycles = sorted({c for c, _ in weights})
    out = []
    for left, right in PAIRS:
        distances = []
        for c in cycles:
            a, b = weights.get((c, left)), weights.get((c, right))
            if a and b:
                distances.append(l1(a, b))
        if not distances:
            continue
        distances_sorted = sorted(distances)
        out.append({
            "contrast": f"{left}-{right}",
            "cycles": len(distances),
            "mean_l1": sum(distances) / len(distances),
            "median_l1": distances_sorted[len(distances) // 2],
            "max_l1": max(distances),
            "share_lt_1pct": sum(1 for d in distances if d < 0.01) / len(distances),
            "share_lt_5pct": sum(1 for d in distances if d < 0.05) / len(distances),
            "share_identical": sum(1 for d in distances if d < 1e-9) / len(distances),
        })
    return out


def mdd(returns: Sequence[float]) -> float:
    nav = peak = 1.0
    worst = 0.0
    for r in returns:
        nav *= (1 + r)
        peak = max(peak, nav)
        worst = min(worst, nav / peak - 1)
    return worst


def annual_return(returns: Sequence[float], periods: int = 250) -> float:
    nav = 1.0
    for r in returns:
        nav *= (1 + r)
    years = len(returns) / periods
    return nav ** (1 / years) - 1 if years > 0 else float("nan")


def sharpe(returns: Sequence[float], periods: int = 250, rf: float = 0.015) -> float:
    if len(returns) < 2:
        return float("nan")
    center = sum(returns) / len(returns)
    var = sum((r - center) ** 2 for r in returns) / (len(returns) - 1)
    vol = math.sqrt(var * periods)
    return (annual_return(returns, periods) - rf) / vol if vol > 0 else float("nan")


def block_indices(n: int, block: int, rng: random.Random) -> List[int]:
    starts = list(range(0, n, block))
    picked: List[int] = []
    while len(picked) < n:
        s = rng.choice(starts)
        picked.extend(range(s, min(s + block, n)))
    return picked[:n]


def paired_bootstrap(series: Mapping[str, Sequence[float]], left: str, right: str,
                     statistic, seed: int = SEED) -> Dict[str, float]:
    a, b = series[left], series[right]
    n = min(len(a), len(b))
    observed = statistic(a[:n]) - statistic(b[:n])
    rng = random.Random(seed)
    diffs = []
    for _ in range(BOOTSTRAP):
        idx = block_indices(n, BLOCK, rng)
        diffs.append(statistic([a[i] for i in idx]) - statistic([b[i] for i in idx]))
    diffs.sort()
    lo = diffs[int(0.025 * len(diffs))]
    hi = diffs[int(0.975 * len(diffs)) - 1]
    below = sum(1 for d in diffs if d <= 0)
    above = sum(1 for d in diffs if d >= 0)
    p = min(1.0, 2 * min(below + 1, above + 1) / (len(diffs) + 1))
    return {"diff": observed, "ci_low": lo, "ci_high": hi, "p_value": p,
            "p_resolution": 2.0 / (BOOTSTRAP + 1)}


def performance_tests(daily: Mapping[str, Sequence[Mapping]]) -> List[Dict]:
    series = {g: [row["net_return"] for row in daily[g]] for g in GROUPS}
    rows = []
    for left, right in PAIRS:
        for name, stat in (("annual_return", annual_return), ("sharpe", sharpe),
                           ("annual_vol", lambda r: math.sqrt(
                               sum((x - sum(r) / len(r)) ** 2 for x in r) / (len(r) - 1) * 250))):
            result = paired_bootstrap(series, left, right, stat)
            rows.append({"contrast": f"{left}-{right}", "metric": name,
                         **{k: v for k, v in result.items()}})
    return rows


def risk_summary(rebalances: Sequence[Mapping]) -> List[Dict]:
    rows = []
    for group in GROUPS:
        block = [r for r in rebalances if r["group"] == group]
        rows.append({
            "group": group,
            "cycles": len(block),
            "mean_budget_deviation": sum(r["deviation"] for r in block) / len(block),
            "max_budget_deviation": max(r["deviation"] for r in block),
            "mean_max_rc": sum(r["max_rc"] for r in block) / len(block),
            "mean_risk_neff": sum(r["risk_neff"] for r in block) / len(block),
            "mean_weight_neff": sum(r["weight_neff"] for r in block) / len(block),
            "mean_max_weight": sum(r["max_weight"] for r in block) / len(block),
            "mean_turnover": sum(r["turnover"] for r in block) / len(block),
            "total_cost": sum(r["cost"] for r in block),
        })
    return rows


def turnover_tests(rebalances: Sequence[Mapping]) -> List[Dict]:
    by_cycle = {(r["cycle"], r["group"]): r for r in rebalances}
    cycles = sorted({r["cycle"] for r in rebalances})
    rows = []
    for left, right in PAIRS:
        diffs = []
        for c in cycles:
            a, b = by_cycle.get((c, left)), by_cycle.get((c, right))
            if a and b:
                diffs.append(a["turnover"] - b["turnover"])
        if not diffs:
            continue
        rng = random.Random(SEED)
        boot = []
        for _ in range(BOOTSTRAP):
            idx = block_indices(len(diffs), 5, rng)
            sample = [diffs[i] for i in idx]
            boot.append(sum(sample) / len(sample))
        boot.sort()
        rows.append({
            "contrast": f"{left}-{right}", "mean_turnover_diff": sum(diffs) / len(diffs),
            "ci_low": boot[int(0.025 * len(boot))], "ci_high": boot[int(0.975 * len(boot)) - 1],
        })
    return rows


def event_analysis(daily: Mapping[str, Sequence[Mapping]]) -> Tuple[List[Dict], List[Dict]]:
    detail, sensitivity = [], []
    for group in GROUPS:
        rows = daily[group]
        event = next((r for r in rows if r["date"] == EVENT_DATE), None)
        returns = [r["net_return"] for r in rows]
        ex = [0.0 if r["date"] == EVENT_DATE else r["net_return"] for r in rows]
        detail.append({
            "group": group,
            "event_date": EVENT_DATE,
            "net_return": event["net_return"] if event else float("nan"),
            "w_begin_stock": event["w_begin"][0] if event else float("nan"),
            "w_begin_bond": event["w_begin"][1] if event else float("nan"),
            "w_begin_gold": event["w_begin"][2] if event else float("nan"),
            "bond_contribution": (event["w_begin"][1] * -0.016768) if event else float("nan"),
        })
        sensitivity.append({
            "group": group,
            "mdd_full": mdd(returns),
            "mdd_ex_event": mdd(ex),
            "sharpe_full": sharpe(returns),
            "sharpe_ex_event": sharpe(ex),
            "mdd_peak_date": max_drawdown_date(rows),
        })
    return detail, sensitivity


def max_drawdown_date(rows: Sequence[Mapping]) -> str:
    nav = peak = 1.0
    worst = 0.0
    worst_date = ""
    for row in rows:
        nav *= (1 + row["net_return"])
        peak = max(peak, nav)
        drawdown = nav / peak - 1
        if drawdown < worst:
            worst = drawdown
            worst_date = row["date"]
    return worst_date


def write_csv(rows: Sequence[Mapping], path: str) -> str:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    return path


def draw_convergence(rows: Sequence[Mapping], path: str) -> str:
    W, H = 900, 480
    base_y, height, left, width = 380, 260, 100, 720
    slot = width / len(rows)
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" font-family="Hiragino Sans GB, PingFang SC, sans-serif">',
             f'<rect width="{W}" height="{H}" fill="white"/>',
             '<text x="40" y="36" font-size="20" fill="#141414">四组决策权重差异（L1 距离，占组合比例）</text>']
    for i, row in enumerate(rows):
        value = float(row["mean_l1"])
        h = max(2.0, value * height / 0.5)
        x = left + i * slot + slot * 0.25
        parts.append(f'<rect x="{x:.1f}" y="{base_y-h:.1f}" width="{slot*0.5:.1f}" height="{h:.1f}" fill="#1c52a0"/>')
        parts.append(f'<text x="{x:.1f}" y="{base_y-h-8:.1f}" font-size="14" fill="#333">{value:.1%}</text>')
        parts.append(f'<text x="{x:.1f}" y="{base_y+24}" font-size="15" fill="#141414">{row["contrast"]}</text>')
    parts.append(f'<line x1="{left}" y1="{base_y}" x2="{left+width}" y2="{base_y}" stroke="#3c3c3c" stroke-width="2"/>')
    parts.append("</svg>")
    with open(path, "w", encoding="utf-8") as stream:
        stream.write("\n".join(parts))
    return path


def draw_event(daily: Mapping[str, Sequence[Mapping]], path: str) -> str:
    """2016-11 至 2017-02 的净值曲线，标出事件日。"""
    W, H = 960, 460
    left, top, width, height = 90, 70, 800, 300
    dates = [r["date"] for r in daily["A"] if "2016-11-01" <= r["date"] <= "2017-02-28"]
    colors = {"A": "#1c52a0", "B": "#3f8f4f", "C": "#c6581c", "D": "#8a3fa0"}
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" font-family="Hiragino Sans GB, PingFang SC, sans-serif">',
             f'<rect width="{W}" height="{H}" fill="white"/>',
             '<text x="40" y="36" font-size="20" fill="#141414">2016-11 至 2017-02 净值（事件日 2016-12-15）</text>']
    for group in GROUPS:
        navs = [r["nav"] for r in daily[group]]
        start = next((i for i, r in enumerate(daily[group]) if r["date"] >= "2016-11-01"), 0)
        start_nav = daily[group][start]["nav"]
        segment = [r for r in daily[group] if "2016-11-01" <= r["date"] <= "2017-02-28"]
        points = []
        for i, row in enumerate(segment):
            x = left + width * i / max(len(segment) - 1, 1)
            norm = row["nav"] / start_nav
            y = top + height * (1 - (norm - 0.96) / 0.06)
            points.append(f"{x:.1f},{y:.1f}")
        parts.append(f'<polyline points="{" ".join(points)}" fill="none" stroke="{colors[group]}" stroke-width="2"/>')
    if EVENT_DATE in dates:
        i = dates.index(EVENT_DATE)
        x = left + width * i / max(len(dates) - 1, 1)
        parts.append(f'<line x1="{x:.1f}" y1="{top}" x2="{x:.1f}" y2="{top+height}" stroke="#999" stroke-dasharray="4 4"/>')
        parts.append(f'<text x="{x+6:.1f}" y="{top+16}" font-size="13" fill="#666">2016-12-15</text>')
    legend_x = left
    for group in GROUPS:
        parts.append(f'<rect x="{legend_x}" y="{H-60}" width="12" height="12" fill="{colors[group]}"/>')
        parts.append(f'<text x="{legend_x+18}" y="{H-49}" font-size="14" fill="#333">{group} 组</text>')
        legend_x += 100
    parts.append("</svg>")
    with open(path, "w", encoding="utf-8") as stream:
        stream.write("\n".join(parts))
    return path


def main(argv=None) -> int:
    import argparse
    parser = argparse.ArgumentParser(description="Stage-5 决策趋同与风险分析")
    parser.add_argument("--run-dir", required=True, help="stage5 结果目录")
    parser.add_argument("--out", default="results/stage5_risk")
    args = parser.parse_args(argv)

    daily = load_daily(os.path.join(args.run_dir, "daily_portfolio.csv"))
    rebalances = load_rebalance(os.path.join(args.run_dir, "rebalance_risk.csv"))

    weights = weights_by_cycle(rebalances, "target")
    conv = convergence(weights)
    perf = performance_tests(daily)
    risk = risk_summary(rebalances)
    turns = turnover_tests(rebalances)
    event_detail, event_sens = event_analysis(daily)

    print("=== 决策权重差异（目标权重 L1）===")
    for row in conv:
        print(f"  {row['contrast']}: 均值 {row['mean_l1']:.2%} 中位 {row['median_l1']:.2%} "
              f"<1pp 占 {row['share_lt_1pct']:.0%} 完全相同 {row['share_identical']:.0%}")
    print("\n=== 绩效差异（分块 bootstrap）===")
    for row in perf:
        print(f"  {row['contrast']} {row['metric']:<14} {row['diff']:+.5f} "
              f"[{row['ci_low']:+.5f}, {row['ci_high']:+.5f}] p={row['p_value']:.4f}")
    print("\n=== 风险结构 ===")
    for row in risk:
        print(f"  {row['group']} 组 预算偏差 {row['mean_budget_deviation']:.4f} "
              f"最大RC {row['mean_max_rc']:.1%} 风险N_eff {row['mean_risk_neff']:.2f} "
              f"换手 {row['mean_turnover']:.1%} 成本 {row['total_cost']:.0f}")
    print("\n=== 换手差异 ===")
    for row in turns:
        print(f"  {row['contrast']}: {row['mean_turnover_diff']:+.2%} "
              f"[{row['ci_low']:+.2%}, {row['ci_high']:+.2%}]")
    print("\n=== 2016-12-15 事件 ===")
    for row, sens in zip(event_detail, event_sens):
        print(f"  {row['group']} 组 当日 {row['net_return']:.2%} 债券权重 {row['w_begin_bond']:.1%} "
              f"| 全区间回撤 {sens['mdd_full']:.2%} 剔除后 {sens['mdd_ex_event']:.2%} "
              f"| 回撤低点 {sens['mdd_peak_date']}")

    for name, rows in (("decision_convergence.csv", conv), ("performance_tests.csv", perf),
                       ("risk_summary.csv", risk), ("turnover_tests.csv", turns),
                       ("event_20161215.csv", event_detail), ("event_sensitivity.csv", event_sens)):
        print("写入", write_csv(rows, os.path.join(args.out, name)))
    print("图:", draw_convergence(conv, os.path.join(args.out, "decision_convergence.svg")))
    print("图:", draw_event(daily, os.path.join(args.out, "event_20161215.svg")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
