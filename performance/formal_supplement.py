"""第五阶段正式绩效补充：A–D 目标权重分化与 2016-12-15 事件敏感性。

本模块只消费 5 号交付的统一逐日表与调仓风险表，不调用 API，不修改冻结参数。

权重口径：目标权重 ``target_*`` 的两两 L1 距离，``Σ|w_X − w_Y|``，不除以 2；
“数值相同”阈值采用 1e-6，并补充 L1 低于 1%、2%、5% 的期数占比作为描述性相近口径。

事件口径：将事件日评价 / 净 / 日收益置为 0 后重算指标；主口径仍保留事件日。
事件日收益只解释 MDD 的一部分，模块同时输出回撤峰值 / 谷底日期、事件日损失占
MDD 比例和剔除事件日后的剩余回撤深度，避免写成“回撤主要由事件当日构成”。
"""
from __future__ import annotations

import csv
import itertools
import json
import math
import statistics
from pathlib import Path
from typing import Mapping, Sequence

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

from performance import contract as C  # noqa: E402
from performance import loader, metrics  # noqa: E402

EVENT_DATE = "2016-12-15"
WEIGHT_EQUALITY_TOL = 1e-6
WEIGHT_NEARNESS_THRESHOLDS = (0.01, 0.02, 0.05)

plt.rcParams["font.sans-serif"] = [
    "Microsoft YaHei", "SimHei", "Arial Unicode MS", "DejaVu Sans"
]
plt.rcParams["axes.unicode_minus"] = False


def _float(value) -> float:
    if value in (None, "", "nan"):
        return float("nan")
    return float(value)


def _target_weights(row: Mapping) -> dict[str, float]:
    weights = {code: _float(row.get(f"target_{code}")) for code in C.ASSET_CODES}
    if any(not math.isfinite(value) for value in weights.values()):
        raise ValueError(f"调仓行缺少目标权重：{row.get('signal_date')} {row.get('strategy')}")
    return weights


def weight_divergence(rebalance_rows: Mapping[str, list[dict]]) -> tuple[list[dict], list[dict]]:
    """A–D 目标权重两两 L1 / Euclidean 距离与近似相同期数。"""
    panel: list[dict] = []
    summary: list[dict] = []

    for strategy_a, strategy_b in itertools.combinations(C.MODEL_KEYS, 2):
        rows_a = {str(row["signal_date"])[:10]: row for row in rebalance_rows[strategy_a]}
        rows_b = {str(row["signal_date"])[:10]: row for row in rebalance_rows[strategy_b]}
        dates = sorted(set(rows_a) & set(rows_b))
        if not dates:
            raise ValueError(f"{strategy_a} 与 {strategy_b} 没有共同信号日")

        l1_values: list[float] = []
        euclid_values: list[float] = []
        equal_count = 0
        below_counts = {threshold: 0 for threshold in WEIGHT_NEARNESS_THRESHOLDS}
        max_date = ""
        max_l1 = float("-inf")

        for date in dates:
            weights_a = _target_weights(rows_a[date])
            weights_b = _target_weights(rows_b[date])
            l1 = sum(abs(weights_a[code] - weights_b[code]) for code in C.ASSET_CODES)
            euclid = math.sqrt(sum(
                (weights_a[code] - weights_b[code]) ** 2 for code in C.ASSET_CODES
            ))
            equal = l1 < WEIGHT_EQUALITY_TOL
            equal_count += int(equal)
            for threshold in WEIGHT_NEARNESS_THRESHOLDS:
                below_counts[threshold] += int(l1 < threshold)
            l1_values.append(l1)
            euclid_values.append(euclid)
            if l1 > max_l1:
                max_l1, max_date = l1, date
            panel.append({
                "signal_date": date,
                "strategy_a": strategy_a,
                "strategy_b": strategy_b,
                "pair": f"{strategy_a}-{strategy_b}",
                "l1_distance": l1,
                "euclidean_distance": euclid,
                "near_identical": equal,
            })

        summary.append({
            "strategy_a": strategy_a,
            "strategy_b": strategy_b,
            "pair": f"{strategy_a}-{strategy_b}",
            "signal_count": len(dates),
            "mean_l1": statistics.fmean(l1_values),
            "median_l1": statistics.median(l1_values),
            "max_l1": max_l1,
            "max_l1_date": max_date,
            "mean_euclidean": statistics.fmean(euclid_values),
            "near_identical_count": equal_count,
            "near_identical_share": equal_count / len(dates),
            "equality_tolerance": WEIGHT_EQUALITY_TOL,
            **{
                f"l1_below_{int(threshold * 100)}pct_count": below_counts[threshold]
                for threshold in WEIGHT_NEARNESS_THRESHOLDS
            },
            **{
                f"l1_below_{int(threshold * 100)}pct_share":
                below_counts[threshold] / len(dates)
                for threshold in WEIGHT_NEARNESS_THRESHOLDS
            },
        })

    return summary, panel


