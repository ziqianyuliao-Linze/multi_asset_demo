"""第三阶段 2号宏观/战略层模块独立测试（标准库 unittest + pandas）。

运行（仓库根目录）：python tests/test_macro_strategic.py
覆盖：矩阵 3236 行对齐与 2013-07-29 归属澄清、strategic 契约（status/evidence 六字段）、
unit/source/status 枚举、value 有限数值、available_date ≤ as_of 全区间防未来、
observation_date ≤ available_date、同日发布 15:00 截断、陈旧剔除、窗口不足、
partial/missing 语义、严格日期、派生指标独立复算（LPR 12M、SHIBOR 60D、M2/GDP、社融12M）。
"""
from __future__ import annotations

import datetime as dt
import json
import math
import sys
import unittest
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from macro_strategic import config, macro_interface as mi, macro_state  # noqa: E402
from macro_strategic.macro_loader import (MacroPanel, load_panel,  # noqa: E402
                                          load_quality, load_release_calendar,
                                          load_trading_calendar)

SAMPLE_AS_OF = "2026-11-20"
SAMPLE_JSON = ROOT / "macro_strategic" / "examples" / f"strategic_{SAMPLE_AS_OF}.json"


def _evidence_map(payload: dict) -> dict[str, dict]:
    return {e["name"]: e for e in payload["strategic"]["evidence"]}


class TestCalendarAlignment(unittest.TestCase):
    """交易日历与统一收益率矩阵严格一致（3236 行，2013-07-30 起）。"""

    def test_calendar_is_frozen_matrix(self):
        cal = load_trading_calendar()
        self.assertEqual(len(cal), 3236)
        self.assertEqual(cal[0], dt.date(2013, 7, 30))
        self.assertEqual(cal[-1], dt.date(2026, 11, 20))
        self.assertNotIn(dt.date(2013, 7, 29), set(cal), "2013-07-29 不属于正式矩阵，不得出现在交易日历")

    def test_state_table_rows_and_order(self):
        st = mi.get_state_table()
        cal = [d.isoformat() for d in load_trading_calendar()]
        self.assertEqual(len(st), 3236)
        self.assertEqual(list(st["as_of_date"]), cal, "每日状态表必须与矩阵逐日同序同值")
        self.assertEqual(st["as_of_date"].duplicated().sum(), 0)

    def test_release_date_never_after_as_of(self):
        st = mi.get_state_table()
        for _, r in st.iterrows():
            if r["release_date"]:
                self.assertLessEqual(r["release_date"], r["as_of_date"], r["as_of_date"])


class TestStrategicContract(unittest.TestCase):
    """state_context.strategic = {status, evidence[]}，不新增并行 macro 字段。"""

    @classmethod
    def setUpClass(cls):
        cls.payload = mi.get_strategic_context(SAMPLE_AS_OF)

    def test_top_level_keys(self):
        self.assertEqual(set(self.payload), {"strategic"})
        self.assertEqual(set(self.payload["strategic"]), {"status", "evidence"})

    def test_no_state_labels_leak_into_payload(self):
        text = json.dumps(self.payload, ensure_ascii=False)
        for key in ("macro_state", "inflation_state", "policy_state",
                    "liquidity_state", "composite_regime", "growth_score"):
            self.assertNotIn(key, text)
        for label in ("扩张", "收缩", "中性", "复苏", "过热", "滞胀", "衰退"):
            self.assertNotIn(label, text)

    def test_status_enum(self):
        self.assertIn(self.payload["strategic"]["status"], config.STATUS_ENUM)

    def test_evidence_fields_exactly_six(self):
        allowed = {"name", "value", "unit", "observation_date", "available_date", "source"}
        for e in self.payload["strategic"]["evidence"]:
            self.assertEqual(set(e), allowed, e["name"])

    def test_evidence_names_registered_and_unique(self):
        names = [e["name"] for e in self.payload["strategic"]["evidence"]]
        self.assertEqual(len(names), len(set(names)))
        for n in names:
            self.assertIn(n, config.INDICATORS)

    def test_value_is_finite_number(self):
        for e in self.payload["strategic"]["evidence"]:
            self.assertIsInstance(e["value"], (int, float), e["name"])
            self.assertFalse(isinstance(e["value"], bool), e["name"])
            self.assertTrue(math.isfinite(e["value"]), e["name"])

    def test_unit_and_source_enum(self):
        for e in self.payload["strategic"]["evidence"]:
            self.assertIn(e["unit"], config.UNIT_ENUM, e["name"])
            self.assertIn(e["source"], config.SOURCE_ENUM, e["name"])

    def test_unit_matches_indicator_config(self):
        for e in self.payload["strategic"]["evidence"]:
            self.assertEqual(e["unit"], config.INDICATORS[e["name"]]["unit"], e["name"])

    def test_dates_are_strict_iso(self):
        import re
        for e in self.payload["strategic"]["evidence"]:
            for k in ("observation_date", "available_date"):
                self.assertRegex(e[k], re.compile(r"^\d{4}-\d{2}-\d{2}$"))
                dt.date.fromisoformat(e[k])  # 非法日历日直接抛错

    def test_evidence_order_is_config_order(self):
        order = list(config.INDICATORS)
        names = [e["name"] for e in self.payload["strategic"]["evidence"]]
        self.assertEqual(names, sorted(names, key=order.index))


