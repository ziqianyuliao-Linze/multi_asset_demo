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


if __name__ == "__main__":
    unittest.main(verbosity=2)
