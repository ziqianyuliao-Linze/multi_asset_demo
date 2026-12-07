"""Continuous multi-period A-D experiment runner.

Each experiment group owns an independent ledger plan.  At every signal date
the runner reconstructs that group's actual holdings, effective risk budget,
NAV and historical feedback from the frozen ledger, then carries the accepted
decision (or fallback) into the next trading day and subsequent signal period.

The runner is shared by the stage-three integration examples and the stage-four
formal batch entry.  Stage four passes unified initial conditions, an explicit
signal range, a checkpoint callback and optionally restored records; the core
decision/ledger loop is otherwise unchanged.
"""

from __future__ import annotations

import json
import math
from pathlib import Path

from backtest_engine.from_interface import load_returns
from backtest_engine.from_interface import (
    month_end_signal_dates as month_end_signal_dates_from_dates,
)
from backtest_engine.ledger import COST_RATE, INITIAL_CAPITAL, run_backtest
from baseline_strategies.state_indicators import compute_evidence
from data_processing.data_interface import get_market_data_input
from data_processing.feature_builder import ASSETS, read_matrix
from interfaces.data_schema import validate_risk_budget, validate_weights
from llm_decision.dual_state import (
    context_hash,
    mask_state_context,
    summarize_state_context,
    validate_state_context,
)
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
DEFAULT_MIN_SIGNAL_HISTORY = 500


def _validate_signal_dates(signal_dates, dates, min_history=DEFAULT_MIN_SIGNAL_HISTORY):
    """Validate ordered month-end signals and their required history."""

    dates = list(dates)
    selected = list(signal_dates)
    if len(selected) < 1 or selected != sorted(set(selected)):
        raise ValueError("signal_dates must be non-empty, unique and ascending")
    valid = set(month_end_signal_dates_from_dates(dates))
    invalid = [day for day in selected if day not in valid]
    if invalid:
        raise ValueError(f"not a completed month-end signal date: {invalid}")
    index = {day: i for i, day in enumerate(dates)}
    missing = [day for day in selected if day not in index]
    if missing:
        raise ValueError(f"signal date not in the common trading calendar: {missing}")
    too_short = [day for day in selected if index[day] < min_history]
    if too_short:
        earliest = next(
            (day for day in sorted(valid) if index[day] >= min_history), None
        )
        raise ValueError(
            f"signal dates need at least {min_history} prior observations: {too_short}; "
            f"earliest supported month-end signal is {earliest}"
        )
    no_next = [day for day in selected if index[day] + 1 >= len(dates)]
    if no_next:
        raise ValueError(f"signal date has no next trading day: {no_next}")
    return selected


def _signals_in_range(dates, start_date=None, end_date=None,
                      min_history=DEFAULT_MIN_SIGNAL_HISTORY):
    """Auto-generate month-end signals inside ``[start_date, end_date]``."""

    dates = list(dates)
    all_signals = month_end_signal_dates_from_dates(dates)
    index = {day: i for i, day in enumerate(dates)}
    selected = [
        day for day in all_signals
        if (start_date is None or day >= start_date)
        and (end_date is None or day <= end_date)
    ]
    if start_date is None:
        selected = [day for day in selected if index[day] >= min_history]
    if end_date is not None:
        selected = [
            day for day in selected
            if index[day] + 1 < len(dates) and dates[index[day] + 1] <= end_date
        ]
    if not selected:
        raise ValueError(
            "backtest range contains no completed month-end signal: "
            f"start={start_date!r} end={end_date!r} "
            f"data={dates[0]}..{dates[-1]}"
        )
    return _validate_signal_dates(selected, dates, min_history)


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


def _resolve_initial_weights(initial_weights, groups=GROUPS):
    """Return per-group initial capital weights.

    ``None`` keeps the legacy stage-three fixtures (one distinct warm start per
    group).  A mapping is applied identically to every selected group, which is
    what the stage-four formal batch requires.
    """

    if initial_weights is None:
        return {group: dict(DEFAULT_PREVIOUS_WEIGHTS[group]) for group in groups}, False
    if not validate_weights(initial_weights):
        raise ValueError("initial_weights must be a valid 0..1 weight vector summing to 1")
    shared = {code: float(initial_weights[code]) for code in ASSETS}
    return {group: dict(shared) for group in groups}, True


def _resolve_initial_budget(initial_budget, initial_weights, groups=GROUPS):
    if initial_budget is None:
        return {group: dict(initial_weights[group]) for group in groups}
    if not validate_risk_budget(initial_budget):
        raise ValueError("initial_risk_budget must be a valid positive budget summing to 1")
    shared = {code: float(initial_budget[code]) for code in ASSETS}
    return {group: dict(shared) for group in groups}


