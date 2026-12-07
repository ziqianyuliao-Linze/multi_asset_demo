"""Offline isolation tests for the stage-five strategic/tactical ablation.

No paid API is called: every arm uses a deterministic in-process provider.  Run
with::

    python -m pytest tests/test_ablation_isolation.py -q
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from copy import deepcopy
from pathlib import Path

import pytest

import stage4.batch as batch
from data_processing.data_loader import load_unified_returns
from data_processing.market_features import compute_market_features
from llm_decision.dual_state import mask_state_context
from llm_decision.prompt import get_system_prompt
from interfaces.data_schema import ASSET_CODES
from llm_decision.validator import GROUP_FEEDBACK_FIELDS
from stage3.integration import LIVE_MODE
from stage3.multiperiod import DEFAULT_THREE_CYCLES, run_multiperiod
from stage4.config import ablation_hash, config_hash, load_config, validate_config


BASE_DIR = Path(__file__).resolve().parent.parent
MATRIX = BASE_DIR / "data" / "unified_returns.xlsx"
FORMAL_CONFIG = BASE_DIR / "config" / "stage4_backtest.json"
ABLATION_CONFIG = BASE_DIR / "config" / "stage5_ablation_2015-2026.json"
FORMAL_CONFIG_HASH = "60aee5a06297771793f853cd1eed134badeae663d08aa21817d7b8ce91c9d41d"
DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")

SIGNALS = ("2026-08-31", "2026-09-30")
ARMS = ("A", "B", "C")
LAYERS = {"A": (), "B": ("strategic",), "C": ("tactical",)}
PROFILES = {group: "D" for group in ARMS}
D_FEEDBACK_KEYS = GROUP_FEEDBACK_FIELDS["D"]


def _metadata():
    return {
        "model": "offline_stub",
        "provider": "offline_stub",
        "attempt": 1,
        "finish_reason": "stub",
        "api_called": False,
        "prompt_tokens": 0,
        "completion_tokens": 0,
        "total_tokens": 0,
    }


def _budget_for(state_context):
    strategic = state_context["strategic"]["status"] != "missing"
    tactical = state_context["tactical"]["status"] != "missing"
    if strategic and tactical:
        return {"510300": 0.40, "511010": 0.30, "518880": 0.30}
    if strategic:
        return {"510300": 0.50, "511010": 0.30, "518880": 0.20}
    if tactical:
        return {"510300": 0.30, "511010": 0.40, "518880": 0.30}
    return {"510300": 0.20, "511010": 0.50, "518880": 0.30}


def arm_provider(market_data, group, feedback=None, state_context=None):
    """Return deterministic but arm-distinct budgets from the injected state."""

    decision = {
        "decision_status": "ok",
        "as_of_date": market_data["as_of_date"],
        "market_state": "uncertain",
        "confidence": 0.5,
        "decision_summary": "Offline ablation isolation fixture.",
        "key_evidence": ["state-dependent deterministic budget"],
        "failure_assumption": "Stub output is not an investment recommendation.",
        "risk_budget": _budget_for(state_context),
    }
    return decision, _metadata()


def insufficient_provider(market_data, group, feedback=None, state_context=None):
    """Mimic S0's worst case: the model reports insufficient_data."""

    if (
        state_context["strategic"]["status"] == "missing"
        and state_context["tactical"]["status"] == "missing"
    ):
        decision = {
            "decision_status": "insufficient_data",
            "as_of_date": market_data["as_of_date"],
            "market_state": "uncertain",
            "confidence": 0.0,
            "decision_summary": "No strategic or tactical state was provided.",
            "key_evidence": ["strategic missing", "tactical missing"],
            "failure_assumption": "Cannot form a state view without any state layer.",
            "risk_budget": None,
        }
        return decision, _metadata()
    return arm_provider(market_data, group, feedback, state_context)