def _sensitivity_rows(rows: Sequence[Mapping], event_date: str) -> list[dict]:
    sensitivity = []
    for row in rows:
        cloned = dict(row)
        if str(row["date"])[:10] == event_date:
            cloned["evaluation_return"] = 0.0
            cloned["net_return"] = 0.0
            cloned["daily_return"] = 0.0
        sensitivity.append(cloned)
    return sensitivity


def _drawdown_window(rows: Sequence[Mapping]) -> tuple[str, str, float, float]:
    series = metrics.nav_series(list(rows))
    dates = series["dates"]
    navs = series["nav"]
    drawdown = series["drawdown"]
    trough_index = min(range(len(drawdown)), key=lambda idx: drawdown[idx])
    peak_index = max(range(trough_index + 1), key=lambda idx: navs[idx])
    return dates[peak_index], dates[trough_index], float(navs[peak_index]), float(navs[trough_index])


def event_sensitivity(daily_rows: Mapping[str, list[dict]],
                      event_date: str = EVENT_DATE) -> list[dict]:
    """剔除事件日收益后重算绩效，并输出事件日对 MDD 的贡献比例。"""
    original: dict[str, dict] = {}
    sensitivity: dict[str, dict] = {}
    event_rows: dict[str, dict] = {}

    for strategy, rows in daily_rows.items():
        source = rows[0].get("data_source", "") if rows else ""
        original[strategy] = metrics.compute_metrics(
            rows, strategy=strategy, data_source=source, mode=C.MODE_FORMAL
        )
        sensitivity[strategy] = metrics.compute_metrics(
            _sensitivity_rows(rows, event_date), strategy=strategy,
            data_source=source, mode=C.MODE_FORMAL,
        )
        event = next((row for row in rows if str(row["date"])[:10] == event_date), None)
        if event is None:
            raise ValueError(f"{strategy} 缺少 {event_date} 事件日行")
        event_rows[strategy] = event

    original_rank = {
        strategy: rank for rank, (strategy, _) in enumerate(
            sorted(original.items(), key=lambda item: item[1]["sharpe"], reverse=True), start=1
        )
    }
    sensitivity_rank = {
        strategy: rank for rank, (strategy, _) in enumerate(
            sorted(sensitivity.items(), key=lambda item: item[1]["sharpe"], reverse=True), start=1
        )
    }

    out: list[dict] = []
    for strategy, base in original.items():
        altered = sensitivity[strategy]
        event = event_rows[strategy]
        event_return = _float(event.get("net_return"))
        mdd = base["max_drawdown"]
        mdd_depth = abs(mdd) if mdd < 0 else 0.0
        event_loss = abs(event_return) if event_return < 0 else 0.0
        event_share = float(event_loss / mdd_depth) if mdd_depth > 0 else float("nan")
        non_event_depth = float(mdd_depth - event_loss)
        peak_date, trough_date, peak_nav, trough_nav = _drawdown_window(rows=daily_rows[strategy])

        out.append({
            "strategy": strategy,
            "label": base["label"],
            "group": base["group"],
            "event_date": event_date,
            "event_net_return": event_return,
            "event_day_return_share_of_mdd": event_share,
            "non_event_drawdown_depth_pp": non_event_depth,
            "mdd_peak_date": peak_date,
            "mdd_trough_date": trough_date,
            "mdd_peak_nav": peak_nav,
            "mdd_trough_nav": trough_nav,
            "event_bond_weight_begin": _float(event.get("w_begin_511010")),
            "event_bond_weight_end": _float(event.get("w_511010")),
            "original_annual_return": base["annual_return"],
            "sensitivity_annual_return": altered["annual_return"],
            "annual_return_diff": altered["annual_return"] - base["annual_return"],
            "original_sharpe": base["sharpe"],
            "sensitivity_sharpe": altered["sharpe"],
            "sharpe_diff": altered["sharpe"] - base["sharpe"],
            "original_max_drawdown": base["max_drawdown"],
            "sensitivity_max_drawdown": altered["max_drawdown"],
            "max_drawdown_diff": altered["max_drawdown"] - base["max_drawdown"],
            "original_annual_turnover": base["annual_turnover"],
            "sensitivity_annual_turnover": altered["annual_turnover"],
            "sharpe_rank_original": original_rank[strategy],
            "sharpe_rank_sensitivity": sensitivity_rank[strategy],
            "rank_change": original_rank[strategy] - sensitivity_rank[strategy],
        })
    return out


