"""第五阶段 3 号绩效分析准备：离线可复现的统计检验、状态表现与交易效率脚本。

边界：

- 只读取 5 号交付的统一逐日表和调仓风险表，不调用付费 API；
- 不修改冻结实验参数、Prompt、数据矩阵、成本口径或客观标签阈值；
- 当前离线 / Mock 结果只用于打通分析链路和检查图表、字段、检验口径，
  不得写成正式大模型效果结论；
- 风险反馈机制有效性（风险贡献、预算偏差、集中度）归 4 号，本模块只做
  收益、风险调整绩效、分市场状态表现、Sharpe 差异显著性和交易效率差异显著性。
"""
from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Sequence

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

from performance import contract as C  # noqa: E402
from performance import loader, statistical_tests as st  # noqa: E402
from risk_metrics import group_risk_analysis as gra  # noqa: E402

plt.rcParams["font.sans-serif"] = [
    "Microsoft YaHei", "SimHei", "Arial Unicode MS", "DejaVu Sans"
]
plt.rcParams["axes.unicode_minus"] = False

WARNING_OFFLINE = (
    "本结果来自离线 / Mock 数据，仅用于分析链路、字段与统计口径准备；"
    "正式研究结论必须以 5 号交付的完整 Formal 实验结果为准。"
)


def _write_csv(path: Path, rows: Sequence[dict], fields: Sequence[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(fields), extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def _mode_prefix(mode: str) -> str:
    if mode == C.MODE_MOCK:
        return "[Mock 模拟结果] "
    if mode == C.MODE_OFFLINE:
        return "[Offline 离线联调结果] "
    if mode == C.MODE_FORMAL:
        return "[Formal 正式结果] "
    return ""


def plot_bootstrap_ci(results: Sequence[st.ComparisonResult], path: Path,
                     mode: str = C.MODE_OFFLINE) -> None:
    labels = [r.comparison_id for r in results]
    y = list(range(len(results)))

    fig, ax = plt.subplots(figsize=(10, 4.8))
    for position, r in zip(y, results):
        color = "#2ca02c" if r.significant_at_5pct else "#7f7f7f"
        ax.plot([r.ci_low, r.ci_high], [position, position], color=color, linewidth=2)
        ax.scatter([r.observed_diff], [position], color="#1f77b4", zorder=3)
    ax.axvline(0, color="#333333", linewidth=1, linestyle="--")
    ax.set_yticks(y)
    ax.set_yticklabels(labels)
    ax.set_xlabel("Sharpe 差（B − A 方向，详见结果表 direction）")
    ax.set_title(_mode_prefix(mode) + "配对 Sharpe 差异 Bootstrap 95% 置信区间")
    ax.grid(alpha=0.3, axis="x")
    fig.tight_layout()
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path, dpi=150)
    plt.close(fig)


def plot_period_ci(results: Sequence[st.PeriodComparisonResult], path: Path,
                   mode: str, x_label: str, title: str) -> None:
    labels = [f"{r.metric_label} {r.comparison_id}" for r in results]
    y = list(range(len(results)))

    fig, ax = plt.subplots(figsize=(10, 5.0))
    for position, r in zip(y, results):
        color = "#2ca02c" if r.significant_at_5pct else "#7f7f7f"
        ax.plot([r.ci_low, r.ci_high], [position, position], color=color, linewidth=2)
        ax.scatter([r.observed_mean_diff], [position], color="#1f77b4", zorder=3)
    ax.axvline(0, color="#333333", linewidth=1, linestyle="--")
    ax.set_yticks(y)
    ax.set_yticklabels(labels)
    ax.set_xlabel(x_label)
    ax.set_title(_mode_prefix(mode) + title)
    ax.grid(alpha=0.3, axis="x")
    fig.tight_layout()
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path, dpi=150)
    plt.close(fig)


