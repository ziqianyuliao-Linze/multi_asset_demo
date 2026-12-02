"""A—D 组风险分析：风险贡献、集中度、预算偏离与状态表现（4 号）。

输入是 stage3 单日期运行的 group_*.json（可多期），输出 CSV 与图表。
只读结果，不改任何模块，也不调用 API。
"""

from __future__ import annotations

import csv
import glob
import json
import math
import os
import sys
from typing import Dict, Iterable, List, Mapping, Sequence

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for extra in ("", "risk_metrics"):
    path = os.path.join(ROOT, extra)
    if path and path not in sys.path:
        sys.path.insert(0, path)

ASSETS = ("510300", "511010", "518880")
NAMES_CN = {"510300": "股票", "511010": "债券", "518880": "黄金"}


DAILY_ALIASES = {
    "date": ("trade_date", "date", "as_of_date"),
    "group": ("group",),
    "nav": ("nav", "ending_nav"),
    "daily_return": ("daily_return", "ret", "net_return"),
    "w_stock": ("w_stock", "w_510300", "weight_stock"),
    "w_bond": ("w_bond", "w_511010", "weight_bond"),
    "w_gold": ("w_gold", "w_518880", "weight_gold"),
    "state": ("market_state_label", "state_label", "state"),
}

REBALANCE_ALIASES = {
    "date": ("as_of_date", "date"),
    "trade_date": ("trade_date", "execution_date"),
    "group": ("group",),
    "budget_stock": ("budget_stock", "budget_510300", "b_stock"),
    "budget_bond": ("budget_bond", "budget_511010", "b_bond"),
    "budget_gold": ("budget_gold", "budget_518880", "b_gold"),
    "rc_stock": ("rc_stock", "rc_510300", "risk_contribution_stock"),
    "rc_bond": ("rc_bond", "rc_511010", "risk_contribution_bond"),
    "rc_gold": ("rc_gold", "rc_518880", "risk_contribution_gold"),
    "turnover": ("turnover",),
    "cost_amount": ("cost_amount", "cost"),
}


def _to_float(value) -> float:
    """缺失或非法值返回 NaN，绝不默认为 0，避免污染正式绩效统计。"""
    if value in (None, "", "nan"):
        return float("nan")
    try:
        return float(value)
    except (TypeError, ValueError):
        return float("nan")


def _pick(row: Mapping, key: str, aliases: Mapping) -> float:
    for name in aliases[key]:
        if name in row and row[name] not in (None, ""):
            return row[name]
    raise KeyError(f"缺少字段 {key}（可接受列名：{aliases[key]}）")


def funding_neff(weights: Sequence[float]) -> float:
    total = sum(w * w for w in weights)
    return 1.0 / total if total > 0 else float("nan")


