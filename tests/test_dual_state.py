"""Offline tests for the third-stage dual-state model input."""

import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from deepseek_client import build_user_payload
from llm_decision.dual_state import (
    context_hash,
    prepare_state_context,
    summarize_state_context,
    validate_state_context,
)
from llm_decision.logger import log_decision
from llm_decision.decision import generate_decision
from llm_decision.prompt import validate_system_prompt
from llm_decision.validator import build_model_input


ROOT = Path(__file__).resolve().parent.parent


def load_market_data():
    with (ROOT / "decision_input.json").open(encoding="utf-8") as stream:
        return json.load(stream)


def sample_context():
    return {
        "as_of_date": "2026-11-20",
        "strategic": {
            "status": "ok",
            "evidence": [
                {
                    "name": "growth_yoy",
                    "value": 4.8,
                    "unit": "percent",
                    "observation_date": "2026-09-30",
                    "available_date": "2026-10-20",
                    "source": "official",
                }
            ],
        },
        "tactical": {
            "status": "partial",
            "evidence": [
                {
                    "name": "equity_vol_60d",
                    "value": 22.0,
                    "unit": "percent",
                    "observation_date": "2026-11-20",
                    "available_date": "2026-11-20",
                    "source": "synthetic",
                }
            ],
        },
    }


class DualStateValidationTests(unittest.TestCase):
    def test_valid_context_and_stable_hash(self):
        context = sample_context()
        self.assertEqual(
            validate_state_context(context, "2026-11-20"),
            [],
        )
        self.assertEqual(
            context_hash(context),
            context_hash(copy.deepcopy(context)),
        )

    def test_invalid_expected_date_is_rejected(self):
        problems = validate_state_context(sample_context(), "2026-11-20Z")
        self.assertEqual(problems, ["expected_date must be YYYY-MM-DD"])

    def test_prepare_returns_independent_copy(self):
        context = sample_context()
        prepared = prepare_state_context(context, "2026-11-20")
        prepared["strategic"]["evidence"][0]["value"] = 0
        self.assertEqual(
            context["strategic"]["evidence"][0]["value"],
            4.8,
        )

    def test_future_information_is_rejected(self):
        context = sample_context()
        context["strategic"]["evidence"][0]["available_date"] = (
            "2026-11-21"
        )
        problems = validate_state_context(context, "2026-11-20")
        self.assertTrue(any("look-ahead" in item for item in problems))

    def test_mismatched_date_is_rejected(self):
        context = sample_context()
        context["as_of_date"] = "2026-11-19"
        self.assertTrue(validate_state_context(context, "2026-11-20"))

    def test_status_evidence_consistency(self):
        context = sample_context()
        context["tactical"] = {"status": "missing", "evidence": []}
        self.assertEqual(
            validate_state_context(context, "2026-11-20"),
            [],
        )
        context["tactical"]["evidence"] = sample_context()["tactical"][
            "evidence"
        ]
        self.assertTrue(validate_state_context(context, "2026-11-20"))

    def test_traceable_file_source_is_accepted(self):
        context = sample_context()
        context["tactical"]["evidence"][0]["source"] = (
            "data/unified_returns.xlsx#sha256:c8ae2dad3039"
        )
        self.assertEqual(
            validate_state_context(context, "2026-11-20"),
            [],
        )

    def test_blank_source_is_rejected(self):
        context = sample_context()
        context["tactical"]["evidence"][0]["source"] = "  "
        self.assertTrue(
            any(
                "non-empty provenance string" in problem
                for problem in validate_state_context(
                    context,
                    "2026-11-20",
                )
            )
        )


class DualStateIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.market_data = load_market_data()
        self.context = sample_context()

    def test_model_input_adds_context_without_group_label(self):
        payload = build_model_input(
            self.market_data,
            "A",
            state_context=self.context,
        )
        self.assertEqual(payload["state_context"], self.context)
        self.assertNotIn("experiment_group", payload)

    def test_existing_second_stage_input_stays_compatible(self):
        payload = build_model_input(self.market_data, "A")
        self.assertNotIn("state_context", payload)

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "decision.jsonl"
            log_decision(
                experiment_group="A",
                market_data=self.market_data,
                decision=None,
                log_file=path,
            )
            record = json.loads(path.read_text(encoding="utf-8"))
        self.assertNotIn("state_context", record)

    def test_compatibility_entry_point_forwards_context(self):
        self.assertEqual(
            build_user_payload(
                self.market_data,
                "A",
                state_context=self.context,
            ),
            build_model_input(
                self.market_data,
                "A",
                state_context=self.context,
            ),
        )

    def test_invalid_context_stops_before_api_call(self):
        invalid = sample_context()
        invalid["as_of_date"] = "2026-11-19"
        with self.assertRaisesRegex(ValueError, "Invalid state_context"):
            build_model_input(
                self.market_data,
                "A",
                state_context=invalid,
            )

    def test_decision_pipeline_forwards_context_to_client(self):
        decision = {
            "decision_status": "ok",
            "as_of_date": self.market_data["as_of_date"],
            "market_state": "normal",
            "confidence": 0.8,
            "decision_summary": "offline dual-state test",
            "key_evidence": ["validated state context"],
            "failure_assumption": "input evidence may change",
            "risk_budget": {
                "510300": 0.4,
                "511010": 0.4,
                "518880": 0.2,
            },
        }
        with patch("llm_decision.decision.DeepSeekClient") as client_type:
            client_type.return_value.generate.return_value = (
                decision,
                {"model": "offline"},
            )
            result, _ = generate_decision(
                self.market_data,
                group="A",
                state_context=self.context,
            )

        self.assertEqual(result, decision)
        payload = client_type.return_value.generate.call_args.kwargs[
            "model_input"
        ]
        self.assertEqual(payload["state_context"], self.context)

    def test_log_records_summary_and_hash(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "decision.jsonl"
            log_decision(
                experiment_group="A",
                market_data=self.market_data,
                decision=None,
                state_context=self.context,
                log_file=path,
            )
            record = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(
            record["state_context"],
            summarize_state_context(self.context),
        )
        self.assertNotIn("evidence", record["state_context"])

    def test_prompt_contains_dual_state_rules(self):
        self.assertTrue(validate_system_prompt())


if __name__ == "__main__":
    unittest.main(verbosity=2)
