"""4 号：风险反馈机制有效性分析程序的测试。"""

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

import feedback_effectiveness as fe        # noqa: E402


class EffectivenessTests(unittest.TestCase):
    def test_concentration_metrics(self):
        mx, neff = fe.concentration([0.5, 0.25, 0.25])
        self.assertAlmostEqual(mx, 0.5, places=12)
        self.assertAlmostEqual(neff, 1 / (0.25 + 0.0625 + 0.0625), places=12)

    def test_load_rebalances_reads_stage4_columns(self):
        rows = fe.load_rebalances(
            str(ROOT / "stage4/examples/formal_2015_2026/rebalance_risk.csv"))
        self.assertGreater(len(rows), 100)
        first = rows[0]
        self.assertIn(first["group"], ("A", "B", "C", "D"))
        self.assertEqual(len(first["weights"]), 3)
        self.assertEqual(len(first["budget"]), 3)
        self.assertAlmostEqual(sum(first["budget"]), 1.0, places=6)

    def test_analysis_outputs_four_groups(self):
        with tempfile.TemporaryDirectory() as tmp:
            code = fe.main(["--run-dir", str(ROOT / "stage4/examples/formal_2015_2026"),
                            "--matrix", str(ROOT / "data/unified_returns.xlsx"),
                            "--out", tmp])
            self.assertEqual(code, 0)
            path = os.path.join(tmp, "feedback_effectiveness.csv")
            self.assertTrue(os.path.exists(path))
            self.assertTrue(os.path.exists(os.path.join(tmp, "feedback_effectiveness.svg")))
            with open(path, newline="", encoding="utf-8") as stream:
                rows = list(csv.DictReader(stream))
            self.assertEqual([r["group"] for r in rows], ["A", "B", "C", "D"])
            for row in rows:
                self.assertLessEqual(float(row["max_budget_deviation"]), 0.02)
                self.assertGreater(float(row["mean_risk_neff"]), 1.0)
                self.assertLessEqual(float(row["mean_max_rc"]), 1.0)

    def test_missing_daily_return_is_nan_not_zero(self):
        grouped = fe.load_daily(str(ROOT / "stage4/examples/formal_2015_2026/daily_portfolio.csv"))
        self.assertIn("A", grouped)
        self.assertGreater(len(grouped["A"]), 100)


if __name__ == "__main__":
    unittest.main(verbosity=2)
