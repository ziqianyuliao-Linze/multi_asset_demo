"""4 号：资产配置约束分析的测试。"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
for extra in ("", "risk_metrics"):
    p = str(ROOT / extra)
    if p not in sys.path:
        sys.path.insert(0, p)

import constraint_analysis as ca      # noqa: E402

COV = np.diag([0.03, 0.00005, 0.08])   # 波动 17.3% / 0.7% / 28.3%（日频）
BUDGET = (1 / 3, 1 / 3, 1 / 3)


class ConstraintTests(unittest.TestCase):
    def test_unconstrained_puts_most_money_in_bond(self):
        result = ca.solve_unconstrained(BUDGET, COV)
        self.assertLess(result["max_error"], 0.01)
        self.assertGreater(result["weights"][1], 0.85)
        self.assertAlmostEqual(float(np.sum(result["weights"])), 1.0, places=9)

    def test_cap_binds_and_weights_legal(self):
        result = ca.solve_capped(BUDGET, COV, 0.0, 0.60)
        self.assertAlmostEqual(float(np.sum(result["weights"])), 1.0, places=9)
        self.assertLessEqual(float(np.max(result["weights"])), 0.60 + 1e-9)
        self.assertGreater(result["max_error"], 0.1)   # 预算被约束破坏

    def test_floor_binds_when_set_high(self):
        result = ca.solve_capped(BUDGET, COV, 0.30, 0.60)
        self.assertGreaterEqual(float(np.min(result["weights"])), 0.30 - 1e-9)
        self.assertAlmostEqual(float(np.sum(result["weights"])), 1.0, places=9)

    def test_effective_n_bounds(self):
        self.assertAlmostEqual(ca.effective_n([1, 0, 0]), 1.0, places=9)
        self.assertAlmostEqual(ca.effective_n([1 / 3] * 3), 3.0, places=9)




class GroupRiskAnalysisTests(unittest.TestCase):
    def test_state_performance_by_group(self):
        import group_risk_analysis as ga
        from datetime import date, timedelta

        rng = np.random.default_rng(5)
        day = date(2024, 1, 1)
        records = []
        for _ in range(400):
            records.append((day.isoformat(), list(rng.normal(0.0002, 0.01, 3))))
            day += timedelta(days=1)
        labels = [("2024-01-01", "low_vol")]
        weights = {"A": [1 / 3] * 3}
        rows = ga.state_performance_by_group(records, weights, labels, horizon=20)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["group"], "A")
        self.assertEqual(rows[0]["state"], "low_vol")
        self.assertGreater(rows[0]["windows"], 0)
        self.assertLessEqual(rows[0]["mean_max_drawdown"], 0.0)

    def test_group_risk_analysis_reads_sample(self):
        import group_risk_analysis as ga
        rows = ga.load_runs(["stage3/examples/single_date_2026-10-30"])
        self.assertEqual({r["group"] for r in rows}, set("ABCD"))
        for row in rows:
            self.assertGreater(row["max_weight"], 0.5)
            self.assertLessEqual(row["max_weight"], 1.0)




class UnifiedTableTests(unittest.TestCase):
    def _write(self, path, header, rows):
        import csv as _csv
        with open(path, "w", newline="", encoding="utf-8") as stream:
            writer = _csv.writer(stream)
            writer.writerow(header)
            writer.writerows(rows)

    def test_unified_tables_read(self):
        import group_risk_analysis as ga
        import tempfile, os
        with tempfile.TemporaryDirectory() as tmp:
            daily = os.path.join(tmp, "daily_portfolio.csv")
            rebalance = os.path.join(tmp, "rebalance_risk.csv")
            self._write(daily,
                        ["trade_date", "group", "nav", "daily_return", "w_stock", "w_bond", "w_gold", "market_state_label"],
                        [["2026-10-30", "A", 1.00, 0.000, 0.90, 0.05, 0.05, "normal"],
                         ["2026-11-02", "A", 1.01, 0.010, 0.03, 0.96, 0.01, "normal"]])
            self._write(rebalance,
                        ["as_of_date", "trade_date", "group", "budget_stock", "budget_bond",
                         "budget_gold", "rc_stock", "rc_bond", "rc_gold", "turnover", "cost_amount"],
                        [["2026-10-30", "2026-11-02", "A", 0.33, 0.34, 0.33, 0.30, 0.35, 0.35, 0.4, 800.0]])
            rows = ga.load_unified_tables(daily, rebalance)
            self.assertEqual(len(rows), 1)
            row = rows[0]
            self.assertAlmostEqual(row["max_weight"], 0.96, places=9)
            self.assertAlmostEqual(row["funding_neff"], 1 / (0.03 ** 2 + 0.96 ** 2 + 0.01 ** 2), places=6)
            self.assertAlmostEqual(row["risk_neff"], 1 / (0.30 ** 2 + 0.35 ** 2 + 0.35 ** 2), places=6)
            self.assertAlmostEqual(row["max_budget_deviation"], 0.03, places=6)
            self.assertEqual(row["state"], "normal")
            self.assertEqual(row["trade_date"], "2026-11-02")



class TradeDateMatchingTests(unittest.TestCase):
    def test_matches_by_trade_date_not_signal_date(self):
        """信号日 10-30 与成交日 11-02 不同，必须取成交日那一行。"""
        import group_risk_analysis as ga
        import tempfile, os

        with tempfile.TemporaryDirectory() as tmp:
            daily = os.path.join(tmp, "daily_portfolio.csv")
            rebalance = os.path.join(tmp, "rebalance_risk.csv")
            with open(daily, "w", newline="", encoding="utf-8") as stream:
                stream.write("trade_date,group,nav,daily_return,w_stock,w_bond,w_gold,market_state_label\n")
                stream.write("2026-10-30,A,1.00,0.000,0.90,0.05,0.05,normal\n")
                stream.write("2026-11-02,A,1.01,0.010,0.03,0.96,0.01,normal\n")
            with open(rebalance, "w", newline="", encoding="utf-8") as stream:
                stream.write("as_of_date,trade_date,group,budget_stock,budget_bond,budget_gold,rc_stock,rc_bond,rc_gold,turnover,cost_amount\n")
                stream.write("2026-10-30,2026-11-02,A,0.33,0.34,0.33,0.30,0.35,0.35,0.4,800.0\n")
            rows = ga.load_unified_tables(daily, rebalance)
            self.assertEqual(len(rows), 1)
            row = rows[0]
            self.assertEqual(row["signal_date"], "2026-10-30")
            self.assertEqual(row["trade_date"], "2026-11-02")
            self.assertAlmostEqual(row["w_bond"], 0.96, places=9)   # 成交后权重
            self.assertAlmostEqual(row["daily_return_on_trade_date"], 0.010, places=12)

    def test_state_performance_uses_actual_daily_returns(self):
        import group_risk_analysis as ga
        import tempfile, os

        with tempfile.TemporaryDirectory() as tmp:
            daily = os.path.join(tmp, "daily_portfolio.csv")
            with open(daily, "w", newline="", encoding="utf-8") as stream:
                stream.write("trade_date,group,nav,daily_return,w_stock,w_bond,w_gold,market_state_label\n")
                for i in range(40):
                    stream.write(f"2024-01-{i+1:02d},A,1.0,0.001,0.5,0.3,0.2,high_vol\n")
            rows = ga.state_performance_from_daily(daily, horizon=10)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["state"], "high_vol")
            self.assertEqual(rows[0]["windows"], 30)
            self.assertAlmostEqual(rows[0]["mean_forward_return"], (1.001 ** 10) - 1, places=9)


    def test_missing_trade_date_raises(self):
        """正式模式缺少 trade_date 必须报错，不允许按信号日推测。"""
        import group_risk_analysis as ga
        import tempfile, os

        with tempfile.TemporaryDirectory() as tmp:
            daily = os.path.join(tmp, "daily_portfolio.csv")
            rebalance = os.path.join(tmp, "rebalance_risk.csv")
            with open(daily, "w", newline="", encoding="utf-8") as stream:
                stream.write("trade_date,group,w_stock,w_bond,w_gold,daily_return\n")
                stream.write("2026-11-02,A,0.03,0.96,0.01,0.01\n")
            with open(rebalance, "w", newline="", encoding="utf-8") as stream:
                stream.write("as_of_date,group,budget_stock,budget_bond,budget_gold,rc_stock,rc_bond,rc_gold\n")
                stream.write("2026-10-30,A,0.33,0.34,0.33,0.30,0.35,0.35\n")
            with self.assertRaises(ValueError):
                ga.load_unified_tables(daily, rebalance)

    def test_unmatched_trade_date_marked(self):
        """trade_date 在逐日表中找不到时，标记 matched=False 且收益为 NaN（不填 0）。"""
        import group_risk_analysis as ga
        import tempfile, os, math

        with tempfile.TemporaryDirectory() as tmp:
            daily = os.path.join(tmp, "daily_portfolio.csv")
            rebalance = os.path.join(tmp, "rebalance_risk.csv")
            with open(daily, "w", newline="", encoding="utf-8") as stream:
                stream.write("trade_date,group,w_stock,w_bond,w_gold,daily_return\n")
                stream.write("2026-11-03,A,0.03,0.96,0.01,0.01\n")
            with open(rebalance, "w", newline="", encoding="utf-8") as stream:
                stream.write("as_of_date,trade_date,group,budget_stock,budget_bond,budget_gold,rc_stock,rc_bond,rc_gold\n")
                stream.write("2026-10-30,2026-11-02,A,0.33,0.34,0.33,0.30,0.35,0.35\n")
            rows = ga.load_unified_tables(daily, rebalance)
            self.assertFalse(rows[0]["matched"])
            self.assertTrue(math.isnan(rows[0]["daily_return_on_trade_date"]))

if __name__ == "__main__":
    unittest.main(verbosity=2)
