"""Offline tests for the stage-four formal batch backtest."""

from __future__ import annotations

import csv
import json
from collections import Counter

import pytest

from backtest_engine.ledger import RECORD_FIELDS
from interfaces.data_schema import ASSET_CODES
from risk_metrics.risk_feedback import read_holdings
from stage3.mock_decision import mock_generate_decision
from stage4.batch import run_batch
from stage4.config import load_config, resolve_signal_dates
from stage4.run_batch import main as cli_main

RANGE = {"start_date": "2026-06-01", "end_date": "2026-09-30"}
GROUP_KEYS = {
    "A": set(),
    "B": {"portfolio_return"},
    "C": {
        "portfolio_return", "portfolio_volatility", "current_drawdown",
        "max_drawdown", "cvar_95", "trigger_flags",
    },
    "D": {
        "portfolio_return", "portfolio_volatility", "current_drawdown",
        "max_drawdown", "cvar_95", "trigger_flags", "risk_contribution",
        "budget_deviation", "drawdown_attribution", "risk_change_attribution",
        "concentration_state",
    },
}


def _config(root, run_id, start="2026-06-01", end="2026-09-30", extra=None):
    overrides = {
        "backtest": {"start_date": start, "end_date": end},
        "output": {"root": str(root), "run_id": run_id},
    }
    if extra:
        for section, values in extra.items():
            overrides.setdefault(section, {}).update(values)
    return load_config(None, overrides)


@pytest.fixture(scope="module")
def main_run(tmp_path_factory):
    root = tmp_path_factory.mktemp("stage4-main")
    summary, ledgers = run_batch(_config(root, "main"))
    return root / "main", summary, ledgers


def test_offline_labels_and_unified_initial_conditions(main_run):
    _, summary, _ = main_run
    assert summary["mode"] == "offline"
    assert summary["api_called"] is False
    assert summary["paid_api_cost"] == 0
    assert summary["provider"] == "offline_mock"
    assert summary["api_call_count"] == 0
    assert summary["token_totals"]["total_tokens"] == 0
    assert summary["cycles"] == 3
    assert summary["decisions"] == 12
    assert summary["initial_conditions_identical"] is True
    assert summary["warmup_history_sha256"]
    assert summary["feedback_isolation_ok"] is True
    assert summary["carry_forward_ok"] is True
    assert summary["all_no_lookahead"] is True


def test_first_cycle_initial_state_is_identical_across_groups(main_run):
    run_dir, _, _ = main_run
    records = {}
    for path in (run_dir / "cycles").glob("cycle_001_*_*.json"):
        record = json.loads(path.read_text(encoding="utf-8"))
        records[record["group"]] = record
    assert set(records) == set("ABCD")
    baseline = records["A"]["state_before"]
    for group, record in records.items():
        assert record["state_before"] == baseline
        assert set(record["model_input"].get("feedback", {})) == GROUP_KEYS[group]
        assert "experiment_group" not in record["model_input"]
        assert record["trade_date"] > record["signal_date"]


def test_daily_records_cover_required_fields_and_metrics(main_run):
    run_dir, summary, _ = main_run
    with open(run_dir / "daily_records.csv", encoding="utf-8-sig") as stream:
        reader = csv.DictReader(stream)
        rows = list(reader)
        fields = set(reader.fieldnames or [])
    required = {
        "date", "group", "beginning_nav", "pre_trade_nav", "ending_nav", "nav",
        "gross_return", "net_return", "cost_amount", "cost_rate", "turnover",
        "signal_date", "fallback_status",
    } | {f"w_{code}" for code in ASSET_CODES} | {f"budget_{code}" for code in ASSET_CODES}
    assert required <= fields
    counts = Counter(row["group"] for row in rows)
    assert set(counts) == set("ABCD")
    assert len(set(counts.values())) == 1
    for row in rows:
        assert float(row["ending_nav"]) > 0
        assert abs(sum(float(row[f"w_{code}"]) for code in ASSET_CODES) - 1) < 1e-6
        assert abs(sum(float(row[f"budget_{code}"]) for code in ASSET_CODES) - 1) < 1e-6

    for group in "ABCD":
        metrics = json.loads((run_dir / f"metrics_{group}.json").read_text(encoding="utf-8"))
        last = [row for row in rows if row["group"] == group][-1]
        assert metrics["backtest_end"] == summary["effective_end_date"]
        assert abs(metrics["end_nav"] - float(last["nav"])) < 1e-9


