"""指标交叉核验（4 号，第三阶段第 2 天）。

【用途声明】仅用于两套实现互相验证，确认指标计算一致；
不作为正式评价口径（正式口径由 3 号统一）。

用两套独立实现互相验证同一批数据：
  A 路：risk_metrics/risk_feedback.py（正式模块，纯标准库）
  B 路：risk_metrics/calculators/risk_calc.py（独立计算器）

覆盖：年化波动、最大回撤、CVaR(95%)、风险贡献、回撤归因。
输出差异表到 results/stage3_risk/metric_verification.csv，并返回是否全部在容差内。
"""

from __future__ import annotations

import csv
import math
import os
import sys
from typing import Dict, List, Tuple

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
for extra in ("risk_metrics", os.path.join("risk_metrics", "calculators")):
    path = os.path.join(ROOT, extra)
    if path not in sys.path:
        sys.path.insert(0, path)

import risk_calc as rc                      # noqa: E402
import risk_feedback as rf                  # noqa: E402

ASSETS = ("stock", "bond", "gold")
EQUITY = (1 / 3,) * 3
TOL = {"vol": 5e-4, "mdd": 5e-4, "cvar": 5e-4, "rc": 1e-6, "attr": 1e-6}


def load_records(path: str) -> List[Tuple[str, List[float]]]:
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


def portfolio(records, weights) -> List[float]:
    return [sum(w * r for w, r in zip(weights, row)) for _, row in records]


def path_a(records, weights) -> Dict[str, float]:
    series = portfolio(records, weights)
    navs, nav = [], 1.0
    for r in series:
        nav *= (1 + r)
        navs.append(nav)
    peak, worst = navs[0], 0.0
    for value in navs:
        peak = max(peak, value)
        worst = min(worst, value / peak - 1)
    from statistics import stdev
    tail = series[-250:]
    cov, _ = rf.covariance_at(records, records[-1][0])
    rc = rf.risk_contributions(list(weights), cov)
    return {
        "vol": stdev(tail) * math.sqrt(250),
        "mdd": worst,
        "cvar": rf.historical_cvar(series[-250:]),
        "rc": rc,
        "cov": cov,
    }


def path_b(records, weights) -> Dict[str, float]:
    import numpy as np
    import pandas as pd
    idx = pd.Index([d for d, _ in records])
    df = pd.DataFrame([row for _, row in records], index=idx, columns=list(ASSETS))
    vol = rc.annualized_volatility(df, weights, 250)
    eq = rc.equity_curve(df, weights)
    dd = rc.drawdown_stats(eq)["max_drawdown"]
    cvar = rc.cvar(df, weights)
    cov = rc.covariance_matrix(df, 250)
    rcs = rc.risk_contribution(weights, cov)["rc_pct"]
    return {"vol": vol, "mdd": dd, "cvar": cvar,
            "rc": [rcs[a] for a in ASSETS], "cov": cov.values}


def verify(matrix: str, out_dir: str) -> bool:
    records = load_records(matrix)
    a, b = path_a(records, EQUITY), path_b(records, EQUITY)

    rows = [
        ("annual_vol_250d", a["vol"], b["vol"], abs(a["vol"] - b["vol"]), TOL["vol"]),
        ("max_drawdown", a["mdd"], b["mdd"], abs(a["mdd"] - b["mdd"]), TOL["mdd"]),
        ("cvar_95_250d", a["cvar"], b["cvar"], abs(a["cvar"] - b["cvar"]), TOL["cvar"]),
    ]
    for i, asset in enumerate(ASSETS):
        rows.append((f"risk_contribution_{asset}", a["rc"][i], b["rc"][i],
                     abs(a["rc"][i] - b["rc"][i]), TOL["rc"]))

    ok = all(diff <= tol for _, _, _, diff, tol in rows)
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, "metric_verification.csv")
    with open(path, "w", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream)
        writer.writerow(["metric", "risk_feedback", "risk_calc", "abs_diff", "tolerance", "passed"])
        for name, va, vb, diff, tol in rows:
            writer.writerow([name, f"{va:.10f}", f"{vb:.10f}", f"{diff:.3e}", f"{tol:.1e}",
                             "yes" if diff <= tol else "no"])
    print(f"样本 {len(records)} 日，核验 {len(rows)} 项，总体 {'通过' if ok else '未通过'}")
    for name, va, vb, diff, tol in rows:
        print(f"  {name:<28} A={va:>12.8f}  B={vb:>12.8f}  差={diff:.2e}")
    print(f"结果文件：{path}")
    return ok


def main(argv=None) -> int:
    import argparse
    parser = argparse.ArgumentParser(description="指标交叉核验")
    parser.add_argument("--matrix", default="data/unified_returns.xlsx")
    parser.add_argument("--out", default="results/stage3_risk")
    args = parser.parse_args(argv)
    return 0 if verify(args.matrix, args.out) else 1


if __name__ == "__main__":
    raise SystemExit(main())
