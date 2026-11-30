"""回测引擎单元测试（不依赖真数据）：

    python -m unittest discover -s tests -v

2026-11-28 评审口径变更：交易费改为隐式方程求解、换手率除以 2V⁻、
账本字段与 interfaces.BacktestRecord 对齐、主实验取消 5%–60% 限仓。
本文件里对应的期望值已按新口径重算（原口径：cost=300.00、turnover=1,000,000）。
"""

import unittest

from backtest_engine import (CODES, WARM_START_DATE, InputError, lots_for,
                             max_affordable, run_backtest, summarize,
                             summarize_formal)
from interfaces.data_schema import BacktestRecord

DATES = ["2026-01-05", "2026-01-06", "2026-01-07", "2026-01-08", "2026-01-09"]
RETS = {
    "510300": [0.0, 0.01, -0.01, 0.02, 0.0],
    "511010": [0.0, 0.001, 0.0, 0.001, 0.0],
    "518880": [0.0, -0.01, 0.02, -0.01, 0.0],
}
PLAN = {"2026-01-05": {"510300": 0.40, "511010": 0.30, "518880": 0.30},
        "2026-01-08": {"510300": 0.50, "511010": 0.25, "518880": 0.25}}
PRICES = {"2026-01-05": {"510300": 4.00, "511010": 100.0, "518880": 8.00},
          "2026-01-06": {"510300": 4.04, "511010": 100.1, "518880": 7.92},
          "2026-01-07": {"510300": 4.00, "511010": 100.0, "518880": 8.08},
          "2026-01-08": {"510300": 4.08, "511010": 100.2, "518880": 8.00},
          "2026-01-09": {"510300": 4.08, "511010": 100.2, "518880": 8.00}}


# 暖启动建仓日（首个交易日 2026-01-05 之前）的收盘价，与首日价格故意不同，
# 这样用错价格（拿 2026-01-05 建仓）会立刻被份额与净值断言抓出来。
WARM_DATE = "2026-01-02"
WARM_PRICES = dict(PRICES)
WARM_PRICES[WARM_DATE] = {"510300": 3.80, "511010": 99.0, "518880": 7.80}


