"""资产配置约束的离线对比（4 号，第三阶段分析用）。

【口径声明】本文件独立实现月度调仓回测，用于比较“加不加约束”的方向性差异，
其交易执行时点、持仓漂移与成本处理与 5 号正式回测引擎并不完全一致。
因此结果**仅用于初步约束诊断，不作为正式绩效结论**；正式绩效以 5 号回测为准。

目的：判断国债资金权重超过 95% 是风险预算优化的必然结果，还是计算/约束问题；
并比较“不设约束 / 单资产上限 / 下限+上限”三种方案对预算实现度、组合风险与分散度的影响。

不修改主分支优化器，也不改任何公共接口；本文件只做离线分析与出图。
"""

from __future__ import annotations

import csv
import math
import os
import sys
from typing import Dict, List, Sequence, Tuple

import numpy as np
from scipy.optimize import minimize

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for extra in ("", "risk_metrics"):
    path = os.path.join(ROOT, extra)
    if path and path not in sys.path:
        sys.path.insert(0, path)

try:
    from . import risk_feedback as rf
except ImportError:
    import risk_feedback as rf          # type: ignore[no-redef]

ASSETS = ("stock", "bond", "gold")
CODES = ("510300", "511010", "518880")
TRADING_DAYS = 250
TOL = 0.005
DIAGNOSTIC_ONLY = True   # 仅用于约束诊断，不作为正式绩效结果


def risk_contribution_pct(w: np.ndarray, cov: np.ndarray) -> np.ndarray:
    marginal = cov @ w
    variance = float(w @ marginal)
    if variance <= 0:
        raise ValueError("组合方差须为正数")
    return (w * marginal) / variance


def solve_unconstrained(budget: Sequence[float], cov: np.ndarray,
                        max_iter: int = 200, tol: float = TOL) -> Dict:
    """与主分支同口径的不动点迭代（此处重写一份，便于对照，不调用主分支）。"""
    b = np.asarray(budget, dtype=float)
    w = np.full(3, 1 / 3)
    iters = 0
    for iters in range(1, max_iter + 1):
        q = risk_contribution_pct(w, cov)
        if np.max(np.abs(q - b)) <= tol:
            break
        w = w * np.sqrt(np.maximum(b, 1e-12) / np.maximum(q, 1e-12))
        w = np.clip(w, 1e-9, None)
        w = w / w.sum()
    q = risk_contribution_pct(w, cov)
    return {"weights": w, "rc": q, "iters": iters,
            "max_error": float(np.max(np.abs(q - b))),
            "converged": bool(np.max(np.abs(q - b)) <= tol), "method": "fixed_point"}


def solve_capped(budget: Sequence[float], cov: np.ndarray,
                 w_min: float = 0.0, w_max: float = 1.0,
                 start: Sequence[float] | None = None) -> Dict:
    """带上下限的风险预算求解：min Σ(q_i − b_i)² s.t. Σw=1, w_min ≤ w ≤ w_max。"""
    b = np.asarray(budget, dtype=float)
    x0 = np.asarray(start if start is not None else np.full(3, 1 / 3), dtype=float)
    x0 = np.clip(x0, w_min + 1e-6, w_max - 1e-6)
    x0 = x0 / x0.sum()

    def objective(w):
        q = risk_contribution_pct(w, cov)
        return float(np.sum((q - b) ** 2))

    constraints = ({"type": "eq", "fun": lambda w: np.sum(w) - 1.0},)
    bounds = [(w_min, w_max)] * 3
    result = minimize(objective, x0, method="SLSQP", bounds=bounds,
                      constraints=constraints,
                      options={"maxiter": 500, "ftol": 1e-14})
    w = np.clip(result.x, w_min, w_max)
    w = w / w.sum()
    q = risk_contribution_pct(w, cov)
    return {"weights": w, "rc": q, "iters": int(result.nit),
            "max_error": float(np.max(np.abs(q - b))),
            "converged": bool(np.max(np.abs(q - b)) <= TOL),
            "method": "slsqp", "success": bool(result.success)}


