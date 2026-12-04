"""Offline tests for the stage-five live-pilot request contract and budget.

No real API is called.  The OpenAI SDK is replaced with a fake object and the
budget ledger / audit log are redirected to a temporary directory.
"""

import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from openai import APIConnectionError

from llm_decision.client import (
    CONFIG_PATH,
    DEFAULT_PARAMS,
    MAX_OUTPUT_TOKENS,
    MODEL_NAME,
    TEMPERATURE,
    DeepSeekClient,
    load_llm_params,
)
from llm_decision.pricing import (
    BudgetExceededError,
    BudgetLedger,
    PRICING_SOURCE,
    estimate_cost_cny,
    estimate_prompt_token_upper_bound,
    estimate_reservation_cny,
    is_peak_time,
)
from stage3.integration import GROUPS
from stage4.config import load_config, resolve_signal_dates
from stage4.probe import build_probe_config


BASE_DIR = Path(__file__).resolve().parent.parent
MATRIX = BASE_DIR / "data" / "unified_returns.xlsx"


def _usage(prompt=100, completion=160, hit=40, miss=60):
    return SimpleNamespace(
        prompt_tokens=prompt,
        completion_tokens=completion,
        total_tokens=prompt + completion,
        prompt_cache_hit_tokens=hit,
        prompt_cache_miss_tokens=miss,
    )


def _response(content='{"decision_status": "ok"}', usage=None, response_id="resp-1"):
    return SimpleNamespace(
        id=response_id,
        model="deepseek-flash",
        choices=[
            SimpleNamespace(
                finish_reason="stop",
                message=SimpleNamespace(content=content),
            )
        ],
        usage=usage if usage is not None else _usage(),
    )


class TestPricing(unittest.TestCase):

    def test_peak_hours(self):
        # Monday 10:00 Beijing -> peak; Monday 13:00 -> off-peak; Saturday -> off-peak.
        self.assertTrue(is_peak_time(datetime(2026, 9, 7, 10, 0)))
        self.assertFalse(is_peak_time(datetime(2026, 9, 7, 13, 0)))
        self.assertTrue(is_peak_time(datetime(2026, 9, 7, 14, 0)))
        self.assertFalse(is_peak_time(datetime(2026, 9, 7, 18, 0)))
        self.assertFalse(is_peak_time(datetime(2026, 9, 5, 10, 0)))
        self.assertTrue(is_peak_time(datetime(2026, 9, 11, 10, 0)))

    def test_cost_uses_official_table(self):
        # 1M cache-hit + 1M miss + 1M output at peak = 0.04 + 2 + 8.
        self.assertAlmostEqual(estimate_cost_cny(1_000_000, 1_000_000, 1_000_000, True), 10.04)
        self.assertAlmostEqual(estimate_cost_cny(1_000_000, 1_000_000, 1_000_000, False), 5.02)
        self.assertEqual(estimate_cost_cny(0, 0, 0, True), 0.0)

    def test_reservation_is_conservative(self):
        bound = estimate_prompt_token_upper_bound("系统提示", '{"a": "中文字段"}')
        self.assertGreaterEqual(bound, len("系统提示") + 5)
        reservation = estimate_reservation_cny(bound, MAX_OUTPUT_TOKENS, True)
        self.assertGreater(reservation, 0.0)