def plot_state_performance(rows: Sequence[dict], path: Path,
                           mode: str = C.MODE_OFFLINE) -> None:
    if not rows:
        return
    strategies = sorted({row["strategy"] for row in rows})
    states = sorted({row["state"] for row in rows})
    fig, ax = plt.subplots(figsize=(11, 5.2))
    width = 0.8 / max(len(strategies), 1)
    colors = plt.cm.tab10.colors
    for index, strategy in enumerate(strategies):
        positions = [index * width - 0.4 + state_index * width
                     for state_index in range(len(states))]
        values = []
        for state in states:
            match = [row for row in rows if row["strategy"] == strategy and row["state"] == state]
            values.append(match[0]["mean_forward_return"] if match else float("nan"))
        ax.bar(positions, values, width, label=C.STRATEGIES.get(strategy, {}).get("label", strategy),
               color=colors[index % len(colors)])
    ax.set_xticks([(len(states) - 1) / 2 + i for i in range(len(states))])
    ax.set_xticklabels(states)
    ax.set_ylabel("状态后 20 个交易日平均收益")
    ax.set_title(_mode_prefix(mode) + "分客观市场状态的策略后续表现")
    ax.yaxis.set_major_formatter(plt.FuncFormatter(lambda v, _: f"{v:.1%}"))
    ax.grid(alpha=0.3, axis="y")
    ax.legend(fontsize=8, ncol=2)
    fig.tight_layout()
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path, dpi=150)
    plt.close(fig)


def _efficiency_results(grouped_periods: dict[str, list[dict]], repeats: int,
                        expected_periods: int | None = None
                        ) -> list[st.PeriodComparisonResult]:
    turnover = st.bootstrap_period_differences(
        grouped_periods, metric_field="turnover", metric_label="单边换手",
        repeats=repeats, expected_periods=expected_periods,
    )
    cost = st.bootstrap_period_differences(
        grouped_periods, metric_field="cost_amount", metric_label="交易成本金额",
        repeats=repeats, expected_periods=expected_periods,
    )
    return turnover + cost