class TestNoLookahead(unittest.TestCase):
    """全区间逐日断言：任何 evidence 的 available_date 不得晚于 as_of。"""

    @classmethod
    def setUpClass(cls):
        cls.cal = load_trading_calendar()

    def test_all_trading_days_point_in_time(self):
        bad = []
        for d in self.cal:
            as_of = d.isoformat()
            for e in mi.get_strategic_context(as_of)["strategic"]["evidence"]:
                if e["available_date"] > as_of or e["observation_date"] > e["available_date"]:
                    bad.append((as_of, e["name"], e["observation_date"], e["available_date"]))
        self.assertEqual(bad, [], f"发现未来数据泄漏：{bad[:5]}")

    def test_cpi_release_gate(self):
        """2026-10 CPI 官方 11-09 发布：11-06 只能用 9 月值，11-09 起切到 10 月值。"""
        self.assertEqual(_evidence_map(mi.get_strategic_context("2026-11-06"))["cpi_yoy"]["observation_date"],
                         "2026-09-30")
        self.assertEqual(_evidence_map(mi.get_strategic_context("2026-11-09"))["cpi_yoy"]["observation_date"],
                         "2026-10-31")

    def test_after_close_release_shifts_to_next_trading_day(self):
        """M2 傍晚发布：11-13 仍为 9 月值，11-16（下一交易日）才用 10 月值。"""
        self.assertEqual(_evidence_map(mi.get_strategic_context("2026-11-13"))["m2_yoy"]["observation_date"],
                         "2026-09-30")
        self.assertEqual(_evidence_map(mi.get_strategic_context("2026-11-16"))["m2_yoy"]["observation_date"],
                         "2026-10-31")

    def test_pmi_month_end_release_shift(self):
        """2026-10 PMI 于 10-31（周六）发布，10-30 收盘时不可得，11-02 可得。"""
        self.assertEqual(_evidence_map(mi.get_strategic_context("2026-10-30"))["pmi"]["observation_date"],
                         "2026-09-30")
        self.assertEqual(_evidence_map(mi.get_strategic_context("2026-11-02"))["pmi"]["observation_date"],
                         "2026-10-31")

    def test_same_day_lpr_available_at_close(self):
        """LPR 20 日 09:00 发布，早于收盘，当日可得。"""
        self.assertEqual(_evidence_map(mi.get_strategic_context(SAMPLE_AS_OF))["lpr_1y"]["observation_date"],
                         SAMPLE_AS_OF)

    def test_release_date_equals_max_available(self):
        st = mi.get_state_table().set_index("as_of_date")
        for as_of in ("2014-11-28", "2020-03-31", "2026-11-20"):
            ev = mi.get_strategic_context(as_of)["strategic"]["evidence"]
            self.assertEqual(max(e["available_date"] for e in ev), st.loc[as_of, "release_date"], as_of)