class TestContinuous(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.led = run_backtest(RETS, PLAN, DATES, mode="continuous")
        cls.rows = cls.led.rows

    def test_01_建仓日扣掉隐式交易费(self):
        # F = 0.0003 × (1,000,000 − F)  =>  F = 300 / 1.0003
        self.assertAlmostEqual(self.rows[0]["ending_nav"], 999700.089973008, places=6)
        self.assertAlmostEqual(self.rows[0]["cost_amount"], 300 / 1.0003, places=6)
        # 换手率 = Σ|Trade| / (2V⁻) = (1,000,000 − F) / 2,000,000
        self.assertAlmostEqual(self.rows[0]["turnover"], 0.5 / 1.0003, places=12)
        self.assertAlmostEqual(self.rows[0]["net_return"], -300 / 1.0003 / 1e6, places=12)

    def test_02_第二天只看收益不再收费(self):
        self.assertAlmostEqual(self.rows[1]["ending_nav"], 1000999.700089973, places=6)
        self.assertAlmostEqual(self.rows[1]["gross_return"], 0.0013, places=12)
        self.assertAlmostEqual(self.rows[1]["cost_amount"], 0.0, places=12)
        self.assertAlmostEqual(self.rows[1]["turnover"], 0.0, places=12)

    def test_03_调仓日换手等于成交额除以二倍成交前净值(self):
        r = self.rows[3]
        self.assertAlmostEqual(r["turnover"], 0.095467232990, places=10)
        self.assertAlmostEqual(r["ending_nav"], 1008109.901519544, places=5)
        # 费用与换手率的恒等关系：F = rate × 2V⁻ × turnover
        self.assertAlmostEqual(r["cost_amount"],
                               r["turnover"] * 2 * r["pre_trade_nav"] * 0.0003, places=9)

    def test_04_净值等于市值加现金(self):
        for r in self.rows:
            self.assertAlmostEqual(r["ending_nav"],
                                   r["pre_trade_nav"] - r["cost_amount"], places=9)
            self.assertAlmostEqual(r["gross_return"],
                                   r["pre_trade_nav"] / r["beginning_nav"] - 1, places=12)

    def test_05_调仓后权重等于目标(self):
        # 2026-01-08 收盘调仓，01-09 开盘（收益发生前）的权重就是目标权重
        for c, w in PLAN["2026-01-08"].items():
            self.assertAlmostEqual(self.rows[4]["actual_weights"][c], w, places=12)

    def test_06_不调仓的日子没有成本(self):
        self.assertAlmostEqual(self.rows[1]["cost_amount"] + self.rows[2]["cost_amount"], 0.0,
                               places=12)

    def test_07_汇总字段齐全(self):
        s = summarize(self.led)
        for k in ("days", "final_nav", "total_return", "annual_vol", "max_drawdown", "total_cost"):
            self.assertIn(k, s)
        self.assertEqual(s["days"], 5)

    def test_08_账本列与BacktestRecord一致(self):
        row = self.led.to_rows()[0]
        self.assertEqual(set(row), set(BacktestRecord.__annotations__))
        self.assertNotIn("trade_amount", row)
        self.assertIsInstance(row["asset_returns"], dict)
        self.assertIsInstance(row["actual_weights"], dict)
        self.assertIsInstance(row["effective_budget"], dict)


class TestLots(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.led = run_backtest(RETS, {"2026-01-05": PLAN["2026-01-05"]}, DATES,
                               prices=PRICES, mode="lots")
        cls.rows = cls.led.rows

    def test_09_现金不够就少买一手(self):
        self.assertAlmostEqual(self.rows[0]["cost_amount"], 299.76, places=2)
        self.assertAlmostEqual(self.rows[0]["ending_nav"], 999700.24, places=2)

    def test_10_持仓是整百份(self):
        shares = self.rows[0]["shares"]
        self.assertEqual(shares["510300"], 100000)
        self.assertEqual(shares["511010"], 3000)
        self.assertEqual(shares["518880"], 37400)
        for r in self.rows:
            for c in CODES:
                self.assertEqual(r["shares"][c] % 100, 0)

    def test_11_取整函数(self):
        self.assertEqual(lots_for(400000, 4.00), 100000)
        self.assertEqual(lots_for(299999, 8.00), 37400)
        self.assertEqual(lots_for(7.99, 8.00), 0)
        self.assertEqual(max_affordable(8.00, 400.0, 100), 0)
        self.assertEqual(max_affordable(8.00, 1000.0, 100), 100)


class TestInput(unittest.TestCase):
    def test_12_口径不对必须报错(self):
        with self.assertRaises(InputError):          # 权重合计不为 1
            run_backtest(RETS, {"2026-01-05": {"510300": 0.7, "511010": 0.2, "518880": 0.2}},
                         DATES)
        with self.assertRaises(InputError):          # 调仓日不在交易日历
            run_backtest(RETS, {"2026-01-09": PLAN["2026-01-08"]}, DATES[:-1], mode="continuous")
        with self.assertRaises(InputError):          # lots 模式缺价格
            run_backtest(RETS, PLAN, DATES, mode="lots")
        with self.assertRaises(InputError):          # 负数权重
            run_backtest(RETS, {"2026-01-05": {"510300": -0.1, "511010": 0.55, "518880": 0.55}},
                         DATES)

    def test_13_截断样本不改变历史(self):
        full = run_backtest(RETS, PLAN, DATES, mode="continuous")
        part = run_backtest({c: RETS[c][:2] for c in CODES},
                            {"2026-01-05": PLAN["2026-01-05"]}, DATES[:2], mode="continuous")
        for i in range(2):
            self.assertAlmostEqual(full.rows[i]["ending_nav"], part.rows[i]["ending_nav"],
                                   places=9)


class TestBounds(unittest.TestCase):
    def test_14_主实验不设五到六十的限制(self):
        plan = {"2026-01-05": {"510300": 0.70, "511010": 0.20, "518880": 0.10}}
        led = run_backtest(RETS, plan, DATES, mode="continuous")
        self.assertAlmostEqual(led.rows[0]["actual_weights"]["510300"], 0.0)  # 收益前为空仓
        self.assertGreater(led.rows[0]["cost_amount"], 0)

    def test_15_稳健性实验可以显式开限仓(self):
        plan = {"2026-01-05": {"510300": 0.70, "511010": 0.20, "518880": 0.10}}
        with self.assertRaises(InputError):
            run_backtest(RETS, plan, DATES, mode="continuous", bounds=(0.05, 0.60))


class TestFormalSummary(unittest.TestCase):
    def test_16_归一化起点与首次费用(self):
        led = run_backtest(RETS, PLAN, DATES, mode="continuous",
                           warm_start={"510300": 1 / 3, "511010": 1 / 3, "518880": 1 / 3})
        s = summarize_formal(led, start=DATES[0])
        self.assertAlmostEqual(s["start_nav"], 1.0, places=12)
        self.assertAlmostEqual(s["end_nav"], led.rows[-1]["ending_nav"] / led.rows[0]["pre_trade_nav"],
                               places=12)
        self.assertAlmostEqual(s["days"], len(DATES), places=12)

    def test_17_夏普扣除年化无风险利率(self):
        led = run_backtest(RETS, PLAN, DATES, mode="continuous",
                           warm_start={"510300": 1 / 3, "511010": 1 / 3, "518880": 1 / 3})
        s = summarize_formal(led, start=DATES[0])
        self.assertAlmostEqual(s["risk_free_annual"], 0.015, places=12)
        self.assertLess(s["sharpe"], summarize(led)["sharpe"] or 1e9)


class TestWarmStartLots(unittest.TestCase):
    """评审第 2、6 条：lots + warm_start 要初始化 shares，且按建仓日收盘价建仓。

    建仓日默认 2013-07-29（WARM_START_DATE），不是首个交易日 2013-07-30。
    本组用 WARM_DATE=2026-01-02 建仓、2026-01-05 起承接收益。
    """

    @classmethod
    def setUpClass(cls):
        cls.warm = {c: 1 / 3 for c in CODES}
        cls.led = run_backtest(RETS, {"2026-01-08": PLAN["2026-01-08"]}, DATES,
                               prices=WARM_PRICES, mode="lots",
                               warm_start=cls.warm, warm_start_date=WARM_DATE)
        cls.rows = cls.led.rows

    def test_18_按建仓日收盘价整手建仓(self):
        first = self.rows[0]
        shares = first["shares"]
        # 每个资产 333,333.33 元，按 2026-01-02 收盘价整手买入：
        # 3.80 → 87,700 份；99.0 → 3,300 份；7.80 → 42,700 份
        self.assertEqual(shares["510300"], 87700)
        self.assertEqual(shares["511010"], 3300)
        self.assertEqual(shares["518880"], 42700)
        for c in CODES:
            self.assertEqual(shares[c] % 100, 0)
        self.assertEqual(first["cost_amount"], 0.0)     # 暖启动不收建仓费
        self.assertEqual(self.led.meta["warm_start_date"], WARM_DATE)

    def test_19_首个交易日按当日价格承接收益(self):
        first = self.rows[0]
        self.assertEqual(first["date"], DATES[0])
        self.assertEqual(first["beginning_nav"], 1_000_000.0)
        # 建仓日市值 993,020（333,260 + 326,700 + 333,060），剩余现金 6,980；
        # 首个交易日按 4.00 / 100.0 / 8.00 重算市值 1,022,400，加现金 = 1,029,380
        self.assertAlmostEqual(first["pre_trade_nav"], 1_029_380.0, places=6)
        self.assertAlmostEqual(first["ending_nav"], 1_029_380.0, places=6)
        self.assertAlmostEqual(first["net_return"], 0.02938, places=10)
        for r in self.rows:
            self.assertGreater(r["pre_trade_nav"], 0.0)
            self.assertGreater(r["ending_nav"], 0.0)

    def test_20_暖启动lots后续调仓正常成交(self):
        trade = [r for r in self.rows if r["date"] == "2026-01-08"][0]
        self.assertGreater(trade["cost_amount"], 0.0)
        self.assertGreater(trade["turnover"], 0.0)
        for c in CODES:
            self.assertEqual(trade["shares"][c] % 100, 0)


class TestWarmStartDate(unittest.TestCase):
    """评审第 6 条：不能用首个交易日价格代替建仓日价格。"""

    def test_24_默认建仓日就是2013_07_29且缺价必须报错(self):
        self.assertEqual(WARM_START_DATE, "2013-07-29")
        warm = {c: 1 / 3 for c in CODES}
        # PRICES 只有交易日价格，没有 2013-07-29 → 必须报错，不能退用首日价格
        with self.assertRaises(InputError) as ctx:
            run_backtest(RETS, {"2026-01-08": PLAN["2026-01-08"]}, DATES,
                         prices=PRICES, mode="lots", warm_start=warm)
        self.assertIn("2013-07-29", str(ctx.exception))

    def test_25_建仓日晚于首个交易日必须报错(self):
        warm = {c: 1 / 3 for c in CODES}
        with self.assertRaises(InputError):
            run_backtest(RETS, {"2026-01-08": PLAN["2026-01-08"]}, DATES,
                         prices=WARM_PRICES, mode="lots", warm_start=warm,
                         warm_start_date="2026-01-06")


class TestBudgetWithoutWarmStart(unittest.TestCase):
    """评审第 3 条：无 warm_start、首期又没给 budget 时不能输出三个 0 的预算。"""

    def test_21_无暖启动且首期无预算按等权起步(self):
        led = run_backtest(RETS,
                           {"2026-01-05": {"weights": PLAN["2026-01-05"], "budget": None}},
                           DATES, mode="continuous")
        for r in led.rows:
            for c in CODES:
                self.assertAlmostEqual(r["effective_budget"][c], 1 / 3, places=12)
                self.assertGreater(r["effective_budget"][c], 0.0)
        for row in led.to_holdings_rows():
            for c in CODES:
                self.assertAlmostEqual(row["budget_" + c], 1 / 3, places=12)

    def test_22_后续某期给出预算即覆盖等权(self):
        budget = {"510300": 0.50, "511010": 0.30, "518880": 0.20}
        led = run_backtest(RETS,
                           {"2026-01-05": {"weights": PLAN["2026-01-05"], "budget": None},
                            "2026-01-08": {"weights": PLAN["2026-01-08"], "budget": budget}},
                           DATES, mode="continuous")
        rows = {r["date"]: r for r in led.rows}
        for c in CODES:
            self.assertAlmostEqual(rows["2026-01-05"]["effective_budget"][c], 1 / 3, places=12)
            self.assertAlmostEqual(rows["2026-01-08"]["effective_budget"][c], budget[c], places=12)
            self.assertAlmostEqual(rows["2026-01-09"]["effective_budget"][c], budget[c], places=12)


class TestFormalFirstMonth(unittest.TestCase):
    """评审第 4 条：首月胜率不含 start 日成交前的市场收益。"""

    def test_23_首月只用归一化后的首日收益(self):
        dates = ["2026-01-05", "2026-01-06", "2026-01-07"]
        rets = {c: [0.10, 0.0, 0.0] for c in CODES}
        warm = {c: 1 / 3 for c in CODES}
        led = run_backtest(rets, {dates[0]: warm}, dates, rate=0.0,
                           mode="continuous", warm_start=warm)
        first = led.rows[0]
        self.assertAlmostEqual(first["net_return"], 0.10, places=12)
        self.assertAlmostEqual(first["ending_nav"] / first["pre_trade_nav"] - 1.0, 0.0, places=12)
        s = summarize_formal(led, start=dates[0])
        self.assertAlmostEqual(s["total_return"], 0.0, places=12)
        self.assertEqual(s["monthly_win_rate"], 0.0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
