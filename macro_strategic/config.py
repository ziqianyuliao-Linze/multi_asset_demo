"""战略层（宏观）指标配置：单位、发布规则、防未来参数、状态识别阈值。

修改任何阈值或规则都必须同步 docs/stage3_macro_interface_requirements.md，
并在 TEST_REPORT 里重跑测试（指标口径是论文可复现性的一部分）。
"""
from __future__ import annotations

import datetime as dt

# ---------------------------------------------------------------------------
# 1. 指标清单
# ---------------------------------------------------------------------------
# tier: core = 决定 strategic.status 的核心指标；optional = 有则进 evidence、缺失只记 missing；
#       derived = 由 core/optional 计算的派生事实（变化、比例）。
INDICATORS: dict[str, dict] = {
    "pmi": dict(label="制造业PMI", unit="index", tier="core", freq="M", enabled_from="2008-01-31",
                stale_days=50),
    "cpi_yoy": dict(label="CPI同比", unit="percent", tier="core", freq="M", enabled_from="2008-01-31"),
    "ppi_yoy": dict(label="PPI同比", unit="percent", tier="optional", freq="M", enabled_from="2006-01-31"),
    "industrial_yoy": dict(label="规模以上工业增加值同比", unit="percent", tier="optional", freq="M", enabled_from="2008-02-29"),
    "retail_yoy": dict(label="社会消费品零售总额同比", unit="percent", tier="optional", freq="M", enabled_from="2008-01-31"),
    "gdp_yoy": dict(label="GDP累计同比（初步核算）", unit="percent", tier="optional", freq="Q", enabled_from="2006-03-31"),
    "m2_yoy": dict(label="M2同比", unit="percent", tier="core", freq="M", enabled_from="2008-01-31"),
    "sf_flow_12m_yoy": dict(label="社融增量12个月滚动同比", unit="percent", tier="optional", freq="M", enabled_from="2016-12-31"),
    "lpr_1y": dict(label="1年期LPR", unit="percent", tier="core", freq="D",
                   enabled_from="2013-10-25", stale_days=40,
                   stale_note="LPR 每月20日重新报价，沿用期最长约31天，故按40天判陈旧"),
    "shibor_3m": dict(label="3个月SHIBOR", unit="percent", tier="optional", freq="D", enabled_from="2006-10-08"),
    "fdr007": dict(label="银银间7天回购定盘利率FDR007", unit="percent", tier="optional", freq="D", enabled_from="2025-11-27"),
    "lpr_1y_chg_12m": dict(label="1年期LPR近12个月变化", unit="bp", tier="derived", freq="D", enabled_from="2014-10-25"),
    "shibor_3m_chg_60d": dict(label="3个月SHIBOR近60个交易日变化", unit="bp", tier="derived", freq="D", enabled_from="2006-10-08"),
    "m2_gdp_ratio": dict(label="M2/滚动四季度GDP", unit="ratio", tier="derived", freq="Q", enabled_from="2008-03-31"),
    # 预留位：7天逆回购操作利率目前无稳定公开历史接口，开启前不得以估计值填充。
    "policy_rate": dict(label="7天逆回购操作利率", unit="percent", tier="core",
                        freq="D", enabled_from="2015-01-22", enabled=False),
}

CORE_INDICATORS = [k for k, v in INDICATORS.items() if v["tier"] == "core" and v.get("enabled", True)]

UNIT_ENUM = ("percent", "index", "bp", "ratio")
SOURCE_ENUM = ("official", "media", "synthetic")
STATUS_ENUM = ("ok", "partial", "missing")

# ---------------------------------------------------------------------------
# 2. 时点规则
# ---------------------------------------------------------------------------
CUTOFF_HOUR = 15  # 当日 15:00 前发布算当日可得（A 股收盘口径）
# 陈旧阈值：月度 50 天（略高于"月末→次月中发布"的自然间隔 46 天，避免假阳性；
# 真正缺一个月时年龄 ≥60 天仍会被剔除）；季度 120 天（覆盖季后 20 日发布 + 一季）；日频 15 天。
STALE_DAYS = {"M": 50, "Q": 120, "D": 15}