class TestStatusSemantics(unittest.TestCase):
    """ok / partial / missing 的判定只依赖核心指标是否齐备，不依赖状态标签。"""

    def test_partial_when_core_missing(self):
        # 2013-07-30：LPR 2013-10-25 才启动，核心指标不全但仍有大量证据
        payload = mi.get_strategic_context("2013-07-30")
        self.assertEqual(payload["strategic"]["status"], "partial")
        self.assertGreater(len(payload["strategic"]["evidence"]), 0)
        self.assertNotIn("lpr_1y", _evidence_map(payload))

    def test_ok_on_sample(self):
        self.assertEqual(mi.get_strategic_context(SAMPLE_AS_OF)["strategic"]["status"], "ok")

    def test_status_function_pure(self):
        p = load_panel()
        d = dt.date.fromisoformat(SAMPLE_AS_OF)
        ev = macro_state.collect_evidence(p, d)["evidence"]
        self.assertEqual(macro_state.strategic_status(ev), "ok")
        self.assertEqual(macro_state.strategic_status([]), "missing")
        core_only_one = [v for v in ev if v.indicator == "pmi"]
        self.assertEqual(macro_state.strategic_status(core_only_one), "partial")

    def test_missing_status_has_empty_evidence(self):
        empty = pd.DataFrame({c: [] for c in
                              ["indicator", "period", "freq", "observation_date", "value",
                               "unit", "publish_datetime", "available_from", "rule", "source"]})
        panel = MacroPanel(empty, empty, load_trading_calendar())
        ev = macro_state.collect_evidence(panel, dt.date(2026, 11, 20))
        self.assertEqual(ev["evidence"], [])
        self.assertEqual(macro_state.strategic_status(ev["evidence"]), "missing")


class TestStaleAndWindow(unittest.TestCase):
    """陈旧与窗口不足必须显式记录，不得静默进 evidence。"""

    def test_stale_series_excluded(self):
        payload = mi.get_strategic_context(SAMPLE_AS_OF)
        names = set(_evidence_map(payload))
        self.assertNotIn("sf_flow_12m_yoy", names, "社融仅到 2026-04，距 as_of 超 45 天应剔除")
        self.assertIn("sf_flow_12m_yoy", mi.get_macro_record(SAMPLE_AS_OF)["stale"])

    def test_insufficient_window_listed_separately(self):
        st = mi.get_state_table().set_index("as_of_date")
        self.assertEqual(st.loc["2013-07-30", "insufficient_window"], "shibor_3m_chg_60d")
        self.assertTrue(pd.isna(st.loc["2013-07-30", "missing"]) or st.loc["2013-07-30", "missing"] == "")

    def test_lpr_not_treated_as_stale_between_quotes(self):
        """LPR 每月报价，两次报价之间（如 11-09）不得判为缺失或陈旧。"""
        st = mi.get_state_table().set_index("as_of_date")
        for d in ("2026-11-09", "2026-11-13"):
            self.assertNotIn("lpr_1y", st.loc[d, "stale"], d)
            self.assertIn("lpr_1y", _evidence_map(mi.get_strategic_context(d)))


class TestStrictDate(unittest.TestCase):
    """as_of 严格 YYYY-MM-DD 且必须是共同交易日（沿用第二阶段语义）。"""

    def test_reject_bad_formats(self):
        for bad in ("2026-11-20 00:00:00", "2026/11/20", " 2026-11-20", "2026-1-20",
                    "20261120", "2026-13-01", "２０２６-11-20", 20261120, None, dt.date(2026, 11, 20)):
            with self.assertRaises(ValueError, msg=repr(bad)):
                mi.get_strategic_context(bad)  # type: ignore[arg-type]

    def test_reject_non_trading_day(self):
        for bad in ("2026-11-21", "2013-07-29", "2013-07-28"):
            with self.assertRaises(ValueError, msg=bad):
                mi.get_strategic_context(bad)