@pytest.fixture(scope="module")
def ablation(tmp_path_factory):
    out = tmp_path_factory.mktemp("stage5-ablation")
    summary, groups = run_multiperiod(
        SIGNALS,
        output_dir=out,
        decision_provider=arm_provider,
        groups=ARMS,
        state_layers_by_group=LAYERS,
        feedback_profile_by_group=PROFILES,
    )
    return out, summary, groups


# 1. State input isolation ---------------------------------------------------

def test_state_input_isolation(ablation):
    _, summary, groups = ablation
    assert summary["groups"] == list(ARMS)
    for index in range(2):
        s0, s1, s2 = (groups[group][index] for group in ARMS)

        assert s0["state_layers"] == []
        assert s0["state_context"]["strategic"] == {"status": "missing", "evidence": []}
        assert s0["state_context"]["tactical"] == {"status": "missing", "evidence": []}

        assert s1["state_layers"] == ["strategic"]
        assert s1["state_context"]["strategic"]["status"] in {"ok", "partial"}
        assert s1["state_context"]["strategic"]["evidence"]
        assert s1["state_context"]["tactical"] == {"status": "missing", "evidence": []}

        assert s2["state_layers"] == ["tactical"]
        assert s2["state_context"]["strategic"] == {"status": "missing", "evidence": []}
        assert s2["state_context"]["tactical"]["status"] in {"ok", "partial"}
        assert s2["state_context"]["tactical"]["evidence"]


# 2. Feedback isolation ------------------------------------------------------

def test_feedback_isolation_uses_each_arms_own_holdings(ablation):
    _, summary, groups = ablation
    assert summary["feedback_isolation_ok"] is True
    for group, records in groups.items():
        for record in records:
            assert record["feedback_profile"] == "D"
            assert set(record["model_input"]["feedback"]) == D_FEEDBACK_KEYS
            assert set(record["feedback"]) - {"as_of_date"} == D_FEEDBACK_KEYS
            assert record["feedback_audit"]["current_weights"] == [
                record["state_before"]["closing_weights"][code]
                for code in ASSET_CODES
            ]

    cycle_two = {group: groups[group][1] for group in ARMS}
    weights = {
        group: tuple(round(value, 10) for value in cycle_two[group]["state_before"]["closing_weights"].values())
        for group in ARMS
    }
    assert len(set(weights.values())) == len(ARMS)
    for group in ARMS:
        expected = [
            cycle_two[group]["state_before"]["closing_weights"][code]
            for code in ASSET_CODES
        ]
        assert cycle_two[group]["feedback_audit"]["current_weights"] == expected


# 3. Group-level history and risk budget isolation ---------------------------

def test_group_history_and_risk_budget_are_independent(ablation):
    _, summary, groups = ablation
    assert summary["carry_forward_ok"] is True
    for group, records in groups.items():
        assert len(records) == 2
        assert records[1]["previous_cycle_run_id"] == records[0]["run_id"]
        assert records[0]["run_id"].endswith(f"-{group}-offline")
        assert (
            records[1]["state_before"]["effective_budget"]
            == records[0]["state_after"]["effective_budget"]
        )

    first_budgets = {
        group: tuple(round(value, 10) for value in groups[group][0]["state_after"]["effective_budget"].values())
        for group in ARMS
    }
    assert len(set(first_budgets.values())) == len(ARMS)


# 4. No future information in model input / prompt ---------------------------

def test_model_input_and_prompt_contain_no_future_information(ablation):
    _, _, groups = ablation
    system_prompt = get_system_prompt()
    prompt_dates = set(DATE_RE.findall(system_prompt))
    # The only future literal in the prompt is the fixed output-format example.
    assert {date for date in prompt_dates if date > SIGNALS[-1]} == {"2026-11-20"}

    for group, records in groups.items():
        for record in records:
            signal_date = record["signal_date"]
            payload = json.dumps(record["model_input"], ensure_ascii=False)
            dates = DATE_RE.findall(payload)
            assert dates, group
            assert max(dates) <= signal_date, (group, signal_date, max(dates))
            if "risk_change_attribution" in record["feedback"]:
                assert record["feedback"]["risk_change_attribution"]["base"] < signal_date