def load_unified_tables(daily_csv: str, rebalance_csv: str) -> List[Dict]:
    """读取负责人下发的两张统一结果表：daily_portfolio.csv 与 rebalance_risk.csv。

    匹配规则（避免调仓前后混淆）：
      - 逐日表以 trade_date 为准建立索引（无该列时退化为 date / as_of_date）；
      - 调仓表若自带成交后权重 w_*，直接采用，不再回查逐日表；
      - 否则按“同组、日期不早于信号日且最接近”的逐日记录取成交日权重；
      - 状态标签与日收益取成交日那一行。
    """
    daily_by_group: Dict[str, List[Dict]] = {}
    with open(daily_csv, newline="", encoding="utf-8-sig") as stream:
        for row in csv.DictReader(stream):
            group = str(_pick(row, "group", DAILY_ALIASES))
            daily_by_group.setdefault(group, []).append(row)
    for rows in daily_by_group.values():
        rows.sort(key=lambda r: str(_pick(r, "date", DAILY_ALIASES))[:10])

    def pick_trade_row(group: str, signal_date: str) -> Dict:
        rows = daily_by_group.get(group, [])
        # T+1：优先取信号日之后的第一条；若没有，再退回信号日当日（同日执行的特殊情形）
        later = [r for r in rows if str(_pick(r, "date", DAILY_ALIASES))[:10] > signal_date]
        if later:
            return later[0]
        same = [r for r in rows if str(_pick(r, "date", DAILY_ALIASES))[:10] == signal_date]
        return same[0] if same else {}

    daily_by_trade: Dict[tuple, Dict] = {}
    for group, rows_ in daily_by_group.items():
        for r in rows_:
            daily_by_trade[(group, str(_pick(r, "date", DAILY_ALIASES))[:10])] = r

    rows: List[Dict] = []
    with open(rebalance_csv, newline="", encoding="utf-8-sig") as stream:
        for row in csv.DictReader(stream):
            signal_date = str(_pick(row, "date", REBALANCE_ALIASES))[:10]
            group = str(_pick(row, "group", REBALANCE_ALIASES))
            if "trade_date" not in row:
                raise ValueError(
                    f"rebalance_risk.csv 缺少 trade_date 列（分组 {group}，信号日 {signal_date}）；"
                    "正式模式不接受按信号日推测成交日")
            trade_date = str(row["trade_date"])[:10]
            budgets = [float(_pick(row, f"budget_{k}", REBALANCE_ALIASES))
                       for k in ("stock", "bond", "gold")]
            rcs = [float(_pick(row, f"rc_{k}", REBALANCE_ALIASES))
                   for k in ("stock", "bond", "gold")]

            trade_row = daily_by_trade.get((group, trade_date), {})
            matched = bool(trade_row)

            post_weights = None
            for key in ("w_stock",):
                if key in row:
                    post_weights = [float(row.get(f"w_{k}") or row.get(f"w_{code}") or float("nan"))
                                    for k, code in zip(("stock", "bond", "gold"),
                                                       ("510300", "511010", "518880"))]
                    break
            if post_weights is None and trade_row:
                post_weights = [float(_pick(trade_row, f"w_{k}", DAILY_ALIASES))
                                for k in ("stock", "bond", "gold")]
            if post_weights is None:
                post_weights = [float("nan")] * 3

            w = post_weights
            rows.append({
                "group": group,
                "signal_date": signal_date,
                "trade_date": trade_date,
                "w_stock": w[0], "w_bond": w[1], "w_gold": w[2],
                "max_weight": max(w) if any(x == x for x in w) else float("nan"),
                "funding_neff": funding_neff(w) if any(x == x for x in w) else float("nan"),
                "rc_stock": rcs[0], "rc_bond": rcs[1], "rc_gold": rcs[2],
                "risk_neff": effective_n(rcs),
                "max_budget_deviation": max(abs(r - b) for r, b in zip(rcs, budgets)),
                "state": str(trade_row.get("market_state_label") or trade_row.get("state_label") or "") if trade_row else "",
                "daily_return_on_trade_date": _to_float(trade_row.get("daily_return", trade_row.get("ret"))),
                "matched": matched,
                "turnover": float(row.get("turnover") or 0.0),
                "cost_amount": float(row.get("cost_amount") or row.get("cost") or 0.0),
            })
    return rows


def load_daily_returns(daily_csv: str) -> Dict[str, List[Dict]]:
    """按组读取逐日实际收益与状态标签（用于正式市场状态分析）。"""
    grouped: Dict[str, List[Dict]] = {}
    with open(daily_csv, newline="", encoding="utf-8-sig") as stream:
        for row in csv.DictReader(stream):
            group = str(_pick(row, "group", DAILY_ALIASES))
            grouped.setdefault(group, []).append({
                "date": str(_pick(row, "date", DAILY_ALIASES))[:10],
                "daily_return": _to_float(row.get("daily_return", row.get("ret"))),
                "state": str(row.get("market_state_label") or row.get("state_label") or ""),
            })
    for rows in grouped.values():
        rows.sort(key=lambda r: r["date"])
    return grouped