class TestDerivedMath(unittest.TestCase):
    """派生指标用独立公式复算，误差 < 1e-9。"""

    @classmethod
    def setUpClass(cls):
        cls.cal = load_trading_calendar()
        cls.daily = pd.read_excel(ROOT / "data" / "macro_daily.xlsx", sheet_name="日频指标", engine="openpyxl")
        cls.monthly = pd.read_excel(ROOT / "data" / "macro_monthly.xlsx", sheet_name="月度指标", engine="openpyxl")
        cls.ev = _evidence_map(mi.get_strategic_context(SAMPLE_AS_OF))

    def _level(self, indicator: str, date_str: str) -> float:
        rows = self.daily[(self.daily.indicator == indicator) &
                          (self.daily.observation_date.astype(str).str.slice(0, 10) <= date_str)]
        return float(rows.sort_values("observation_date").iloc[-1]["value"])

    def test_lpr_chg_12m(self):
        i = self.cal.index(dt.date(2026, 11, 20))
        target = self.cal[i] - dt.timedelta(days=365)
        j = max(k for k, d in enumerate(self.cal) if d <= target)
        expect = round((self._level("lpr_1y", "2026-11-20") - self._level("lpr_1y", self.cal[j].isoformat())) * 100, 2)
        self.assertAlmostEqual(self.ev["lpr_1y_chg_12m"]["value"], expect, places=9)

    def test_shibor_chg_60d(self):
        i = self.cal.index(dt.date(2026, 11, 20))
        base = self.cal[i - 60].isoformat()
        expect = round((self._level("shibor_3m", "2026-11-20") - self._level("shibor_3m", base)) * 100, 2)
        self.assertAlmostEqual(self.ev["shibor_3m_chg_60d"]["value"], expect, places=9)

    def test_m2_gdp_ratio(self):
        gdp = pd.read_csv(ROOT / "data" / "raw" / "gdp.csv", encoding="utf-8-sig")
        lv = {r["季度"]: r["国内生产总值-绝对值"] for _, r in gdp.iterrows()}
        q4_2025 = lv["2025年第1-4季度"] - lv["2025年第1-3季度"]
        q1 = lv["2026年第1季度"]
        q2 = lv["2026年第1-2季度"] - q1
        q3 = lv["2026年第1-3季度"] - lv["2026年第1-2季度"]
        m2 = pd.read_csv(ROOT / "data" / "raw" / "m2.csv", encoding="utf-8-sig")
        m2_sep = float(m2[m2["月份"] == "2026年09月份"]["货币和准货币(M2)-数量(亿元)"].iloc[0])
        expect = round(m2_sep / (q4_2025 + q1 + q2 + q3), 4)
        self.assertAlmostEqual(self.ev["m2_gdp_ratio"]["value"], expect, places=4)

    def test_sf_flow_12m_yoy(self):
        sf = pd.read_csv(ROOT / "data" / "raw" / "social_financing.csv", encoding="utf-8-sig")
        sf["p"] = sf["月份"].astype(str).str.replace(r"\.0$", "", regex=True)
        sf = sf.sort_values("p").reset_index(drop=True)
        i = sf.index[sf["p"] == "202604"][0]
        cur = sf.loc[i - 11:i, "社会融资规模增量"].sum()
        base = sf.loc[i - 23:i - 12, "社会融资规模增量"].sum()
        row = self.monthly[(self.monthly.indicator == "sf_flow_12m_yoy") &
                           (self.monthly.period == "2026-04")]
        self.assertAlmostEqual(float(row.iloc[0]["value"]), round((cur / base - 1) * 100, 4), places=4)

    def test_m2_gdp_ratio_plausible(self):
        """量纲自检：M2/滚动四季度 GDP 应在 1.5~3.5 之间（避免亿元/万亿元混用）。"""
        for v in self.monthly[self.monthly.indicator == "m2_gdp_ratio"]["value"]:
            self.assertTrue(1.5 <= float(v) <= 3.5, v)


class TestFilesAndFrozenSample(unittest.TestCase):
    """底稿、发布日历、质量记录与冻结样例的一致性。"""

    def test_release_calendar_schema(self):
        cal = load_release_calendar()
        for col in ("indicator", "period", "observation_date", "publish_datetime",
                    "available_from", "rule", "source", "source_url"):
            self.assertIn(col, cal.columns)
        self.assertTrue((cal["available_from"] >= cal["observation_date"]).all())
        self.assertTrue(set(cal["rule"]) <= {"verified_actual", "fallback_rule", "standing_schedule"})

    def test_quality_covers_all_indicators(self):
        q = load_quality()
        covered = set(q["indicator"]) - {"__state_table__"}
        self.assertTrue(set(config.INDICATORS) - {"policy_rate"} <= covered)

    def test_sample_json_matches_api(self):
        self.assertTrue(SAMPLE_JSON.exists(), "缺少 2026-11-20 样例文件")
        saved = json.loads(SAMPLE_JSON.read_text(encoding="utf-8"))
        self.assertEqual(saved, json.loads(json.dumps(mi.strategic_json(SAMPLE_AS_OF), ensure_ascii=False)),
                         "样例文件与接口输出不一致，需重新生成")

    def test_sample_serializable_strict(self):
        json.dumps(mi.strategic_json(SAMPLE_AS_OF), ensure_ascii=False, allow_nan=False)

    def test_no_shared_schema_mutation(self):
        """共享接口文件不在2号职责范围：不得存在被本模块改写的 stage3_schema。"""
        p = ROOT / "interfaces" / "stage3_schema.py"
        if p.exists():
            self.assertNotIn("macro_strategic", p.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
