"""Offline tests for the stage-four formal batch backtest."""

from __future__ import annotations

import csv
import hashlib
import json
from collections import Counter
from pathlib import Path

import pytest

from backtest_engine.ledger import RECORD_FIELDS
from interfaces.data_schema import ASSET_CODES
from performance.contract import GROUP_STRATEGY
from risk_metrics.risk_feedback import read_holdings
from stage3.mock_decision import mock_generate_decision
from stage4.batch import reexport_run, run_batch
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


def test_daily_portfolio_covers_required_fields_and_metrics(main_run):
    run_dir, summary, _ = main_run
    with open(run_dir / "daily_portfolio.csv", encoding="utf-8-sig") as stream:
        reader = csv.DictReader(stream)
        rows = list(reader)
        fields = set(reader.fieldnames or [])
    required = {
        "date", "group", "beginning_nav", "pre_trade_nav", "ending_nav", "nav",
        "gross_return", "net_return", "cost_amount", "cost_rate", "turnover",
        "signal_date", "fallback_status", "market_state", "market_state_label",
    } | {f"w_{code}" for code in ASSET_CODES} | {f"budget_{code}" for code in ASSET_CODES}
    assert required <= fields
    assert not (run_dir / "daily_records.csv").exists()
    counts = Counter(row["group"] for row in rows)
    assert set(counts) == set("ABCD")
    assert len(set(counts.values())) == 1
    for row in rows:
        assert float(row["ending_nav"]) > 0
        assert abs(sum(float(row[f"w_{code}"]) for code in ASSET_CODES) - 1) < 1e-6
        assert abs(sum(float(row[f"budget_{code}"]) for code in ASSET_CODES) - 1) < 1e-6
        assert row["market_state_label"] in {
            "risk_on", "risk_off", "neutral", "missing", "",
        }
        if row["signal_date"]:
            assert row["market_state"] in {"normal", "risk_elevated", "stress", "uncertain"}

    for group in "ABCD":
        metrics = json.loads((run_dir / f"metrics_{group}.json").read_text(encoding="utf-8"))
        last = [row for row in rows if row["group"] == group][-1]
        assert metrics["backtest_end"] == summary["effective_end_date"]
        assert abs(metrics["end_nav"] - float(last["nav"])) < 1e-9


def test_rebalance_risk_is_one_row_per_cycle_and_group(main_run):
    run_dir, _, _ = main_run
    with open(run_dir / "rebalance_risk.csv", encoding="utf-8-sig") as stream:
        reader = csv.DictReader(stream)
        rows = list(reader)
        fields = set(reader.fieldnames or [])
    required = {
        "trade_date", "signal_date", "group", "cycle_index", "market_state",
        "market_state_label", "decision_status", "confidence",
        "ledger_period_status", "fallback_used", "fallback_action",
        "cost_amount", "cost_rate", "turnover", "covariance_shrinkage",
        "no_lookahead", "portfolio_return_d20", "portfolio_return_d60",
        "portfolio_volatility_d20", "portfolio_volatility_d60",
        "current_drawdown", "max_drawdown", "cvar_95",
    } | {f"target_{code}" for code in ASSET_CODES} \
      | {f"w_{code}" for code in ASSET_CODES} \
      | {f"budget_{code}" for code in ASSET_CODES} \
      | {f"risk_contribution_{code}" for code in ASSET_CODES} \
      | {f"budget_deviation_{code}" for code in ASSET_CODES}
    assert required <= fields
    assert len(rows) == 12
    assert {(row["cycle_index"], row["group"]) for row in rows} == {
        (str(cycle), group) for cycle in range(1, 4) for group in "ABCD"
    }
    for row in rows:
        assert row["market_state_label"] in {
            "risk_on", "risk_off", "neutral", "missing", "",
        }
        assert row["market_state"] in {"normal", "risk_elevated", "stress", "uncertain"}
        assert abs(sum(float(row[f"target_{code}"]) for code in ASSET_CODES) - 1) < 1e-6
        assert abs(sum(float(row[f"w_{code}"]) for code in ASSET_CODES) - 1) < 1e-6
        assert abs(sum(float(row[f"budget_{code}"]) for code in ASSET_CODES) - 1) < 1e-6


def _finite(value) -> bool:
    try:
        return abs(float(value)) < float("inf")
    except (TypeError, ValueError):
        return False