# 保守兜底发布规则（只推迟、不提前；来源取证缺失时使用并打标 fallback_rule）
FALLBACK_RULE = {
    "pmi": dict(month_offset=0, day="month_end", hour=9, minute=30),
    "cpi_yoy": dict(month_offset=1, day=14, hour=9, minute=30),
    "ppi_yoy": dict(month_offset=1, day=14, hour=9, minute=30),
    "industrial_yoy": dict(month_offset=1, day=19, hour=10, minute=0),
    "retail_yoy": dict(month_offset=1, day=19, hour=10, minute=0),
    "gdp_yoy": dict(month_offset=1, day=21, hour=10, minute=0),
    "m2_yoy": dict(month_offset=1, day=15, hour=17, minute=30),
    "sf_flow_12m_yoy": dict(month_offset=1, day=15, hour=17, minute=30),
    "lpr_1y": dict(month_offset=0, day=20, hour=9, minute=0),
    "shibor_3m": dict(month_offset=0, day="same_day", hour=11, minute=0),
    "fdr007": dict(month_offset=0, day="same_day", hour=11, minute=30),
}

# 已核实实际发布日（2026 年官方日程表 + 官媒带时刻报道，来源见文档附录B）
# 键为数据所属期间，值为实际发布日；未列出的期间走 FALLBACK_RULE。
VERIFIED_RELEASES: dict[str, dict[str, str]] = {
    "cpi_yoy": {
        "2025-12": "2026-01-09", "2026-01": "2026-02-11", "2026-02": "2026-03-09",
        "2026-03": "2026-04-10", "2026-04": "2026-05-11", "2026-05": "2026-06-10",
        "2026-06": "2026-07-09", "2026-07": "2026-08-09", "2026-08": "2026-09-09",
        "2026-09": "2026-10-14", "2026-10": "2026-11-09",
    },
    "ppi_yoy": {
        "2025-12": "2026-01-09", "2026-01": "2026-02-11", "2026-02": "2026-03-09",
        "2026-03": "2026-04-10", "2026-04": "2026-05-11", "2026-05": "2026-06-10",
        "2026-06": "2026-07-09", "2026-07": "2026-08-09", "2026-08": "2026-09-09",
        "2026-09": "2026-10-14", "2026-10": "2026-11-09",
    },
    "industrial_yoy": {
        "2025-12": "2026-01-19", "2026-01": "2026-03-16", "2026-02": "2026-03-16",
        "2026-03": "2026-04-16", "2026-04": "2026-05-18", "2026-05": "2026-06-16",
        "2026-06": "2026-07-15", "2026-07": "2026-08-17", "2026-08": "2026-09-15",
        "2026-09": "2026-10-19", "2026-10": "2026-11-16",
    },
    "retail_yoy": {
        "2025-12": "2026-01-19", "2026-01": "2026-03-16", "2026-02": "2026-03-16",
        "2026-03": "2026-04-16", "2026-04": "2026-05-18", "2026-05": "2026-06-16",
        "2026-06": "2026-07-15", "2026-07": "2026-08-17", "2026-08": "2026-09-15",
        "2026-09": "2026-10-19", "2026-10": "2026-11-16",
    },
    "gdp_yoy": {"2026-Q3": "2026-10-20"},
    "m2_yoy": {"2026-04": "2026-05-14", "2026-08": "2026-09-14", "2026-09": "2026-10-14"},
}

# ---------------------------------------------------------------------------
# 3. 状态识别阈值（内部审计与回测分组使用，不进模型输入）
# ---------------------------------------------------------------------------
TH_PMI_HIGH = 50.5
TH_PMI_LOW = 49.5
TH_PMI_DELTA = 0.5          # 3 个月变化，指数点
TH_INDUSTRIAL_DELTA = 0.5   # 3 个月变化，pp
TH_CPI_DELTA = 0.3          # 3 个月变化，pp
TH_CPI_HIGH = 3.0           # 水平，%
TH_CPI_LOW = 1.0
POLICY_WINDOW_DAYS = 90     # 政策维度观察窗
TH_LIQUIDITY_DELTA = 20.0   # 20 个交易日变化，bp

# 宏观内部枚举（中文，与3号市场状态英文枚举命名空间隔离）
MACRO_STATES = ("扩张", "中性", "收缩", "uncertain")
INFLATION_STATES = ("rising", "stable", "falling", "uncertain")
POLICY_STATES = ("easing", "neutral", "tightening", "uncertain")
LIQUIDITY_STATES = ("ample", "neutral", "tight", "uncertain")
COMPOSITE_REGIMES = ("复苏", "过热", "滞胀", "衰退", "uncertain")

# 统一收益率矩阵（冻结，只读）
RETURNS_XLSX = "data/unified_returns.xlsx"
RETURNS_SHEET = "日收益率矩阵"
RETURNS_SHA256_12 = "c8ae2dad3039"
RETURNS_ROWS = 3236
RETURNS_START = "2013-07-30"
RETURNS_END = "2026-11-20"


def parse_date(value: str) -> dt.date:
    return dt.date.fromisoformat(value)