def _write_csv(path: Path, rows: list[dict], fields: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def plot_weight_divergence(panel: list[dict], path: Path) -> None:
    pairs = sorted({row["pair"] for row in panel})
    fig, ax = plt.subplots(figsize=(11, 5.5))
    for pair in pairs:
        rows = [row for row in panel if row["pair"] == pair]
        dates = [row["signal_date"] for row in rows]
        l1 = [row["l1_distance"] for row in rows]
        ax.plot(dates, l1, label=pair, linewidth=1.4)
    ax.set_title("A–D 目标权重 L1 距离（按调仓期）")
    ax.set_ylabel("L1 距离 = Σ|w_X − w_Y|")
    ax.grid(alpha=0.3)
    ax.legend(fontsize=7, ncol=2)
    ax.xaxis.set_major_locator(plt.MaxNLocator(8))
    fig.tight_layout()
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path, dpi=150)
    plt.close(fig)


def run_supplement(daily_csv: str | Path, out_dir: str | Path,
                   rebalance_csv: str | Path | None = None,
                   mode: str = C.MODE_FORMAL) -> dict:
    daily_csv, out_dir = Path(daily_csv), Path(out_dir)
    rebalance_path = Path(rebalance_csv) if rebalance_csv is not None else None
    out_dir.mkdir(parents=True, exist_ok=True)

    daily_rows = loader.read_daily_portfolio(daily_csv)
    sensitivity_rows = event_sensitivity(daily_rows)

    weight_summary: list[dict] = []
    weight_panel: list[dict] = []
    if rebalance_path is not None:
        rebalance_rows = loader.read_rebalance_risk(rebalance_path)
        weight_summary, weight_panel = weight_divergence(rebalance_rows)
        _write_csv(out_dir / "weight_divergence_summary.csv", weight_summary,
                   list(weight_summary[0].keys()))
        _write_csv(out_dir / "weight_divergence_panel.csv", weight_panel,
                   list(weight_panel[0].keys()))
        plot_weight_divergence(weight_panel, out_dir / "weight_divergence_l1.png")

    _write_csv(out_dir / "event_20161215_sensitivity.csv", sensitivity_rows,
                list(sensitivity_rows[0].keys()))

    model_events = [row for row in sensitivity_rows if row["strategy"] in C.MODEL_KEYS]
    bond_weights = [row["event_bond_weight_begin"] for row in model_events]
    shares = [row["event_day_return_share_of_mdd"] for row in model_events]
    summary = {
        "mode": mode,
        "event_date": EVENT_DATE,
        "weight_equality_tolerance": WEIGHT_EQUALITY_TOL,
        "weight_nearness_thresholds": list(WEIGHT_NEARNESS_THRESHOLDS),
        "weight_distance_basis": "target_* weights; L1 = Σ|w_X − w_Y|, not divided by 2",
        "sensitivity_rule": "Set event-day evaluation/net/daily return to zero; main results retain the event day.",
        "event_bond_weight_begin_min": float(min(bond_weights)) if bond_weights else None,
        "event_bond_weight_begin_max": float(max(bond_weights)) if bond_weights else None,
        "event_day_return_share_of_mdd_range": [min(shares), max(shares)] if shares else [],
        "strategies": sorted(daily_rows),
        "outputs": [
            *(["weight_divergence_summary.csv", "weight_divergence_panel.csv",
               "weight_divergence_l1.png"] if weight_summary else []),
            "event_20161215_sensitivity.csv",
            "supplement_summary.json",
        ],
    }
    (out_dir / "supplement_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
        encoding="utf-8",
    )
    return summary