def _restore_progress(restored_records, signal_dates, dates, groups=GROUPS):
    """Rebuild plans / processed signals / run ids from checkpoint records."""

    if not restored_records:
        return {}
    signal_index = {day: i for i, day in enumerate(signal_dates)}
    date_index = {day: i for i, day in enumerate(dates)}
    restored = {}
    for record in restored_records:
        try:
            cycle_index = int(record["cycle_index"])
            group = record["group"]
            signal_date = record["signal_date"]
            trade_date = record["trade_date"]
        except (KeyError, TypeError, ValueError) as error:
            raise ValueError(f"invalid restored record: {error}") from error
        if group not in groups:
            raise ValueError(f"restored record has unknown group: {group!r}")
        if signal_date not in signal_index:
            raise ValueError(f"restored signal date not in this run: {signal_date}")
        if cycle_index != signal_index[signal_date] + 1:
            raise ValueError(
                f"restored cycle_index {cycle_index} does not match signal {signal_date}"
            )
        expected_trade = dates[date_index[signal_date] + 1]
        if trade_date != expected_trade:
            raise ValueError(
                f"restored trade date {trade_date} does not match {expected_trade}"
            )
        key = (cycle_index, group)
        if key in restored:
            raise ValueError(f"duplicated restored record: cycle {cycle_index} group {group}")
        restored[key] = record

    # Each group's checkpoints must be a prefix of the signal sequence.
    for group in groups:
        indices = sorted(index for (index, item_group) in restored if item_group == group)
        if indices != list(range(1, len(indices) + 1)):
            raise ValueError(f"group {group} checkpoint sequence is not a contiguous prefix")
    return restored