def state_performance_from_daily(daily_csv: str, horizon: int = 20) -> List[Dict]:
    """按状态统计各组**实际逐日收益**的后续表现（不使用固定权重重算）。"""
    grouped = load_daily_returns(daily_csv)
    out: List[Dict] = []
    for group, rows in grouped.items():
        by_state: Dict[str, List[Tuple[float, float, float]]] = {}
        for i in range(len(rows) - horizon):
            state = rows[i]["state"]
            if not state:
                continue
            window = [r["daily_return"] for r in rows[i + 1: i + 1 + horizon]]
            nav, peak, worst = 1.0, 1.0, 0.0
            for r in window:
                nav *= (1 + r)
                peak = max(peak, nav)
                worst = min(worst, nav / peak - 1)
            center = sum(window) / len(window)
            variance = sum((x - center) ** 2 for x in window) / (len(window) - 1)
            by_state.setdefault(state, []).append((nav - 1, math.sqrt(variance * 250), worst))
        for state, items in by_state.items():
            out.append({
                "group": group, "state": state, "windows": len(items),
                "mean_forward_return": sum(x[0] for x in items) / len(items),
                "median_forward_vol": sorted(x[1] for x in items)[len(items) // 2],
                "mean_max_drawdown": sum(x[2] for x in items) / len(items),
            })
    return out


def effective_n(values: Sequence[float]) -> float:
    total = sum(v * v for v in values)
    return 1.0 / total if total > 0 else float("nan")


def analyze_group(record: Mapping) -> Dict[str, float]:
    """单组单期的风险结构摘要。"""
    feedback = record.get("feedback") or {}
    weights = record.get("target_weights") or {}
    budget = record.get("smoothed_risk_budget") or {}
    rc = feedback.get("risk_contribution") or {}
    deviation = feedback.get("budget_deviation") or {}
    concentration = feedback.get("concentration_state") or {}
    trade = record.get("trade") or {}

    solver = record.get("solver") or {}
    solver_rc = solver.get("rc_pct") or []
    has_rc = bool(rc)
    has_dev = bool(deviation)

    w_values = [float(weights.get(code, 0.0)) for code in ASSETS]
    rc_values = [float(rc.get(code, 0.0)) for code in ASSETS]
    dev_values = [float(deviation.get(code, 0.0)) for code in ASSETS]
    post_rc = [float(v) for v in solver_rc] if solver_rc else [float("nan")] * 3

    return {
        "group": record.get("group"),
        "signal_date": record.get("signal_date"),
        "trade_date": record.get("trade_date"),
        "w_stock": w_values[0], "w_bond": w_values[1], "w_gold": w_values[2],
        "max_weight": max(w_values),
        "weight_neff": effective_n(w_values),
        "funding_neff": funding_neff(w_values),
        "rc_stock": rc_values[0] if has_rc else float("nan"),
        "rc_bond": rc_values[1] if has_rc else float("nan"),
        "rc_gold": rc_values[2] if has_rc else float("nan"),
        "post_rc_stock": post_rc[0], "post_rc_bond": post_rc[1], "post_rc_gold": post_rc[2],
        "solver_error": float(solver.get("max_budget_error", float("nan"))),
        "solver_converged": bool(solver.get("converged", False)),
        "risk_neff": float(concentration.get("neff", effective_n(rc_values))) if has_rc else float("nan"),
        "max_rc": max(rc_values) if has_rc else float("nan"),
        "budget_stock": float(budget.get("510300", 0.0)),
        "budget_bond": float(budget.get("511010", 0.0)),
        "budget_gold": float(budget.get("518880", 0.0)),
        "max_budget_deviation": max(abs(v) for v in dev_values) if has_dev else float("nan"),
        "portfolio_vol_20d": float((feedback.get("portfolio_volatility") or {}).get("d20", 0.0)),
        "current_drawdown": float(feedback.get("current_drawdown", 0.0)),
        "max_drawdown": float(feedback.get("max_drawdown", 0.0)),
        "cvar_95": float(feedback.get("cvar_95", 0.0)),
        "trigger_count": sum(1 for v in (feedback.get("trigger_flags") or {}).values() if v),
        "turnover": float(trade.get("turnover", 0.0)),
        "cost_amount": float(trade.get("cost_amount", 0.0)),
        "api_called": bool(record.get("api_called")),
    }


def load_runs(paths: Iterable[str]) -> List[Dict[str, float]]:
    rows = []
    for run_dir in paths:
        for path in sorted(glob.glob(os.path.join(run_dir, "group_*.json"))):
            rows.append(analyze_group(json.load(open(path, encoding="utf-8"))))
    return rows


def write_csv(rows: Sequence[Mapping], path: str) -> str:
    fields = list(rows[0]) if rows else ["group"]
    with open(path, "w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        for row in rows:
            writer.writerow(row)
    return path


def draw_risk_chart(rows: Sequence[Mapping], path: str) -> str:
    """生成 SVG 柱状图：资金权重与风险贡献占比并列，不依赖第三方绘图库。"""
    W, H = 1100, 620
    base_y, height = 520, 360
    left, width = 80, 920
    slot = width / max(len(rows), 1)
    colors = {"stock": "#1c52a0", "bond": "#c6581c", "gold": "#b08e28"}
    names = {"stock": "股票", "bond": "债券", "gold": "黄金"}

    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" '
             f'viewBox="0 0 {W} {H}" font-family="Hiragino Sans GB, PingFang SC, sans-serif">',
             f'<rect width="{W}" height="{H}" fill="white"/>',
             '<text x="40" y="40" font-size="26" fill="#141414">各组资金权重与风险贡献占比</text>']

    for i, row in enumerate(rows):
        x0 = left + i * slot
        for j, key in enumerate(("stock", "bond", "gold")):
            w = float(row[f"w_{key}"])
            rc = float(row[f"rc_{key}"])
            bw = slot * 0.28
            for value, offset in ((w, 0.0), (rc, bw * 1.2)):
                x = x0 + slot * 0.12 + offset
                h = max(2.0, value * height)
                parts.append(f'<rect x="{x:.1f}" y="{base_y - h:.1f}" width="{bw:.1f}" '
                             f'height="{h:.1f}" fill="{colors[key]}" stroke="white"/>')
                parts.append(f'<text x="{x:.1f}" y="{base_y - h - 6:.1f}" font-size="14" '
                             f'fill="#505050">{value:.0%}</text>')
        parts.append(f'<text x="{x0 + slot * 0.12:.1f}" y="{base_y + 26}" font-size="18" '
                     f'fill="#141414">{row["group"]} 组</text>')

    parts.append(f'<line x1="{left}" y1="{base_y}" x2="{left + width}" y2="{base_y}" '
                 f'stroke="#3c3c3c" stroke-width="2"/>')
    for i, key in enumerate(("stock", "bond", "gold")):
        parts.append(f'<rect x="{left + i * 120}" y="60" width="14" height="14" fill="{colors[key]}"/>')
        parts.append(f'<text x="{left + i * 120 + 20}" y="73" font-size="15" fill="#3c3c3c">{names[key]}</text>')
    parts.append(f'<text x="{left + 380}" y="73" font-size="15" fill="#787878">'
                 f'左柱：资金权重　右柱：风险贡献占比</text>')
    parts.append("</svg>")

    with open(path, "w", encoding="utf-8") as stream:
        stream.write("\n".join(parts))
    return path




def state_performance_by_group(records, group_weights: Mapping[str, Sequence[float]],
                               labels: Sequence, horizon: int = 20) -> List[Dict]:
    """按市场状态统计各组组合的后续表现（状态在 t 日确定，风险只看 t+1..t+horizon）。"""
    try:
        from . import state_profile as sp
    except ImportError:
        import state_profile as sp          # type: ignore[no-redef]

    dates = [d for d, _ in records]
    position = {d: i for i, d in enumerate(dates)}
    rows: List[Dict] = []
    for group, weights in group_weights.items():
        series = [sum(w * r for w, r in zip(weights, row)) for _, row in records]
        for state in ("low_vol", "mid_vol", "high_vol"):
            windows = []
            for day, label in labels:
                if label != state:
                    continue
                i = position.get(day)
                if i is None or i + horizon >= len(series):
                    continue
                chunk = series[i + 1: i + 1 + horizon]
                nav, peak, worst = 1.0, 1.0, 0.0
                for r in chunk:
                    nav *= (1 + r)
                    peak = max(peak, nav)
                    worst = min(worst, nav / peak - 1)
                center = sum(chunk) / len(chunk)
                variance = sum((x - center) ** 2 for x in chunk) / (len(chunk) - 1)
                windows.append((nav - 1, math.sqrt(variance * 250), worst))
            if not windows:
                continue
            rows.append({
                "group": group, "state": state, "windows": len(windows),
                "mean_forward_return": sum(w[0] for w in windows) / len(windows),
                "median_forward_vol": sorted(w[1] for w in windows)[len(windows) // 2],
                "mean_max_drawdown": sum(w[2] for w in windows) / len(windows),
            })
    return rows


def load_group_weights(run_dir: str) -> Dict[str, Sequence[float]]:
    weights = {}
    for path in sorted(glob.glob(os.path.join(run_dir, "group_*.json"))):
        record = json.load(open(path, encoding="utf-8"))
        target = record.get("target_weights") or {}
        weights[str(record.get("group"))] = [float(target.get(code, 0.0)) for code in ASSETS]
    return weights

def main(argv=None) -> int:
    import argparse
    parser = argparse.ArgumentParser(description="A—D 组风险分析")
    parser.add_argument("--runs", nargs="+", default=["stage3/examples/single_date_2026-10-30"])
    parser.add_argument("--out", default="results/stage3_risk")
    parser.add_argument("--chart", default="results/stage3_risk/group_risk.svg")
    parser.add_argument("--matrix", default="data/unified_returns.xlsx")
    parser.add_argument("--horizon", type=int, default=20)
    parser.add_argument("--daily", default=None, help="统一结果表 daily_portfolio.csv")
    parser.add_argument("--rebalance", default=None, help="统一结果表 rebalance_risk.csv")
    args = parser.parse_args(argv)

    os.makedirs(args.out, exist_ok=True)
    if args.daily and args.rebalance:
        rows = load_unified_tables(args.daily, args.rebalance)
        csv_path = write_csv(rows, os.path.join(args.out, "group_risk_summary.csv"))
        print(f"统一两表模式：{len(rows)} 条记录 -> {csv_path}")
        missing = [r for r in rows if not r.get("matched")]
        if missing:
            print(f"  [缺失] {len(missing)} 条记录在 daily_portfolio.csv 中找不到对应 trade_date，已标记 matched=False")
        for row in rows:
            print(f"  {row['group']} 信号日 {row['signal_date']} 成交日 {row['trade_date']} "
                  f"最大权重 {row['max_weight']:.1%} 资金N_eff {row['funding_neff']:.2f} "
                  f"风险N_eff {row['risk_neff']:.2f} 最大偏差 {row['max_budget_deviation']:.4f}")

        labels = {str(r.get("state") or "") for r in rows}
        if not any(labels):
            print("  [暂不可分析] daily_portfolio.csv 缺少 market_state_label，"
                  "状态分组分析暂不执行（不使用占位标签生成正式结果）")
        else:
            state_rows = state_performance_from_daily(args.daily, args.horizon)
            if state_rows:
                state_path = write_csv(state_rows, os.path.join(args.out, "group_state_performance.csv"))
                print("  状态分组:", state_path)
                for row in state_rows:
                    print(f"    {row['group']} {row['state']:<10} {row['windows']:>4} 窗口 "
                          f"收益 {row['mean_forward_return']:>7.2%} 波动 {row['median_forward_vol']:>6.2%} "
                          f"回撤 {row['mean_max_drawdown']:>7.2%}")
        return 0
    rows = load_runs(args.runs)
    if not rows:
        raise SystemExit("没有找到 group_*.json")
    csv_path = write_csv(rows, os.path.join(args.out, "group_risk_summary.csv"))
    chart_path = draw_risk_chart(rows, args.chart)
    print(f"共 {len(rows)} 组记录")
    for row in rows:
        pretrade = (f"交易前RC {row['rc_stock']:.1%}/{row['rc_bond']:.1%}/{row['rc_gold']:.1%}"
                    if row["risk_neff"] == row["risk_neff"] else "交易前RC 未提供")
        solved = (f"求解后RC {row['post_rc_stock']:.1%}/{row['post_rc_bond']:.1%}/{row['post_rc_gold']:.1%}"
                  f" 误差 {row['solver_error']:.4f}" if row["solver_error"] == row["solver_error"] else "无求解记录")
        print(f"  {row['group']} 组 权重 {row['w_stock']:.1%}/{row['w_bond']:.1%}/{row['w_gold']:.1%} | "
              f"{pretrade} | {solved}")
    print("CSV:", csv_path)
    print("图:", chart_path)

    # 状态维度：用各组成交后权重近似持有，统计不同状态下的后续表现
    try:
        import importlib
        stage3 = importlib.import_module("risk_metrics.constraint_analysis")
        from . import state_profile as sp
    except ImportError:
        import constraint_analysis as stage3    # type: ignore[no-redef]
        import state_profile as sp              # type: ignore[no-redef]
    records = stage3.load_records(args.matrix)
    labels = sp.rule_state_labels(records, [1 / 3] * 3)
    weight_map = load_group_weights(args.runs[0])
    state_rows = state_performance_by_group(records, weight_map, labels, args.horizon)
    if state_rows:
        state_path = write_csv(state_rows, os.path.join(args.out, "group_state_performance.csv"))
        print("状态分组:", state_path)
        for row in state_rows:
            print(f"  {row['group']} 组 {row['state']:<9} {row['windows']:>4} 窗口 "
                  f"收益 {row['mean_forward_return']:>7.2%} 波动 {row['median_forward_vol']:>6.2%} "
                  f"回撤 {row['mean_max_drawdown']:>7.2%}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
