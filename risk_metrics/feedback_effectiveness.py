"""风险反馈机制有效性分析（4 号，第三阶段）。

目标：用现有离线结果，比较 A—D 四组的风险贡献、预算偏差、资金/风险集中度，
并给出反馈效果的初步结论。只读统一结果表与冻结矩阵，不调用 API、不改冻结参数。

输入：
  daily_portfolio.csv    逐日净值与权重（date/group/w_*/net_return）
  rebalance_risk.csv     调仓时点预算与成交后权重（trade_date/group/budget_*/w_*）
  data/unified_returns.xlsx  用于按信号日重算协方差与风险贡献
输出：
  results/stage3_risk/feedback_effectiveness.csv
  results/stage3_risk/feedback_effectiveness.svg
"""

from __future__ import annotations

import csv
import math
import os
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


def load_records(matrix: str) -> List[Tuple[str, List[float]]]:
    try:
        from data_processing.data_loader import load_unified_returns
        df = load_unified_returns(matrix)
        return [(str(index)[:10], list(row)) for index, row in df.iterrows()]
    except Exception:
        import pandas as pd
        df = pd.read_excel(matrix, sheet_name="日收益率矩阵")
        df.columns = ["date", *CODES]
        df["date"] = pd.to_datetime(df["date"])
        return [(str(d)[:10], list(row)) for d, row in df.set_index("date").iterrows()]


def _f(row: Mapping, *names) -> float:
    for name in names:
        value = row.get(name)
        if value not in (None, ""):
            return float(value)
    return float("nan")


def load_rebalances(path: str) -> List[Dict]:
    rows = []
    with open(path, newline="", encoding="utf-8-sig") as stream:
        for row in csv.DictReader(stream):
            rows.append({
                "group": str(row["group"]).strip(),
                "signal_date": str(row.get("signal_date") or row.get("as_of_date"))[:10],
                "trade_date": str(row["trade_date"])[:10],
                "weights": [_f(row, f"w_{c}") for c in CODES],
                "budget": [_f(row, f"budget_{c}") for c in CODES],
                "turnover": _f(row, "turnover"),
                "cost": _f(row, "cost_amount", "cost"),
            })
    return rows


def load_daily(path: str) -> Dict[str, List[Tuple[str, float]]]:
    grouped: Dict[str, List[Tuple[str, float]]] = {g: [] for g in GROUPS}
    with open(path, newline="", encoding="utf-8-sig") as stream:
        for row in csv.DictReader(stream):
            group = str(row["group"]).strip()
            ret = _f(row, "net_return", "daily_return", "ret")
            if group in grouped and ret == ret:
                grouped[group].append((str(row["date"])[:10], ret))
    for rows in grouped.values():
        rows.sort()
    return grouped


def risk_contribution(weights: Sequence[float], cov) -> np.ndarray:
    w = np.asarray(weights, dtype=float)
    if np.any(~np.isfinite(w)) or w.sum() <= 0:
        raise ValueError("权重缺失或非正")
    matrix = cov.tolist() if hasattr(cov, "tolist") else [list(map(float, row)) for row in cov]
    return np.asarray(rf.risk_contributions(list(w), matrix), dtype=float)


def concentration(values: Sequence[float]) -> Tuple[float, float]:
    total = sum(v * v for v in values)
    neff = 1.0 / total if total > 0 else float("nan")
    return max(values), neff


def performance(daily: Sequence[Tuple[str, float]]) -> Dict[str, float]:
    rets = [r for _, r in daily]
    if len(rets) < 60:
        return {"days": len(rets), "annual_return": float("nan"), "annual_vol": float("nan"),
                "max_drawdown": float("nan"), "cvar_95": float("nan")}
    nav, peak, worst = 1.0, 1.0, 0.0
    for r in rets:
        nav *= (1 + r)
        peak = max(peak, nav)
        worst = min(worst, nav / peak - 1)
    center = sum(rets) / len(rets)
    variance = sum((x - center) ** 2 for x in rets) / (len(rets) - 1)
    losses = sorted((-r for r in rets), reverse=True)[: max(1, math.ceil(0.05 * len(rets)))]
    years = len(rets) / TRADING_DAYS
    return {
        "days": len(rets),
        "annual_return": nav ** (1 / years) - 1,
        "annual_vol": math.sqrt(variance * TRADING_DAYS),
        "max_drawdown": worst,
        "cvar_95": sum(losses) / len(losses),
    }