class TestBudgetLedger(unittest.TestCase):

    def setUp(self):
        self.tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.path = Path(self.tmp) / "budget.json"
        self.enterContext(patch.dict("os.environ", {"STAGE5_BUDGET_LIMIT_CNY": ""}))

    def test_spend_survives_restart(self):
        ledger = BudgetLedger(self.path, limit_cny=20.0)
        reservation = ledger.reserve(0.5)
        ledger.settle(reservation, 0.25)
        again = BudgetLedger(self.path)
        snapshot = again.snapshot()
        self.assertAlmostEqual(snapshot["spent_cny"], 0.25)
        self.assertAlmostEqual(snapshot["remaining_cny"], 19.75)

    def test_open_reservation_is_recovered_as_uncertain(self):
        ledger = BudgetLedger(self.path, limit_cny=20.0)
        ledger.reserve(0.5)
        restarted = BudgetLedger(self.path)
        snapshot = restarted.snapshot()
        self.assertAlmostEqual(snapshot["uncertain_cny"], 0.5)
        self.assertEqual(snapshot["recovered_interruptions"], 1)
        self.assertAlmostEqual(snapshot["remaining_cny"], 19.5)

    def test_budget_limit_stops_next_reservation(self):
        ledger = BudgetLedger(self.path, limit_cny=1.0)
        first = ledger.reserve(0.6)
        ledger.settle(first, 0.6)
        with self.assertRaises(BudgetExceededError):
            ledger.reserve(0.5)

    def test_limit_cannot_be_changed_on_existing_ledger(self):
        BudgetLedger(self.path, limit_cny=1.0)
        with self.assertRaises(RuntimeError):
            BudgetLedger(self.path, limit_cny=20.0)

    def test_corrupt_ledger_is_not_reset(self):
        self.path.write_text("not-json", encoding="utf-8")
        with self.assertRaises(RuntimeError):
            BudgetLedger(self.path)


