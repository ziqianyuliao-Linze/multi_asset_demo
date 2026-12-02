"""Result writers aligned with member-3 baseline and member-4 risk formats.

Per-group files mirror ``baseline_strategies.backtest``:

    nav_<group>.csv, weights_<group>.csv, ledger_<group>.jsonl,
    trades_<group>.csv, metrics_<group>.json

``holdings.csv`` uses the exact column order expected by
``risk_metrics.risk_feedback.read_holdings``.  ``daily_portfolio.csv`` is a
per-trading-day portfolio table and ``rebalance_risk.csv`` is the matching
per-rebalance risk table.  ``market_state`` is the model's own eight-field
judgement; ``market_state_label`` is reserved for member 3's objective
classification (rules not delivered yet, so it is written as an empty
placeholder and is never part of the model input).
"""

from __future__ import annotations

import csv
import hashlib
import json
import os
import tempfile
from pathlib import Path

from backtest_engine.ledger import COST_RATE, RISK_FREE_ANNUAL, summarize_formal
from baseline_strategies.backtest import normalized_nav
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


def _trade_records(ledger, records) -> list[dict]:
    """Stage-4 rebalance rows: target weights, amounts, cost, turnover.

    ``baseline_strategies.backtest.trade_records`` now requires baseline
    ``diagnostics`` and a strategy key that is mapped through
    ``STRATEGY_GROUPS``; stage-4 groups A-D have no such baseline strategy
    identity, and its per-rebalance risk fields already live in
    ``rebalance_risk.csv``.  Keep the stage-4 trade table on the original
    accounting formula instead of inventing diagnostics/strategy values.
    """

    decisions = _decisions_from_records(records)
    by_date = {row["date"]: row for row in ledger.rows}
    out = []
    for period in ledger.periods:
        row = by_date.get(period["trade_date"])
        if row is None or period["status"] != "applied":
            continue
        target = decisions[period["signal_date"]]["weights"]
        pre_trade, fee = row["pre_trade_nav"], row["cost_amount"]
        after = pre_trade - fee
        amounts = {
            code: target[code] * after
            - row["actual_weights"][code] * row["beginning_nav"]
            * (1.0 + row["asset_returns"][code])
            for code in ASSET_CODES
        }
        out.append({
            "trade_date": period["trade_date"],
            "signal_date": period["signal_date"],
            "status": period["status"],
            **{f"target_{code}": target[code] for code in ASSET_CODES},
            **{f"amount_{code}": amounts[code] for code in ASSET_CODES},
            "pre_trade_nav": pre_trade,
            "cost_amount": fee,
            "turnover": row["turnover"],
            "cost_rate": row["cost_rate"],
        })
    return out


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

    trades = _trade_records(ledger, records)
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


def _market_states(records) -> dict:
    """Map ``group -> trade_date -> model market_state`` for valid decisions."""

    states = {}
    for record in records:
        decision = record.get("decision") or {}
        state = decision.get("market_state")
        if isinstance(state, str) and state:
            states.setdefault(record["group"], {})[record["trade_date"]] = state
    return states


def write_daily_portfolio(ledgers, records, out_dir: Path, formal_start,
                          effective_end) -> None:
    """One portfolio row per (date, group) covering the formal NAV period."""

    states = _market_states(records)
    rows = []
    for group, ledger in ledgers.items():
        base_row = next(row for row in ledger.rows if row["date"] >= formal_start)
        base_nav = base_row["pre_trade_nav"]
        if base_nav <= 0:
            raise ValueError(f"{group} formal start pre-trade NAV must be positive")
        current_state = ""
        for row in ledger.rows:
            if row["date"] < formal_start or row["date"] > effective_end:
                continue
            current_state = states.get(group, {}).get(row["date"], current_state)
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
            item["market_state"] = current_state
            item["market_state_label"] = ""
            rows.append(item)
    rows.sort(key=lambda item: (item["date"], item["group"]))
    _write_csv(Path(out_dir) / "daily_portfolio.csv", rows, digits=10)


def _flatten(prefix, value, target) -> None:
    """Flatten nested feedback dicts while keeping the original key path."""

    if isinstance(value, dict):
        for key, item in value.items():
            _flatten(f"{prefix}_{key}" if prefix else key, item, target)
    else:
        target[prefix] = value


def write_rebalance_risk(records, out_dir: Path) -> None:
    """One risk row per (cycle, group) rebalance, using existing field names."""

    base_rows = []
    feedback_rows = []
    ordered_records = sorted(
        records, key=lambda item: (item["cycle_index"], item["group"])
    )
    for record in ordered_records:
        decision = record.get("decision") or {}
        trade = record.get("trade") or {}
        state_after = record.get("state_after") or {}
        item = {
            "trade_date": record["trade_date"],
            "signal_date": record["signal_date"],
            "group": record["group"],
            "cycle_index": record["cycle_index"],
            "market_state": decision.get("market_state", ""),
            "market_state_label": "",
            "decision_status": decision.get("decision_status", ""),
            "confidence": decision.get("confidence", ""),
            "ledger_period_status": record.get("ledger_period_status"),
            "fallback_used": record.get("fallback_used"),
            "fallback_action": record.get("fallback_action"),
            "fallback_reason": record.get("fallback_reason"),
        }
        for code in ASSET_CODES:
            item[f"target_{code}"] = record["target_weights"][code]
        for code in ASSET_CODES:
            item[f"w_{code}"] = state_after["holdings"][code]
        for code in ASSET_CODES:
            item[f"budget_{code}"] = state_after["effective_budget"][code]
        item["cost_amount"] = trade.get("cost_amount")
        item["cost_rate"] = trade.get("cost_rate")
        item["turnover"] = trade.get("turnover")
        feedback = {}
        _flatten("", record.get("feedback") or {}, feedback)
        base_rows.append(item)
        feedback_rows.append(feedback)
    # Group A has no feedback and D has the widest schema, so feedback columns
    # are the ordered union across rows and always follow the base block.
    feedback_fields = []
    seen = set()
    for feedback in feedback_rows:
        for key in feedback:
            if key not in seen:
                seen.add(key)
                feedback_fields.append(key)
    extras = {"covariance_shrinkage": None, "no_lookahead": None}
    fields = list(base_rows[0]) + feedback_fields + list(extras)
    rows = []
    for base, feedback, record in zip(base_rows, feedback_rows, ordered_records):
        row = {key: base.get(key) for key in fields}
        row.update({key: feedback.get(key) for key in feedback_fields})
        row["covariance_shrinkage"] = record.get("covariance_shrinkage")
        row["no_lookahead"] = record.get("no_lookahead")
        rows.append(row)
    _write_csv(Path(out_dir) / "rebalance_risk.csv", rows, digits=10)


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
