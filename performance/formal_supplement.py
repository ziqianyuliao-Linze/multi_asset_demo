"""第五阶段正式绩效补充分析：权重分化与 2016-12-15 事件敏感性。

本模块只消费 5 号交付的统一逐日表与调仓风险表，不调用 API，不修改冻结参数。
权重距离按 4 号口径中的目标权重与 L1（不除以 2）计算；“近似相同”阈值采用
1e-6。事件敏感性只重算收益、净值、波动、Sharpe 与回撤，不把剔除事件日的结果
写成主口径。
"""
from __future__ import annotations

import csv
import itertools
import json
import math
import statistics
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

from performance import contract as C  # noqa: E402
from performance import loader, metrics  # noqa: E402

EVENT_DATE = "2016-12-15"
WEIGHT_EQUALITY_TOL = 1e-6

plt.rcParams["font.sans-serif"] = [
    "Microsoft YaHei", "SimHei", "Arial Unicode MS", "DejaVu Sans"
]
plt.rcParams["axes.unicode_minus"] = False


def _float(value) -> float:
    if value in (None, "", "nan"):
        return float("nan")
    return float(value)


def _target_weights(row: dict) -> dict[str, float]:
    weights = {}
    for code in C.ASSET_CODES:
        weights[code] = _float(row.get(f"target_{code}"))
    if any(not math.isfinite(value) for value in weights.values()):
        raise ValueError(f"调仓行缺少目标权重：{row.get('signal_date')} {row.get('strategy')}")
    return weights


def weight_divergence(rebalance_rows: dict[str, list[dict]]) -> tuple[list[dict], list[dict]]:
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
        })

    return summary, panel


def _sensitivity_rows(rows: list[dict], event_date: str) -> list[dict]:
    sensitivity = []
    for row in rows:
        cloned = dict(row)
        if str(row["date"])[:10] == event_date:
            cloned["evaluation_return"] = 0.0
            cloned["net_return"] = 0.0
            cloned["daily_return"] = 0.0
        sensitivity.append(cloned)
    return sensitivity


def event_sensitivity(daily_rows: dict[str, list[dict]],
                      event_date: str = EVENT_DATE) -> list[dict]:
    """将事件日评价收益置零后重算绩效，主口径仍保留事件日。"""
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
        out.append({
            "strategy": strategy,
            "label": base["label"],
            "group": base["group"],
            "event_date": event_date,
            "event_net_return": _float(event.get("net_return")),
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


def run_supplement(daily_csv: str | Path, rebalance_csv: str | Path,
                   out_dir: str | Path) -> dict:
    daily_csv, rebalance_csv, out_dir = Path(daily_csv), Path(rebalance_csv), Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    daily_rows = loader.read_daily_portfolio(daily_csv)
    rebalance_rows = loader.read_rebalance_risk(rebalance_csv)
    weight_summary, weight_panel = weight_divergence(rebalance_rows)
    sensitivity_rows = event_sensitivity(daily_rows)

    _write_csv(out_dir / "weight_divergence_summary.csv", weight_summary, list(weight_summary[0]))
    _write_csv(out_dir / "weight_divergence_panel.csv", weight_panel, list(weight_panel[0]))
    _write_csv(out_dir / "event_20161215_sensitivity.csv", sensitivity_rows,
                list(sensitivity_rows[0]))
    plot_weight_divergence(weight_panel, out_dir / "weight_divergence_l1.png")

    summary = {
        "event_date": EVENT_DATE,
        "weight_equality_tolerance": WEIGHT_EQUALITY_TOL,
        "weight_distance_basis": "target_* weights; L1 = Σ|w_X − w_Y|, not divided by 2",
        "sensitivity_rule": "Set event-day evaluation/net/daily return to zero; main results retain the event day.",
        "strategies": sorted(daily_rows),
        "outputs": [
            "weight_divergence_summary.csv",
            "weight_divergence_panel.csv",
            "event_20161215_sensitivity.csv",
            "weight_divergence_l1.png",
            "supplement_summary.json",
        ],
    }
    (out_dir / "supplement_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
        encoding="utf-8",
    )
    return summary