def effective_n(q: Sequence[float]) -> float:
    return float(1.0 / sum(v * v for v in q))


def max_drawdown(returns: Sequence[float]) -> float:
    nav = peak = 1.0
    worst = 0.0
    for r in returns:
        nav *= (1 + r)
        peak = max(peak, nav)
        worst = min(worst, nav / peak - 1)
    return float(worst)


def cvar(returns: Sequence[float], level: float = 0.95) -> float:
    losses = sorted((-r for r in returns), reverse=True)
    k = max(1, math.ceil((1 - level) * len(losses) - 1e-9))
    return float(sum(losses[:k]) / k)


def monthly_rebalances(records) -> List[int]:
    """每个自然月最后一个交易日的位置。"""
    out = []
    for i in range(1, len(records) - 1):
        if records[i][0][:7] != records[i + 1][0][:7]:
            out.append(i)
    return out


def run_scenario(records, budget, w_min=0.0, w_max=1.0, cost=0.0003) -> Dict:
    """月度调仓、按给定约束求解权重，返回组合表现与约束诊断。"""
    days = [d for d, _ in records]
    positions = monthly_rebalances(records)
    nav = 1.0
    w = np.full(3, 1 / 3)
    series, turnovers, errors, n_effs, max_weights, min_weights, shrinkages = [], [], [], [], [], [], []
    for idx in positions:
        if idx < TRADING_DAYS:
            continue
        window = [row for _, row in records[idx - TRADING_DAYS + 1: idx + 1]]
        cov = np.asarray(rf.covariance(window), dtype=float)
        if not rf.positive_definite(cov):
            cov, shrink = rf.ledoit_wolf(window)
            shrinkages.append(shrink)
            cov = np.asarray(cov, dtype=float)
        if w_max >= 1.0 and w_min <= 0.0:
            official = rf.solve_weights([float(x) for x in budget], cov.tolist(), samples=window)
            solved = {"weights": np.asarray(official["weights"], dtype=float),
                      "rc": np.asarray(official["rc_pct"], dtype=float),
                      "max_error": float(official["max_budget_error"]),
                      "converged": bool(official["converged"]),
                      "method": official["method"]}
        else:
            solved = solve_capped(budget, cov, w_min, w_max, start=w)
        target = solved["weights"]
        turnover = float(np.sum(np.abs(target - w)) / 2)
        turnovers.append(turnover)
        errors.append(solved["max_error"])
        n_effs.append(effective_n(solved["rc"]))
        max_weights.append(float(np.max(target)))
        min_weights.append(float(np.min(target)))
        nav *= (1 - cost * float(np.sum(np.abs(target - w))))
        w = target
        nxt = positions[positions.index(idx) + 1] if positions.index(idx) + 1 < len(positions) else len(records) - 1
        for j in range(idx + 1, min(nxt + 1, len(records))):
            r = float(np.dot(w, records[j][1]))
            series.append(r)
            nav *= (1 + r)
    if len(series) < 60:
        raise ValueError("样本不足，无法评估")
    years = len(series) / TRADING_DAYS
    annual = nav ** (1 / years) - 1
    vol = float(np.std(series, ddof=1) * math.sqrt(TRADING_DAYS))
    return {
        "days": len(series), "annual_return": annual, "annual_vol": vol,
        "max_drawdown": max_drawdown(series), "cvar_95": cvar(series),
        "sharpe": (annual - 0.015) / vol if vol > 0 else float("nan"),
        "avg_max_weight": float(np.mean(max_weights)),
        "avg_neff": float(np.mean(n_effs)),
        "avg_budget_error": float(np.mean(errors)),
        "max_budget_error": float(np.max(errors)),
        "avg_turnover": float(np.mean(turnovers)),
        "avg_min_weight": float(np.mean(min_weights)),
        "rebalances": len(turnovers),
    }


BUDGET_GRID = {
    "30/50/20": (0.30, 0.50, 0.20),
    "25/55/20": (0.25, 0.55, 0.20),
    "30/45/25": (0.30, 0.45, 0.25),
    "30/55/15": (0.30, 0.55, 0.15),
}


