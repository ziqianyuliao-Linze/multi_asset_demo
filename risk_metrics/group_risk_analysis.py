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
    # 统一逐日表以 date 为交易日；旧表可能只有 trade_date/as_of_date。
    "date": ("date", "trade_date", "as_of_date"),
    "signal_date": ("signal_date", "as_of_date"),
    "strategy": ("strategy",),
    "group": ("group",),
    "nav": ("nav", "ending_nav"),
    # 正式绩效统一使用 evaluation_return（首日按成交前净值锚定）；旧表缺失时
    # 才回退 daily_return / net_return，避免把首日隔夜毛收益算进状态表现。
    "daily_return": ("evaluation_return", "daily_return", "net_return", "ret"),
    "w_stock": ("w_510300", "w_stock", "weight_stock"),
    "w_bond": ("w_511010", "w_bond", "weight_bond"),
    "w_gold": ("w_518880", "w_gold", "weight_gold"),
    "state": ("market_state_label", "state_label", "state"),
}

REBALANCE_ALIASES = {
    # 信号日：新契约 signal_date；旧表 as_of_date 或 date。
    "signal_date": ("signal_date", "as_of_date", "date"),
    "trade_date": ("trade_date", "execution_date"),
    "strategy": ("strategy",),
    "group": ("group",),
    "budget_stock": ("budget_stock", "budget_510300", "b_stock"),
    "budget_bond": ("budget_bond", "budget_511010", "b_bond"),
    "budget_gold": ("budget_gold", "budget_518880", "b_gold"),
    # 只允许新计算的成交后 rc_*；禁止把旧 feedback.risk_contribution 当别名。
    "rc_stock": ("rc_stock", "rc_510300"),
    "rc_bond": ("rc_bond", "rc_511010"),
    "rc_gold": ("rc_gold", "rc_518880"),
    "rc_before_stock": ("rc_before_stock", "rc_before_510300"),
    "rc_before_bond": ("rc_before_bond", "rc_before_511010"),
    "rc_before_gold": ("rc_before_gold", "rc_before_518880"),
    "turnover": ("turnover",),
    "cost_amount": ("cost_amount", "cost"),
}


def _strategy_key(row: Mapping) -> str:
    """唯一策略标识优先，旧表只有 group 时退化为 group。"""
    strategy = str(_optional(row, ("strategy",)) or "")
    return strategy or str(_optional(row, ("group",)) or "")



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


def _optional(row: Mapping, names: Sequence[str]):
    """按顺序取第一个非空字段；都没有则返回 None，不填 0。"""
    for name in names:
        if name in row and row[name] not in (None, ""):
            return row[name]
    return None


def _optional_float(row: Mapping, names: Sequence[str]) -> float:
    value = _optional(row, names)
    return _to_float(value)



def funding_neff(weights: Sequence[float]) -> float:
    total = sum(w * w for w in weights)
    return 1.0 / total if total > 0 else float("nan")


