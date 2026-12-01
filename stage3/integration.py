"""Single-date A-D offline integration for stage three.

The pipeline joins the frozen modules without changing their public contracts:

market data -> strategic/tactical state -> group feedback -> decision provider
-> risk-budget solver -> next-trading-day ledger -> auditable JSON outputs.

The default decision provider is an offline mock. A live provider must be
passed explicitly by a caller; this module never calls a paid API on its own.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from backtest_engine.from_interface import load_returns
from backtest_engine.ledger import COST_RATE, run_backtest
from baseline_strategies.state_indicators import compute_evidence
from data_processing.data_interface import get_market_data_input, next_trading_day
from data_processing.feature_builder import ASSETS, read_matrix
from llm_decision.dual_state import (
    context_hash,
    summarize_state_context,
    validate_state_context,
)
from llm_decision.validator import build_model_input, validate_decision_output
from macro_strategic.macro_interface import get_strategic_context
from risk_metrics.risk_feedback import build_feedback, closing_weights, covariance_at
from risk_metrics.risk_integration import decision_to_weights

from .mock_decision import mock_generate_decision


GROUPS = "ABCD"
OFFLINE_MODE = "offline"
LIVE_MODE = "live"
DEFAULT_SIGNAL_DATE = "2026-10-30"
DEFAULT_PREVIOUS_WEIGHTS = {
    "A": {"510300": 1 / 3, "511010": 1 / 3, "518880": 1 / 3},
    "B": {"510300": 0.40, "511010": 0.35, "518880": 0.25},
    "C": {"510300": 0.30, "511010": 0.50, "518880": 0.20},
    "D": {"510300": 0.25, "511010": 0.45, "518880": 0.30},
}


def select_decision_provider(mode, decision_provider=None, allow_live_api=False):
    """Select a provider without importing the live client in offline mode.

    Live mode is intentionally double-gated: callers must select ``live`` and
    explicitly set ``allow_live_api=True``.  Merely importing or running the
    stage-three entry points can therefore never create a paid request.
    """

    if mode not in {OFFLINE_MODE, LIVE_MODE}:
        raise ValueError("mode must be offline or live")
    if mode == OFFLINE_MODE:
        return decision_provider or mock_generate_decision
    if not allow_live_api:
        raise ValueError("live mode requires allow_live_api=True")
    if decision_provider is not None:
        return decision_provider
    from llm_decision.decision import generate_decision

    return generate_decision


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _json_hash(value) -> str:
    encoded = json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _json_write(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
        encoding="utf-8",
    )


def _slice_inputs(dates, returns, last_date):
    end = dates.index(last_date) + 1
    return dates[:end], {code: values[:end] for code, values in returns.items()}


def _history_from_ledger(ledger):
    history = []
    for row in ledger.to_holdings_rows():
        history.append({
            "date": row["as_of_date"],
            "weights": [row["w_" + code] for code in ASSETS],
            "budget": [row["budget_" + code] for code in ASSETS],
            "cost": row["cost_rate"],
        })
    return history


def _feedback_keys(group):
    common = {"portfolio_return"}
    risk = {
        "portfolio_volatility", "current_drawdown", "max_drawdown",
        "cvar_95", "trigger_flags",
    }
    attribution = {
        "risk_contribution", "budget_deviation", "drawdown_attribution",
        "risk_change_attribution", "concentration_state",
    }
    if group == "A":
        return set()
    if group == "B":
        return common
    if group == "C":
        return common | risk
    return common | risk | attribution


def _trade_details(row, target_weights):
    grown = {
        code: row["actual_weights"][code]
        * row["beginning_nav"]
        * (1.0 + row["asset_returns"][code])
        for code in ASSETS
    }
    amounts = {
        code: target_weights[code] * row["ending_nav"] - grown[code]
        for code in ASSETS
    }
    return {
        "amounts": amounts,
        "cost_amount": row["cost_amount"],
        "cost_rate": row["cost_rate"],
        "turnover": row["turnover"],
    }


def run_single_date(
    signal_date: str = DEFAULT_SIGNAL_DATE,
    output_dir: str | Path | None = None,
    matrix_path: str | Path | None = None,
    decision_provider=None,
    mode: str = OFFLINE_MODE,
    allow_live_api: bool = False,
):
    """Run and optionally persist one complete offline A-D experiment.

    Returns ``(summary, group_records)``. ``decision_provider`` must use the
    existing ``generate_decision(market_data, group, feedback, state_context)``
    call shape and return ``(decision, metadata)``.
    """

    provider = select_decision_provider(mode, decision_provider, allow_live_api)
    root = Path(__file__).resolve().parents[1]
    matrix = Path(matrix_path) if matrix_path else root / "data" / "unified_returns.xlsx"
    matrix = matrix.resolve()
    market_data = get_market_data_input(signal_date, matrix)
    strategic = get_strategic_context(signal_date)["strategic"]
    tactical = compute_evidence(signal_date, matrix)
    state_context = {
        "as_of_date": signal_date,
        "strategic": strategic,
        "tactical": tactical,
    }
    state_problems = validate_state_context(state_context, signal_date)
    if state_problems:
        raise ValueError("invalid state_context: " + "; ".join(state_problems))

    records = read_matrix(matrix)
    dates, returns = load_returns(matrix)
    if signal_date not in dates:
        raise ValueError("signal_date is not in the common trading calendar")
    trade_date = next_trading_day(signal_date, matrix)
    if trade_date is None:
        raise ValueError("signal_date has no next trading day in the matrix")
    signal_index = dates.index(signal_date)
    if signal_index < 500:
        raise ValueError("signal_date needs at least 500 prior observations")
    base_date = dates[signal_index - 250]
    signal_dates, signal_returns = _slice_inputs(dates, returns, signal_date)
    trade_dates, trade_returns = _slice_inputs(dates, returns, trade_date)
    daily_returns = dict(records)[signal_date]
    covariance, shrinkage = covariance_at(records, signal_date)

    group_records = {}
    for group in GROUPS:
        previous_weights = dict(DEFAULT_PREVIOUS_WEIGHTS[group])
        pre_ledger = run_backtest(
            signal_returns,
            {},
            signal_dates,
            group=group,
            warm_start=previous_weights,
        )
        history = _history_from_ledger(pre_ledger)
        raw_feedback, feedback_audit = build_feedback(
            records,
            history,
            signal_date,
            group,
            base_date if group == "D" else None,
        )
        feedback = None if group == "A" else raw_feedback
        model_input = build_model_input(
            market_data=market_data,
            group=group,
            feedback=feedback,
            state_context=state_context,
        )
        actual_feedback_keys = set(model_input.get("feedback", {}))
        if actual_feedback_keys != _feedback_keys(group):
            raise ValueError(f"{group} feedback isolation failed")

        decision, metadata = provider(
            market_data,
            group,
            feedback=feedback,
            state_context=state_context,
        )
        if not validate_decision_output(decision, signal_date):
            raise ValueError(f"{group} decision provider returned invalid output")
        if mode == OFFLINE_MODE and metadata.get("api_called") is not False:
            raise ValueError("offline integration requires api_called=False")

        current_weights = closing_weights(history[-1], daily_returns)
        proposal = decision_to_weights(
            decision,
            history[-1]["budget"],
            current_weights,
            covariance,
            signal_date,
        )
        if proposal["status"] != "proposal":
            raise ValueError(f"{group} risk-budget solver did not converge")
        target_weights = proposal["weights"]
        execution = run_backtest(
            trade_returns,
            {
                trade_date: {
                    "weights": target_weights,
                    "budget": proposal["risk_budget"],
                    "signal_date": signal_date,
                }
            },
            trade_dates,
            group=group,
            warm_start=previous_weights,
            signals=[signal_date],
        )
        trade_row = next(row for row in execution.rows if row["date"] == trade_date)
        if trade_row["fallback_status"] != "applied":
            raise ValueError(f"{group} decision was not applied on the next trading day")

        record = {
            "run_id": f"stage3-{signal_date.replace('-', '')}-{group}-offline",
            "mode": "offline_mock" if mode == OFFLINE_MODE else "live",
            "api_called": mode == LIVE_MODE,
            "group": group,
            "signal_date": signal_date,
            "trade_date": trade_date,
            "matrix_sha256": _sha256(matrix),
            "state_context": state_context,
            "state_context_digest": summarize_state_context(state_context),
            "state_context_hash": context_hash(state_context),
            "model_input": model_input,
            "model_input_hash": _json_hash(model_input),
            "feedback": {} if feedback is None else feedback,
            "feedback_audit": feedback_audit,
            "decision": decision,
            "decision_metadata": metadata,
            "previous_effective_budget": dict(zip(ASSETS, history[-1]["budget"])),
            "closing_weights_on_signal_date": dict(zip(ASSETS, current_weights)),
            "smoothed_risk_budget": proposal["risk_budget"],
            "target_weights": target_weights,
            "solver": proposal["solver"],
            "fallback_used": False,
            "fallback_action": None,
            "fallback_reason": None,
            "trade": _trade_details(trade_row, target_weights),
            "holdings_after_trade": target_weights,
            "portfolio_return_on_trade_date": trade_row["net_return"],
            "ending_nav": trade_row["ending_nav"],
            "feedback_used_next_round": "pending_next_signal_date",
            "no_lookahead": all(
                item["available_date"] <= signal_date
                for layer in (strategic, tactical)
                for item in layer["evidence"]
            ),
        }
        group_records[group] = record

    summary = {
        "mode": "offline_mock" if mode == OFFLINE_MODE else "live",
        "api_called": mode == LIVE_MODE,
        "paid_api_cost": 0 if mode == OFFLINE_MODE else None,
        "signal_date": signal_date,
        "trade_date": trade_date,
        "risk_change_base_date": base_date,
        "matrix_path": (
            matrix.relative_to(root).as_posix()
            if matrix.is_relative_to(root)
            else str(matrix)
        ),
        "matrix_sha256": _sha256(matrix),
        "matrix_rows": len(records),
        "cost_rate_one_way": COST_RATE,
        "groups": list(GROUPS),
        "state_context_hash": context_hash(state_context),
        "covariance_shrinkage": shrinkage,
        "all_groups_completed": set(group_records) == set(GROUPS),
        "all_decisions_applied": all(
            not record["fallback_used"] for record in group_records.values()
        ),
        "output_sha256": {},
    }

    if output_dir is not None:
        out = Path(output_dir).resolve()
        out.mkdir(parents=True, exist_ok=True)
        for group, record in group_records.items():
            target = out / f"group_{group}.json"
            _json_write(target, record)
            summary["output_sha256"][target.name] = _sha256(target)
        _json_write(out / "summary.json", summary)

    return summary, group_records
