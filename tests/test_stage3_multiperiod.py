"""Offline tests for continuous stage-three A-D execution."""

from __future__ import annotations

import json

import pytest

from stage3.integration import run_single_date
from stage3.mock_decision import mock_generate_decision
from stage3.multiperiod import DEFAULT_THREE_CYCLES, run_multiperiod


@pytest.fixture(scope="module")
def three_cycles(tmp_path_factory):
    out = tmp_path_factory.mktemp("stage3-multiperiod")
    summary, groups = run_multiperiod(DEFAULT_THREE_CYCLES, output_dir=out)
    return out, summary, groups


def test_default_mode_is_offline_and_completes_twelve_decisions(three_cycles):
    _, summary, groups = three_cycles
    assert summary["mode"] == "offline"
    assert summary["api_called"] is False
    assert summary["paid_api_cost"] == 0
    assert summary["cycles"] == 3
    assert summary["decisions"] == 12
    assert summary["fallback_events"] == 0
    assert all(len(records) == 3 for records in groups.values())
    assert all(not event["api_called"] for records in groups.values() for event in records)


def test_group_state_is_carried_into_next_cycle(three_cycles):
    _, summary, groups = three_cycles
    assert summary["carry_forward_ok"] is True
    for group, records in groups.items():
        for index in range(1, len(records)):
            assert records[index]["previous_cycle_run_id"] == records[index - 1]["run_id"]
            assert (
                records[index]["state_before"]["effective_budget"]
                == records[index - 1]["state_after"]["effective_budget"]
            )
        if group != "A":
            assert records[1]["feedback_audit"]["cost_days"] >= 1


def test_every_cycle_keeps_feedback_isolated_and_lookahead_free(three_cycles):
    _, summary, groups = three_cycles
    assert summary["feedback_isolation_ok"] is True
    assert summary["all_no_lookahead"] is True
    allowed = {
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
    for group, records in groups.items():
        for event in records:
            assert event["no_lookahead"] is True
            assert set(event["model_input"].get("feedback", {})) == allowed[group]
            assert "experiment_group" not in event["model_input"]
            assert event["trade_date"] > event["signal_date"]


def test_output_log_and_cycle_files_are_complete(three_cycles):
    out, summary, _ = three_cycles
    lines = (out / "run_log.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 12
    assert all(json.loads(line)["mode"] == "offline" for line in lines)
    assert len(summary["output_sha256"]) == 13
    assert (out / "summary.json").exists()


def test_provider_failure_falls_back_and_preserves_budget(tmp_path):
    failed_date = DEFAULT_THREE_CYCLES[1]

    def provider(market_data, group, feedback=None, state_context=None):
        if market_data["as_of_date"] == failed_date:
            raise RuntimeError("synthetic provider outage")
        return mock_generate_decision(market_data, group, feedback, state_context)

    summary, groups = run_multiperiod(
        DEFAULT_THREE_CYCLES[:2],
        output_dir=tmp_path,
        decision_provider=provider,
    )
    assert summary["fallback_events"] == 4
    for records in groups.values():
        failed = records[1]
        assert failed["fallback_used"] is True
        assert failed["fallback_action"] == "hold_previous"
        assert "synthetic provider outage" in failed["fallback_reason"]
        assert failed["ledger_period_status"] == "hold_previous"
        assert failed["trade"]["cost_amount"] == 0
        assert (
            failed["state_after"]["effective_budget"]
            == failed["state_before"]["effective_budget"]
        )


def test_live_mode_is_double_gated_without_calling_api():
    with pytest.raises(ValueError, match="allow_live_api"):
        run_single_date(mode="live")
    with pytest.raises(ValueError, match="allow_live_api"):
        run_multiperiod(DEFAULT_THREE_CYCLES[:1], mode="live")