def test_holdings_file_matches_member4_reader(main_run):
    run_dir, summary, _ = main_run
    groups = read_holdings(run_dir / "holdings.csv")
    assert set(groups) == set("ABCD")
    for rows in groups.values():
        assert rows[0]["date"] == "2013-07-30"
        assert rows[-1]["date"] == summary["effective_end_date"]
        assert all(abs(sum(row["weights"]) - 1) < 1e-8 for row in rows)
        assert all(abs(sum(row["budget"]) - 1) < 1e-8 for row in rows)


def test_group_files_are_aligned_with_baseline_formats(main_run):
    run_dir, _, _ = main_run
    with open(run_dir / "nav_A.csv", encoding="utf-8-sig") as stream:
        assert next(csv.reader(stream)) == [
            "date", "nav", "net_return", "gross_return", "cost_amount",
            "cost_rate", "turnover",
        ]
    with open(run_dir / "weights_A.csv", encoding="utf-8-sig") as stream:
        assert next(csv.reader(stream)) == ["date", "nav", *ASSET_CODES]
    with open(run_dir / "trades_A.csv", encoding="utf-8-sig") as stream:
        header = next(csv.reader(stream))
    assert header[:3] == ["trade_date", "signal_date", "status"]
    assert header[-4:] == ["pre_trade_nav", "cost_amount", "turnover", "cost_rate"]

    first_ledger = json.loads(
        (run_dir / "ledger_A.jsonl").read_text(encoding="utf-8").splitlines()[0]
    )
    assert list(first_ledger) == list(RECORD_FIELDS)

    metrics = json.loads((run_dir / "metrics_A.json").read_text(encoding="utf-8"))
    for key in (
        "total_return", "annual_return", "annual_vol", "sharpe", "max_drawdown",
        "calmar", "cvar_95", "monthly_win_rate", "annual_turnover", "total_cost",
        "rebalances", "window_days", "cost_rate_one_way", "initial_capital",
    ):
        assert key in metrics
    with open(run_dir / "metrics_comparison.csv", encoding="utf-8-sig") as stream:
        comparison = list(csv.DictReader(stream))
    assert [row["group"] for row in comparison] == list("ABCD")


def test_resume_skips_completed_decisions(main_run, tmp_path):
    main_dir, _, _ = main_run
    calls = {"n": 0}

    def interrupted(market_data, group, feedback=None, state_context=None):
        calls["n"] += 1
        if calls["n"] == 4:
            raise KeyboardInterrupt("synthetic interruption")
        return mock_generate_decision(market_data, group, feedback, state_context)

    config = _config(tmp_path, "resume")
    with pytest.raises(KeyboardInterrupt):
        run_batch(config, decision_provider=interrupted)
    assert calls["n"] == 4

    resume_calls = {"n": 0}

    def counting(market_data, group, feedback=None, state_context=None):
        resume_calls["n"] += 1
        return mock_generate_decision(market_data, group, feedback, state_context)

    summary, _ = run_batch(
        config,
        resume_dir=str(tmp_path / "resume"),
        decision_provider=counting,
    )
    assert resume_calls["n"] == 9
    assert summary["restored_decisions"] == 3
    assert summary["new_decisions"] == 9
    assert summary["decisions"] == 12
    assert summary["status"] == "completed"

    log_lines = (tmp_path / "resume" / "run_log.jsonl").read_text(
        encoding="utf-8"
    ).splitlines()
    assert len(log_lines) == 12
    keys = {(json.loads(line)["cycle_index"], json.loads(line)["group"]) for line in log_lines}
    assert len(keys) == 12

    expected = json.loads((main_dir / "metrics_A.json").read_text(encoding="utf-8"))
    actual = json.loads((tmp_path / "resume" / "metrics_A.json").read_text(encoding="utf-8"))
    for key in (
        "total_return", "annual_return", "annual_vol", "sharpe", "max_drawdown",
        "cvar_95", "total_cost", "total_turnover", "absolute_end_nav",
    ):
        assert actual[key] == pytest.approx(expected[key], rel=1e-12, abs=1e-9)


