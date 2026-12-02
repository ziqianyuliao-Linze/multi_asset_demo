"""Continuous multi-period A-D experiment runner.

Each experiment group owns an independent ledger plan.  At every signal date
the runner reconstructs that group's actual holdings, effective risk budget,
NAV and historical feedback from the frozen ledger, then carries the accepted
decision (or fallback) into the next trading day and subsequent signal period.
"""

from __future__ import annotations

import json
from pathlib import Path

from backtest_engine.from_interface import load_returns
from backtest_engine.ledger import COST_RATE, run_backtest
from baseline_strategies.state_indicators import compute_evidence
from data_processing.data_interface import (
    get_market_data_input,
    month_end_signal_dates,
    next_trading_day,
)
from data_processing.feature_builder import ASSETS, read_matrix
from llm_decision.dual_state import context_hash, summarize_state_context, validate_state_context
from llm_decision.fallback import resolve_fallback
from llm_decision.validator import build_model_input, validate_decision_output
from macro_strategic.macro_interface import get_strategic_context
from risk_metrics.risk_feedback import build_feedback, closing_weights, covariance_at
from risk_metrics.risk_integration import decision_to_weights

from .integration import (
    DEFAULT_PREVIOUS_WEIGHTS,
    GROUPS,
    LIVE_MODE,
    OFFLINE_MODE,
    _feedback_keys,
    _history_from_ledger,
    _json_hash,
    _json_write,
    _sha256,
    _slice_inputs,
    _trade_details,
    select_decision_provider,
)


DEFAULT_THREE_CYCLES = ("2026-08-31", "2026-09-30", "2026-10-30")


def _validate_signal_dates(signal_dates, matrix):
    dates = list(signal_dates)
    if len(dates) < 1 or dates != sorted(set(dates)):
        raise ValueError("signal_dates must be non-empty, unique and ascending")
    valid = set(month_end_signal_dates(matrix))
    invalid = [day for day in dates if day not in valid]
    if invalid:
        raise ValueError(f"not a completed month-end signal date: {invalid}")
    return dates


def _state_context(signal_date, matrix):
    context = {
        "as_of_date": signal_date,
        "strategic": get_strategic_context(signal_date)["strategic"],
        "tactical": compute_evidence(signal_date, matrix),
    }
    problems = validate_state_context(context, signal_date)
    if problems:
        raise ValueError("invalid state_context: " + "; ".join(problems))
    return context


def _after_trade_weights(trade_row, target_weights, applied):
    if applied:
        return dict(target_weights)
    row = {
        "weights": [trade_row["actual_weights"][code] for code in ASSETS],
    }
    values = closing_weights(row, [trade_row["asset_returns"][code] for code in ASSETS])
    return dict(zip(ASSETS, values))


def _fallback_trade(trade_row):
    return {
        "amounts": {code: 0.0 for code in ASSETS},
        "cost_amount": trade_row["cost_amount"],
        "cost_rate": trade_row["cost_rate"],
        "turnover": trade_row["turnover"],
    }