class TestClientContract(unittest.TestCase):

    def setUp(self):
        self.tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.ledger_path = Path(self.tmp) / "budget.json"
        self.audit_path = Path(self.tmp) / "audit.jsonl"
        self.enterContext(patch.dict("os.environ", {
            "DEEPSEEK_API_KEY": "offline-test",
            "STAGE5_BUDGET_LEDGER": str(self.ledger_path),
            "STAGE5_API_AUDIT": str(self.audit_path),
            "STAGE5_BUDGET_LIMIT_CNY": "",
        }))
        self.sdk = self.enterContext(patch("llm_decision.client.OpenAI"))
        self.create = self.sdk.return_value.chat.completions.create

    def test_frozen_request_params_and_audit(self):
        self.create.return_value = _response()
        result, metadata = DeepSeekClient().generate("系统提示", {"as_of_date": "2026-09-30"})

        self.assertEqual(result, {"decision_status": "ok"})
        request = self.create.call_args.kwargs
        self.assertEqual(request["model"], "deepseek-flash")
        self.assertEqual(request["temperature"], 0.1)
        self.assertEqual(request["max_tokens"], 4096)
        self.assertEqual(request["response_format"], {"type": "json_object"})
        self.assertEqual(request["extra_body"], {"thinking": {"type": "disabled"}})
        self.assertFalse(request["stream"])
        self.assertNotIn("tools", request)

        self.assertEqual(metadata["response_id"], "resp-1")
        self.assertEqual(metadata["request_params"]["temperature"], 0.1)
        self.assertEqual(metadata["request_params"]["max_tokens"], 4096)
        self.assertTrue(metadata["cache_tokens_known"])
        self.assertEqual(metadata["cache_hit_tokens"], 40)
        self.assertEqual(metadata["cache_miss_tokens"], 60)
        expected = estimate_cost_cny(
            40, 60, 160, peak=metadata["pricing_period"] == "peak"
        )
        self.assertAlmostEqual(metadata["cost_cny"], expected)
        self.assertFalse(metadata["cost_uncertain"])
        self.assertLess(metadata["budget_remaining_cny"], 20.0)

        lines = self.audit_path.read_text(encoding="utf-8").strip().splitlines()
        self.assertEqual(len(lines), 1)
        record = json.loads(lines[0])
        self.assertEqual(record["status"], "success")
        self.assertEqual(record["response_id"], "resp-1")
        self.assertEqual(record["request_params"]["temperature"], 0.1)
        self.assertEqual(record["pricing_source"], PRICING_SOURCE)
        self.assertFalse(record["api_key_recorded"])
        self.assertNotIn("offline-test", lines[0])

    def test_missing_cache_split_is_priced_as_upper_bound(self):
        usage = SimpleNamespace(
            prompt_tokens=100,
            completion_tokens=160,
            total_tokens=260,
        )
        self.create.return_value = _response(usage=usage)
        _, metadata = DeepSeekClient().generate("系统提示", {"as_of_date": "2026-09-30"})

        self.assertFalse(metadata["cache_tokens_known"])
        self.assertTrue(metadata["cost_is_upper_bound"])
        self.assertFalse(metadata["cost_uncertain"])
        expected = estimate_cost_cny(
            0, 100, 160, peak=metadata["pricing_period"] == "peak"
        )
        self.assertAlmostEqual(metadata["cost_cny"], expected)

    def test_reasoning_fields_are_present_even_when_missing(self):
        self.create.return_value = _response()
        _, metadata = DeepSeekClient().generate("系统提示", {"as_of_date": "2026-09-30"})

        self.assertIn("reasoning_tokens", metadata)
        self.assertIsNone(metadata["reasoning_tokens"])
        self.assertIn("reasoning_content", metadata)
        self.assertIsNone(metadata["reasoning_content"])
        record = json.loads(
            self.audit_path.read_text(encoding="utf-8").strip().splitlines()[0]
        )
        self.assertIn("reasoning_tokens", record)
        self.assertIsNone(record["reasoning_tokens"])
        self.assertIn("reasoning_content", record)
        self.assertIsNone(record["reasoning_content"])

    def test_reasoning_tokens_and_content_marker_are_recorded(self):
        usage = _usage()
        usage.completion_tokens_details = SimpleNamespace(reasoning_tokens=12)
        response = _response(usage=usage)
        response.choices[0].message.reasoning_content = "内部推理"
        self.create.return_value = response
        _, metadata = DeepSeekClient().generate("系统提示", {"as_of_date": "2026-09-30"})

        self.assertEqual(metadata["reasoning_tokens"], 12)
        self.assertEqual(metadata["reasoning_content"], "present")
        record = json.loads(
            self.audit_path.read_text(encoding="utf-8").strip().splitlines()[0]
        )
        self.assertEqual(record["reasoning_tokens"], 12)
        self.assertEqual(record["reasoning_content"], "present")

        empty_usage = _usage()
        empty_usage.completion_tokens_details = SimpleNamespace(reasoning_tokens=0)
        empty_response = _response(usage=empty_usage)
        empty_response.choices[0].message.reasoning_content = "   "
        self.create.return_value = empty_response
        _, empty_metadata = DeepSeekClient().generate(
            "系统提示", {"as_of_date": "2026-09-30"}
        )
        self.assertEqual(empty_metadata["reasoning_tokens"], 0)
        self.assertEqual(empty_metadata["reasoning_content"], "empty")

    def test_custom_params_drive_request(self):
        self.create.return_value = _response()
        params = dict(DEFAULT_PARAMS, model="deepseek-test", temperature=0.3, max_tokens=512)
        _, metadata = DeepSeekClient(params=params).generate(
            "系统提示", {"as_of_date": "2026-09-30"}
        )

        request = self.create.call_args.kwargs
        self.assertEqual(request["model"], "deepseek-test")
        self.assertEqual(request["temperature"], 0.3)
        self.assertEqual(request["max_tokens"], 512)
        self.assertEqual(metadata["request_params"]["model"], "deepseek-test")

    def test_budget_exhausted_stops_before_request(self):
        with patch.dict("os.environ", {"STAGE5_BUDGET_LIMIT_CNY": "0.000001"}):
            with self.assertRaises(BudgetExceededError):
                DeepSeekClient().generate("系统提示", {"as_of_date": "2026-09-30"})
        self.create.assert_not_called()

    def test_failed_attempt_is_recorded_as_uncertain_and_retried(self):
        self.create.side_effect = [
            APIConnectionError(request=SimpleNamespace(headers={})),
            _response(),
        ]
        with patch("llm_decision.client.time.sleep"):
            _, metadata = DeepSeekClient().generate("系统提示", {"as_of_date": "2026-09-30"})

        self.assertEqual(metadata["attempt"], 2)
        self.assertEqual(self.create.call_count, 2)
        records = [
            json.loads(line)
            for line in self.audit_path.read_text(encoding="utf-8").strip().splitlines()
        ]
        self.assertEqual(len(records), 2)
        self.assertEqual(records[0]["attempt"], 1)
        self.assertTrue(records[0]["cost_uncertain"])
        self.assertEqual(records[1]["status"], "success")
        self.assertGreater(records[1]["budget_uncertain_cny"], 0.0)
        self.assertAlmostEqual(records[1]["budget_spent_cny"], records[1]["cost_cny"])


