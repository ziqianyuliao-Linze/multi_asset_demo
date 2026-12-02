"""3号 baseline_strategies：三种传统基准策略的完整回测（第三阶段）。

做什么
    按《统一数据口径说明》把等权（equal_weight）、最小方差（min_variance）、
    风险平价（risk_parity）三条基准策略，跑成与 1 号动态策略**完全同口径**的
    净值曲线，便于第三阶段横向对比。

口径（全部复用已有模块，不另立一套）
    1. 数据：data/unified_returns.xlsx（2 号冻结矩阵），250 日滚动窗口；
    2. 信号：各完整月份最后一个共同交易日（月末信号日）；
    3. 成交：信号日次一共同交易日收盘成交（backtest_engine.ledger.run_backtest）；
    4. 暖启动：2013-07-29 收盘三资产等权，2015-09-01 首次成交（与 A–D 同区间）；
    5. 成本：买卖双边各 0.03%，按隐式方程 F = 0.0003·Σ|w_i(V⁻−F) − A_i⁻| 求解；
    6. 初始资金 100 万；权重仅受 0≤w≤1、Σw=1 约束，不设 5%–60% 限仓；
    7. 绩效：2015-09-01 成交前净值归一，夏普扣 1.5% 年化无风险利率，
       CVaR 按 7.4 的 250 日 12.5 笔口径（backtest_engine.ledger.summarize_formal）。

    协方差由本模块的 portfolio_optimizer 在窗口内自算（第二阶段整改要求 4），
    不使用上游或 1 号传递的协方差，避免与他人口径漂移。

输出（默认 results/baseline/）
    nav_<策略>.csv          归一净值、当日净/毛收益、费用、换手
    weights_<策略>.csv      逐日权重（收益发生前，即当日盘中持仓）
    ledger_<策略>.jsonl     完整账本（interfaces.BacktestRecord 字段）
    trades_<策略>.csv       每次调仓的目标权重、成交金额、费用、换手
    metrics_<策略>.json     年化收益/波动/夏普/最大回撤/Calmar/CVaR 等
    metrics_comparison.csv  三策略指标对比表
    run_log.json            运行记录（版本、数据指纹、耗时、告警）

命令行（仓库根目录执行）
    python -m baseline_strategies.backtest --out results/baseline
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import platform
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

import numpy as np

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backtest_engine import ledger as lg
from backtest_engine.from_interface import (formal_signals, load_returns,
                                            next_trading_day, run_formal)
from baseline_strategies import portfolio_optimizer as po

STRATEGIES = ("equal_weight", "min_variance", "risk_parity")
STRATEGY_GROUPS = {
    "equal_weight": "传统基准", "min_variance": "传统基准", "risk_parity": "传统基准",
}
DEFAULT_OUT = "results/baseline"
DEFAULT_MATRIX = "data/unified_returns.xlsx"
# 七策略统一初始条件：基准与 A–D 使用同一正式区间（首信号 2015-08-31、
# 首成交 2015-09-01），预热期持仓路径一致；不改 backtest_engine 的历史默认值。
BASELINE_START = "2015-09-01"


# --------------------------------------------------------------------------- #
# 一、逐期生成决策（每个月末信号日一套权重）
# --------------------------------------------------------------------------- #
def build_decisions(dates, strategy, start=BASELINE_START, window_days=po.WINDOW_DAYS,
                    path=None) -> tuple[dict, dict]:
    """按月末信号日逐期求解基准权重。

    返回 (decisions, diagnostics)：
        decisions   {信号日: {"weights": {代码: 权重}, "budget": None}}
        diagnostics {"periods": [...逐期诊断...], "skipped": [...窗口/求解失败...],
                     "signals": [信号日], "elapsed_sec": float}

    基准策略不产生风险预算，budget 一律为 None（不得把资金权重当预算传给 4 号）。
    窗口不足或求解失败的信号日不写入决策，账本会按口径回退（沿用上一期持仓），
    同时在 diagnostics["skipped"] 里留痕，绝不静默补值。
    """
    from data_processing.data_interface import get_returns_window

    if strategy not in STRATEGIES:
        raise ValueError(f"策略 {strategy!r} 不存在，仅支持 {list(STRATEGIES)}")

    signals = formal_signals(dates, start)
    decisions, periods, skipped = {}, [], []
    began = time.perf_counter()
    for signal in signals:
        try:
            window = get_returns_window(signal, n=window_days, path=path)
        except ValueError as exc:                      # 数据不足，留痕后跳过
            skipped.append({"signal_date": signal, "stage": "window", "reason": str(exc)})
            continue
        if list(window.columns) != po.ASSET_POOL or str(window.index[-1]) != signal:
            skipped.append({"signal_date": signal, "stage": "window",
                            "reason": "窗口列顺序或末日与信号日不一致"})
            continue
        cov = po.compute_sample_covariance(window)
        try:
            result = po.run_baseline(cov, po.ASSET_POOL, strategy)
        except (ValueError, RuntimeError) as exc:      # 含 RiskBudgetError
            skipped.append({"signal_date": signal, "stage": "solve", "reason": str(exc)})
            continue

        decisions[signal] = {"weights": dict(result["weight"]), "budget": None}
        periods.append({
            "signal_date": signal,
            "trade_date": next_trading_day(signal, dates),
            "weights": {k: round(float(v), 10) for k, v in result["weight"].items()},
            "risk_contribution_ratio": {k: round(float(v), 10)
                                        for k, v in result["risk_contribution_ratio"].items()},
            "portfolio_variance": float(result["portfolio_variance"]),
            "covariance_shrinkage": {
                "shrunk": bool(result["covariance_shrinkage"]["shrunk"]),
                "shrink_delta": float(result["covariance_shrinkage"]["shrink_delta"]),
                "min_eigenvalue_before": float(
                    result["covariance_shrinkage"]["min_eigenvalue_before"]),
            },
            "risk_budget_pass": result["risk_budget_pass"],
        })
    return decisions, {"periods": periods, "skipped": skipped, "signals": signals,
                       "elapsed_sec": round(time.perf_counter() - began, 3)}


# --------------------------------------------------------------------------- #
# 二、名义净值与调仓明细
# --------------------------------------------------------------------------- #
def normalized_nav(led, start=BASELINE_START) -> list[dict]:
    """以 start 日成交前净值为 1.0 重新归一（与 summarize_formal 完全一致）。"""
    rows = [r for r in led.rows if r["date"] >= start]
    if not rows:
        raise lg.InputError(f"账本里没有 {start} 及之后的交易日")
    base = rows[0]["pre_trade_nav"]
    nav = 1.0
    out = [{"date": rows[0]["date"], "nav": 1.0, "net_return": None,
            "gross_return": None, "cost_amount": 0.0, "cost_rate": 0.0, "turnover": 0.0}]
    first = rows[0]["ending_nav"] / base - 1.0
    nav *= 1.0 + first
    out.append({"date": rows[0]["date"], "nav": nav, "net_return": first,
                "gross_return": rows[0]["pre_trade_nav"] / base - 1.0,
                "cost_amount": rows[0]["cost_amount"],
                "cost_rate": rows[0]["cost_amount"] / base,
                "turnover": rows[0]["turnover"]})
    for r in rows[1:]:
        nav *= 1.0 + r["net_return"]
        out.append({"date": r["date"], "nav": nav, "net_return": r["net_return"],
                    "gross_return": r["gross_return"], "cost_amount": r["cost_amount"],
                    "cost_rate": r["cost_rate"], "turnover": r["turnover"]})
    return out


def _concentration(rc_pct: dict[str, float]) -> dict:
    """由风险贡献占比计算 HHI、有效风险资产数与最大 RC（与 4 号口径一致）。"""
    vals = np.array([rc_pct[c] for c in po.ASSET_POOL], dtype=float)
    hhi = float(np.sum(vals ** 2))
    neff = 1.0 / hhi if hhi > 1e-12 else float(len(po.ASSET_POOL))
    top = max(rc_pct, key=rc_pct.get)
    return {"max_rc": float(rc_pct[top]), "max_rc_asset": top,
            "neff": neff, "hhi": hhi,
            "concentration_alert": bool(rc_pct[top] > 0.55 or neff < 1.5)}


def trade_records(led, decisions, diagnostics, strategy: str) -> list[dict]:
    """每次实际调仓一行：目标权重、成交金额、费用、换手、风险贡献/集中度。

    目标权重取自当期决策（``led.periods[*]["weights"]`` 记的是调仓前的漂移持仓，
    不是目标权重，不能拿来当 target）。成交金额按账本口径反解：
    TradeAmount_i = w_i(V⁻ − F) − A_i⁻，其中
    A_i⁻ = 成交前持仓 = 期初权重 × 期初净值 × (1 + 当日收益)
    （账本里 ``actual_weights`` 是收益发生前的权重，必须再叠加当日漂移才等于成交前市值）。

    传统基准**没有适用的风险预算目标**：``target_budget_*`` / ``smoothed_budget_*`` /
    ``budget_*`` / ``dev_*`` 一律留空，绝不把账本占位预算当成风险预算。
    风险贡献 ``rc_*`` 来自当期协方差求解诊断（目标权重在同一信号日协方差下的占比）；
    ``rc_before_*`` 不在基准算法中计算，留空而不伪造。
    """
    by_date = {r["date"]: r for r in led.rows}
    diag_by_signal = {p["signal_date"]: p for p in diagnostics["periods"]}
    out = []
    for period in led.periods:
        row = by_date.get(period["trade_date"])
        if row is None or period["status"] != "applied":
            continue
        target = decisions[period["signal_date"]]["weights"]
        pre_trade, fee = row["pre_trade_nav"], row["cost_amount"]
        after = pre_trade - fee
        amounts = {c: target[c] * after
                   - row["actual_weights"][c] * row["beginning_nav"]
                   * (1.0 + row["asset_returns"][c])
                   for c in po.ASSET_POOL}
        diag = diag_by_signal.get(period["signal_date"])
        rc_pct = diag["risk_contribution_ratio"] if diag else {c: None for c in po.ASSET_POOL}
        w = [float(target[c]) for c in po.ASSET_POOL]
        w_hhi = sum(x * x for x in w)
        conc = _concentration(rc_pct) if diag else {f: None for f in
               ("max_rc", "max_rc_asset", "neff", "hhi", "concentration_alert")}
        out.append({
            "as_of_date": period["signal_date"],
            "signal_date": period["signal_date"],
            "trade_date": period["trade_date"],
            "strategy": strategy,
            "group": STRATEGY_GROUPS[strategy],
            "decision_status": "ok" if diag else "",
            "ledger_period_status": period["status"],
            "status": period["status"],
            "market_state": "", "market_state_label": "",
            "strategic_status": "", "tactical_status": "", "confidence": "",
            **{f"target_budget_{c}": None for c in po.ASSET_POOL},
            **{f"smoothed_budget_{c}": None for c in po.ASSET_POOL},
            **{f"budget_{c}": None for c in po.ASSET_POOL},
            **{f"target_{c}": target[c] for c in po.ASSET_POOL},
            **{f"w_{c}": target[c] for c in po.ASSET_POOL},
            **{f"amount_{c}": amounts[c] for c in po.ASSET_POOL},
            "pre_trade_nav": pre_trade, "cost_amount": fee, "turnover": row["turnover"],
            "cost_rate": row["cost_rate"],
            **{f"rc_before_{c}": None for c in po.ASSET_POOL},
            **{f"rc_{c}": rc_pct[c] for c in po.ASSET_POOL},
            **{f"dev_{c}": None for c in po.ASSET_POOL},
            **conc,
            "weight_neff": 1.0 / w_hhi if w_hhi > 1e-12 else None,
            "risk_neff": conc.get("neff"),
            "max_weight": max(w),
            "budget_deviation": None,
            "fallback_used": False, "fallback_action": "none", "fallback_reason": "",
            "mode": "", "data_source": "benchmark_ledger",
        })
    return out


# --------------------------------------------------------------------------- #
# 三、指标
# --------------------------------------------------------------------------- #
def strategy_metrics(led, strategy, diagnostics, data_meta, start=BASELINE_START) -> dict:
    """summarize_formal 的正式绩效 + 回测规模与成本占比等补充字段。"""
    summary = lg.summarize_formal(led, start=start)
    rows = [r for r in led.rows if r["date"] >= start]
    total_return = summary["total_return"]
    costs = summary["total_cost"]
    base = rows[0]["pre_trade_nav"] if rows else float("nan")
    out = {"strategy": strategy}
    out.update({k: (float(v) if isinstance(v, float) else v)
                for k, v in summary.items()})
    out.update({
        "rebalances": len(led.periods),
        "signals": len(diagnostics["signals"]),
        "skipped_signals": len(diagnostics["skipped"]),
        "cost_share_of_gross_profit": (costs / (base * total_return)
                                       if total_return > 0 and base > 0 else None),
        "cost_bps_of_initial": 1e4 * costs / base if base > 0 else None,
        "window_days": po.WINDOW_DAYS,
        "cost_rate_one_way": lg.COST_RATE,
        "initial_capital": lg.INITIAL_CAPITAL,
        "risk_free_annual": lg.RISK_FREE_ANNUAL,
    })
    out.update(data_meta)
    return out


# --------------------------------------------------------------------------- #
# 四、导出
# --------------------------------------------------------------------------- #
def _write_csv(path: Path, rows: list[dict], digits=10):
    if not rows:
        raise ValueError(f"{path.name} 没有数据可写")
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        for row in rows:
            writer.writerow({k: (round(v, digits) if isinstance(v, float) else v)
                             for k, v in row.items()})


def export_strategy(led, strategy, decisions, diagnostics, out_dir: Path, data_meta,
                    start=BASELINE_START) -> dict:
    """落盘一个策略的全部记录，返回指标字典。"""
    out_dir.mkdir(parents=True, exist_ok=True)
    nav_rows = normalized_nav(led, start=start)
    _write_csv(out_dir / f"nav_{strategy}.csv", nav_rows, digits=10)

    weight_rows = [{"date": r["date"], "nav": r["ending_nav"],
                    **{c: r["actual_weights"][c] for c in po.ASSET_POOL}}
                   for r in led.rows if r["date"] >= start]
    _write_csv(out_dir / f"weights_{strategy}.csv", weight_rows, digits=10)

    rebalance_rows = trade_records(led, decisions, diagnostics, strategy)
    _write_csv(out_dir / f"trades_{strategy}.csv", rebalance_rows, digits=6)
    _write_csv(out_dir / f"rebalance_risk_{strategy}.csv", rebalance_rows, digits=10)

    with open(out_dir / f"ledger_{strategy}.jsonl", "w", encoding="utf-8") as f:
        for record in led.to_rows(group=strategy):
            f.write(json.dumps(record, ensure_ascii=False) + "\n")

    metrics = strategy_metrics(led, strategy, diagnostics, data_meta, start=start)
    with open(out_dir / f"metrics_{strategy}.json", "w", encoding="utf-8") as f:
        json.dump(metrics, f, ensure_ascii=False, indent=2, allow_nan=False)
    return metrics


def write_comparison(metrics_list, out_dir: Path):
    keys = ("total_return", "annual_return", "annual_vol", "sharpe", "max_drawdown",
            "calmar", "cvar_95", "monthly_win_rate", "annual_turnover", "total_cost",
            "cost_bps_of_initial", "cost_share_of_gross_profit", "rebalances")
    rows = []
    for m in metrics_list:
        row = {"strategy": m["strategy"]}
        row.update({k: m.get(k) for k in keys})
        rows.append(row)
    _write_csv(out_dir / "metrics_comparison.csv", rows, digits=6)


# --------------------------------------------------------------------------- #
# 五、运行记录
# --------------------------------------------------------------------------- #
def data_fingerprint(path=None) -> dict:
    matrix = Path(path) if path else Path(__file__).resolve().parents[1] / DEFAULT_MATRIX
    payload = matrix.read_bytes()
    return {"data_file": str(matrix.relative_to(matrix.parents[1])).replace("\\", "/"),
            "data_sha256": hashlib.sha256(payload).hexdigest()[:12],
            "data_bytes": len(payload)}


def _git_commit() -> str | None:
    try:
        done = subprocess.run(["git", "rev-parse", "--short", "HEAD"],
                              cwd=Path(__file__).resolve().parents[1],
                              capture_output=True, text=True, timeout=10)
        return done.stdout.strip() or None
    except Exception:                                   # 没装 git 也能跑
        return None


def _versions() -> dict:
    import scipy
    info = {"python": platform.python_version(), "numpy": np.__version__,
            "scipy": scipy.__version__}
    try:
        import pandas
        info["pandas"] = pandas.__version__
    except Exception:
        info["pandas"] = None
    return info


# --------------------------------------------------------------------------- #
# 六、主流程
# --------------------------------------------------------------------------- #
def run_one(strategy, dates=None, returns=None, path=None, start=BASELINE_START):
    """单策略：算决策 → 跑账本。返回 (led, decisions, diagnostics)。"""
    if dates is None or returns is None:
        dates, returns = load_returns(path)
    decisions, diagnostics = build_decisions(dates, strategy, start=start, path=path)
    led = run_formal(returns, dates, decisions, group=strategy, start=start)
    return led, decisions, diagnostics


def run_all(strategies=STRATEGIES, out_dir=DEFAULT_OUT, path=None,
            start=BASELINE_START, rate=None) -> dict:
    """跑指定策略集合，落盘全部产物，返回 {策略: 指标}。"""
    if rate is not None and float(rate) != lg.COST_RATE:
        raise ValueError(f"交易成本必须使用项目统一口径 {lg.COST_RATE}，收到 {rate!r}")
    out = Path(out_dir)
    if not out.is_absolute():
        out = Path(__file__).resolve().parents[1] / out

    began = time.perf_counter()
    dates, returns = load_returns(path)
    data_meta = data_fingerprint(path)
    log = {"started_at": datetime.now().isoformat(timespec="seconds"),
           "data_range": [dates[0], dates[-1]], "trading_days": len(dates),
           "formal_start": start, "versions": _versions(), "git_commit": _git_commit(),
           **data_meta, "strategies": {}, "warnings": []}

    results = {}
    for strategy in strategies:
        t0 = time.perf_counter()
        led, decisions, diagnostics = run_one(strategy, dates, returns, path=path, start=start)
        metrics = export_strategy(led, strategy, decisions, diagnostics, out, data_meta,
                                  start=start)
        results[strategy] = metrics
        elapsed = round(time.perf_counter() - t0, 2)
        log["strategies"][strategy] = {
            "signals": len(diagnostics["signals"]),
            "decisions": len(decisions),
            "rebalances": len(led.periods),
            "skipped": len(diagnostics["skipped"]),
            "solve_sec": diagnostics["elapsed_sec"],
            "total_sec": elapsed,
            "final_nav": metrics["end_nav"],
            "annual_return": metrics["annual_return"],
            "sharpe": metrics["sharpe"],
            "max_drawdown": metrics["max_drawdown"],
        }
        for item in diagnostics["skipped"]:
            log["warnings"].append(f"{strategy} {item['signal_date']} {item['stage']}：{item['reason']}")

    write_comparison([results[s] for s in strategies], out)
    log["finished_at"] = datetime.now().isoformat(timespec="seconds")
    log["elapsed_sec"] = round(time.perf_counter() - began, 2)
    log["outputs"] = sorted(p.name for p in out.iterdir() if p.is_file())
    with open(out / "run_log.json", "w", encoding="utf-8") as f:
        json.dump(log, f, ensure_ascii=False, indent=2, allow_nan=False)
    return results


def main():
    parser = argparse.ArgumentParser(description="3号 baseline_strategies：三种基准策略完整回测")
    parser.add_argument("--out", default=DEFAULT_OUT, help="输出目录")
    parser.add_argument("--path", default=None, help="冻结矩阵路径，默认 data/unified_returns.xlsx")
    parser.add_argument("--strategies", default=",".join(STRATEGIES),
                        help="逗号分隔，默认三条全跑")
    parser.add_argument("--start", default=BASELINE_START, help="正式绩效起点")
    args = parser.parse_args()

    picked = tuple(s.strip() for s in args.strategies.split(",") if s.strip())
    unknown = [s for s in picked if s not in STRATEGIES]
    if unknown:
        parser.error(f"未知策略 {unknown}，仅支持 {list(STRATEGIES)}")

    results = run_all(picked, out_dir=args.out, path=args.path, start=args.start)
    header = f"{'策略':<14}{'年化收益':>10}{'年化波动':>10}{'夏普':>8}{'最大回撤':>10}{'Calmar':>8}{'CVaR95':>9}"
    print(header)
    for name, m in results.items():
        print(f"{name:<14}{m['annual_return']:>10.2%}{m['annual_vol']:>10.2%}"
              f"{m['sharpe']:>8.2f}{m['max_drawdown']:>10.2%}{m['calmar']:>8.2f}"
              f"{m['cvar_95']:>9.2%}")
    print(f"\n输出目录：{Path(args.out).resolve()}")


if __name__ == "__main__":
    main()