# 5. Lookahead: evidence dates -----------------------------------------------

def test_state_evidence_respects_available_date(ablation):
    _, _, groups = ablation
    for records in groups.values():
        for record in records:
            assert record["no_lookahead"] is True
            for layer in ("strategic", "tactical"):
                for item in record["state_context"][layer]["evidence"]:
                    assert item["observation_date"] <= item["available_date"]
                    assert item["available_date"] <= record["signal_date"]


# 6. Lookahead: market features ignore future rows ---------------------------

def test_market_features_ignore_future_rows(ablation):
    _, _, groups = ablation
    frame = load_unified_returns(MATRIX)
    for index, signal_date in enumerate(SIGNALS):
        recorded = groups["A"][index]["model_input"]
        position = frame.index.get_loc(signal_date)
        tampered = frame.copy()
        tampered.iloc[position + 1:] = tampered.iloc[position + 1:] * 1000.0
        recomputed = compute_market_features(tampered, signal_date)
        assert recomputed["market_features"] == recorded["market_features"]
        assert recomputed["asset_correlations"] == recorded["asset_correlations"]


# 7. Masking is a deep copy --------------------------------------------------

def test_mask_state_context_does_not_mutate_source():
    evidence = {
        "name": "mom_60d",
        "value": 0.05,
        "unit": "ratio",
        "observation_date": "2026-09-30",
        "available_date": "2026-09-30",
        "source": "unit-test",
    }
    source = {
        "as_of_date": "2026-09-30",
        "strategic": {"status": "ok", "evidence": [dict(evidence)]},
        "tactical": {"status": "ok", "evidence": [dict(evidence)]},
    }
    masked = mask_state_context(source, ("strategic",))
    assert masked is not source
    assert masked["strategic"] == source["strategic"]
    assert masked["tactical"] == {"status": "missing", "evidence": []}
    source["strategic"]["evidence"][0]["value"] = 999.0
    assert masked["strategic"]["evidence"][0]["value"] == 0.05


# 8. Ablation identity never enters config_hash ------------------------------

def test_ablation_block_does_not_change_config_hash():
    # The formal result package is live; the offline repository config hashes
    # differently only because canonical_config includes mode/allow_live_api.
    base = deepcopy(load_config(FORMAL_CONFIG))
    base["mode"] = "live"
    base["allow_live_api"] = True
    validate_config(base)
    assert config_hash(base) == FORMAL_CONFIG_HASH
    assert ablation_hash(base) is None

    with_ablation = deepcopy(base)
    with_ablation["ablation"] = {
        "enabled": True,
        "arms": {"A": "S0", "B": "S1", "C": "S2"},
        "state_layers": {"A": [], "B": ["strategic"], "C": ["tactical"]},
        "feedback_profile": "D",
    }
    validate_config(with_ablation)
    assert config_hash(with_ablation) == FORMAL_CONFIG_HASH
    assert ablation_hash(with_ablation) != ablation_hash(base)

    formal_ablation_config = load_config(ABLATION_CONFIG)
    assert config_hash(formal_ablation_config) == FORMAL_CONFIG_HASH
    assert ablation_hash(formal_ablation_config) is not None


# 9. Process-level ledger/audit environment isolation ------------------------

def test_run_environment_is_rebound_between_runs(monkeypatch):
    monkeypatch.setattr(batch, "_OWNED_ENV", set())
    monkeypatch.delenv("STAGE5_BUDGET_LEDGER", raising=False)
    monkeypatch.delenv("STAGE5_API_AUDIT", raising=False)

    batch._bind_run_env("STAGE5_BUDGET_LEDGER", "/tmp/run_one/budget_ledger.json")
    batch._bind_run_env("STAGE5_BUDGET_LEDGER", "/tmp/run_two/budget_ledger.json")
    assert os.environ["STAGE5_BUDGET_LEDGER"] == "/tmp/run_two/budget_ledger.json"

    # An operator-supplied override set before the first run still wins.
    monkeypatch.setattr(batch, "_OWNED_ENV", set())
    monkeypatch.setenv("STAGE5_API_AUDIT", "/tmp/operator/api_audit.jsonl")
    batch._bind_run_env("STAGE5_API_AUDIT", "/tmp/run_three/api_audit.jsonl")
    assert os.environ["STAGE5_API_AUDIT"] == "/tmp/operator/api_audit.jsonl"


