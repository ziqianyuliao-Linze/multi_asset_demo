"""Offline decision provider with the same signature as generate_decision.

This module never imports or calls the DeepSeek client. The different budgets
are deterministic fixtures used only to prove that all four experiment paths
reach the risk solver and backtest ledger.
"""

from __future__ import annotations


MOCK_BUDGETS = {
    "A": {"510300": 0.40, "511010": 0.35, "518880": 0.25},
    "B": {"510300": 0.35, "511010": 0.40, "518880": 0.25},
    "C": {"510300": 0.30, "511010": 0.50, "518880": 0.20},
    "D": {"510300": 0.25, "511010": 0.55, "518880": 0.20},
}


def mock_generate_decision(market_data, group, feedback=None, state_context=None):
    """Return a valid eight-field decision without any network access."""

    if group not in MOCK_BUDGETS:
        raise ValueError("group must be A/B/C/D")
    decision = {
        "decision_status": "ok",
        "as_of_date": market_data["as_of_date"],
        "market_state": "uncertain",
        "confidence": 0.5,
        "decision_summary": "Offline deterministic fixture for integration testing.",
        "key_evidence": ["Validated strategic and tactical state_context"],
        "failure_assumption": "Mock output is not an investment recommendation.",
        "risk_budget": dict(MOCK_BUDGETS[group]),
    }
    metadata = {
        "model": "offline_mock",
        "attempt": 1,
        "finish_reason": "mock",
        "api_called": False,
        "prompt_tokens": 0,
        "completion_tokens": 0,
        "total_tokens": 0,
    }
    return decision, metadata
