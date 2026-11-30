"""4 号第三阶段：基准风险绩效口径与报告脚本的测试。"""

from __future__ import annotations

import csv
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from risk_metrics import baseline_metrics as bm      # noqa: E402
from risk_metrics import stage3_report as sr         # noqa: E402


def records_from(returns):
    from datetime import date, timedelta
    day = date(2024, 1, 1)
    out = []
    for row in returns:
        out.append((day.isoformat(), list(row)))
        day += timedelta(days=1)
    return out


class BaselineMetricsTests(unittest.TestCase):
    def test_constant_return_metrics(self):
        records = records_from([[0.001, 0.001, 0.001]] * 250)
        result = bm.evaluate(records, [1 / 3] * 3)
        self.assertAlmostEqual(result["annual_return"], (1.001 ** 250) - 1, places=9)
        self.assertAlmostEqual(result["annual_vol"], 0.0, places=12)
        self.assertAlmostEqual(result["max_drawdown"], 0.0, places=12)

    def test_drawdown_known(self):
        series = [0.2, -0.5, 0.1]
        self.assertAlmostEqual(bm.max_drawdown(series), -0.5, places=12)

    def test_cvar_positive(self):
        series = [-0.02] * 5 + [0.001] * 95
        self.assertAlmostEqual(bm.cvar(series), 0.02, places=9)

    def test_weighted_returns_by_date(self):
        records = records_from([[0.01, 0.0, 0.0], [0.02, 0.0, 0.0]])
        weights = {records[1][0]: [0.5, 0.5, 0.0]}
        series = bm.portfolio_returns(records, weights)
        self.assertEqual(len(series), 1)
        self.assertAlmostEqual(series[0][1], 0.01, places=12)


class ReportScriptTests(unittest.TestCase):
    def test_holdings_reader_and_summary(self):
        with tempfile.TemporaryDirectory() as tmp:
            holdings = Path(tmp) / "holdings.csv"
            with holdings.open("w", newline="", encoding="utf-8") as stream:
                writer = csv.writer(stream)
                writer.writerow(["date", "group", "w_stock", "w_bond", "w_gold"])
                writer.writerow(["2024-01-02", "A", 0.4, 0.3, 0.3])
                writer.writerow(["2024-01-03", "A", 0.5, 0.2, 0.3])
            parsed = sr.read_holdings(str(holdings))
            self.assertIn("A", parsed)
            self.assertEqual(len(parsed["A"]), 2)
            self.assertAlmostEqual(sum(parsed["A"]["2024-01-02"]), 1.0)

            out = Path(tmp) / "out"
            rc = sr.main(["--matrix", str(ROOT / "data" / "unified_returns.xlsx"),
                          "--out", str(out), "--smooth", "10",
                          "--holdings", str(holdings)])
            self.assertEqual(rc, 0)
            for name in ("state_profile.csv", "state_events.csv", "risk_summary.csv"):
                self.assertTrue((out / name).exists(), name)


if __name__ == "__main__":
    unittest.main(verbosity=2)
