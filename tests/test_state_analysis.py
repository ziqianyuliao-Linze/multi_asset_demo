"""4 号第三阶段：状态上下文校验、切换事件与状态风险画像的测试。"""

from __future__ import annotations

import math
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from risk_metrics import state_context as sc          # noqa: E402
from risk_metrics import state_events as se          # noqa: E402
from risk_metrics import state_profile as sp         # noqa: E402


def synthetic_records(n=400, seed=7):
    """确定性合成收益，形如 [(日期, [股票, 债券, 黄金]), ...]"""
    state = seed
    records = []
    from datetime import date, timedelta
    day = date(2024, 1, 1)
    for i in range(n):
        state = (1103515245 * state + 12345) % (2 ** 31)
        r1 = ((state % 2000) - 1000) / 100000.0
        state = (1103515245 * state + 12345) % (2 ** 31)
        r2 = ((state % 200) - 100) / 100000.0
        state = (1103515245 * state + 12345) % (2 ** 31)
        r3 = ((state % 1000) - 500) / 100000.0
        records.append((day.isoformat(), [r1, r2, r3]))
        day += timedelta(days=1)
    return records


def sample_context(as_of="2024-06-30"):
    return {
        "as_of_date": as_of,
        "strategic": {
            "status": "ok",
            "evidence": [{
                "name": "growth_yoy", "value": -1.0, "unit": "percent",
                "observation_date": "2024-05-31", "available_date": "2024-06-15",
                "source": "synthetic",
            }],
        },
        "tactical": {"status": "missing", "evidence": []},
    }


class StateContextTests(unittest.TestCase):
    def test_valid_context_passes(self):
        self.assertEqual(sc.validate_state_context(sample_context(), "2024-06-30"), [])

    def test_future_available_date_rejected(self):
        ctx = sample_context()
        ctx["strategic"]["evidence"][0]["available_date"] = "2024-07-15"
        problems = sc.validate_state_context(ctx, "2024-06-30")
        self.assertTrue(any("未来信息" in p for p in problems), problems)

    def test_bad_status_and_unit_rejected(self):
        ctx = sample_context()
        ctx["strategic"]["status"] = "unknown"
        self.assertTrue(sc.validate_state_context(ctx, "2024-06-30"))

        ctx = sample_context()
        ctx["strategic"]["evidence"][0]["unit"] = "元"
        self.assertTrue(any("unit" in p for p in sc.validate_state_context(ctx, "2024-06-30")))

    def test_ok_without_evidence_rejected(self):
        ctx = sample_context()
        ctx["strategic"]["evidence"] = []
        self.assertTrue(sc.validate_state_context(ctx, "2024-06-30"))

    def test_hash_is_stable(self):
        a = sc.context_hash(sample_context())
        b = sc.context_hash(sample_context())
        self.assertEqual(a, b)
        changed = sample_context()
        changed["tactical"]["status"] = "ok"
        self.assertNotEqual(a, sc.context_hash(changed))


class StateEventTests(unittest.TestCase):
    def test_detect_events(self):
        labels = [("2024-01-01", "low_vol"), ("2024-01-02", "low_vol"),
                  ("2024-01-03", "high_vol"), ("2024-01-04", "low_vol")]
        events = se.detect_events(labels)
        self.assertEqual(len(events), 2)
        self.assertEqual(events[0]["previous"], "low_vol")
        self.assertEqual(events[0]["current"], "high_vol")
        self.assertEqual(events[0]["days_in_previous"], 2)

    def test_transition_attribution_runs(self):
        records = synthetic_records(600)
        weights = [1 / 3, 1 / 3, 1 / 3]
        event_day = records[300][0]
        result = se.transition_attribution(records, weights, event_day, window=60)
        self.assertEqual(result["event_date"], event_day)
        self.assertAlmostEqual(sum(result["rc_before"].values()), 1.0, places=9)
        self.assertAlmostEqual(sum(result["rc_after"].values()), 1.0, places=9)
        for code in ("510300", "511010", "518880"):
            self.assertEqual(set(result["change_attribution"][code]),
                             {"weight", "vol", "corr", "residual"})

    def test_unknown_event_date_rejected(self):
        records = synthetic_records(120)
        with self.assertRaises(ValueError):
            se.transition_attribution(records, [1 / 3] * 3, "1999-01-01")


class StateProfileTests(unittest.TestCase):
    def test_rule_labels_cover_rows_after_warmup(self):
        records = synthetic_records(600)
        labels = sp.rule_state_labels(records, [1 / 3] * 3, window=60, min_history=120)
        self.assertEqual(len(labels), len(records) - 59 - 119)
        # 历史不足时不应打标签
        short = sp.rule_state_labels(records[:150], [1 / 3] * 3, window=60, min_history=120)
        self.assertEqual(short, [])
        self.assertTrue({label for _, label in labels} <= set(sp.STATE_ORDER))

    def test_smoothing_reduces_switches(self):
        records = synthetic_records()
        labels = sp.rule_state_labels(records, [1 / 3] * 3, window=60)
        raw = len(se.detect_events(labels))
        smoothed = sp.smooth_labels(labels, min_duration=10)
        self.assertLessEqual(len(se.detect_events(smoothed)), raw)
        self.assertEqual(len(smoothed), len(labels))

    def test_profile_has_three_states(self):
        records = synthetic_records()
        labels = sp.rule_state_labels(records, [1 / 3] * 3, window=60)
        profile = sp.state_risk_profile(records, [1 / 3] * 3, labels, horizon=20)
        self.assertEqual(set(profile), set(sp.STATE_ORDER))
        total = sum(profile[s]["days"] for s in profile)
        self.assertGreater(total, 0)
        for state in sp.STATE_ORDER:
            row = profile[state]
            if row["days"]:
                self.assertGreaterEqual(row["annual_vol_median"], 0.0)
                self.assertLessEqual(row["max_drawdown_mean"], 0.0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