def run_multiperiod(
    signal_dates=None,
    output_dir: str | Path | None = None,
    matrix_path: str | Path | None = None,
    decision_provider=None,
    mode: str = OFFLINE_MODE,
    allow_live_api: bool = False,
    *,
    start_date: str | None = None,
    end_date: str | None = None,
    initial_weights=None,
    initial_budget=None,
    initial_nav: float | None = None,
    weight_bounds=None,
    solver_max_iter: int = 200,
    min_signal_history: int = DEFAULT_MIN_SIGNAL_HISTORY,
    restored_records=None,
    on_record=None,
    run_prefix: str = "stage3",
    groups=None,
    state_layers_by_group=None,
    feedback_profile_by_group=None,
    fallback_on_error: bool = False,
):
    """Run independent A-D ledgers across ordered monthly signal dates.

    ``signal_dates`` may be omitted when ``start_date`` / ``end_date`` are
    given; month-end signal dates are then generated automatically.  Signals are
    month-end dates inside the requested range, and the first execution is the
    next common trading day.

    ``restored_records`` skips decisions already persisted by a checkpoint and
    rebuilds the corresponding ledger plans, so a resumed run never calls the
    decision provider again for completed (cycle, group) pairs.

    The three optional ablation arguments default to ``None``, which keeps the
    formal A-D behaviour byte-identical:

    * ``groups`` selects the arms to run (default ``GROUPS`` = "ABCD");
    * ``state_layers_by_group`` masks omitted state layers per arm, replacing
      them with ``{"status": "missing", "evidence": []}``;
    * ``feedback_profile_by_group`` decouples the feedback tier from the arm
      label, so ablation arms can all receive the full D-tier feedback.

    ``fallback_on_error`` is an explicit opt-in for live-mode containment: when
    true, a provider/solver failure is recorded as a fallback instead of
    aborting the run.  It defaults to false so formal live runs keep failing
    loudly.
    """

    selected_groups = tuple(GROUPS if groups is None else groups)
    if not selected_groups or len(set(selected_groups)) != len(selected_groups):
        raise ValueError("groups must be a non-empty list of unique arm labels")
    unknown_groups = [group for group in selected_groups if group not in GROUPS]
    if unknown_groups:
        raise ValueError(f"groups contains unknown arm labels: {unknown_groups}")
    for mapping, label in (
        (state_layers_by_group, "state_layers_by_group"),
        (feedback_profile_by_group, "feedback_profile_by_group"),
    ):
        if mapping is None:
            continue
        stray = [group for group in mapping if group not in selected_groups]
        if stray:
            raise ValueError(f"{label} contains groups outside this run: {stray}")
    if state_layers_by_group is not None:
        for group, layers in state_layers_by_group.items():
            invalid = [layer for layer in layers if layer not in ("strategic", "tactical")]
            if invalid:
                raise ValueError(f"{group} has unknown state layers: {invalid}")
    if feedback_profile_by_group is not None:
        for group, profile in feedback_profile_by_group.items():
            if profile not in GROUPS:
                raise ValueError(f"{group} has an unknown feedback profile: {profile!r}")

    provider = select_decision_provider(mode, decision_provider, allow_live_api)
    root = Path(__file__).resolve().parents[1]
    matrix = Path(matrix_path) if matrix_path else root / "data" / "unified_returns.xlsx"
    matrix = matrix.resolve()
    records = read_matrix(matrix)
    dates, returns = load_returns(matrix)
    records_by_date = dict(records)
    date_index = {day: index for index, day in enumerate(dates)}

    if signal_dates is None:
        if start_date is None and end_date is None:
            raise ValueError("signal_dates or start_date/end_date must be provided")
        signal_dates = _signals_in_range(
            dates, start_date=start_date, end_date=end_date,
            min_history=min_signal_history,
        )
    else:
        signal_dates = _validate_signal_dates(signal_dates, dates, min_signal_history)

    resolved_weights, unified_initial = _resolve_initial_weights(
        initial_weights, selected_groups
    )
    resolved_budgets = _resolve_initial_budget(
        initial_budget, resolved_weights, selected_groups
    )
    nav = INITIAL_CAPITAL if initial_nav is None else float(initial_nav)
    if not math.isfinite(nav) or nav <= 0:
        raise ValueError(f"initial_nav must be a positive finite number, got {initial_nav!r}")

    restored = _restore_progress(
        restored_records, signal_dates, dates, selected_groups
    )

    plans = {group: {} for group in selected_groups}
    processed_signals = {group: [] for group in selected_groups}
    prior_run_id = {group: None for group in selected_groups}
    group_records = {group: [] for group in selected_groups}

    def plans_from(record):
        if record["ledger_period_status"] != "applied":
            return None
        budget = record.get("smoothed_risk_budget")
        if budget is None:
            raise ValueError(
                f"restored applied record {record['run_id']} has no effective budget"
            )
        return {
            "weights": dict(record["target_weights"]),
            "budget": dict(budget),
            "signal_date": record["signal_date"],
        }

    for group in selected_groups:
        items = sorted(
            (record for (_, item_group), record in restored.items() if item_group == group),
            key=lambda item: item["cycle_index"],
        )
        for record in items:
            processed_signals[group].append(record["signal_date"])
            plan_item = plans_from(record)
            if plan_item is not None:
                plans[group][record["trade_date"]] = plan_item
            group_records[group].append(record)
            prior_run_id[group] = record["run_id"]

    # Unified initial conditions must produce exactly the same warm-up history
    # for every group.  The first pre-signal ledger is reused in cycle one.
    first_signal = signal_dates[0]
    first_slice, first_returns = _slice_inputs(dates, returns, first_signal)
    warmup_pre = {}
    warmup_digests = {}
    for group in selected_groups:
        pre_ledger = run_backtest(
            first_returns,
            {},
            first_slice,
            group=group,
            initial=nav,
            bounds=weight_bounds,
            warm_start=resolved_weights[group],
            initial_budget=resolved_budgets[group],
            signals=[],
        )
        history = _history_from_ledger(pre_ledger)
        warmup_pre[group] = (pre_ledger, history)
        warmup_digests[group] = _json_hash(history)
    all_warmups_equal = len(set(warmup_digests.values())) == 1
    if unified_initial and not all_warmups_equal:
        raise ValueError(
            "unified initial conditions produced different warm-up histories across groups"
        )
    warmup_history_sha256 = (
        next(iter(warmup_digests.values())) if all_warmups_equal else None
    )

    for cycle_index, signal_date in enumerate(signal_dates, 1):
        # Skip the expensive market-data/state work for fully restored cycles.
        if all((cycle_index, group) in restored for group in selected_groups):
            continue
        signal_index = date_index[signal_date]
        trade_date = dates[signal_index + 1]
        base_date = dates[signal_index - 250]
        market_data = get_market_data_input(signal_date, matrix)
        state_context = _state_context(signal_date, matrix)
        signal_dates_slice, signal_returns = _slice_inputs(dates, returns, signal_date)
        trade_dates_slice, trade_returns = _slice_inputs(dates, returns, trade_date)
        daily_returns = records_by_date[signal_date]
        covariance, shrinkage = covariance_at(records, signal_date)

        for group in selected_groups:
            if (cycle_index, group) in restored:
                continue
            warm_start = dict(resolved_weights[group])
            if cycle_index == 1:
                before_ledger, history = warmup_pre[group]
            else:
                before_ledger = run_backtest(
                    signal_returns,
                    plans[group],
                    signal_dates_slice,
                    group=group,
                    initial=nav,
                    bounds=weight_bounds,
                    warm_start=warm_start,
                    initial_budget=resolved_budgets[group],
                    signals=processed_signals[group],
                )
                history = _history_from_ledger(before_ledger)
            before_row = before_ledger.rows[-1]
            current_weights_list = closing_weights(history[-1], daily_returns)
            current_weights = dict(zip(ASSETS, current_weights_list))
            previous_budget = dict(zip(ASSETS, history[-1]["budget"]))

            layers = ("strategic", "tactical")
            if state_layers_by_group is not None and group in state_layers_by_group:
                layers = tuple(state_layers_by_group[group])
                group_context = mask_state_context(state_context, layers)
            else:
                group_context = state_context

            profile = group
            if feedback_profile_by_group is not None and group in feedback_profile_by_group:
                profile = feedback_profile_by_group[group]

            feedback_raw, feedback_audit = build_feedback(
                records,
                history,
                signal_date,
                profile,
                base_date if profile == "D" else None,
            )
            feedback = None if profile == "A" else feedback_raw
            try:
                model_input = build_model_input(
                    market_data,
                    profile,
                    feedback=feedback,
                    state_context=group_context,
                )
            except ValueError as error:
                raise ValueError(
                    f"{group} {signal_date} feedback/input error: {error}"
                ) from error
            if set(model_input.get("feedback", {})) != _feedback_keys(profile):
                raise ValueError(f"{group} feedback isolation failed at {signal_date}")

            decision = None
            metadata = {}
            failure_reason = None
            proposal = None
            try:
                decision, metadata = provider(
                    market_data,
                    profile,
                    feedback=feedback,
                    state_context=group_context,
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
                    max_iter=solver_max_iter,
                )
                if proposal["status"] != "proposal":
                    raise ValueError("risk-budget solver did not converge")
            except Exception as error:
                if mode == LIVE_MODE and not fallback_on_error:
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
                initial=nav,
                bounds=weight_bounds,
                warm_start=warm_start,
                initial_budget=resolved_budgets[group],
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
            run_id = f"{run_prefix}-{signal_date.replace('-', '')}-{group}-{mode}"
            record = {
                "run_id": run_id,
                "previous_cycle_run_id": prior_run_id[group],
                "cycle_index": cycle_index,
                "mode": mode,
                "api_called": mode == LIVE_MODE,
                "provider": metadata.get("provider") or metadata.get("model") or mode,
                "group": group,
                "signal_date": signal_date,
                "trade_date": trade_date,
                "state_context": group_context,
                "state_context_digest": summarize_state_context(group_context),
                "state_context_hash": context_hash(group_context),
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
                        for layer in (
                            group_context["strategic"],
                            group_context["tactical"],
                        )
                        for item in layer["evidence"]
                    )
                ),
                "covariance_shrinkage": shrinkage,
            }
            if feedback_profile_by_group is not None:
                record["feedback_profile"] = profile
            if state_layers_by_group is not None:
                record["state_layers"] = list(layers)
            group_records[group].append(record)
            prior_run_id[group] = run_id
            if on_record is not None:
                on_record(record)

    events = [record for group in selected_groups for record in group_records[group]]
    events.sort(
        key=lambda item: (item["cycle_index"], selected_groups.index(item["group"]))
    )

    carry_forward_ok = all(
        records_for_group[index]["state_before"]["effective_budget"]
        == records_for_group[index - 1]["state_after"]["effective_budget"]
        for records_for_group in group_records.values()
        for index in range(1, len(records_for_group))
    )
    token_totals = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
    api_call_count = 0
    models = set()
    for event in events:
        if event.get("api_called"):
            api_call_count += 1
        metadata = event.get("decision_metadata") or {}
        for key in token_totals:
            value = metadata.get(key)
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                token_totals[key] += value
        if metadata.get("model"):
            models.add(str(metadata["model"]))
    summary = {
        "mode": mode,
        "api_called": mode == LIVE_MODE,
        "paid_api_cost": 0 if mode == OFFLINE_MODE else None,
        "api_call_count": api_call_count,
        "token_totals": token_totals,
        "models": sorted(models),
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
        "groups": list(selected_groups),
        "decisions": len(events),
        "restored_decisions": len(restored),
        "new_decisions": len(events) - len(restored),
        "fallback_events": sum(event["fallback_used"] for event in events),
        "all_no_lookahead": all(event["no_lookahead"] for event in events),
        "carry_forward_ok": carry_forward_ok,
        "feedback_isolation_ok": all(
            set(event["model_input"].get("feedback", {}))
            == _feedback_keys(event.get("feedback_profile", event["group"]))
            for event in events
        ),
        "initial_conditions": {
            "initial_nav": nav,
            "initial_weights": dict(resolved_weights[selected_groups[0]]),
            "initial_risk_budget": dict(resolved_budgets[selected_groups[0]]),
            "unified_across_groups": unified_initial,
            "weight_bounds": None if weight_bounds is None else list(weight_bounds),
            "solver_max_iter": solver_max_iter,
            "min_signal_history": min_signal_history,
        },
        "initial_conditions_identical": all_warmups_equal,
        "warmup_history_sha256": warmup_history_sha256,
        "requested_start_date": start_date,
        "requested_end_date": end_date,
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