# 10. S0 insufficient_data handling -----------------------------------------

def test_s0_insufficient_data_falls_back_in_ablation_live_mode(tmp_path):
    summary, groups = run_multiperiod(
        SIGNALS[:1],
        output_dir=tmp_path,
        decision_provider=insufficient_provider,
        mode=LIVE_MODE,
        allow_live_api=True,
        groups=("A",),
        state_layers_by_group={"A": ()},
        feedback_profile_by_group={"A": "D"},
        fallback_on_error=True,
    )
    record = groups["A"][0]
    assert summary["fallback_events"] == 1
    assert record["fallback_used"] is True
    assert "insufficient_data" in record["fallback_reason"]
    assert record["ledger_period_status"] in {"hold_previous", "warm_start"}
    assert record["state_after"]["effective_budget"] == record["state_before"]["effective_budget"]


def test_live_mode_still_fails_loudly_without_the_opt_in():
    with pytest.raises(ValueError, match="insufficient_data"):
        run_multiperiod(
            SIGNALS[:1],
            decision_provider=insufficient_provider,
            mode=LIVE_MODE,
            allow_live_api=True,
            groups=("A",),
            state_layers_by_group={"A": ()},
            feedback_profile_by_group={"A": "D"},
        )


# 11. Default path keeps its original record shape ---------------------------

def test_default_path_keeps_original_record_shape(tmp_path):
    summary, groups = run_multiperiod(
        DEFAULT_THREE_CYCLES[:1], output_dir=tmp_path
    )
    assert summary["groups"] == list("ABCD")
    for records in groups.values():
        for record in records:
            assert "feedback_profile" not in record
            assert "state_layers" not in record


# 12. --re-export must verify ablation_hash before writing anything ----------

def _reexport_config(root, run_id):
    return load_config(None, {
        "backtest": {"start_date": "2026-06-01", "end_date": "2026-09-30"},
        "output": {"root": str(root), "run_id": run_id},
        "ablation": {
            "enabled": True,
            "arms": {"A": "S0", "B": "S1"},
            "state_layers": {"A": [], "B": ["strategic"]},
            "feedback_profile": "D",
            "fallback_on_error": True,
        },
    })


def _snapshot(run_dir):
    return {
        path.relative_to(run_dir).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(run_dir.rglob("*"))
        if path.is_file()
    }


def _tamper_hash(path, value):
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["ablation_hash"] = value
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def test_reexport_rejects_run_config_ablation_hash_mismatch(tmp_path):
    run_dir = tmp_path / "reexport-run-config"
    batch.run_batch(_reexport_config(tmp_path, "reexport-run-config"))
    _tamper_hash(run_dir / "run_config.json", "0" * 64)
    before = _snapshot(run_dir)

    with pytest.raises(ValueError, match="ablation_hash.*run_config.json"):
        batch.reexport_run(run_dir)

    assert _snapshot(run_dir) == before


def test_reexport_rejects_state_ablation_hash_mismatch(tmp_path):
    run_dir = tmp_path / "reexport-state"
    batch.run_batch(_reexport_config(tmp_path, "reexport-state"))
    _tamper_hash(run_dir / "state.json", "0" * 64)
    before = _snapshot(run_dir)

    with pytest.raises(ValueError, match="ablation_hash.*state.json"):
        batch.reexport_run(run_dir)

    assert _snapshot(run_dir) == before