def test_daily_and_rebalance_tables_follow_unified_contract(main_run):
    run_dir, _, _ = main_run
    with open(run_dir / "daily_portfolio.csv", encoding="utf-8-sig") as stream:
        reader = csv.DictReader(stream)
        daily = list(reader)
        daily_fields = set(reader.fieldnames or [])
    for field in ("strategy", "daily_return", "is_rebalance", "mode", "data_source"):
        assert field in daily_fields
    for prefix in ("ret_", "w_begin_", "w_", "budget_"):
        assert {prefix + code for code in ASSET_CODES} <= daily_fields

    for row in daily:
        assert row["strategy"] == GROUP_STRATEGY[row["group"]]
        assert row["mode"] == "offline"
        assert row["data_source"]
        assert float(row["daily_return"]) == pytest.approx(float(row["net_return"]))
        for prefix in ("w_begin_", "w_", "budget_"):
            assert abs(sum(float(row[prefix + code]) for code in ASSET_CODES) - 1) < 1e-6
        assert (float(row["turnover"]) > 0) is (row["is_rebalance"] == "True")
    # 最后交易日也必须输出由真实账本计算的日末权重。
    last = {}
    for row in daily:
        last[row["group"]] = row
    for row in last.values():
        assert abs(sum(float(row[f"w_{code}"]) for code in ASSET_CODES) - 1) < 1e-6

    # 同一信号日七种策略（此处四组）使用相同的客观标签。
    by_signal = {}
    for row in daily:
        if row["signal_date"]:
            by_signal.setdefault(row["signal_date"], set()).add(row["market_state_label"])
    for labels in by_signal.values():
        assert len(labels) == 1

    with open(run_dir / "rebalance_risk.csv", encoding="utf-8-sig") as stream:
        reader = csv.DictReader(stream)
        rebalance = list(reader)
        rebalance_fields = set(reader.fieldnames or [])
    for field in ("as_of_date", "signal_date", "trade_date", "strategy", "group",
                  "budget_deviation", "fallback_used", "fallback_action",
                  "fallback_reason", "mode", "data_source"):
        assert field in rebalance_fields
    for prefix in ("target_budget_", "smoothed_budget_", "budget_", "target_",
                   "w_", "amount_", "rc_before_", "rc_", "dev_"):
        assert {prefix + code for code in ASSET_CODES} <= rebalance_fields

    for row in rebalance:
        assert row["strategy"] == GROUP_STRATEGY[row["group"]]
        assert row["signal_date"] == row["as_of_date"]
        for prefix in ("target_", "w_", "budget_"):
            assert abs(sum(float(row[prefix + code]) for code in ASSET_CODES) - 1) < 1e-6
        # A–D 四组都必须有完整的研究风险字段，不依赖 D 组 feedback。
        for prefix in ("rc_before_", "rc_", "dev_"):
            for code in ASSET_CODES:
                assert _finite(row[prefix + code]), (row["group"], prefix, code)
        assert sum(float(row[f"rc_{code}"]) for code in ASSET_CODES) == pytest.approx(1.0)
        assert sum(float(row[f"rc_before_{code}"]) for code in ASSET_CODES) == pytest.approx(1.0)
        assert _finite(row["budget_deviation"])
    # 旧模型反馈仍以独立列保留，不能作为成交后 rc 的别名。
    assert any(field.startswith("risk_contribution_") for field in rebalance_fields)

    # 研究风险字段绝不进入模型输入。
    for path in sorted((run_dir / "cycles").glob("*.json")):
        record = json.loads(path.read_text(encoding="utf-8"))
        keys = set(_keys(record["model_input"]))
        assert "research_risk" not in keys
        assert not any(key.startswith("rc_before_") for key in keys)


def _keys(value):
    if isinstance(value, dict):
        for key, item in value.items():
            yield key
            yield from _keys(item)
    elif isinstance(value, list):
        for item in value:
            yield from _keys(item)


def test_objective_market_state_label_never_enters_model_input(main_run):
    run_dir, _, _ = main_run
    records = [
        json.loads(path.read_text(encoding="utf-8"))
        for path in sorted((run_dir / "cycles").glob("*.json"))
    ]
    assert len(records) == 12
    for record in records:
        assert "market_state_label" not in set(_keys(record["model_input"]))
        assert "market_state_label" not in json.dumps(record["model_input"])
        # market_state is the model's own output, not an input field.
        assert "market_state" not in set(_keys(record["model_input"]))


def test_daily_evaluation_return_is_anchored_and_matches_nav(main_run):
    run_dir, _, _ = main_run
    with open(run_dir / "daily_portfolio.csv", encoding="utf-8-sig") as stream:
        daily = list(csv.DictReader(stream))
    by_group = {}
    for row in daily:
        by_group.setdefault(row["group"], []).append(row)
    assert set(by_group) == set("ABCD")

    for group, rows in by_group.items():
        rows.sort(key=lambda row: row["date"])
        first = rows[0]
        expected = (float(first["ending_nav"]) / float(first["pre_trade_nav"])
                    - 1.0)
        assert float(first["evaluation_return"]) == pytest.approx(expected, abs=1e-9)
        if abs(float(first["gross_return"])) > 1e-12:
            # 首日评价收益不含成交前的隔夜毛收益，因此不等于账本 net_return。
            assert abs(float(first["evaluation_return"])
                       - float(first["net_return"])) > 1e-12
        nav = 1.0
        for index, row in enumerate(rows):
            nav *= 1.0 + float(row["evaluation_return"])
            if index > 0:
                assert float(row["evaluation_return"]) == pytest.approx(
                    float(row["net_return"]), abs=1e-9)
        last = rows[-1]
        assert float(last["nav"]) == pytest.approx(nav, rel=1e-9, abs=1e-9)
        metrics = json.loads(
            (run_dir / f"metrics_{group}.json").read_text(encoding="utf-8"))
        assert metrics["end_nav"] == pytest.approx(nav, rel=1e-9, abs=1e-9)


