"""Offline acceptance tests for the single-date A-D integration."""

from __future__ import annotations

import json

import pytest

from llm_decision.dual_state import validate_state_context
from stage3.integration import run_single_date


@pytest.fixture(scope="module")
def completed(tmp_path_factory):
    out = tmp_path_factory.mktemp("stage3-integration")
    summary, groups = run_single_date(output_dir=out)
    return out, summary, groups


def test_all_four_groups_complete_without_api(completed):
    _, summary, groups = completed
    assert set(groups) == set("ABCD")
    assert summary["all_groups_completed"] is True
    assert summary["all_decisions_applied"] is True
    assert summary["api_called"] is False
    assert summary["paid_api_cost"] == 0
    assert all(record["api_called"] is False for record in groups.values())


def test_state_context_is_shared_valid_and_lookahead_free(completed):
    _, summary, groups = completed
    hashes = {record["state_context_hash"] for record in groups.values()}
    assert hashes == {summary["state_context_hash"]}
    for record in groups.values():
        assert validate_state_context(record["state_context"], record["signal_date"]) == []
        assert record["no_lookahead"] is True


def test_exact_feedback_isolation(completed):
    _, _, groups = completed
    expected = {
        "A": set(),
        "B": {"portfolio_return"},
        "C": {
            "portfolio_return", "portfolio_volatility", "current_drawdown",
            "max_drawdown", "cvar_95", "trigger_flags",
        },
        "D": {
            "portfolio_return", "portfolio_volatility", "current_drawdown",
            "max_drawdown", "cvar_95", "trigger_flags", "risk_contribution",
            "budget_deviation", "drawdown_attribution",
            "risk_change_attribution", "concentration_state",
        },
    }
    for group, record in groups.items():
        assert set(record["model_input"].get("feedback", {})) == expected[group]
        assert "experiment_group" not in record["model_input"]


def test_budget_solver_and_next_day_execution(completed):
    _, _, groups = completed
    for record in groups.values():
        assert record["trade_date"] > record["signal_date"]
        assert record["solver"]["converged"] is True
        assert math_is_one(record["smoothed_risk_budget"])
        assert math_is_one(record["target_weights"])
        assert record["trade"]["cost_amount"] >= 0
        assert record["trade"]["turnover"] >= 0
        assert record["ending_nav"] > 0


def math_is_one(values):
    return abs(sum(values.values()) - 1.0) <= 1e-8


def test_outputs_are_parseable_and_hashed(completed):
    out, summary, _ = completed
    saved_summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))
    assert saved_summary["output_sha256"] == summary["output_sha256"]
    for group in "ABCD":
        payload = json.loads((out / f"group_{group}.json").read_text(encoding="utf-8"))
        assert payload["group"] == group
        assert payload["mode"] == "offline_mock"
