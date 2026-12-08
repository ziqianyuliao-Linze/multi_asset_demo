"""分市场环境绩效补充分析：修正周期对齐、联合块长 Bootstrap 和可复现入口。

本脚本只读正式本地结果，不调用付费 API，也不修改第五阶段正式实验数据。

周期口径：
    - 月度周期按调仓 ``trade_date`` 到下一调仓日前一交易日切分；
    - 周期首日使用 ``evaluation_return``，其锚点为成交前净值 ``pre_trade_nav``；
    - 周期最大回撤以该周期成交前净值归一为 1.0 后的 NAV 序列计算。

Bootstrap 口径：
    - 在完整月度时间序列上同步抽取环境标签和配对差值，不先按环境筛选后再抽样；
    - 主块长 5 期，3 期和 8 期仅作敏感性；
    - 零假设下按环境均值中心化；主 Holm 范围为“环境 × 指标”内 B-A、C-A、D-A 三个比较。
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
from pathlib import Path
from typing import Dict, Iterable, List, Optional

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

BOOTSTRAP_REPEATS = 5000
BOOTSTRAP_SEED = 20261204
MAIN_BLOCK_LENGTH = 5
SENSITIVITY_BLOCK_LENGTHS = (3, 8)
ALPHA = 0.05
EXPECTED_UNIFIED_RETURNS_SHA256 = "c8ae2dad303986719d5e68ff1279fd90ce682ca30bbca12e976155e85b70ee98"

STRATEGY_LABELS = {
    "equal_weight": "等权",
    "min_variance": "最小方差",
    "risk_parity": "风险平价",
    "A_no_feedback": "A 无反馈",
    "B_return_feedback": "B 收益反馈",
    "C_risk_feedback": "C 整体风险反馈",
    "D_attribution_feedback": "D 风险归因反馈",
}
STRATEGY_GROUP = {
    "equal_weight": "传统基准", "min_variance": "传统基准", "risk_parity": "传统基准",
    "A_no_feedback": "大模型实验", "B_return_feedback": "大模型实验",
    "C_risk_feedback": "大模型实验", "D_attribution_feedback": "大模型实验",
}
STATE_ORDER = ["risk_on", "neutral", "risk_off", "missing"]
STATE_LABELS = {"risk_on": "偏多 Risk-on", "neutral": "中性 Neutral", "risk_off": "偏空 Risk-off", "missing": "缺失 Missing"}
METRICS = {
    "period_return": {"label": "周期收益", "direction": "higher_better", "unit": "ratio"},
    "period_vol_ann": {"label": "周期年化波动", "direction": "lower_better", "unit": "ratio"},
    "period_max_drawdown": {"label": "周期最大回撤", "direction": "lower_better", "unit": "ratio"},
    "turnover": {"label": "单边换手", "direction": "lower_better", "unit": "ratio"},
    "cost_amount": {"label": "成本金额", "direction": "lower_better", "unit": "currency"},
    "budget_deviation": {"label": "风险预算偏差", "direction": "lower_better", "unit": "ratio"},
    "max_rc": {"label": "最大风险贡献", "direction": "lower_better", "unit": "ratio"},
    "risk_neff": {"label": "风险有效分散数", "direction": "higher_better", "unit": "count"},
}
COMPARISONS = [
    ("B_return_feedback", "A_no_feedback", "B-A"),
    ("C_risk_feedback", "A_no_feedback", "C-A"),
    ("D_attribution_feedback", "A_no_feedback", "D-A"),
]

plt.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei", "Arial Unicode MS", "DejaVu Sans"]
plt.rcParams["axes.unicode_minus"] = False


def sha256_file(path: Path) -> Optional[str]:
    if not path.exists():
        return None
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_csv(df: pd.DataFrame, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(path, index=False, encoding="utf-8-sig")


def anchored_period_rows(g: pd.DataFrame) -> Dict[str, object]:
    g = g.sort_values("date").reset_index(drop=True)
    first = g.iloc[0]
    base = first.get("pre_trade_nav")
    if pd.isna(base) or float(base) <= 0:
        base = first["beginning_nav"]
    base = float(base)

    returns: List[float] = []
    first_eval = first.get("evaluation_return")
    if pd.isna(first_eval):
        first_eval = float(first["ending_nav"]) / base - 1.0
    returns.append(float(first_eval))
    for _, row in g.iloc[1:].iterrows():
        value = row.get("evaluation_return")
        if pd.isna(value):
            value = row["net_return"]
        returns.append(float(value))

    navs = [1.0]
    for ret in returns:
        navs.append(navs[-1] * (1.0 + ret))
    navs = np.asarray(navs, dtype=float)
    peak = np.maximum.accumulate(navs)
    drawdown = float(np.min(navs / peak - 1.0))
    vol = float(np.std(returns, ddof=1) * math.sqrt(250)) if len(returns) > 1 else float("nan")

    return {
        "n_days": int(len(g)),
        "period_return": float(navs[-1] - 1.0),
        "period_vol_ann": vol,
        "period_max_drawdown": drawdown,
        "period_initial_nav": base,
        "period_final_nav": float(g.iloc[-1]["ending_nav"]),
        "anchored_return_mean": float(np.mean(returns)),
    }


def assign_periods(daily: pd.DataFrame, risk: pd.DataFrame) -> tuple[pd.DataFrame, dict]:
    daily = daily.copy()
    risk = risk.copy()
    daily["date"] = pd.to_datetime(daily["date"])
    daily["signal_date"] = pd.to_datetime(daily["signal_date"])
    risk["trade_date"] = pd.to_datetime(risk["trade_date"])
    risk["signal_date"] = pd.to_datetime(risk["signal_date"])

    schedule_cols = ["trade_date", "signal_date", "market_state_label", "market_state"]
    schedule = risk[schedule_cols].drop_duplicates("trade_date").sort_values("trade_date").reset_index(drop=True)
    daily = daily.sort_values(["date", "strategy"]).reset_index(drop=True)
    assigned = pd.merge_asof(
        daily, schedule, left_on="date", right_on="trade_date", direction="backward", suffixes=("", "_schedule")
    )
    assigned = assigned.sort_values(["strategy", "date"]).reset_index(drop=True)
    if assigned["signal_date_schedule"].isna().any():
        raise ValueError("存在无法按实际 T+1 调仓日归属周期的交易日")

    assigned["corrected_signal_date"] = assigned["signal_date_schedule"].dt.date.astype(str)
    assigned["corrected_market_state_label"] = assigned["market_state_label_schedule"]

    old_signal = assigned["signal_date"].dt.date.astype(str)
    reassigned_rows = assigned["corrected_signal_date"] != old_signal
    label_changed_rows = assigned["corrected_market_state_label"] != assigned["market_state_label"]
    audit = {
        "period_alignment": "按 risk.trade_date 到下一 trade_date 前一交易日切分；首日锚定 pre_trade_nav 和 evaluation_return",
        "rows_reassigned_to_previous_period": int(reassigned_rows.sum()),
        "reassigned_signal_dates": int(old_signal[reassigned_rows].nunique()),
        "rows_label_changed_after_alignment": int(label_changed_rows.sum()),
        "label_changed_trade_signal_dates": int(assigned.loc[label_changed_rows, "corrected_signal_date"].nunique()),
        "trading_days": int(assigned["date"].nunique()),
        "periods": int(schedule["trade_date"].nunique()),
    }

    expected_dates = set(assigned["corrected_signal_date"].dropna().unique())
    for strategy, g in assigned.groupby("strategy"):
        dates = set(g["corrected_signal_date"].dropna().unique())
        if dates != expected_dates:
            raise ValueError(f"策略 {strategy} 周期信号日集合与其他策略不一致")
    if assigned["corrected_market_state_label"].isna().any():
        raise ValueError("存在未标注市场环境的周期")
    return assigned, audit


def build_period_panel(daily: pd.DataFrame, risk: pd.DataFrame) -> tuple[pd.DataFrame, dict]:
    assigned, audit = assign_periods(daily, risk)
    period_rows: List[dict] = []
    risk = risk.copy()
    risk["signal_date"] = pd.to_datetime(risk["signal_date"])
    risk_cols = [
        "signal_date", "strategy", "turnover", "cost_amount", "cost_rate", "budget_deviation",
        "max_rc", "max_rc_asset", "risk_neff", "weight_neff", "neff", "hhi",
        "rc_510300", "rc_511010", "rc_518880", "rc_before_510300", "rc_before_511010", "rc_before_518880",
    ]
    risk_small = risk[risk_cols].copy()
    risk_small["signal_date"] = risk_small["signal_date"].dt.date.astype(str)

    for (strategy, signal_date, label), g in assigned.groupby(
        ["strategy", "corrected_signal_date", "corrected_market_state_label"], sort=True
    ):
        metrics = anchored_period_rows(g)
        period_rows.append({
            "strategy": strategy,
            "group": STRATEGY_GROUP[strategy],
            "signal_date": signal_date,
            "trade_date": g["trade_date"].iloc[0].date().isoformat(),
            "market_state_label": label,
            **metrics,
        })
    panel = pd.DataFrame(period_rows).merge(
        risk_small, left_on=["signal_date", "strategy"], right_on=["signal_date", "strategy"],
        how="outer", validate="one_to_one"
    )
    panel["strategy_label"] = panel["strategy"].map(STRATEGY_LABELS)
    panel["strategy_group"] = panel["strategy"].map(STRATEGY_GROUP)
    return panel.sort_values(["market_state_label", "strategy", "signal_date"]).reset_index(drop=True), audit


def summarize_panel(panel: pd.DataFrame) -> pd.DataFrame:
    agg = {
        "n_days": ("n_days", "sum"),
        "mean_period_return": ("period_return", "mean"),
        "median_period_return": ("period_return", "median"),
        "mean_period_vol_ann": ("period_vol_ann", "mean"),
        "median_period_vol_ann": ("period_vol_ann", "median"),
        "mean_period_max_drawdown": ("period_max_drawdown", "mean"),
        "median_period_max_drawdown": ("period_max_drawdown", "median"),
        "mean_turnover": ("turnover", "mean"),
        "median_turnover": ("turnover", "median"),
        "mean_cost_amount": ("cost_amount", "mean"),
        "median_cost_amount": ("cost_amount", "median"),
        "mean_budget_deviation": ("budget_deviation", "mean"),
        "mean_max_rc": ("max_rc", "mean"),
        "mean_risk_neff": ("risk_neff", "mean"),
        "mean_weight_neff": ("weight_neff", "mean"),
        "mean_hhi": ("hhi", "mean"),
        "mean_rc_510300": ("rc_510300", "mean"),
        "mean_rc_511010": ("rc_511010", "mean"),
        "mean_rc_518880": ("rc_518880", "mean"),
    }
    summary = panel.groupby(["market_state_label", "strategy"], dropna=False).agg(
        n_periods=("signal_date", "nunique"), **agg
    ).reset_index()
    summary["strategy_label"] = summary["strategy"].map(STRATEGY_LABELS)
    summary["strategy_group"] = summary["strategy"].map(STRATEGY_GROUP)
    summary["state_label"] = summary["market_state_label"].map(STATE_LABELS)
    return summary.sort_values(["market_state_label", "strategy"]).reset_index(drop=True)


def holm_adjust(p_values: List[float]) -> List[float]:
    raw = np.asarray(p_values, dtype=float)
    m = len(raw)
    order = np.argsort(raw)
    adjusted = np.empty(m)
    running = 0.0
    for rank, pos in enumerate(order):
        running = max(running, min(1.0, (m - rank) * raw[pos]))
        adjusted[pos] = running
    return adjusted.tolist()


def block_indices(n: int, block_length: int, rng: np.random.Generator) -> List[np.ndarray]:
    block = min(block_length, n)
    blocks = math.ceil(n / block)
    indices: List[np.ndarray] = []
    for _ in range(blocks):
        start = int(rng.integers(0, max(1, n - block + 1)))
        indices.append(np.arange(start, min(n, start + block)))
    return np.concatenate(indices)[:n]


def bootstrap_comparison(panel: pd.DataFrame, feedback: str, baseline: str, metric: str,
                         repeats: int, seed: int) -> List[dict]:
    fb = panel[panel["strategy"] == feedback].set_index("signal_date")
    base = panel[panel["strategy"] == baseline].set_index("signal_date")
    common = fb.index.intersection(base.index)
    if len(common) == 0:
        raise ValueError(f"{feedback} 与 {baseline} 无共同周期")
    diff = (fb.loc[common, metric].astype(float) - base.loc[common, metric].astype(float)).dropna()
    common = diff.index
    labels = fb.loc[common, "market_state_label"].to_numpy()
    diff_arr = diff.to_numpy(dtype=float)
    states = [s for s in STATE_ORDER if s in set(labels)]
    centered = diff_arr.copy()
    for state in states:
        mask = labels == state
        centered[mask] = diff_arr[mask] - float(np.mean(diff_arr[mask]))

    state_masks = {state: labels == state for state in states}
    observed_by_state = {state: float(np.mean(diff_arr[mask])) for state, mask in state_masks.items()}
    results: List[dict] = []
    rng = np.random.default_rng(seed)
    state_p_values: Dict[str, Dict[int, float]] = {state: {} for state in states}
    state_cis: Dict[str, Dict[int, tuple[float, float]]] = {state: {} for state in states}

    for block_length in [MAIN_BLOCK_LENGTH, *SENSITIVITY_BLOCK_LENGTHS]:
        boot_null_by_state: Dict[str, List[float]] = {state: [] for state in states}
        boot_est_by_state: Dict[str, List[float]] = {state: [] for state in states}
        for _ in range(repeats):
            idx = block_indices(len(diff_arr), block_length, rng)
            res_labels = labels[idx]
            for state in states:
                state_idx = res_labels == state
                if state_idx.any():
                    boot_null_by_state[state].append(float(np.mean(centered[idx][state_idx])))
                    boot_est_by_state[state].append(float(np.mean(diff_arr[idx][state_idx])))
                else:
                    boot_null_by_state[state].append(np.nan)
                    boot_est_by_state[state].append(np.nan)
        for state in states:
            boot_null = np.asarray(boot_null_by_state[state], dtype=float)
            boot_est = np.asarray(boot_est_by_state[state], dtype=float)
            observed = observed_by_state[state]
            if np.allclose(diff_arr[state_masks[state]], 0.0, atol=1e-15):
                p_value = 1.0
            else:
                valid = np.isfinite(boot_null)
                p_value = float((1 + np.sum(valid & (np.abs(boot_null) >= abs(observed) - 1e-12))) / (repeats + 1))
            state_p_values[state][block_length] = p_value
            state_cis[state][block_length] = (
                float(np.nanpercentile(boot_est, 2.5)), float(np.nanpercentile(boot_est, 97.5))
            )

    for state in states:
        state_mask = state_masks[state]
        observed = observed_by_state[state]
        block_p_values = state_p_values[state]
        cis = state_cis[state]
        results.append({
            "market_state_label": state,
            "state_label": STATE_LABELS[state],
            "metric_field": metric,
            "metric_label": METRICS[metric]["label"],
            "metric_direction": METRICS[metric]["direction"],
            "comparison_id": f"{feedback}__{baseline}",
            "feedback_strategy": feedback,
            "baseline_strategy": baseline,
            "comparison_label": {"B-A": "B-A", "C-A": "C-A", "D-A": "D-A"}[
                next(label for fb_s, _, label in COMPARISONS if fb_s == feedback)
            ],
            "n_periods": int(state_mask.sum()),
            "observed_mean_diff": observed,
            "main_block_length": MAIN_BLOCK_LENGTH,
            "ci_low_main": cis[MAIN_BLOCK_LENGTH][0],
            "ci_high_main": cis[MAIN_BLOCK_LENGTH][1],
            "p_value_raw_main": block_p_values[MAIN_BLOCK_LENGTH],
            "p_value_raw_block3": block_p_values[3],
            "p_value_raw_block8": block_p_values[8],
            "bootstrap_repeats": repeats,
            "bootstrap_seed": seed,
            "null_centering": "按市场环境均值中心化；标签与配对差值在完整月度序列上联合分块重抽样",
        })
    return results


def run_tests(panel: pd.DataFrame, repeats: int, seed: int) -> pd.DataFrame:
    rows: List[dict] = []
    for feedback, baseline, _ in COMPARISONS:
        for metric in METRICS:
            rows.extend(bootstrap_comparison(panel, feedback, baseline, metric, repeats, seed))
    tests = pd.DataFrame(rows)
    tests["p_value_holm_main"] = np.nan
    for (state, metric), g in tests.groupby(["market_state_label", "metric_field"], sort=False):
        adjusted = holm_adjust(g["p_value_raw_main"].tolist())
        tests.loc[g.index, "p_value_holm_main"] = adjusted
    tests["significant_at_5pct_main"] = tests["p_value_holm_main"] < ALPHA
    cols = [
        "market_state_label", "state_label", "comparison_id", "comparison_label", "feedback_strategy",
        "baseline_strategy", "metric_field", "metric_label", "metric_direction", "n_periods",
        "main_block_length", "observed_mean_diff", "ci_low_main", "ci_high_main",
        "p_value_raw_main", "p_value_holm_main", "significant_at_5pct_main",
        "p_value_raw_block3", "p_value_raw_block8", "bootstrap_repeats", "bootstrap_seed", "null_centering",
    ]
    return tests[cols].sort_values(["market_state_label", "metric_field", "comparison_label"]).reset_index(drop=True)


def plot_summary(summary: pd.DataFrame, out: Path) -> None:
    pivot = summary.pivot_table(index="market_state_label", columns="strategy_label", values="mean_period_return")
    pivot = pivot.reindex([s for s in STATE_ORDER if s in pivot.index])
    ax = pivot.plot(kind="bar", figsize=(12, 5.5), width=0.82)
    ax.set_title("分客观市场状态：各策略平均周期收益")
    ax.set_xlabel("市场环境")
    ax.set_ylabel("平均周期收益")
    ax.yaxis.set_major_formatter(plt.FuncFormatter(lambda v, _: f"{v:.1%}"))
    ax.grid(axis="y", alpha=0.3)
    ax.legend(fontsize=8, ncol=2)
    fig = ax.get_figure(); fig.tight_layout(); fig.savefig(out / "图1_分环境平均周期收益.png", dpi=150); plt.close(fig)

    fig, axes = plt.subplots(1, 2, figsize=(13, 5.2))
    for ax, field, title, fmt in [
        (axes[0], "mean_period_vol_ann", "分环境：平均周期年化波动", "{:.1%}"),
        (axes[1], "mean_period_max_drawdown", "分环境：平均周期最大回撤", "{:.1%}"),
    ]:
        pivot = summary.pivot_table(index="market_state_label", columns="strategy_label", values=field)
        pivot = pivot.reindex([s for s in STATE_ORDER if s in pivot.index])
        pivot.plot(kind="bar", ax=ax, width=0.82)
        ax.set_title(title); ax.grid(axis="y", alpha=0.3); ax.legend(fontsize=7, ncol=2)
    fig.tight_layout(); fig.savefig(out / "图2_分环境波动与回撤.png", dpi=150); plt.close(fig)

    fig, axes = plt.subplots(1, 2, figsize=(13, 5.2))
    for ax, field, title in [
        (axes[0], "mean_turnover", "分环境：平均单边换手"),
        (axes[1], "mean_cost_amount", "分环境：平均交易成本金额"),
    ]:
        pivot = summary.pivot_table(index="market_state_label", columns="strategy_label", values=field)
        pivot = pivot.reindex([s for s in STATE_ORDER if s in pivot.index])
        pivot.plot(kind="bar", ax=ax, width=0.82)
        ax.set_title(title); ax.grid(axis="y", alpha=0.3); ax.legend(fontsize=7, ncol=2)
    fig.tight_layout(); fig.savefig(out / "图3_分环境换手与成本.png", dpi=150); plt.close(fig)

    fig, axes = plt.subplots(1, 3, figsize=(16, 5.0))
    for ax, field, title, ylabel in [
        (axes[0], "mean_budget_deviation", "风险预算偏差", "偏差"),
        (axes[1], "mean_max_rc", "最大风险贡献", "风险贡献"),
        (axes[2], "mean_risk_neff", "风险有效分散数", "Neff"),
    ]:
        pivot = summary.pivot_table(index="market_state_label", columns="strategy_label", values=field)
        pivot = pivot.reindex([s for s in STATE_ORDER if s in pivot.index])
        pivot.plot(kind="bar", ax=axes[list(METRICS).index("max_rc")] if False else ax, width=0.82)
        ax.set_title(title); ax.set_ylabel(ylabel); ax.grid(axis="y", alpha=0.3); ax.legend(fontsize=6, ncol=2)
    fig.tight_layout(); fig.savefig(out / "图4_分环境风险贡献与分散度.png", dpi=150); plt.close(fig)


def plot_tests(tests: pd.DataFrame, out: Path) -> None:
    plot_metrics = ["period_return", "turnover", "cost_amount", "budget_deviation", "max_rc"]
    fig, axes = plt.subplots(len(plot_metrics), 1, figsize=(13, 15), sharex=False)
    for ax, metric in zip(axes, plot_metrics):
        sub = tests[tests["metric_field"] == metric].copy()
        labels = [f"{r.state_label.replace(' ', chr(10))}｜{r.comparison_label}" for r in sub.itertuples()]
        y = np.arange(len(sub))
        colors = ["#2ca02c" if sig else "#7f7f7f" for sig in sub["significant_at_5pct_main"]]
        ax.hlines(y, sub["ci_low_main"], sub["ci_high_main"], color=colors, linewidth=2)
        ax.scatter(sub["observed_mean_diff"], y, color="#1f77b4", zorder=3)
        ax.axvline(0, color="#333", linestyle="--", linewidth=1)
        ax.set_yticks(y); ax.set_yticklabels(labels, fontsize=8)
        ax.set_title(METRICS[metric]["label"] + "：反馈组 − A（完整序列联合块长 Bootstrap，Holm 5%）")
        ax.grid(axis="x", alpha=0.3)
    fig.tight_layout(); fig.savefig(out / "图5_分环境反馈组相对A的配对差异区间.png", dpi=150); plt.close(fig)


def write_rules(label_summary: dict, out: Path) -> None:
    rules = {
        "rule_version": label_summary.get("rule_version"),
        "reference_asset": label_summary.get("reference_asset"),
        "reference_asset_name": label_summary.get("reference_asset_name"),
        "frozen_before_looking_at_results": True,
        "label_not_input": label_summary.get("label_not_input"),
        "definitions": {
            "mom_60d": label_summary.get("mom_60d_definition"),
            "vol_20d_ann": label_summary.get("vol_20d_ann_definition"),
        },
        "thresholds": {
            "mom_bull": label_summary.get("mom_bull_threshold"),
            "mom_bear": label_summary.get("mom_bear_threshold"),
            "vol_low": label_summary.get("vol_low_threshold"),
            "vol_high": label_summary.get("vol_high_threshold"),
        },
        "classification": {
            "risk_on": "mom_60d ≥ +5% 且 vol_20d_ann < 20%",
            "risk_off": "mom_60d ≤ −5% 或 vol_20d_ann ≥ 25%",
            "neutral": "其余情形",
            "missing": "证据缺失、非有限值或窗口不足",
        },
        "sample_counts": label_summary.get("label_counts"),
        "sample_shares": label_summary.get("label_shares"),
    }
    (out / "market_environment_rules.json").write_text(json.dumps(rules, ensure_ascii=False, indent=2), encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description="分市场环境绩效补充分析（离线，不调用 API）")
    parser.add_argument("--input-dir", default="results/formal_performance", help="正式本地结果目录")
    parser.add_argument("--output-dir", default="results/market_environment_revision", help="输出目录")
    parser.add_argument("--data-file", default="data/unified_returns.xlsx", help="冻结统一收益矩阵，用于记录哈希")
    parser.add_argument("--bootstrap-repeats", type=int, default=BOOTSTRAP_REPEATS)
    parser.add_argument("--seed", type=int, default=BOOTSTRAP_SEED)
    args = parser.parse_args()

    in_dir = Path(args.input_dir).resolve()
    out_dir = Path(args.output_dir).resolve()
    (out_dir / "tables").mkdir(parents=True, exist_ok=True)
    (out_dir / "charts").mkdir(parents=True, exist_ok=True)
    (out_dir / "rules").mkdir(parents=True, exist_ok=True)

    daily = pd.read_csv(in_dir / "daily_portfolio_all.csv")
    risk = pd.read_csv(in_dir / "rebalance_risk_all.csv")
    labels = pd.read_csv(in_dir / "objective_labels.csv")
    label_summary = json.loads((in_dir / "objective_label_summary.json").read_text(encoding="utf-8"))

    panel, audit = build_period_panel(daily, risk)
    summary = summarize_panel(panel)
    tests = run_tests(panel, args.bootstrap_repeats, args.seed)

    write_csv(panel, out_dir / "tables" / "environment_period_panel.csv")
    write_csv(summary, out_dir / "tables" / "environment_strategy_summary.csv")
    write_csv(tests, out_dir / "tables" / "environment_pairwise_tests.csv")
    labels.to_csv(out_dir / "rules" / "objective_market_state_labels.csv", index=False, encoding="utf-8-sig")
    write_rules(label_summary, out_dir / "rules")
    plot_summary(summary, out_dir / "charts")
    plot_tests(tests, out_dir / "charts")

    input_hashes = {name: sha256_file(in_dir / name) for name in [
        "daily_portfolio_all.csv", "rebalance_risk_all.csv", "objective_labels.csv", "objective_label_summary.json"
    ]}
    frozen_data_path = Path(args.data_file).resolve() if Path(args.data_file).is_absolute() else (Path.cwd() / args.data_file).resolve()
    frozen_data_hash = sha256_file(frozen_data_path)
    summary_payload = {
        "mode": "formal_local_results_no_new_api_call",
        "input_dir": str(in_dir),
        "output_dir": str(out_dir),
        "audit": audit,
        "rule_version": label_summary.get("rule_version"),
        "sample_counts": label_summary.get("label_counts"),
        "sample_shares": label_summary.get("label_shares"),
        "bootstrap": {
            "repeats": args.bootstrap_repeats,
            "seed": args.seed,
            "main_block_length": MAIN_BLOCK_LENGTH,
            "sensitivity_block_lengths": list(SENSITIVITY_BLOCK_LENGTHS),
            "block_length_basis": "5期主块长对应约一个季度的月度调仓记忆；3期和8期分别检验较短和较长依赖窗口。",
            "holm_scope": "主检验族为每个市场环境 × 指标内 B-A、C-A、D-A 三个比较；3期和8期块长仅报告原始 p 值作为敏感性。",
            "null_centering": "按环境均值中心化后，在完整月度序列上联合重抽样标签和配对差值。",
        },
        "significant_tests": tests[tests["significant_at_5pct_main"]][[
            "market_state_label", "comparison_label", "metric_field", "metric_label",
            "observed_mean_diff", "ci_low_main", "ci_high_main", "p_value_holm_main"
        ]].to_dict(orient="records"),
        "frozen_data": {
            "unified_returns_expected_sha256": EXPECTED_UNIFIED_RETURNS_SHA256,
            "unified_returns_actual_sha256": frozen_data_hash,
            "input_file_sha256": input_hashes,
        },
        "boundary": [
            "结论仅限于各市场环境内部的策略比较，不能推断不同市场环境之间反馈效果存在显著差异。",
            "本报告未调用付费 API，未修改冻结实验参数、Prompt、数据矩阵或成本口径。",
            "完整风险贡献、预算偏差、风险集中度和反馈有效性归因归 4 号风险分析。",
        ],
    }
    (out_dir / "analysis_summary.json").write_text(json.dumps(summary_payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Completed: {out_dir}")
    print(f"Period rows={len(panel)}, summary rows={len(summary)}, tests={len(tests)}, significant={len(summary_payload['significant_tests'])}")
    print(json.dumps(audit, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