def analyze(records, rebalances, daily) -> List[Dict]:
    positions = {day: i for i, (day, _) in enumerate(records)}
    stats: Dict[str, Dict[str, List[float]]] = {
        g: {"dev": [], "rc_max": [], "rc_neff": [], "w_max": [], "w_neff": [],
            "budget_max": [], "budget_neff": [], "turnover": []}
        for g in GROUPS
    }

    for item in rebalances:
        group = item["group"]
        if group not in stats:
            continue
        idx = positions.get(item["signal_date"])
        if idx is None or idx < TRADING_DAYS:
            continue
        window = [row for _, row in records[idx - TRADING_DAYS + 1: idx + 1]]
        cov = rf.checked_covariance(rf.covariance(window))
        if not rf.positive_definite(cov):
            cov, _ = rf.ledoit_wolf(window)
        try:
            rc = risk_contribution(item["weights"], cov)
        except ValueError:
            continue
        budget = np.asarray(item["budget"], dtype=float)
        if np.any(~np.isfinite(budget)) or abs(budget.sum() - 1) > 1e-6:
            continue
        stats[group]["dev"].append(float(np.max(np.abs(rc - budget))))
        rc_max, rc_neff = concentration(rc)
        w_max, w_neff = concentration(item["weights"])
        stats[group]["rc_max"].append(rc_max)
        stats[group]["rc_neff"].append(rc_neff)
        stats[group]["w_max"].append(w_max)
        stats[group]["w_neff"].append(w_neff)
        stats[group]["budget_max"].append(float(np.max(budget)))
        stats[group]["budget_neff"].append(float(1.0 / np.sum(budget ** 2)))
        stats[group]["turnover"].append(item["turnover"])

    def mean(values):
        clean = [v for v in values if v == v]
        return sum(clean) / len(clean) if clean else float("nan")

    rows = []
    for group in GROUPS:
        block = stats[group]
        perf = performance(daily.get(group, []))
        rows.append({
            "group": group,
            "rebalances": len(block["dev"]),
            "mean_budget_deviation": mean(block["dev"]),
            "max_budget_deviation": max(block["dev"]) if block["dev"] else float("nan"),
            "mean_max_rc": mean(block["rc_max"]),
            "mean_risk_neff": mean(block["rc_neff"]),
            "mean_max_weight": mean(block["w_max"]),
            "mean_funding_neff": mean(block["w_neff"]),
            "mean_max_budget": mean(block["budget_max"]),
            "mean_budget_neff": mean(block["budget_neff"]),
            "mean_turnover": mean(block["turnover"]),
            **perf,
        })
    return rows


def write_csv(rows: Sequence[Mapping], path: str) -> str:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    return path


def draw(rows: Sequence[Mapping], path: str) -> str:
    W, H = 1100, 520
    labels = [("mean_budget_deviation", "平均预算偏差", "#c6581c"),
              ("mean_max_rc", "平均最大风险贡献", "#1c52a0"),
              ("mean_max_weight", "平均最大资金权重", "#b08e28")]
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}" font-family="Hiragino Sans GB, PingFang SC, sans-serif">',
             f'<rect width="{W}" height="{H}" fill="white"/>',
             '<text x="40" y="40" font-size="24" fill="#141414">四组风险结构对比（越低越好）</text>']
    base_y, height, left, width = 430, 320, 90, 900
    slot = width / len(rows)
    for i, row in enumerate(rows):
        x0 = left + i * slot
        for j, (key, _, color) in enumerate(labels):
            value = float(row[key])
            if value != value:
                continue
            h = max(2.0, min(value, 1.0) * height)
            bw = slot * 0.2
            x = x0 + slot * 0.15 + j * bw * 1.15
            parts.append(f'<rect x="{x:.1f}" y="{base_y - h:.1f}" width="{bw:.1f}" height="{h:.1f}" fill="{color}"/>')
            parts.append(f'<text x="{x:.1f}" y="{base_y - h - 6:.1f}" font-size="13" fill="#505050">{value:.1%}</text>')
        parts.append(f'<text x="{x0 + slot * 0.15:.1f}" y="{base_y + 26}" font-size="18" fill="#141414">{row["group"]} 组</text>')
    parts.append(f'<line x1="{left}" y1="{base_y}" x2="{left + width}" y2="{base_y}" stroke="#3c3c3c" stroke-width="2"/>')
    for i, (_, name, color) in enumerate(labels):
        parts.append(f'<rect x="{left + i * 200}" y="60" width="14" height="14" fill="{color}"/>')
        parts.append(f'<text x="{left + i * 200 + 20}" y="73" font-size="15" fill="#3c3c3c">{name}</text>')
    parts.append("</svg>")
    with open(path, "w", encoding="utf-8") as stream:
        stream.write("\n".join(parts))
    return path


def main(argv=None) -> int:
    import argparse
    parser = argparse.ArgumentParser(description="风险反馈机制有效性分析")
    parser.add_argument("--run-dir", default="stage4/examples/formal_2015_2026")
    parser.add_argument("--matrix", default="data/unified_returns.xlsx")
    parser.add_argument("--out", default="results/stage3_risk")
    args = parser.parse_args(argv)

    records = load_records(args.matrix)
    rebalances = load_rebalances(os.path.join(args.run_dir, "rebalance_risk.csv"))
    daily = load_daily(os.path.join(args.run_dir, "daily_portfolio.csv"))
    rows = analyze(records, rebalances, daily)

    csv_path = write_csv(rows, os.path.join(args.out, "feedback_effectiveness.csv"))
    svg_path = draw(rows, os.path.join(args.out, "feedback_effectiveness.svg"))

    print(f"记录：{len(rebalances)} 次调仓，矩阵 {len(records)} 日")
    for row in rows:
        print(f"  {row['group']} 组 偏差均值 {row['mean_budget_deviation']:.4f} 最大 {row['max_budget_deviation']:.4f} | "
              f"最大RC {row['mean_max_rc']:.1%} 风险N_eff {row['mean_risk_neff']:.2f} | "
              f"最大权重 {row['mean_max_weight']:.1%} 资金N_eff {row['mean_funding_neff']:.2f} | "
              f"波动 {row['annual_vol']:.2%} 回撤 {row['max_drawdown']:.2%} CVaR {row['cvar_95']:.2%}")
    print("CSV:", csv_path)
    print("图:", svg_path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