def test_reexport_reuses_checkpoints_and_rebinds_hashes(tmp_path):
    run_dir = tmp_path / "reexport"
    run_batch(_config(tmp_path, "reexport"))
    before = json.loads((run_dir / "summary.json").read_text(encoding="utf-8"))
    checkpoints = sorted(
        (path.name, path.stat().st_mtime_ns)
        for path in (run_dir / "cycles").glob("*.json"))
    assert checkpoints

    summary = reexport_run(run_dir)
    assert summary["run_id"] == before["run_id"]
    assert summary["status"] == "completed"
    assert summary["reexported_at"]
    assert set(summary["outputs_sha256"]) == set(before["outputs_sha256"])
    for name, digest in summary["outputs_sha256"].items():
        path = run_dir / name
        assert path.exists(), name
        assert hashlib.sha256(path.read_bytes()).hexdigest() == digest, name
    # 重新导出只读 checkpoint，不重新执行决策。
    assert sorted(
        (path.name, path.stat().st_mtime_ns)
        for path in (run_dir / "cycles").glob("*.json")) == checkpoints


def test_reexport_rejects_tampered_checkpoint(tmp_path):
    run_dir = tmp_path / "tamper"
    run_batch(_config(tmp_path, "tamper"))
    checkpoint = sorted((run_dir / "cycles").glob("cycle_001_*_A.json"))[0]
    record = json.loads(checkpoint.read_text(encoding="utf-8"))
    record["signal_date"] = "1999-01-01"
    checkpoint.write_text(json.dumps(record), encoding="utf-8")

    with pytest.raises(ValueError, match="signal_date mismatch"):
        reexport_run(run_dir)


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


def test_formal_config_range_and_signal_count():
    repo = Path(__file__).resolve().parents[1]
    config = load_config(repo / "config" / "stage4_backtest.json")
    backtest = config["backtest"]
    assert backtest["start_date"] == "2015-09-01"
    assert backtest["end_date"] == "2026-11-20"
    assert backtest["first_signal_date"] == "2015-08-31"
    assert backtest["last_signal_date"] == "2026-10-30"
    assert backtest["expected_signal_count"] == 135
    assert backtest["weight_bounds"] is None

    resolved = resolve_signal_dates(config)
    assert resolved["signal_count"] == 135
    assert resolved["first_signal_date"] == "2015-08-31"
    assert resolved["last_signal_date"] == "2026-10-30"
    assert resolved["first_trade_date"] == "2015-09-01"
    assert resolved["last_trade_date"] <= "2026-11-20"
    assert resolved["effective_start_date"] == "2015-09-01"
    assert resolved["effective_end_date"] == "2026-11-20"


def test_formal_initial_conditions_are_confirmed_equal_weight():
    repo = Path(__file__).resolve().parents[1]
    config = load_config(repo / "config" / "stage4_backtest.json")
    initial = config["initial_conditions"]
    assert initial["confirmed"] is True
    assert initial["initial_nav"] == 1_000_000.0
    for code in ASSET_CODES:
        assert initial["initial_weights"][code] == pytest.approx(1.0 / 3.0)
        assert initial["initial_risk_budget"][code] == pytest.approx(1.0 / 3.0)
    assert abs(sum(initial["initial_weights"].values()) - 1) < 1e-12
    assert abs(sum(initial["initial_risk_budget"].values()) - 1) < 1e-12

    # The same block remains a switchable entry for future sensitivity runs.
    switched = load_config(
        repo / "config" / "stage4_backtest.json",
        {"initial_conditions": {
            "initial_weights": {"510300": 0.5, "511010": 0.25, "518880": 0.25},
            "initial_risk_budget": {"510300": 0.5, "511010": 0.25, "518880": 0.25},
        }},
    )
    assert switched["initial_conditions"]["initial_nav"] == 1_000_000.0
    assert switched["initial_conditions"]["initial_weights"]["510300"] == 0.5


def test_robustness_weight_bounds_live_in_separate_preset():
    repo = Path(__file__).resolve().parents[1]
    main = load_config(repo / "config" / "stage4_backtest.json")
    preset = load_config(repo / "config" / "stage4_robustness_5_60.json")
    assert main["backtest"]["weight_bounds"] is None
    assert preset["backtest"]["weight_bounds"] == [0.05, 0.6]
    assert preset["backtest"]["first_signal_date"] == "2015-08-31"
    assert resolve_signal_dates(preset)["signal_count"] == 135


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
    assert (tmp_path / "fallback" / "daily_portfolio.csv").exists()
    assert (tmp_path / "fallback" / "rebalance_risk.csv").exists()
    assert (tmp_path / "fallback" / "summary.json").exists()