def test_resume_rejects_changed_initial_conditions(tmp_path):
    calls = {"n": 0}

    def interrupted(market_data, group, feedback=None, state_context=None):
        calls["n"] += 1
        if calls["n"] == 1:
            raise KeyboardInterrupt("synthetic interruption")
        return mock_generate_decision(market_data, group, feedback, state_context)

    config = _config(tmp_path, "changed")
    with pytest.raises(KeyboardInterrupt):
        run_batch(config, decision_provider=interrupted)

    changed = _config(tmp_path, "changed")
    changed["initial_conditions"]["initial_weights"] = {
        "510300": 0.4, "511010": 0.4, "518880": 0.2,
    }
    with pytest.raises(ValueError, match="cannot resume"):
        run_batch(
            changed,
            resume_dir=str(tmp_path / "changed"),
            decision_provider=interrupted,
        )


def test_cli_resume_uses_frozen_config(tmp_path):
    calls = {"n": 0}

    def interrupted(market_data, group, feedback=None, state_context=None):
        calls["n"] += 1
        if calls["n"] == 1:
            raise KeyboardInterrupt("synthetic interruption")
        return mock_generate_decision(market_data, group, feedback, state_context)

    with pytest.raises(KeyboardInterrupt):
        run_batch(_config(tmp_path, "cli_resume"), decision_provider=interrupted)

    # No --start/--end: the frozen run_config.json supplies them.
    assert cli_main(["--resume", str(tmp_path / "cli_resume")]) == 0
    summary = json.loads(
        (tmp_path / "cli_resume" / "summary.json").read_text(encoding="utf-8")
    )
    assert summary["status"] == "completed"
    assert summary["decisions"] == 12


def test_config_rejects_changed_frozen_rules():
    with pytest.raises(ValueError, match="cost_rate_one_way"):
        load_config(None, {"execution": {"cost_rate_one_way": 0.001}})
    with pytest.raises(ValueError, match="risk_window_days"):
        load_config(None, {"execution": {"risk_window_days": 200}})
    with pytest.raises(ValueError, match="initial_risk_budget"):
        load_config(None, {"initial_conditions": {"initial_risk_budget": None}})
    with pytest.raises(ValueError, match="allow_live_api"):
        load_config(None, {"mode": "live"})


def test_signal_range_validation():
    too_early = load_config(None, {"backtest": {
        "start_date": "2014-01-01", "end_date": "2014-12-31",
    }})
    with pytest.raises(ValueError, match="earliest supported"):
        resolve_signal_dates(too_early)
    no_execution = load_config(None, {"backtest": {
        "start_date": "2026-06-01", "end_date": "2026-06-15",
    }})
    with pytest.raises(ValueError, match="no completed month-end signal"):
        resolve_signal_dates(no_execution)


def test_offline_fallback_is_recorded_and_run_completes(tmp_path):
    failed_signal = "2026-07-31"

    def provider(market_data, group, feedback=None, state_context=None):
        if market_data["as_of_date"] == failed_signal:
            raise RuntimeError("synthetic provider outage")
        return mock_generate_decision(market_data, group, feedback, state_context)

    summary, _ = run_batch(
        _config(tmp_path, "fallback"), decision_provider=provider
    )
    assert summary["fallback_events"] == 4
    assert len(summary["warnings"]) == 4
    for group in "ABCD":
        record = json.loads(
            (tmp_path / "fallback" / "cycles" / f"cycle_002_{failed_signal}_{group}.json")
            .read_text(encoding="utf-8")
        )
        assert record["fallback_used"] is True
        assert record["ledger_period_status"] == "hold_previous"
        assert record["trade"]["cost_amount"] == 0
        assert record["state_after"]["effective_budget"] == record["state_before"]["effective_budget"]
    assert (tmp_path / "fallback" / "daily_records.csv").exists()
    assert (tmp_path / "fallback" / "summary.json").exists()