def load_unified_tables(daily_csv: str, rebalance_csv: str) -> List[Dict]:
    """读取负责人下发的两张统一结果表：daily_portfolio.csv 与 rebalance_risk.csv。

    读取约定（对应统一字段规范）：
      - 逐日表以 date 为交易日；持仓与收益按 ``(strategy, trade_date)`` 精确匹配，
        旧表无 strategy 时退化为 group；
      - 调仓表信号日优先 signal_date，其次 as_of_date / date；成交日必须有 trade_date；
      - 成交后风险贡献只认新计算的 ``rc_*``；旧 ``risk_contribution_*`` 不再作为别名；
      - 调仓表自带成交后 ``w_*`` 时直接采用，否则取成交日逐日行的日末权重；
      - 缺失数值一律返回 NaN，不填 0。
    """
    daily_by_group: Dict[str, List[Dict]] = {}
    daily_by_date: Dict[tuple, Dict] = {}
    with open(daily_csv, newline="", encoding="utf-8-sig") as stream:
        for row in csv.DictReader(stream):
            group = str(_optional(row, ("group",)) or "")
            key = _strategy_key(row)
            if group:
                daily_by_group.setdefault(group, []).append(row)
            day = str(_pick(row, "date", DAILY_ALIASES))[:10]
            if key:
                daily_by_date[(key, day)] = row
            if group:
                daily_by_date[(group, day)] = row
    for rows in daily_by_group.values():
        rows.sort(key=lambda r: str(_pick(r, "date", DAILY_ALIASES))[:10])

    def trade_row_for(key: str, group: str, trade_date: str) -> Dict:
        return (daily_by_date.get((key, trade_date))
                or daily_by_date.get((group, trade_date))
                or {})

    def post_weights(row: Mapping, trade_row: Mapping) -> List[float]:
        # 调仓表成交后权重优先；旧结构可能只有 w_stock 等别名。
        direct = [_optional_float(row, (f"w_{code}", f"w_{k}"))
                  for code, k in zip(ASSETS, ("stock", "bond", "gold"))]
        if all(x == x for x in direct):
            return direct
        if trade_row:
            return [_optional_float(trade_row, (f"w_{code}", f"w_{k}"))
                    for code, k in zip(ASSETS, ("stock", "bond", "gold"))]
        return [float("nan")] * 3

    rows: List[Dict] = []
    with open(rebalance_csv, newline="", encoding="utf-8-sig") as stream:
        for row in csv.DictReader(stream):
            signal_date = str(_pick(row, "signal_date", REBALANCE_ALIASES))[:10]
            key = _strategy_key(row)
            group = str(_optional(row, ("group",)) or key)
            if "trade_date" not in row or row["trade_date"] in (None, ""):
                raise ValueError(
                    f"rebalance_risk.csv 缺少 trade_date 列（策略 {key}，信号日 {signal_date}）；"
                    "正式模式不接受按信号日推测成交日")
            trade_date = str(row["trade_date"])[:10]

            budgets = [_optional_float(row, REBALANCE_ALIASES[f"budget_{k}"])
                       for k in ("stock", "bond", "gold")]
            rcs = [_optional_float(row, REBALANCE_ALIASES[f"rc_{k}"])
                   for k in ("stock", "bond", "gold")]
            rc_befores = [_optional_float(row, REBALANCE_ALIASES[f"rc_before_{k}"])
                          for k in ("stock", "bond", "gold")]

            trade_row = trade_row_for(key, group, trade_date)
            matched = bool(trade_row)
            w = post_weights(row, trade_row)
            known_dev = [abs(r - b) for r, b in zip(rcs, budgets)
                         if r == r and b == b]
            known_w = [x for x in w if x == x]
            all_w = len(known_w) == len(ASSETS)

            rows.append({
                "strategy": key,
                "group": group,
                "as_of_date": signal_date,
                "signal_date": signal_date,
                "trade_date": trade_date,
                "w_stock": w[0], "w_bond": w[1], "w_gold": w[2],
                "max_weight": max(known_w) if all_w else float("nan"),
                "funding_neff": funding_neff(w) if all_w else float("nan"),
                "rc_before_stock": rc_befores[0],
                "rc_before_bond": rc_befores[1],
                "rc_before_gold": rc_befores[2],
                "rc_stock": rcs[0], "rc_bond": rcs[1], "rc_gold": rcs[2],
                "risk_neff": effective_n(rcs) if all(x == x for x in rcs) else float("nan"),
                "max_budget_deviation": max(known_dev) if known_dev else float("nan"),
                "state": str(_optional(trade_row, ("market_state_label", "state_label", "state")) or ""),
                "daily_return_on_trade_date": _optional_float(
                    trade_row, DAILY_ALIASES["daily_return"]),
                "matched": matched,
                "turnover": _optional_float(row, ("turnover",)),
                "cost_amount": _optional_float(row, ("cost_amount", "cost")),
            })
    return rows


def load_daily_returns(daily_csv: str) -> Dict[str, List[Dict]]:
    """按唯一策略标识读取逐日实际收益与状态标签（用于正式市场状态分析）。

    旧表无 strategy 列时以 group 作为唯一标识，避免把三个传统基准合并。
    """
    grouped: Dict[str, List[Dict]] = {}
    with open(daily_csv, newline="", encoding="utf-8-sig") as stream:
        for row in csv.DictReader(stream):
            key = _strategy_key(row)
            group = str(_optional(row, ("group",)) or key)
            grouped.setdefault(key, []).append({
                "date": str(_pick(row, "date", DAILY_ALIASES))[:10],
                "strategy": key,
                "group": group,
                "daily_return": _optional_float(row, DAILY_ALIASES["daily_return"]),
                "state": str(_optional(row, ("market_state_label", "state_label", "state")) or ""),
            })
    for rows in grouped.values():
        rows.sort(key=lambda r: r["date"])
    return grouped


def state_performance_from_daily(daily_csv: str, horizon: int = 20) -> List[Dict]:
    """按状态统计各策略**实际逐日收益**的后续表现（不使用固定权重重算）。

    缺失标签不参与统计；含 NaN 收益的窗口整体排除，并报告被排除的数量。
    """
    grouped = load_daily_returns(daily_csv)
    out: List[Dict] = []
    for key, rows in grouped.items():
        by_state: Dict[str, List[Tuple[float, float, float]]] = {}
        excluded_nan = 0
        excluded_label = 0
        group = rows[0]["group"] if rows else key
        for i in range(len(rows) - horizon):
            state = rows[i]["state"]
            # 空标签与 objective_label 的 missing 都不是可用市场状态，整窗排除。
            if not state or state == "missing":
                excluded_label += 1
                continue
            window = [r["daily_return"] for r in rows[i + 1: i + 1 + horizon]]
            if any(value != value for value in window):
                excluded_nan += 1
                continue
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
                "strategy": key, "group": group, "state": state, "windows": len(items),
                "mean_forward_return": sum(x[0] for x in items) / len(items),
                "median_forward_vol": sorted(x[1] for x in items)[len(items) // 2],
                "mean_max_drawdown": sum(x[2] for x in items) / len(items),
                "excluded_nan_windows": excluded_nan,
                "excluded_missing_label": excluded_label,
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
            print(f"  {row['strategy']} 信号日 {row['signal_date']} 成交日 {row['trade_date']} "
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
                    print(f"    {row['strategy']} {row['state']:<10} {row['windows']:>4} 窗口 "
                          f"收益 {row['mean_forward_return']:>7.2%} 波动 {row['median_forward_vol']:>6.2%} "
                          f"回撤 {row['mean_max_drawdown']:>7.2%} "
                          f"排除NaN窗口 {row['excluded_nan_windows']} 缺标签 {row['excluded_missing_label']}")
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