def run_preparation(daily_csv: str | Path, out_dir: str | Path,
                    horizon: int = 20, mode: str = C.MODE_OFFLINE,
                    repeats: int = st.BOOTSTRAP_REPEATS,
                    rebalance_csv: str | Path | None = None) -> dict:
    """读取统一逐日表，输出绩效显著性、状态表现和交易效率检验结果。"""
    daily_csv = Path(daily_csv).resolve()
    out_dir = Path(out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    grouped = loader.read_daily_portfolio(daily_csv)
    expected_days = C.FORMAL_TRADING_DAYS if mode == C.MODE_FORMAL else None
    expected_periods = C.EVAL_REBALANCES if mode == C.MODE_FORMAL else None
    results = st.bootstrap_sharpe_differences(
        grouped, repeats=repeats, expected_days=expected_days
    )
    result_rows = [r.as_dict() for r in results]
    result_fields = list(result_rows[0].keys()) if result_rows else [
        "comparison_id", "strategy_b", "strategy_a"
    ]
    _write_csv(out_dir / "sharpe_bootstrap_comparison.csv", result_rows, result_fields)

    state_rows = gra.state_performance_from_daily(str(daily_csv), horizon=horizon)
    state_fields = (
        "strategy", "group", "state", "windows", "mean_forward_return",
        "median_forward_vol", "mean_max_drawdown", "excluded_nan_windows",
        "excluded_missing_label",
    )
    _write_csv(out_dir / "market_state_performance.csv", state_rows, state_fields)

    efficiency_rows: list[dict] = []
    efficiency_by_metric: dict[str, list[st.PeriodComparisonResult]] = {}
    grouped_periods: dict[str, list[dict]] = {}
    rebalance_path = Path(rebalance_csv).resolve() if rebalance_csv else None
    if rebalance_path is not None:
        grouped_periods = loader.read_rebalance_risk(rebalance_path)
        efficiency = _efficiency_results(grouped_periods, repeats, expected_periods)
        efficiency_rows = [row.as_dict() for row in efficiency]
        efficiency_by_metric = {
            metric: [row for row in efficiency if row.metric_field == metric]
            for metric in ("turnover", "cost_amount")
        }
        efficiency_fields = list(efficiency_rows[0].keys()) if efficiency_rows else [
            "comparison_id", "strategy_b", "strategy_a", "metric_field"
        ]
        _write_csv(out_dir / "trading_efficiency_bootstrap.csv",
                   efficiency_rows, efficiency_fields)

    plot_bootstrap_ci(results, out_dir / "sharpe_bootstrap_ci.png", mode)
    plot_state_performance(state_rows, out_dir / "market_state_performance.png", mode)
    if rebalance_path is not None:
        plot_period_ci(
            efficiency_by_metric.get("turnover", []),
            out_dir / "turnover_efficiency_ci.png", mode,
            "单边换手差（D − 其他组；负值表示 D 换手更低）",
            "配对换手差异 Bootstrap 95% 置信区间",
        )
        plot_period_ci(
            efficiency_by_metric.get("cost_amount", []),
            out_dir / "transaction_cost_efficiency_ci.png", mode,
            "交易成本金额差（D − 其他组；负值表示 D 成本更低）",
            "配对交易成本差异 Bootstrap 95% 置信区间",
        )

    strategies = sorted(grouped)
    outputs = [
        "sharpe_bootstrap_comparison.csv",
        "market_state_performance.csv",
        "sharpe_bootstrap_ci.png",
        *(["market_state_performance.png"] if state_rows else []),
    ]
    if rebalance_path is not None:
        outputs.extend([
            "trading_efficiency_bootstrap.csv",
            "turnover_efficiency_ci.png",
            "transaction_cost_efficiency_ci.png",
        ])
    outputs.append("preparation_summary.json")

    summary = {
        "mode": mode,
        "status": "prepared_offline" if mode != C.MODE_FORMAL else "formal_ready",
        "warning": WARNING_OFFLINE if mode != C.MODE_FORMAL else "",
        "input": {
            "daily_portfolio": str(daily_csv),
            "rebalance_risk": str(rebalance_path) if rebalance_path else "",
            "strategies": strategies,
            "strategy_count": len(strategies),
        },
        "frozen_statistics": {
            "adjustment_method": st.ADJUSTMENT_METHOD,
            "alpha_level": st.ALPHA_LEVEL,
            "sharpe_block_length": st.BLOCK_LENGTH,
            "period_block_length": st.PERIOD_BLOCK_LENGTH,
            "bootstrap_repeats": repeats,
            "seed": st.BOOTSTRAP_SEED,
            "comparisons": [
                {"comparison_id": cid, "strategy_b": b, "strategy_a": a}
                for cid, b, a in st.COMPARISONS
            ],
            "efficiency_comparisons": [
                {"comparison_id": cid, "strategy_b": b, "strategy_a": a}
                for cid, b, a in st.EFFICIENCY_COMPARISONS
            ],
            "risk_free_annual": C.RISK_FREE_ANNUAL,
            "trading_days": C.TRADING_DAYS,
            "formal_expected_trading_days": C.FORMAL_TRADING_DAYS,
            "formal_expected_rebalances": C.EVAL_REBALANCES,
        },
        "state_analysis": {
            "horizon_trading_days": horizon,
            "rows": len(state_rows),
            "excluded_nan_windows": sum(int(row.get("excluded_nan_windows") or 0) for row in state_rows),
            "excluded_missing_label": sum(int(row.get("excluded_missing_label") or 0) for row in state_rows),
        },
        "efficiency_analysis": {
            "rows": len(efficiency_rows),
            "metrics": ["turnover", "cost_amount"] if rebalance_path is not None else [],
        },
        "outputs": outputs,
        "boundary": (
            "3 号负责绩效对比、分状态表现、统计检验和绩效结论；风险反馈有效性、"
            "数据最终复核、正式实验执行与完整性核验分别由 4 号、2 号、5 号负责。"
        ),
    }
    (out_dir / "preparation_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
        encoding="utf-8",
    )
    return summary