def budget_grid_comparison(records, dates: Sequence[str],
                           budgets: Mapping[str, Sequence[float]] = None) -> List[Dict]:
    """指定日期上，对多组模型预算做无约束与限仓求解的离线对比（不重新跑回测）。"""
    budgets = BUDGET_GRID if budgets is None else budgets
    positions = {day: i for i, (day, _) in enumerate(records)}
    rows: List[Dict] = []
    for day in dates:
        idx = positions.get(day)
        if idx is None or idx < TRADING_DAYS:
            raise ValueError(f"{day} 不是矩阵交易日或历史不足 {TRADING_DAYS} 日")
        window = [row for _, row in records[idx - TRADING_DAYS + 1: idx + 1]]
        cov = np.asarray(rf.covariance(window), dtype=float)
        if not rf.positive_definite(cov):
            cov, _ = rf.ledoit_wolf(window)
            cov = np.asarray(cov, dtype=float)
        for name, budget in budgets.items():
            plain = rf.solve_weights([float(x) for x in budget], cov.tolist(), samples=window)
            capped = solve_capped(budget, cov, 0.05, 0.60)
            for scheme, solved in (("无约束", plain), ("5%–60%", capped)):
                weights = [float(v) for v in solved["weights"]]
                rc = ([float(v) for v in solved["rc_pct"]] if "rc_pct" in solved
                      else [float(v) for v in solved["rc"]])
                rows.append({
                    "date": day, "budget": name, "scheme": scheme,
                    "w_stock": weights[0], "w_bond": weights[1], "w_gold": weights[2],
                    "rc_stock": rc[0], "rc_bond": rc[1], "rc_gold": rc[2],
                    "max_budget_deviation": float(np.max(np.abs(np.array(rc) - np.array(budget)))),
                    "max_weight": max(weights),
                })
    return rows


def load_records(matrix: str) -> List[Tuple[str, List[float]]]:
    try:
        from data_processing.data_loader import load_unified_returns
        df = load_unified_returns(matrix)
        return [(str(i)[:10], list(row)) for i, row in df.iterrows()]
    except Exception:
        import pandas as pd
        df = pd.read_excel(matrix, sheet_name="日收益率矩阵")
        df.columns = ["date", *ASSETS]
        df["date"] = pd.to_datetime(df["date"])
        return [(str(d)[:10], list(row)) for d, row in df.set_index("date").iterrows()]


def analytic_weights(budget: Sequence[float], vols: Sequence[float]) -> np.ndarray:
    """对角协方差下的风险预算解析解：w_i ∝ sqrt(b_i)/σ_i。

    推导：RC_i = w_i²σ_i²/σ_p，令 RC_i/σ_p = b_i，得 w_i = σ_p·sqrt(b_i)/σ_i。
    """
    b = np.asarray(budget, dtype=float)
    sigma = np.asarray(vols, dtype=float)
    if np.any(sigma <= 0):
        raise ValueError("波动率须为正")
    w = np.sqrt(np.maximum(b, 0.0)) / sigma
    total = w.sum()
    if total <= 0:
        raise ValueError("预算全为零，无法归一")
    return w / total


def diagnose(records, budget=(1 / 3, 1 / 3, 1 / 3)) -> Dict:
    """解释“国债权重为何接近 100%”：用当前 250 日波动做解析近似 w ∝ sqrt(b)/σ。"""
    window = [row for _, row in records[-TRADING_DAYS:]]
    cov = np.asarray(rf.covariance(window), dtype=float)
    vols = np.sqrt(np.diag(cov) * TRADING_DAYS)   # 年化
    b = np.asarray(budget, dtype=float)
    analytic = analytic_weights(b, vols)
    solved = rf.solve_weights([float(x) for x in b], cov.tolist(), samples=window)
    return {
        "as_of": records[-1][0],
        "vol_stock": float(vols[0]), "vol_bond": float(vols[1]), "vol_gold": float(vols[2]),
        "budget": [float(v) for v in b],
        "analytic_weight_stock": float(analytic[0]),
        "analytic_weight_bond": float(analytic[1]),
        "analytic_weight_gold": float(analytic[2]),
        "solved_weight_stock": float(solved["weights"][0]),
        "solved_weight_bond": float(solved["weights"][1]),
        "solved_weight_gold": float(solved["weights"][2]),
        "solved_rc": [float(v) for v in solved["rc_pct"]],
        "solved_error": float(solved["max_budget_error"]),
        "vol_ratio_stock_bond": float(vols[0] / vols[1]),
    }


