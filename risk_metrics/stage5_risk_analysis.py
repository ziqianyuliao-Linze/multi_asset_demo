"""Stage-5 正式实验风险分析（4 号，按 3 号统一口径）。

3 号口径（preparation_summary.json）：
  Holm 校正、alpha=0.05、Sharpe 块长 20 日、周期指标块长 5 期、
  bootstrap 5000 次、种子 20261204、无风险利率 1.5%、年化 250 日。

输入：
  rebalance_risk_all.csv  3 号统一后的七策略调仓风险表（本分析只用 A–D）
  daily_portfolio.csv     5 号逐日结果（净值、期初权重），用于事件与回撤
输出：风险指标、配对检验、事件双口径、图表。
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
    "A_no_feedback": "A",
    "B_return_feedback": "B",
    "C_risk_feedback": "C",
    "D_attribution_feedback": "D",
}
PAIRS = (("B", "A"), ("C", "B"), ("D", "C"), ("D", "A"))
EVENT_DATE = "2016-12-15"

# 3 号冻结口径
ALPHA = 0.05
BOOTSTRAP = 5000
PERIOD_BLOCK = 5
SEED = 20261204
RISK_FREE = 0.015
TRADING_DAYS = 250

METRICS = (
    ("budget_deviation", "风险预算偏差"),
    ("max_rc", "最大风险贡献"),
    ("risk_neff", "有效风险分散数"),
    ("weight_neff", "有效资金分散数"),
    ("max_weight", "最大资金权重"),
    ("turnover", "单边换手"),
    ("cost_amount", "交易成本金额"),
)


def _f(row: Mapping, key: str) -> float:
    try:
        return float(row.get(key))
    except (TypeError, ValueError):
        return float("nan")


def load_rebalance(path: str) -> List[Dict]:
    rows = []
    with open(path, newline="", encoding="utf-8-sig") as stream:
        for row in csv.DictReader(stream):
            group = STRATEGIES.get(str(row.get("strategy", "")).strip())
            if group is None:
                continue
            rows.append({
                # 3 号表的 cycle_index 可能为空，统一用信号日作为周期键
                "cycle": str(row.get("signal_date") or row.get("as_of_date"))[:10],
                "group": group,
                "signal_date": str(row.get("signal_date") or row.get("as_of_date"))[:10],
                "budget_deviation": _f(row, "budget_deviation"),
                "max_rc": _f(row, "max_rc"),
                "risk_neff": _f(row, "risk_neff"),
                "weight_neff": _f(row, "weight_neff"),
                "max_weight": _f(row, "max_weight"),
                "turnover": _f(row, "turnover"),
                "cost_amount": _f(row, "cost_amount"),
                "rc": [_f(row, f"rc_{c}") for c in CODES],
                "rc_before": [_f(row, f"rc_before_{c}") for c in CODES],
                "budget": [_f(row, f"budget_{c}") for c in CODES],
                "dev": [_f(row, f"dev_{c}") for c in CODES],
                "target": [_f(row, f"target_{c}") for c in CODES],
            })
    rows.sort(key=lambda r: (r["cycle"], r["group"]))
    return rows


def load_daily(path: str) -> Dict[str, List[Dict]]:
    grouped: Dict[str, List[Dict]] = {g: [] for g in STRATEGIES.values()}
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
                "rc": [_f(row, f"rc_{c}") for c in CODES],
            })
    for rows in grouped.values():
        rows.sort(key=lambda r: r["date"])
    return grouped


def summary(rows: Sequence[Mapping]) -> List[Dict]:
    out = []
    for group in ("A", "B", "C", "D"):
        block = [r for r in rows if r["group"] == group]
        if not block:
            continue
        out.append({
            "group": group,
            "periods": len(block),
            "mean_budget_deviation": sum(r["budget_deviation"] for r in block) / len(block),
            "mean_max_rc": sum(r["max_rc"] for r in block) / len(block),
            "mean_risk_neff": sum(r["risk_neff"] for r in block) / len(block),
            "mean_weight_neff": sum(r["weight_neff"] for r in block) / len(block),
            "mean_max_weight": sum(r["max_weight"] for r in block) / len(block),
            "mean_turnover": sum(r["turnover"] for r in block) / len(block),
            "total_cost": sum(r["cost_amount"] for r in block),
            "mean_rc_stock": sum(r["rc"][0] for r in block) / len(block),
            "mean_rc_bond": sum(r["rc"][1] for r in block) / len(block),
            "mean_rc_gold": sum(r["rc"][2] for r in block) / len(block),
            "mean_dev_bond": sum(r["dev"][1] for r in block) / len(block),
            "mean_abs_dev_bond": sum(abs(r["dev"][1]) for r in block) / len(block),
        })
    return out


def block_indices(n: int, block: int, rng: random.Random) -> List[int]:
    starts = list(range(0, n, block))
    picked: List[int] = []
    while len(picked) < n:
        start = rng.choice(starts)
        picked.extend(range(start, min(start + block, n)))
    return picked[:n]


def paired_test(values: Mapping[str, Mapping[int, float]], left: str, right: str) -> Dict[str, float]:
    cycles = sorted(set(values[left]) & set(values[right]))
    diffs = [values[left][c] - values[right][c] for c in cycles]
    if not diffs:
        return {}
    rng = random.Random(SEED)
    means = []
    for _ in range(BOOTSTRAP):
        idx = block_indices(len(diffs), PERIOD_BLOCK, rng)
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


def holm(rows: List[Dict]) -> None:
    for metric in {r["metric"] for r in rows}:
        block = [r for r in rows if r["metric"] == metric]
        block.sort(key=lambda r: r["p_value"])
        running = 0.0
        for i, row in enumerate(block):
            running = max(running, min(1.0, (len(block) - i) * row["p_value"]))
            row["p_holm"] = running
            row["significant"] = bool(running < ALPHA)


def tests(rows: Sequence[Mapping]) -> List[Dict]:
    by_group = {g: {} for g in ("A", "B", "C", "D")}
    for r in rows:
        by_group[r["group"]][r["cycle"]] = r
    out = []
    for left, right in PAIRS:
        for key, label in METRICS:
            values = {
                left: {c: block[key] for c, block in by_group[left].items() if key in block},
                right: {c: block[key] for c, block in by_group[right].items() if key in block},
            }
            result = paired_test(values, left, right)
            if result:
                out.append({"contrast": f"{left}-{right}", "metric": label,
                            "metric_key": key, **result})
    holm(out)
    return out


def mdd(returns: Sequence[float]) -> float:
    nav = peak = 1.0
    worst = 0.0
    for r in returns:
        nav *= (1 + r)
        peak = max(peak, nav)
        worst = min(worst, nav / peak - 1)
    return worst


def sharpe(returns: Sequence[float]) -> float:
    if len(returns) < 2:
        return float("nan")
    center = sum(returns) / len(returns)
    var = sum((r - center) ** 2 for r in returns) / (len(returns) - 1)
    vol = math.sqrt(var * TRADING_DAYS)
    nav = 1.0
    for r in returns:
        nav *= (1 + r)
    annual = nav ** (TRADING_DAYS / len(returns)) - 1
    return (annual - RISK_FREE) / vol if vol > 0 else float("nan")


def event(daily: Mapping[str, Sequence[Mapping]]) -> Tuple[List[Dict], List[Dict]]:
    detail, sensitivity = [], []
    for group in ("A", "B", "C", "D"):
        rows = daily[group]
        day = next((r for r in rows if r["date"] == EVENT_DATE), None)
        returns = [r["net_return"] for r in rows]
        ex = [0.0 if r["date"] == EVENT_DATE else r["net_return"] for r in rows]
        detail.append({
            "group": group,
            "net_return": day["net_return"] if day else float("nan"),
            "w_begin_stock": day["w_begin"][0] if day else float("nan"),
            "w_begin_bond": day["w_begin"][1] if day else float("nan"),
            "w_begin_gold": day["w_begin"][2] if day else float("nan"),
            "rc_bond": day["rc"][1] if day else float("nan"),
        })
        sensitivity.append({
            "group": group,
            "mdd_full": mdd(returns),
            "mdd_ex_event": mdd(ex),
            "sharpe_full": sharpe(returns),
            "sharpe_ex_event": sharpe(ex),
        })
    return detail, sensitivity


def write_csv(rows: Sequence[Mapping], path: str) -> str:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    return path


def bar_chart(rows: Sequence[Mapping], key: str, title: str, path: str, scale: float = 1.0) -> str:
    W, H = 860, 460
    base_y, height, left, width = 360, 250, 100, 680
    slot = width / len(rows)
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" font-family="Hiragino Sans GB, PingFang SC, sans-serif">',
             f'<rect width="{W}" height="{H}" fill="white"/>',
             f'<text x="40" y="36" font-size="19" fill="#141414">{title}</text>']
    for i, row in enumerate(rows):
        value = float(row[key]) * scale
        h = max(2.0, value * height / 0.5)
        x = left + i * slot + slot * 0.22
        parts.append(f'<rect x="{x:.1f}" y="{base_y-h:.1f}" width="{slot*0.56:.1f}" height="{h:.1f}" fill="#1c52a0"/>')
        parts.append(f'<text x="{x:.1f}" y="{base_y-h-8:.1f}" font-size="14" fill="#333">{value:.1%}</text>')
        parts.append(f'<text x="{x:.1f}" y="{base_y+24}" font-size="15" fill="#141414">{row["group"]} 组</text>')
    parts.append(f'<line x1="{left}" y1="{base_y}" x2="{left+width}" y2="{base_y}" stroke="#3c3c3c" stroke-width="2"/>')
    parts.append("</svg>")
    with open(path, "w", encoding="utf-8") as stream:
        stream.write("\n".join(parts))
    return path


def main(argv=None) -> int:
    import argparse
    parser = argparse.ArgumentParser(description="Stage-5 风险分析与反馈有效性检验")
    parser.add_argument("--rebalance", required=True, help="3 号统一后的 rebalance_risk_all.csv")
    parser.add_argument("--daily", required=True, help="5 号 daily_portfolio.csv")
    parser.add_argument("--out", default="results/stage5_risk")
    args = parser.parse_args(argv)

    rows = load_rebalance(args.rebalance)
    daily = load_daily(args.daily)
    metrics = summary(rows)
    test_rows = tests(rows)
    event_detail, event_sens = event(daily)

    print("=== 风险指标（135 期）===")
    for row in metrics:
        print(f"  {row['group']} 组 偏差 {row['mean_budget_deviation']:.4f} "
              f"最大RC {row['mean_max_rc']:.1%} 风险N_eff {row['mean_risk_neff']:.2f} "
              f"换手 {row['mean_turnover']:.2%} 成本 {row['total_cost']:.0f}")
    print("\n=== 配对检验（Holm 校正）===")
    for row in test_rows:
        flag = "显著" if row["significant"] else "未检出差异"
        print(f"  {row['contrast']:<6} {row['metric']:<12} {row['mean_diff']:+.5f} "
              f"[{row['ci_low']:+.5f}, {row['ci_high']:+.5f}] p={row['p_value']:.4f} "
              f"holm={row['p_holm']:.4f} {flag}")
    print("\n=== 2016-12-15 ===")
    for d, s in zip(event_detail, event_sens):
        print(f"  {d['group']} 组 当日 {d['net_return']:.2%} 债券权重 {d['w_begin_bond']:.1%} "
              f"债券RC {d['rc_bond']:.1%} | MDD {s['mdd_full']:.2%} 剔除后 {s['mdd_ex_event']:.2%}")

    write_csv(metrics, os.path.join(args.out, "stage5_risk_metrics.csv"))
    write_csv(test_rows, os.path.join(args.out, "stage5_risk_tests.csv"))
    write_csv(event_detail, os.path.join(args.out, "stage5_event_detail.csv"))
    write_csv(event_sens, os.path.join(args.out, "stage5_event_sensitivity.csv"))
    bar_chart(metrics, "mean_max_rc", "四组平均最大风险贡献", os.path.join(args.out, "max_rc.svg"))
    bar_chart(metrics, "mean_risk_neff", "四组平均有效风险分散数（3 为均分）", os.path.join(args.out, "risk_neff.svg"), 1.0)
    bar_chart(metrics, "mean_turnover", "四组平均单边换手", os.path.join(args.out, "turnover.svg"), 1.0)
    print("输出:", args.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
