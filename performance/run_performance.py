"""3 号绩效流水线主入口：七种策略统一指标 + 对比表 + 三张图。

跑法（仓库根目录）
    python -m performance.run_performance --mode mock
    python -m performance.run_performance --mode formal --daily-dir results/group_ad
    python -m performance.run_performance --daily-dir results/group_ad --out results/performance

模式
    mock：允许用 synthetic_mock 曲线补齐缺失的模型策略；对比表、日志和图表标题
          都会标注 Mock，模拟绩效不得作为正式研究结论。
    offline：显示提供 Stage4 实际离线账本（daily_portfolio.csv / rebalance_risk.csv），
           真实市场数据 + 离线模拟模型决策，用于完整系统联调，不得进入 Formal。
    formal：必须提供七种策略真实 Live 结果；任一策略缺失立即报错，不自动生成模拟曲线；
          并执行数据完整性检查与 Formal 门禁（拒绝 offline/offline_mock 与不完整结果）。

输入
    --backtest-dir  基准策略账本目录（ledger_equal_weight.jsonl、rebalance_risk_*.csv）
    --daily-dir     5 号正式输出目录；读取 daily_portfolio.csv 与 rebalance_risk.csv

输出（--out，默认 results/performance/）
    performance_comparison.csv / .json   七策略核心指标对比
    daily_portfolio_all.csv              七策略统一逐日结果表
    rebalance_risk_all.csv               七策略统一调仓风险表
    objective_labels.csv                 3 号独立客观标签（按信号日，不进模型输入）
    objective_label_summary.json          标签规则元数据、135 期标签数量与占比
    nav_comparison.png                    累计净值对比图
    drawdown_comparison.png               回撤对比图
    metrics_comparison.png                核心绩效指标对比图
    significance/                         Sharpe、换手与成本配对 Bootstrap 检验结果和图
    supplement/                           目标权重分化与 2016-12-15 事件敏感性复核
    run_log.json                          运行记录与口径参数

正式模型结果出来后：把 5 号 daily_portfolio.csv / rebalance_risk.csv 放到
--daily-dir，用 --mode formal 再跑一次即可，不需要改基准策略或本流水线。
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
import time
from datetime import datetime
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from data_processing.data_interface import month_end_signal_dates  # noqa: E402

from performance import (  # noqa: E402
    analysis_prep, contract as C, formal_supplement,
    loader, metrics, objective_label, plotting, validation,
)

# 模拟模型策略参数（仅 synthetic_mock 测试用；正式结果接入后不生效）
MOCK_CONFIG = {
    "A_no_feedback": {"alpha": 0.004, "noise_vol": 0.0035, "seed": 11},
    "B_return_feedback": {"alpha": 0.008, "noise_vol": 0.0035, "seed": 12},
    "C_risk_feedback": {"alpha": 0.012, "noise_vol": 0.0030, "seed": 13},
    "D_attribution_feedback": {"alpha": 0.015, "noise_vol": 0.0030, "seed": 14},
}


def _write_csv(path: Path, rows: list[dict], fields: tuple[str, ...]):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(fields), extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow({k: row.get(k, "") for k in fields})


def run(backtest_dir="results/baseline", daily_dir=None, out_dir="results/performance",
        matrix=None, start=C.EVAL_START, mode=C.MODE_MOCK, run_dir=None):
    began = time.perf_counter()
    root = Path(__file__).resolve().parents[1]
    backtest_dir = Path(backtest_dir)
    if not backtest_dir.is_absolute():
        backtest_dir = root / backtest_dir
    out_dir = Path(out_dir)
    if not out_dir.is_absolute():
        out_dir = root / out_dir
    if mode not in (C.MODE_MOCK, C.MODE_OFFLINE, C.MODE_FORMAL):
        raise ValueError(f"未知运行模式：{mode!r}，仅支持 mock / offline / formal")

    signals = [d for d in month_end_signal_dates(matrix)
               if C.EVAL_FIRST_SIGNAL <= d <= C.EVAL_LAST_SIGNAL]
    if len(signals) != C.EVAL_REBALANCES:
        raise ValueError(f"信号日 {len(signals)} 期，与口径 {C.EVAL_REBALANCES} 不符")

    # 1. 客观标签（同一信号日七策略一致；不进模型输入）
    labels = {row["signal_date"]: row for row in objective_label.label_table(signals, matrix)}

    # 2. 基准策略账本与统一调仓风险表
    grouped = loader.load_benchmark_dir(backtest_dir)
    rebalance_grouped = loader.load_benchmark_rebalance_dir(backtest_dir)
    source = {k: C.DATA_SOURCE_BENCHMARK for k in grouped}

    # 3. 模型策略：Offline/Formal 必须使用 Stage4 实际账本，禁止合成替换
    daily_path = rebalance_path = None
    if daily_dir:
        daily_dir_p = Path(daily_dir)
        if not daily_dir_p.is_absolute():
            daily_dir_p = root / daily_dir_p
        daily_path = daily_dir_p / "daily_portfolio.csv"
        rebalance_path = daily_dir_p / "rebalance_risk.csv"
    stage4_source = (C.DATA_SOURCE_OFFLINE if mode == C.MODE_OFFLINE
                     else C.DATA_SOURCE_LEDGER)
    if mode in (C.MODE_OFFLINE, C.MODE_FORMAL):
        if daily_path is None or not daily_path.exists():
            raise ValueError(f"{mode} 模式必须提供 Stage4 daily_portfolio.csv")
        if rebalance_path is None or not rebalance_path.exists():
            raise ValueError(f"{mode} 模式必须提供 Stage4 rebalance_risk.csv")
    if daily_path and daily_path.exists():
        loaded = loader.read_daily_portfolio(daily_path)
        for key, rows in loaded.items():
            if key not in C.MODEL_KEYS:
                continue
            grouped[key] = rows
            source[key] = stage4_source
    if rebalance_path and rebalance_path.exists():
        loaded_reb = loader.read_rebalance_risk(rebalance_path)
        for key, rows in loaded_reb.items():
            if key not in C.MODEL_KEYS:
                continue
            rebalance_grouped[key] = rows

    missing_model = [k for k in C.MODEL_KEYS if k not in grouped]
    if mode in (C.MODE_OFFLINE, C.MODE_FORMAL) and missing_model:
        raise ValueError(f"{mode} 模式缺少 Stage4 模型策略结果：{missing_model}")

    base_mock = grouped["risk_parity"]
    for key in C.MODEL_KEYS:
        if key in grouped:
            continue
        cfg = MOCK_CONFIG[key]
        grouped[key] = loader.mock_model_rows(base_mock, key, cfg["seed"],
                                              cfg["alpha"], cfg["noise_vol"])
        source[key] = C.DATA_SOURCE_MOCK

    # 4. 完整性校验：非 Mock 模式严格；Mock 也校验已提供数据
    validation.validate_grouped(grouped, mode=mode)
    if mode in (C.MODE_OFFLINE, C.MODE_FORMAL):
        validation.validate_rebalance_tables(rebalance_grouped, grouped, signals)
    if mode == C.MODE_FORMAL:
        if run_dir is None:
            raise ValueError("Formal 模式必须提供 Stage4 运行目录 --run-dir")
        validation.validate_formal_run(
            run_dir, grouped, rebalance_grouped, signals,
            daily_csv=daily_path, rebalance_csv=rebalance_path,
        )

    for key, rows in grouped.items():
        for row in rows:
            row["mode"] = mode
            row["data_source"] = source[key]
    for key, rows in rebalance_grouped.items():
        for row in rows:
            row["mode"] = mode
            row["data_source"] = source.get(key, C.DATA_SOURCE_DAILY)

    # 5. 标签回填 + 绩效计算
    all_rows: list[dict] = []
    all_rebalance: list[dict] = []
    metric_list, series = [], {}
    for key in C.STRATEGIES:
        rows = grouped[key]
        loader.attach_labels(rows, labels, signals)
        metric_list.append(metrics.compute_metrics(rows, start=start, strategy=key,
                                                    data_source=source[key], mode=mode))
        series[key] = metrics.nav_series(rows, start=start)
        all_rows.extend(rows)
        if key in rebalance_grouped:
            reb_rows = rebalance_grouped[key]
            loader.attach_rebalance_labels(reb_rows, labels, signals)
            all_rebalance.extend(reb_rows)

    all_rows.sort(key=lambda r: (r["date"], r["strategy"]))
    all_rebalance.sort(key=lambda r: (r["trade_date"], r["strategy"]))

    # 6. 落盘结果表
    _write_csv(out_dir / "performance_comparison.csv", metric_list, C.METRIC_FIELDS)
    with open(out_dir / "performance_comparison.json", "w", encoding="utf-8") as f:
        json.dump(metric_list, f, ensure_ascii=False, indent=2, allow_nan=False)
    _write_csv(out_dir / "daily_portfolio_all.csv", all_rows, C.DAILY_PORTFOLIO_FIELDS)
    _write_csv(out_dir / "rebalance_risk_all.csv", all_rebalance, C.REBALANCE_RISK_FIELDS)

    label_fields = ("signal_date", "market_state_label", "rule_version", "reference_asset",
                    "reference_asset_name", "mom_60d", "vol_20d_ann", "evidence_status",
                    "evidence_source", "rule_note")
    _write_csv(out_dir / "objective_labels.csv", list(labels.values()), label_fields)
    summary = objective_label.label_summary(list(labels.values()))
    with open(out_dir / "objective_label_summary.json", "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=2, allow_nan=False)

    # 7. 三张图（Mock 标题与日志显式标注模拟）
    plotting.plot_nav(series, out_dir / "nav_comparison.png", mode=mode)
    plotting.plot_drawdown(series, out_dir / "drawdown_comparison.png", mode=mode)
    plotting.plot_metrics_bar(metric_list, out_dir / "metrics_comparison.png", mode=mode)

    daily_all = out_dir / "daily_portfolio_all.csv"
    rebalance_all = out_dir / "rebalance_risk_all.csv"
    model_rebalance_ready = all(key in rebalance_grouped for key in C.MODEL_KEYS)
    analysis_prep.run_preparation(
        daily_all,
        out_dir / "significance_state",
        mode=mode,
        rebalance_csv=rebalance_all if model_rebalance_ready else None,
    )
    formal_supplement.run_supplement(
        daily_all,
        out_dir / "supplement",
        rebalance_csv=rebalance_all if model_rebalance_ready else None,
        mode=mode,
    )

    log = {
        "started_at": datetime.now().isoformat(timespec="seconds"),
        "mode": mode,
        "mode_note": {
            C.MODE_MOCK: "Mock：合成模拟曲线，仅用于绘图流水线测试，不得作为正式研究结论",
            C.MODE_OFFLINE: "Offline：真实市场数据 + 离线模拟模型决策，使用 Stage4 实际离线账本，仅供完整系统联调",
            C.MODE_FORMAL: "Formal：真实市场数据 + 真实 Live 模型决策，已通过完整性门禁，未使用模拟曲线",
        }[mode],
        "eval_window": [start, C.EVAL_END], "rebalances": len(signals),
        "signals": [signals[0], signals[-1]],
        "cost_rate_one_way": C.COST_RATE, "risk_free_annual": C.RISK_FREE_ANNUAL,
        "trading_days": C.TRADING_DAYS,
        "validation": "passed",
        "strategies": {m["strategy"]: {"source": m["data_source"], "mode": m["mode"],
                                       "annual_return": m["annual_return"],
                                       "annual_vol": m["annual_vol"], "sharpe": m["sharpe"],
                                       "max_drawdown": m["max_drawdown"], "calmar": m["calmar"],
                                       "cvar_95_recent250": m["cvar_95_recent250"],
                                       "cvar_95_full_sample": m["cvar_95_full_sample"],
                                       "annual_turnover": m["annual_turnover"],
                                       "annual_turnover_by_rebalance":
                                           m["annual_turnover_by_rebalance"]}
                       for m in metric_list},
        "label_rule": objective_label.RULE_VERSION,
        "label_counts": summary["label_counts"],
        "label_shares": summary["label_shares"],
        "outputs": sorted(p.name for p in out_dir.iterdir() if p.is_file()),
        "elapsed_sec": round(time.perf_counter() - began, 2),
    }
    with open(out_dir / "run_log.json", "w", encoding="utf-8") as f:
        json.dump(log, f, ensure_ascii=False, indent=2, allow_nan=False)
    return metric_list, log


def main():
    parser = argparse.ArgumentParser(description="3 号七策略统一绩效与绘图流水线")
    parser.add_argument("--backtest-dir", default="results/baseline")
    parser.add_argument("--daily-dir", default=None, help="5 号正式 daily_portfolio.csv 所在目录")
    parser.add_argument("--out", default="results/performance")
    parser.add_argument("--matrix", default=None)
    parser.add_argument("--start", default=C.EVAL_START)
    parser.add_argument("--mode", choices=(C.MODE_MOCK, C.MODE_OFFLINE, C.MODE_FORMAL),
                        default=C.MODE_MOCK,
                        help="mock 允许模拟补齐并标注；offline 使用 Stage4 离线账本；"
                             "formal 必须七种真实 Live 结果且执行完整性门禁")
    parser.add_argument("--run-dir", default=None,
                        help="Stage4 运行目录（Formal 必填，用于读取 run_config/state/summary/cycles）")
    args = parser.parse_args()

    metric_list, log = run(args.backtest_dir, args.daily_dir, args.out, args.matrix,
                           args.start, args.mode, run_dir=args.run_dir)
    mode_tag = {C.MODE_MOCK: "[Mock]", C.MODE_OFFLINE: "[Offline]",
                C.MODE_FORMAL: "[Formal]"}[args.mode]
    print(f"{mode_tag} {'策略':<18}{'年化收益':>9}{'年化波动':>9}{'夏普':>7}{'最大回撤':>10}"
          f"{'Calmar':>8}{'CVaR250':>9}{'CVaR全样本':>11}")
    for m in metric_list:
        print(f"{m['label']:<18}{m['annual_return']:>9.2%}{m['annual_vol']:>9.2%}"
              f"{m['sharpe']:>7.2f}{m['max_drawdown']:>10.2%}{m['calmar']:>8.2f}"
              f"{m['cvar_95_recent250']:>9.2%}{m['cvar_95_full_sample']:>11.2%}"
              f"  [{m['data_source']}]")
    print(f"\n输出目录：{Path(args.out).resolve()}")


if __name__ == "__main__":
    main()