def run_multiperiod(
    signal_dates=DEFAULT_THREE_CYCLES,
    output_dir: str | Path | None = None,
    matrix_path: str | Path | None = None,
    decision_provider=None,
    mode: str = OFFLINE_MODE,
    allow_live_api: bool = False,
):
    """Run independent A-D ledgers across ordered monthly signal dates."""

    provider = select_decision_provider(mode, decision_provider, allow_live_api)
    root = Path(__file__).resolve().parents[1]
    matrix = Path(matrix_path) if matrix_path else root / "data" / "unified_returns.xlsx"
    matrix = matrix.resolve()
    signal_dates = _validate_signal_dates(signal_dates, matrix)
    records = read_matrix(matrix)
    dates, returns = load_returns(matrix)
    plans = {group: {} for group in GROUPS}
    processed_signals = {group: [] for group in GROUPS}
    prior_run_id = {group: None for group in GROUPS}
    group_records = {group: [] for group in GROUPS}
    events = []

    for cycle_index, signal_date in enumerate(signal_dates, 1):
        signal_index = dates.index(signal_date)
        if signal_index < 500:
            raise ValueError("every signal date needs at least 500 prior observations")
        trade_date = next_trading_day(signal_date, matrix)
        if trade_date is None:
            raise ValueError(f"{signal_date} has no next trading day")
        base_date = dates[signal_index - 250]
        market_data = get_market_data_input(signal_date, matrix)
        state_context = _state_context(signal_date, matrix)
        signal_dates_slice, signal_returns = _slice_inputs(dates, returns, signal_date)
        trade_dates_slice, trade_returns = _slice_inputs(dates, returns, trade_date)
        daily_returns = dict(records)[signal_date]
        covariance, shrinkage = covariance_at(records, signal_date)

        for group in GROUPS:
            warm_start = dict(DEFAULT_PREVIOUS_WEIGHTS[group])
            before_ledger = run_backtest(
                signal_returns,
                plans[group],
                signal_dates_slice,
                group=group,
                warm_start=warm_start,
                signals=processed_signals[group],
            )
            history = _history_from_ledger(before_ledger)
            before_row = before_ledger.rows[-1]
            current_weights_list = closing_weights(history[-1], daily_returns)
            current_weights = dict(zip(ASSETS, current_weights_list))
            previous_budget = dict(zip(ASSETS, history[-1]["budget"]))
            feedback_raw, feedback_audit = build_feedback(
                records,
                history,
                signal_date,
                group,
                base_date if group == "D" else None,
            )
            feedback = None if group == "A" else feedback_raw
            model_input = build_model_input(
                market_data,
                group,
                feedback=feedback,
                state_context=state_context,
            )
            if set(model_input.get("feedback", {})) != _feedback_keys(group):
                raise ValueError(f"{group} feedback isolation failed at {signal_date}")

            decision = None
            metadata = {}
            failure_reason = None
            proposal = None
            try:
                decision, metadata = provider(
                    market_data,
                    group,
                    feedback=feedback,
                    state_context=state_context,
                )
                if mode == OFFLINE_MODE and metadata.get("api_called") is not False:
                    raise ValueError("offline integration requires api_called=False")
                if not validate_decision_output(decision, signal_date):
                    raise ValueError("invalid eight-field decision")
                if decision["decision_status"] != "ok":
                    raise ValueError("decision_status=insufficient_data")
                proposal = decision_to_weights(
                    decision,
                    history[-1]["budget"],
                    current_weights_list,
                    covariance,
                    signal_date,
                )
                if proposal["status"] != "proposal":
                    raise ValueError("risk-budget solver did not converge")
            except Exception as error:
                if mode == LIVE_MODE:
                    raise
                failure_reason = f"{type(error).__name__}: {error}"

            fallback = resolve_fallback(
                decision if failure_reason is None else None,
                signal_date,
                previous_budget,
                current_weights,
                warm_start,
                failure_reason=failure_reason,
            )
            applied = not fallback["fallback_used"] and proposal is not None
            if applied:
                target_weights = dict(proposal["weights"])
                effective_budget = dict(proposal["risk_budget"])
                plans[group][trade_date] = {
                    "weights": target_weights,
                    "budget": effective_budget,
                    "signal_date": signal_date,
                }
            else:
                target_weights = dict(fallback["target_weights"])
                effective_budget = dict(previous_budget)

            processed_signals[group].append(signal_date)
            execution = run_backtest(
                trade_returns,
                plans[group],
                trade_dates_slice,
                group=group,
                warm_start=warm_start,
                signals=processed_signals[group],
            )
            trade_row = next(row for row in execution.rows if row["date"] == trade_date)
            period = next(
                item for item in execution.periods if item["signal_date"] == signal_date
            )
            if applied and period["status"] != "applied":
                raise ValueError(f"{group} accepted decision was not applied")
            if not applied and period["status"] not in {"hold_previous", "warm_start"}:
                raise ValueError(f"{group} fallback was not recorded by the ledger")

            after_weights = _after_trade_weights(trade_row, target_weights, applied)
            after_budget = dict(trade_row["effective_budget"])
            run_id = f"stage3-{signal_date.replace('-', '')}-{group}-{mode}"
            record = {
                "run_id": run_id,
                "previous_cycle_run_id": prior_run_id[group],
                "cycle_index": cycle_index,
                "mode": mode,
                "api_called": mode == LIVE_MODE,
                "group": group,
                "signal_date": signal_date,
                "trade_date": trade_date,
                "state_context": state_context,
                "state_context_digest": summarize_state_context(state_context),
                "state_context_hash": context_hash(state_context),
                "model_input": model_input,
                "model_input_hash": _json_hash(model_input),
                "feedback": {} if feedback is None else feedback,
                "feedback_hash": _json_hash({} if feedback is None else feedback),
                "feedback_audit": feedback_audit,
                "decision": decision,
                "decision_metadata": metadata,
                "state_before": {
                    "nav": before_row["ending_nav"],
                    "closing_weights": current_weights,
                    "effective_budget": previous_budget,
                    "history_end": signal_date,
                },
                "smoothed_risk_budget": None if proposal is None else proposal["risk_budget"],
                "target_weights": target_weights,
                "solver": None if proposal is None else proposal["solver"],
                "fallback_used": fallback["fallback_used"],
                "fallback_action": fallback["action"],
                "fallback_reason": fallback["failure_reason"],
                "ledger_period_status": period["status"],
                "trade": _trade_details(trade_row, target_weights) if applied
                else _fallback_trade(trade_row),
                "state_after": {
                    "nav": trade_row["ending_nav"],
                    "holdings": after_weights,
                    "effective_budget": after_budget,
                },
                "feedback_used_next_round": (
                    signal_dates[cycle_index] if cycle_index < len(signal_dates) else None
                ),
                "no_lookahead": (
                    market_data["data_quality"]["no_lookahead"] is True
                    and all(
                        item["available_date"] <= signal_date
                        for layer in (state_context["strategic"], state_context["tactical"])
                        for item in layer["evidence"]
                    )
                ),
                "covariance_shrinkage": shrinkage,
            }
            group_records[group].append(record)
            events.append(record)
            prior_run_id[group] = run_id

    carry_forward_ok = all(
        records_for_group[index]["state_before"]["effective_budget"]
        == records_for_group[index - 1]["state_after"]["effective_budget"]
        for records_for_group in group_records.values()
        for index in range(1, len(records_for_group))
    )
    summary = {
        "mode": mode,
        "api_called": mode == LIVE_MODE,
        "paid_api_cost": 0 if mode == OFFLINE_MODE else None,
        "matrix_path": (
            matrix.relative_to(root).as_posix()
            if matrix.is_relative_to(root)
            else str(matrix)
        ),
        "matrix_sha256": _sha256(matrix),
        "matrix_rows": len(records),
        "cost_rate_one_way": COST_RATE,
        "signal_dates": signal_dates,
        "cycles": len(signal_dates),
        "groups": list(GROUPS),
        "decisions": len(events),
        "fallback_events": sum(event["fallback_used"] for event in events),
        "all_no_lookahead": all(event["no_lookahead"] for event in events),
        "carry_forward_ok": carry_forward_ok,
        "feedback_isolation_ok": all(
            set(event["model_input"].get("feedback", {})) == _feedback_keys(event["group"])
            for event in events
        ),
        "output_sha256": {},
    }

    if output_dir is not None:
        out = Path(output_dir).resolve()
        out.mkdir(parents=True, exist_ok=True)
        log_path = out / "run_log.jsonl"
        with log_path.open("w", encoding="utf-8") as stream:
            for event in events:
                stream.write(json.dumps(event, ensure_ascii=False, allow_nan=False) + "\n")
        summary["output_sha256"][log_path.name] = _sha256(log_path)
        for event in events:
            target = out / f"cycle_{event['cycle_index']}_{event['signal_date']}_{event['group']}.json"
            _json_write(target, event)
            summary["output_sha256"][target.name] = _sha256(target)
        _json_write(out / "summary.json", summary)

    return summary, group_records
