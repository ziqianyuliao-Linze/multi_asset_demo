"""4 号：风险反馈有效性推断分析的测试。"""

from __future__ import annotations

import csv
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
for extra in ("", "risk_metrics"):
    p = str(ROOT / extra)
    if p not in sys.path:
        sys.path.insert(0, p)

import feedback_inference as fi        # noqa: E402


def write_fake_rebalances(path, dates=("2025-06-30", "2025-07-31"), groups=("A", "B", "C", "D")):
    header = ["trade_date", "signal_date", "group", "cycle_index", "market_state_label",
              "w_510300", "w_511010", "w_518880",
              "target_budget_510300", "target_budget_511010", "target_budget_518880",
              "smoothed_budget_510300", "smoothed_budget_511010", "smoothed_budget_518880",
              "budget_510300", "budget_511010", "budget_518880"]
    with open(path, "w", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream)
        writer.writerow(header)
        for i, day in enumerate(dates):
            for group in groups:
                budget = [0.4, 0.35, 0.25] if group == "A" else [0.25, 0.5, 0.25]
                writer.writerow([day, day, group, i + 1, "neutral",
                                 0.05, 0.9, 0.05,
                                 *budget, *budget, *budget])


class InferenceTests(unittest.TestCase):
    def test_block_bootstrap_ci_contains_mean(self):
        values = [0.1, 0.12, 0.09, 0.11, 0.10, 0.13, 0.08, 0.12, 0.10, 0.11] * 3
        lo, hi, p_value = fi.block_bootstrap_ci(values, seed=1)
        mean = sum(values) / len(values)
        self.assertLessEqual(lo, mean)
        self.assertGreaterEqual(hi, mean)
        self.assertGreaterEqual(p_value, 0.0)
        self.assertLessEqual(p_value, 1.0)

    def test_build_samples_from_fake_rebalances(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "rebalance_risk.csv")
            write_fake_rebalances(path)
            samples = fi.build_samples(str(ROOT / "data/unified_returns.xlsx"), path)
            self.assertEqual(len(samples), 8)          # 2 周期 × 4 组
            for s in samples:
                self.assertEqual(len(s["layers"]["effective"]), 3)
                self.assertGreaterEqual(s["risk_neff"], 1.0)
                self.assertLessEqual(s["risk_neff"], 3.0 + 1e-9)
                self.assertGreaterEqual(s["budget_deviation"], 0.0)

    def test_group_means_and_pairwise_shapes(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "rebalance_risk.csv")
            records = fi.load_matrix(str(ROOT / "data/unified_returns.xlsx"))
            dates = [d for d, _ in records[-12:]]
            write_fake_rebalances(path, dates=tuple(dates))
            samples = fi.build_samples(str(ROOT / "data/unified_returns.xlsx"), path)
            groups = fi.group_means(samples)
            self.assertEqual([g["group"] for g in groups], ["A", "B", "C", "D"])
            pairs = fi.pairwise(samples)
            self.assertEqual({p["contrast"] for p in pairs}, {"B-A", "C-B", "D-C", "D-A"})
            for row in pairs:
                self.assertLessEqual(row["ci_low"], row["ci_high"])
                self.assertIn("p_value", row)
                self.assertIn("p_holm", row)

    def test_state_breakdown_uses_labels(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "rebalance_risk.csv")
            write_fake_rebalances(path)
            samples = fi.build_samples(str(ROOT / "data/unified_returns.xlsx"), path)
            rows = fi.state_breakdown(samples)
            self.assertEqual({r["state"] for r in rows}, {"neutral"})
            self.assertEqual(len(rows), 4)


    def test_mock_budget_check_matches_presets(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "rebalance_risk.csv")
            write_fake_rebalances(path)
            samples = fi.build_samples(str(ROOT / "data/unified_returns.xlsx"), path)
            rows = fi.mock_budget_check(samples)
            self.assertTrue(rows)
            presets = {r["group"]: r["mock_neff"] for r in rows}
            self.assertIn("A", presets)
            self.assertAlmostEqual(presets["A"], 1 / (0.40 ** 2 + 0.35 ** 2 + 0.25 ** 2), places=6)

    def test_cycle_metrics_attached(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "rebalance_risk.csv")
            write_fake_rebalances(path)
            samples = fi.build_samples(str(ROOT / "data/unified_returns.xlsx"), path)
            daily = fi.load_daily(str(ROOT / "stage4/examples/formal_2015_2026/daily_portfolio.csv"))
            fi.attach_cycle_metrics(samples, daily)
            self.assertIn("cycle_vol", samples[0])
            self.assertIn("cycle_cvar", samples[0])

if __name__ == "__main__":
    unittest.main(verbosity=2)
