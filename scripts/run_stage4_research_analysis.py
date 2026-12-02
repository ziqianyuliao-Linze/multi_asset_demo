"""Stage4 离线研究分析：七策略图表与 A–D 风险数据表（可复现交付脚本）。

只读统一结果表，不调用任何外部 API，不修改原始运行目录。所有图表标题显式
标注“Offline 离线联调结果”，不得作为正式真实模型实验结论。

输入（默认使用上一轮重导出的交付目录）
    --daily       七策略统一逐日表 daily_portfolio_all.csv
    --rebalance   七策略统一调仓风险表 rebalance_risk_all.csv
    --performance 七策略绩效对比表 performance_comparison.csv
    --out         输出目录

输出
    数据表：weights_AD.csv / risk_budget_AD.csv / risk_contribution_compare_AD.csv /
            budget_concentration_AD.csv / market_state_performance.csv /
            turnover_cost.csv
    图表：weights_AD.png / risk_budget_AD.png / risk_contribution_before_after_AD.png /
          budget_deviation_concentration_AD.png / market_state_performance.png /
          turnover_cost.png

用法（仓库根目录）
    python scripts/run_stage4_research_analysis.py
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import statistics
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.dates as mdates  # noqa: E402
import matplotlib.pyplot as plt  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from performance import contract as C  # noqa: E402
from risk_metrics import group_risk_analysis as gra  # noqa: E402

DEFAULT_DAILY = "results/performance_reexport_20261203/daily_portfolio_all.csv"
DEFAULT_REBALANCE = "results/performance_reexport_20261203/rebalance_risk_all.csv"
DEFAULT_PERFORMANCE = "results/performance_reexport_20261203/performance_comparison.csv"
DEFAULT_OUT = "results/stage4_research_20261203"
OFFLINE_PREFIX = "[Offline 离线联调结果] "
ASSETS = C.ASSET_CODES
ASSET_LABELS = {"510300": "股票 510300", "511010": "债券 511010", "518880": "黄金 518880"}
MODEL_GROUPS = ("A", "B", "C", "D")
COLORS = {"510300": "#1c52a0", "511010": "#c6581c", "518880": "#b08e28"}

plt.rcParams["font.sans-serif"] = [
    "Microsoft YaHei", "SimHei", "Arial Unicode MS", "DejaVu Sans"]
plt.rcParams["axes.unicode_minus"] = False


def _read_csv(path: Path) -> list[dict]:
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def _write_csv(path: Path, rows: list[dict], fields: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def _num(value) -> float:
    if value in (None, "", "nan"):
        return float("nan")
    try:
        return float(value)
    except (TypeError, ValueError):
        return float("nan")


def _mean(values) -> float:
    clean = [value for value in values if value == value]
    return statistics.fmean(clean) if clean else float("nan")


def _group_rows(rows: list[dict], group: str) -> list[dict]:
    return sorted(
        (row for row in rows if str(row.get("group")) == group),
        key=lambda row: str(row.get("trade_date") or row.get("date")),
    )


def _strategy_label(strategy: str) -> str:
    return C.STRATEGIES.get(strategy, {}).get("label", strategy)


def _prepare_tables(rebalance: list[dict], performance: list[dict]) -> dict:
    weights, budgets, contributions, concentration = [], [], [], []
    for row in rebalance:
        group = str(row.get("group") or "")
        if group not in MODEL_GROUPS:
            continue
        signal_date = str(row.get("signal_date") or "")[:10]
        trade_date = str(row.get("trade_date") or "")[:10]
        weights.append({
            "group": group, "signal_date": signal_date, "trade_date": trade_date,
            **{f"w_{code}": _num(row.get(f"w_{code}")) for code in ASSETS},
        })
        budgets.append({
            "group": group, "signal_date": signal_date, "trade_date": trade_date,
            **{f"budget_{code}": _num(row.get(f"budget_{code}")) for code in ASSETS},
        })
        item = {
            "group": group, "signal_date": signal_date, "trade_date": trade_date,
        }
        for code in ASSETS:
            before = _num(row.get(f"rc_before_{code}"))
            after = _num(row.get(f"rc_{code}"))
            item[f"rc_before_{code}"] = before
            item[f"rc_{code}"] = after
            item[f"delta_{code}"] = after - before
        contributions.append(item)

        deviations = [abs(_num(row.get(f"dev_{code}"))) for code in ASSETS]
        deviations = [value for value in deviations if value == value]
        concentration.append({
            "group": group, "signal_date": signal_date, "trade_date": trade_date,
            "max_abs_budget_deviation": max(deviations) if deviations else float("nan"),
            "risk_neff": _num(row.get("risk_neff")),
            "max_rc": _num(row.get("max_rc")),
            "max_weight": _num(row.get("max_weight")),
        })

    turnover = [{
        "strategy": row["strategy"],
        "label": _strategy_label(row["strategy"]),
        "mode": row.get("mode", ""),
        "total_turnover": _num(row.get("total_turnover")),
        "annual_turnover": _num(row.get("annual_turnover")),
        "total_cost": _num(row.get("total_cost")),
        "rebalances": row.get("rebalances", ""),
    } for row in performance]

    return {
        "weights": weights, "budgets": budgets,
        "contributions": contributions, "concentration": concentration,
        "turnover": turnover,
    }


def _plot_stacked(rows: list[dict], prefix: str, title: str, path: Path,
                  ylabel: str, percent: bool = True):
    fig, axes = plt.subplots(4, 1, figsize=(11, 10), sharex=True)
    for ax, group in zip(axes, MODEL_GROUPS):
        subset = _group_rows(rows, group)
        dates = [dt.date.fromisoformat(mrow["trade_date"]) for mrow in subset]
        values = [[_num(mrow.get(f"{prefix}_{code}")) for mrow in subset]
                  for code in ASSETS]
        ax.stackplot(dates, values, labels=[ASSET_LABELS[code] for code in ASSETS],
                     colors=[COLORS[code] for code in ASSETS], alpha=0.9)
        ax.set_title(f"{group} 组", fontsize=10)
        ax.set_ylabel(ylabel)
        ax.grid(alpha=0.3)
        if percent:
            ax.yaxis.set_major_formatter(plt.FuncFormatter(lambda v, _: f"{v:.0%}"))
        ax.legend(fontsize=7, loc="upper right", ncol=3)
        ax.xaxis.set_major_locator(mdates.YearLocator(2))
        ax.xaxis.set_major_formatter(mdates.DateFormatter("%Y"))
        ax.tick_params(axis="x", labelsize=8)
    fig.suptitle(OFFLINE_PREFIX + title)
    fig.tight_layout()
    fig.savefig(path, dpi=150)
    plt.close(fig)


def _plot_risk_contribution(contributions: list[dict], path: Path):
    fig, axes = plt.subplots(1, 4, figsize=(14, 4.5), sharey=True)
    width = 0.36
    for ax, group in zip(axes, MODEL_GROUPS):
        subset = _group_rows(contributions, group)
        before = [_mean([_num(row.get(f"rc_before_{code}")) for row in subset])
                  for code in ASSETS]
        after = [_mean([_num(row.get(f"rc_{code}")) for row in subset])
                 for code in ASSETS]
        positions = list(range(len(ASSETS)))
        ax.bar([p - width / 2 for p in positions], before, width,
               label="调仓前", color="#9aa7b8")
        ax.bar([p + width / 2 for p in positions], after, width,
               label="调仓后", color="#E45756")
        ax.set_xticks(positions)
        ax.set_xticklabels([c for c in ASSETS], fontsize=8)
        ax.set_title(f"{group} 组", fontsize=10)
        ax.grid(alpha=0.3, axis="y")
        ax.yaxis.set_major_formatter(plt.FuncFormatter(lambda v, _: f"{v:.1%}"))
    axes[0].set_ylabel("平均风险贡献占比")
    axes[0].legend(fontsize=8)
    fig.suptitle(OFFLINE_PREFIX + "A–D 调仓前后风险贡献对比（135 期均值）")
    fig.tight_layout()
    fig.savefig(path, dpi=150)
    plt.close(fig)


def _plot_concentration(concentration: list[dict], path: Path):
    fig, (left, right) = plt.subplots(1, 2, figsize=(12, 4.8))
    palette = {"A": "#4C78A8", "B": "#F58518", "C": "#54A24B", "D": "#B279A2"}
    for group in MODEL_GROUPS:
        subset = _group_rows(concentration, group)
        dates = [dt.date.fromisoformat(row["trade_date"]) for row in subset]
        left.plot(dates, [_num(row["max_abs_budget_deviation"]) for row in subset],
                  label=f"{group} 组", color=palette[group], linewidth=1.2)
        right.plot(dates, [_num(row["risk_neff"]) for row in subset],
                   label=f"{group} 组", color=palette[group], linewidth=1.2)
    left.set_title("最大预算偏差 |RC − 预算|", fontsize=10)
    left.set_ylabel("绝对偏差")
    left.grid(alpha=0.3)
    left.legend(fontsize=8)
    right.set_title("风险贡献有效分散度 N_eff", fontsize=10)
    right.set_ylabel("N_eff")
    right.grid(alpha=0.3)
    right.legend(fontsize=8)
    for ax in (left, right):
        ax.xaxis.set_major_locator(mdates.YearLocator(2))
        ax.xaxis.set_major_formatter(mdates.DateFormatter("%Y"))
        ax.tick_params(axis="x", labelsize=8)
    fig.suptitle(OFFLINE_PREFIX + "A–D 预算偏差与风险集中度对比")
    fig.tight_layout()
    fig.savefig(path, dpi=150)
    plt.close(fig)


def _plot_market_state(state_rows: list[dict], path: Path):
    states = [s for s in ("risk_on", "neutral", "risk_off")
              if any(row["state"] == s for row in state_rows)]
    states += sorted({row["state"] for row in state_rows} - set(states))
    strategies = [key for key in C.STRATEGIES
                  if any(row["strategy"] == key for row in state_rows)]
    lookup = {(row["strategy"], row["state"]): row for row in state_rows}
    width = 0.8 / max(len(states), 1)
    fig, ax = plt.subplots(figsize=(13, 5.5))
    palette = {"risk_on": "#54A24B", "neutral": "#4C78A8", "risk_off": "#E45756"}
    for index, state in enumerate(states):
        values = []
        for strategy in strategies:
            row = lookup.get((strategy, state))
            values.append(float(row["mean_forward_return"])
                          if row and row["windows"] else 0.0)
        positions = [i + (index - (len(states) - 1) / 2) * width
                     for i in range(len(strategies))]
        ax.bar(positions, values, width, label=state,
               color=palette.get(state, "#999999"))
    ax.set_xticks(range(len(strategies)))
    ax.set_xticklabels([_strategy_label(key) for key in strategies],
                       rotation=25, fontsize=8)
    ax.axhline(0, color="#333333", linewidth=0.8)
    ax.set_ylabel("状态后 20 交易日平均收益")
    ax.yaxis.set_major_formatter(plt.FuncFormatter(lambda v, _: f"{v:.1%}"))
    ax.grid(alpha=0.3, axis="y")
    ax.legend(fontsize=8)
    fig.suptitle(OFFLINE_PREFIX + "不同客观市场状态下的七策略表现")
    fig.tight_layout()
    fig.savefig(path, dpi=150)
    plt.close(fig)


def _plot_turnover_cost(turnover_rows: list[dict], path: Path):
    labels = [row["label"] for row in turnover_rows]
    fig, (left, right) = plt.subplots(1, 2, figsize=(13, 5))
    left.bar(labels, [row["annual_turnover"] for row in turnover_rows],
             color="#4C78A8")
    left.set_title("年化换手率", fontsize=10)
    left.yaxis.set_major_formatter(plt.FuncFormatter(lambda v, _: f"{v:.0%}"))
    left.grid(alpha=0.3, axis="y")
    right.bar(labels, [row["total_cost"] for row in turnover_rows],
              color="#E45756")
    right.set_title("全区间累计交易成本（元）", fontsize=10)
    right.grid(alpha=0.3, axis="y")
    for ax in (left, right):
        ax.tick_params(axis="x", labelrotation=35, labelsize=8)
    fig.suptitle(OFFLINE_PREFIX + "换手率与交易成本对比")
    fig.tight_layout()
    fig.savefig(path, dpi=150)
    plt.close(fig)


def _validate_inputs(daily: list[dict], rebalance: list[dict]) -> None:
    strategies = {row.get("strategy") for row in daily}
    missing = [key for key in C.STRATEGIES if key not in strategies]
    if missing:
        raise ValueError(f"统一逐日表缺少策略：{missing}")
    if "evaluation_return" not in (daily[0] if daily else {}):
        raise ValueError("统一逐日表缺少 evaluation_return，无法按统一评价口径分析")
    for group in MODEL_GROUPS:
        count = sum(1 for row in rebalance if str(row.get("group")) == group)
        if count != C.EVAL_REBALANCES:
            raise ValueError(f"{group} 组调仓记录 {count} 条，应为 {C.EVAL_REBALANCES} 条")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--daily", default=DEFAULT_DAILY)
    parser.add_argument("--rebalance", default=DEFAULT_REBALANCE)
    parser.add_argument("--performance", default=DEFAULT_PERFORMANCE)
    parser.add_argument("--out", default=DEFAULT_OUT)
    parser.add_argument("--horizon", type=int, default=20)
    args = parser.parse_args(argv)

    daily_path = (ROOT / args.daily).resolve()
    rebalance_path = (ROOT / args.rebalance).resolve()
    performance_path = (ROOT / args.performance).resolve()
    out_dir = (ROOT / args.out).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    daily = _read_csv(daily_path)
    rebalance = _read_csv(rebalance_path)
    performance = _read_csv(performance_path)
    _validate_inputs(daily, rebalance)
    tables = _prepare_tables(rebalance, performance)

    _write_csv(out_dir / "weights_AD.csv", tables["weights"],
               ["group", "signal_date", "trade_date", *[f"w_{c}" for c in ASSETS]])
    _write_csv(out_dir / "risk_budget_AD.csv", tables["budgets"],
               ["group", "signal_date", "trade_date", *[f"budget_{c}" for c in ASSETS]])
    _write_csv(out_dir / "risk_contribution_compare_AD.csv",
               tables["contributions"],
               ["group", "signal_date", "trade_date",
                *[f"rc_before_{c}" for c in ASSETS],
                *[f"rc_{c}" for c in ASSETS],
                *[f"delta_{c}" for c in ASSETS]])
    _write_csv(out_dir / "budget_concentration_AD.csv", tables["concentration"],
               ["group", "signal_date", "trade_date", "max_abs_budget_deviation",
                "risk_neff", "max_rc", "max_weight"])
    _write_csv(out_dir / "turnover_cost.csv", tables["turnover"],
               ["strategy", "label", "mode", "total_turnover", "annual_turnover",
                "total_cost", "rebalances"])

    state_rows = gra.state_performance_from_daily(str(daily_path), args.horizon)
    _write_csv(out_dir / "market_state_performance.csv", state_rows,
               ["strategy", "group", "state", "windows", "mean_forward_return",
                "median_forward_vol", "mean_max_drawdown",
                "excluded_nan_windows", "excluded_missing_label"])

    _plot_stacked(tables["weights"], "w", "A–D 资产配置权重变化",
                  out_dir / "weights_AD.png", "权重")
    _plot_stacked(tables["budgets"], "budget", "A–D 风险预算变化",
                  out_dir / "risk_budget_AD.png", "风险预算占比")
    _plot_risk_contribution(
        tables["contributions"], out_dir / "risk_contribution_before_after_AD.png")
    _plot_concentration(
        tables["concentration"], out_dir / "budget_deviation_concentration_AD.png")
    _plot_market_state(state_rows, out_dir / "market_state_performance.png")
    _plot_turnover_cost(tables["turnover"], out_dir / "turnover_cost.png")

    print(f"{OFFLINE_PREFIX}研究分析输出目录：{out_dir}")
    for name in ("weights_AD.csv", "risk_budget_AD.csv",
                 "risk_contribution_compare_AD.csv",
                 "budget_concentration_AD.csv", "turnover_cost.csv",
                 "market_state_performance.csv", "weights_AD.png",
                 "risk_budget_AD.png", "risk_contribution_before_after_AD.png",
                 "budget_deviation_concentration_AD.png",
                 "market_state_performance.png", "turnover_cost.png"):
        path = out_dir / name
        print(f"  {name}: {path.stat().st_size} bytes")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
