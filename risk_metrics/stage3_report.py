"""第三阶段 4 号报告脚本：状态标签、切换事件、状态风险画像与基准风险绩效。

用法（仓库根目录）：
    python -m risk_metrics.stage3_report \
        --matrix data/unified_returns.xlsx \
        --out results/stage3_risk \
        --smooth 10

可选 --holdings path/to/holdings.csv：5 号回测输出的逐日持仓（含 group、w_stock 等列），
存在时按组输出风险绩效；不存在时只输出等权组合的对照结果。

只读数据、只写结果，不修改任何已冻结接口。
"""

from __future__ import annotations

import argparse
import csv
import os
from typing import Dict, List

try:
    from . import baseline_metrics as bm
    from . import state_events as se
    from . import state_profile as sp
except ImportError:                       # 直接运行脚本
    import baseline_metrics as bm         # type: ignore[no-redef]
    import state_events as se             # type: ignore[no-redef]
    import state_profile as sp            # type: ignore[no-redef]

ASSETS = ("stock", "bond", "gold")
GROUPS = ("A", "B", "C", "D")


def load_records(path: str):
    """优先用 2 号的加载器（只读调用），保证数据口径一致。"""
    try:
        from data_processing.data_loader import load_unified_returns
        df = load_unified_returns(path)
        return [(str(index)[:10], list(row)) for index, row in df.iterrows()]
    except Exception:
        import pandas as pd
        df = pd.read_excel(path, sheet_name="日收益率矩阵")
        df.columns = ["date", *ASSETS]
        df["date"] = pd.to_datetime(df["date"])
        return [(str(d)[:10], list(row)) for d, row in df.set_index("date").iterrows()]


def read_holdings(path: str) -> Dict[str, Dict[str, List[float]]]:
    """读 5 号持仓：列为 date, group, w_stock, w_bond, w_gold（列名允许前缀 w_）。"""
    result: Dict[str, Dict[str, List[float]]] = {g: {} for g in GROUPS}
    with open(path, newline="", encoding="utf-8-sig") as stream:
        for row in csv.DictReader(stream):
            group = (row.get("group") or "").strip().upper()
            if group not in result:
                continue
            day = (row.get("date") or row.get("as_of_date") or "").strip()[:10]
            try:
                weights = [float(row[f"w_{a}"]) for a in ASSETS]
            except (KeyError, TypeError, ValueError):
                weights = [float(row[a]) for a in ASSETS]
            result[group][day] = weights
    return result


def write_risk_summary(rows: List[Dict], path: str) -> str:
    fields = ["scope", "days", "annual_return", "annual_vol", "max_drawdown",
              "sharpe", "calmar", "cvar_95"]
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        for row in rows:
            writer.writerow({k: row.get(k) for k in fields})
    return path


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="第三阶段 4 号风险报告")
    parser.add_argument("--matrix", default="data/unified_returns.xlsx")
    parser.add_argument("--out", default="results/stage3_risk")
    parser.add_argument("--smooth", type=int, default=10,
                        help="状态标签最短停留期，0 表示不平滑")
    parser.add_argument("--holdings", default=None)
    args = parser.parse_args(argv)

    os.makedirs(args.out, exist_ok=True)
    records = load_records(args.matrix)
    equal = [1 / 3] * 3

    labels = sp.rule_state_labels(records, equal)
    if args.smooth > 1:
        labels = sp.smooth_labels(labels, args.smooth)
    events = se.detect_events(labels, layer="tactical")
    profile = sp.state_risk_profile(records, equal, labels)

    sp.write_profile_csv(profile, os.path.join(args.out, "state_profile.csv"))
    se.write_events_csv(events, os.path.join(args.out, "state_events.csv"))

    summary = [{"scope": "equal_weight", **bm.evaluate(records, equal)}]
    if args.holdings and os.path.exists(args.holdings):
        holdings = read_holdings(args.holdings)
        for group, weights_by_date in holdings.items():
            if not weights_by_date:
                continue
            summary.append({"scope": f"group_{group}",
                            **bm.performance([r for _, r in bm.portfolio_returns(records, weights_by_date)])})
    write_risk_summary(summary, os.path.join(args.out, "risk_summary.csv"))

    print(f"样本 {len(records)} 日，状态标签 {len(labels)} 条，平滑 {args.smooth}，切换 {len(events)} 次")
    for row in summary:
        print(f"  {row['scope']:<14} 年化 {row['annual_return']:.2%} 波动 {row['annual_vol']:.2%} "
              f"回撤 {row['max_drawdown']:.2%} Sharpe {row['sharpe']:.2f} CVaR {row['cvar_95']:.2%}")
    print(f"结果目录：{args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
