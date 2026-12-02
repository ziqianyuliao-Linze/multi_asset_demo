"""Result writers aligned with member-3 baseline and member-4 risk formats.

Per-group files mirror ``baseline_strategies.backtest``:

    nav_<group>.csv, weights_<group>.csv, ledger_<group>.jsonl,
    trades_<group>.csv, metrics_<group>.json

``holdings.csv`` uses the exact column order expected by
``risk_metrics.risk_feedback.read_holdings``.  ``daily_records.csv`` is a
convenience superset with one row per trading day and group.
"""

from __future__ import annotations

import csv
import hashlib
import json
import os
import tempfile
from pathlib import Path

from backtest_engine.ledger import COST_RATE, RISK_FREE_ANNUAL, summarize_formal
from baseline_strategies.backtest import normalized_nav, trade_records
from interfaces.data_schema import ASSET_CODES
from risk_metrics.risk_feedback import HOLDING_COLUMNS


def sha256_file(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def atomic_write_json(path: Path, value) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    handle, temporary = tempfile.mkstemp(
        prefix=".tmp-", suffix=".json", dir=str(path.parent)
    )
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    except BaseException:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass
        raise


def _write_csv(path: Path, rows: list[dict], digits: int = 10) -> None:
    """Same serialisation rules as baseline_strategies.backtest._write_csv."""

    if not rows:
        raise ValueError(f"{path.name} has no data to write")
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        for row in rows:
            writer.writerow(
                {key: (round(value, digits) if isinstance(value, float) else value)
                 for key, value in row.items()}
            )


def _decisions_from_records(records) -> dict:
    decisions = {}
    for record in records:
        decisions[record["signal_date"]] = {"weights": record["target_weights"]}
    return decisions


def _group_metrics(ledger, group, records, meta, formal_start, effective_end) -> dict:
    summary = summarize_formal(ledger, start=formal_start)
    rows = [row for row in ledger.rows if row["date"] >= formal_start]
    total_return = summary["total_return"]
    costs = summary["total_cost"]
    base = rows[0]["pre_trade_nav"] if rows else float("nan")
    metrics = {"group": group, "strategy": f"stage4_group_{group}"}
    metrics.update({key: (float(value) if isinstance(value, float) else value)
                    for key, value in summary.items()})
    metrics.update({
        "rebalances": len(ledger.periods),
        "applied_rebalances": sum(
            1 for period in ledger.periods if period["status"] == "applied"
        ),
        "signals": len(records),
        "skipped_signals": sum(1 for record in records if record["fallback_used"]),
        "cost_share_of_gross_profit": (
            costs / (base * total_return) if total_return > 0 and base > 0 else None
        ),
        "cost_bps_of_initial": 1e4 * costs / base if base > 0 else None,
        "window_days": meta["risk_window_days"],
        "cost_rate_one_way": COST_RATE,
        "initial_capital": meta["initial_nav"],
        "risk_free_annual": RISK_FREE_ANNUAL,
        "absolute_end_nav": ledger.rows[-1]["ending_nav"],
        "mode": meta["mode"],
        "api_called": meta["api_called"],
        "provider": meta["provider"],
        "initial_conditions": meta["initial_conditions"],
        "matrix_sha256": meta["matrix_sha256"],
        "backtest_start": formal_start,
        "backtest_end": effective_end,
        "api_metadata": meta["api_metadata"],
    })
    return metrics


def write_group_outputs(ledger, group, records, out_dir: Path, formal_start,
                        effective_end, meta) -> dict:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    nav_rows = normalized_nav(ledger, start=formal_start)
    _write_csv(out_dir / f"nav_{group}.csv", nav_rows, digits=10)

    weight_rows = [
        {
            "date": row["date"],
            "nav": row["ending_nav"],
            **{code: row["actual_weights"][code] for code in ASSET_CODES},
        }
        for row in ledger.rows
        if row["date"] >= formal_start
    ]
    _write_csv(out_dir / f"weights_{group}.csv", weight_rows, digits=10)

    trades = trade_records(ledger, _decisions_from_records(records))
    _write_csv(out_dir / f"trades_{group}.csv", trades, digits=6)

    with open(out_dir / f"ledger_{group}.jsonl", "w", encoding="utf-8") as stream:
        for row in ledger.to_rows(group=group):
            stream.write(json.dumps(row, ensure_ascii=False, allow_nan=False) + "\n")

    metrics = _group_metrics(ledger, group, records, meta, formal_start, effective_end)
    atomic_write_json(out_dir / f"metrics_{group}.json", metrics)
    return metrics


def write_metrics_comparison(metrics_list, out_dir: Path) -> None:
    keys = (
        "total_return", "annual_return", "annual_vol", "sharpe", "max_drawdown",
        "calmar", "cvar_95", "monthly_win_rate", "annual_turnover", "total_cost",
        "cost_bps_of_initial", "cost_share_of_gross_profit", "rebalances",
        "applied_rebalances", "skipped_signals", "absolute_end_nav",
    )
    rows = []
    for metrics in metrics_list:
        row = {"group": metrics["group"], "strategy": metrics["strategy"]}
        row.update({key: metrics.get(key) for key in keys})
        row.update({"mode": metrics["mode"], "api_called": metrics["api_called"]})
        rows.append(row)
    _write_csv(Path(out_dir) / "metrics_comparison.csv", rows, digits=6)


def write_daily_records(ledgers, out_dir: Path, formal_start,
                        effective_end) -> None:
    """One row per (date, group) covering the formal backtest period."""

    rows = []
    for group, ledger in ledgers.items():
        base_row = next(row for row in ledger.rows if row["date"] >= formal_start)
        base_nav = base_row["pre_trade_nav"]
        if base_nav <= 0:
            raise ValueError(f"{group} formal start pre-trade NAV must be positive")
        for row in ledger.rows:
            if row["date"] < formal_start or row["date"] > effective_end:
                continue
            item = {
                "date": row["date"],
                "group": group,
                "beginning_nav": row["beginning_nav"],
                "pre_trade_nav": row["pre_trade_nav"],
                "ending_nav": row["ending_nav"],
                "nav": row["ending_nav"] / base_nav,
                "gross_return": row["gross_return"],
                "net_return": row["net_return"],
                "cost_amount": row["cost_amount"],
                "cost_rate": row["cost_rate"],
                "turnover": row["turnover"],
            }
            for code in ASSET_CODES:
                item[f"w_{code}"] = row["actual_weights"][code]
            for code in ASSET_CODES:
                item[f"budget_{code}"] = row["effective_budget"][code]
            item["signal_date"] = row.get("signal_date")
            item["fallback_status"] = row.get("fallback_status")
            rows.append(item)
    rows.sort(key=lambda item: (item["date"], item["group"]))
    _write_csv(Path(out_dir) / "daily_records.csv", rows, digits=10)


def write_holdings(ledgers, out_dir: Path) -> None:
    """Write the exact member-4 holdings schema (full warm-up + backtest)."""

    path = Path(out_dir) / "holdings.csv"
    with open(path, "w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(HOLDING_COLUMNS))
        writer.writeheader()
        for group, ledger in ledgers.items():
            for row in ledger.to_holdings_rows(group=group):
                writer.writerow(row)


def write_run_log(records, path: Path) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as stream:
        for record in records:
            stream.write(json.dumps(record, ensure_ascii=False, allow_nan=False) + "\n")