class TestProbeConfig(unittest.TestCase):

    def test_probe_is_one_signal_four_groups_and_isolated(self):
        base = load_config(BASE_DIR / "config" / "stage4_backtest.json")
        config = build_probe_config(
            base,
            matrix_path=MATRIX,
            run_id="probe_test",
            output_root="results/stage5_probe_test",
        )
        resolved = resolve_signal_dates(config, MATRIX)
        self.assertEqual(resolved["signal_count"], 1)
        self.assertEqual(resolved["signals"], ["2026-10-30"])
        self.assertEqual(resolved["first_trade_date"], "2026-11-02")
        self.assertEqual(len(GROUPS), 4)
        self.assertEqual(config["mode"], "live")
        self.assertTrue(config["allow_live_api"])
        self.assertEqual(config["output"]["root"], "results/stage5_probe_test")
        self.assertEqual(config["output"]["run_id"], "probe_test")
        self.assertEqual(base["mode"], "offline")
        self.assertIsNone(base["output"]["run_id"])


class TestLLMParamsConfig(unittest.TestCase):

    def test_repository_config_matches_formal_contract(self):
        self.assertTrue(CONFIG_PATH.exists())
        params = load_llm_params()
        self.assertEqual(params["model"], "deepseek-flash")
        self.assertEqual(params["temperature"], 0.1)
        self.assertEqual(params["max_tokens"], 4096)
        self.assertEqual(params["thinking_mode"], "disabled")
        self.assertEqual(params["thinking_extra_body"], {"thinking": {"type": "disabled"}})

    def test_config_overrides_defaults(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        path = Path(tmp) / "llm_params.json"
        path.write_text(
            json.dumps({"model": "custom-model", "max_tokens": 1280, "_note": "ignored"}),
            encoding="utf-8",
        )
        params = load_llm_params(path)
        self.assertEqual(params["model"], "custom-model")
        self.assertEqual(params["max_tokens"], 1280)
        self.assertNotIn("_note", params)
        # Unspecified keys keep the frozen defaults.
        self.assertEqual(params["temperature"], DEFAULT_PARAMS["temperature"])

    def test_invalid_max_tokens_is_rejected(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        path = Path(tmp) / "llm_params.json"
        path.write_text(json.dumps({"max_tokens": 0}), encoding="utf-8")
        with self.assertRaises(ValueError):
            load_llm_params(path)


class TestPilotConfigs(unittest.TestCase):

    CASES = {
        "stage5_pilot_2020Q1.json": (
            ["2020-01-23", "2020-02-28", "2020-03-31"],
            "2020-02-03",
            "2020-04-01",
        ),
        "stage5_pilot_2022Q4.json": (
            ["2022-09-30", "2022-10-31", "2022-11-30"],
            "2022-10-10",
            "2022-12-01",
        ),
        "stage5_pilot_2026Q4.json": (
            ["2026-08-31", "2026-09-30", "2026-10-30"],
            "2026-09-01",
            "2026-11-02",
        ),
    }

    def test_configs_resolve_three_signals(self):
        for name, (signals, first_trade, last_trade) in self.CASES.items():
            with self.subTest(config=name):
                config = load_config(BASE_DIR / "config" / name)
                resolved = resolve_signal_dates(config, MATRIX)
                self.assertEqual(resolved["signals"], signals)
                self.assertEqual(resolved["first_trade_date"], first_trade)
                self.assertEqual(resolved["last_trade_date"], last_trade)
                self.assertEqual(resolved["signal_count"], 3)
                self.assertEqual(config["pilot"]["expected_decisions"], 12)
                self.assertEqual(config["pilot"]["model"], "deepseek-flash")
                self.assertEqual(config["pilot"]["temperature"], 0.1)
                self.assertEqual(config["pilot"]["max_tokens"], 4096)
                self.assertEqual(config["pilot"]["shared_budget_cny"], 20.0)
                self.assertEqual(config["initial_conditions"]["initial_nav"], 1000000.0)

    def test_frozen_client_constants(self):
        self.assertEqual(MODEL_NAME, "deepseek-flash")
        self.assertEqual(TEMPERATURE, 0.1)
        self.assertEqual(MAX_OUTPUT_TOKENS, 4096)


if __name__ == "__main__":
    unittest.main(verbosity=2)