SCENARIOS = [
    ("无约束 / 预算 1:1:1", (1 / 3, 1 / 3, 1 / 3), 0.0, 1.0),
    ("无约束 / 预算 25:50:25", (0.25, 0.50, 0.25), 0.0, 1.0),
    ("上限 60% / 预算 1:1:1", (1 / 3, 1 / 3, 1 / 3), 0.0, 0.60),
    ("下限 5% + 上限 60% / 预算 1:1:1", (1 / 3, 1 / 3, 1 / 3), 0.05, 0.60),
    ("上限 60% / 预算 25:50:25", (0.25, 0.50, 0.25), 0.0, 0.60),
    ("下限 5% + 上限 60% / 预算 25:50:25", (0.25, 0.50, 0.25), 0.05, 0.60),
]


def main(argv=None) -> int:
    import argparse
    parser = argparse.ArgumentParser(description="资产配置约束离线对比")
    parser.add_argument("--matrix", default="data/unified_returns.xlsx")
    parser.add_argument("--out", default="results/stage3_risk")
    args = parser.parse_args(argv)
    os.makedirs(args.out, exist_ok=True)

    records = load_records(args.matrix)
    diag = diagnose(records)
    print(f"诊断（{diag['as_of']}，250 日）：股票波动 {diag['vol_stock']:.2%}，"
          f"债券 {diag['vol_bond']:.2%}，黄金 {diag['vol_gold']:.2%}；"
          f"股债波动比 {diag['vol_ratio_stock_bond']:.1f} 倍")
    print(f"  等风险预算下解析权重：{diag['analytic_weight_stock']:.2%} / "
          f"{diag['analytic_weight_bond']:.2%} / {diag['analytic_weight_gold']:.2%}；"
          f"求解器结果：{diag['solved_weight_stock']:.2%} / "
          f"{diag['solved_weight_bond']:.2%} / {diag['solved_weight_gold']:.2%}")
    with open(os.path.join(args.out, "constraint_diagnosis.csv"), "w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(diag))
        writer.writeheader()
        writer.writerow(diag)

    rows = []
    for name, budget, wmin, wmax in SCENARIOS:
        result = run_scenario(records, budget, wmin, wmax)
        rows.append({"scenario": name, **result})
        print(f"{name:<34} 年化 {result['annual_return']:>7.2%} 波动 {result['annual_vol']:>6.2%} "
              f"回撤 {result['max_drawdown']:>7.2%} N_eff {result['avg_neff']:>4.2f} "
              f"最大权重 {result['avg_max_weight']:>6.2%} 预算误差 {result['avg_budget_error']:.4f}")

    grid_rows = budget_grid_comparison(records, ["2026-09-30", "2026-10-30"])
    grid_path = os.path.join(args.out, "constraint_budget_grid.csv")
    with open(grid_path, "w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(grid_rows[0]))
        writer.writeheader()
        writer.writerows(grid_rows)
    print("预算网格对比：", grid_path)
    for row in grid_rows:
        print(f"  {row['date']} 预算 {row['budget']:<9} {row['scheme']:<6} "
              f"权重 {row['w_stock']:>6.2%}/{row['w_bond']:>6.2%}/{row['w_gold']:>6.2%} "
              f"偏差 {row['max_budget_deviation']:.4f}")

    path = os.path.join(args.out, "constraint_comparison.csv")
    fields = list(rows[0])
    with open(path, "w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    print("注意：以上为初步约束诊断结果，不作为正式绩效结论（正式绩效以 5 号回测为准）。")
    print("结果文件：", path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
