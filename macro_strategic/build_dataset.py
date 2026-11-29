"""由 data/raw 原始快照构建宏观数据集（离线可复现，不联网）。

产物：
- data/macro_monthly.xlsx  月度/季度指标（含发布时刻与 available_from）
- data/macro_daily.xlsx    日频利率（含 available_from）
- data/macro_release_calendar.csv  发布日历
- data/macro_state_stage3.csv      3236 个交易日每日状态表
- data/macro_data_quality.csv      指标级质量记录

运行：python -m macro_strategic.build_dataset
"""
from __future__ import annotations

import bisect
import calendar as pycal
import datetime as dt
import hashlib
from pathlib import Path

import pandas as pd

from . import config
from .macro_loader import (CALENDAR_PATH, DAILY_PATH, MONTHLY_PATH, QUALITY_PATH,
                           STATE_PATH, load_panel, load_trading_calendar)

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "raw"

SOURCE_URL = {
    "pmi": "https://www.stats.gov.cn/sj/zxfb/",
    "cpi_yoy": "https://www.stats.gov.cn/sj/zxfb/",
    "ppi_yoy": "https://www.stats.gov.cn/sj/zxfb/",
    "industrial_yoy": "https://www.stats.gov.cn/sj/zxfb/",
    "retail_yoy": "https://www.stats.gov.cn/sj/zxfb/",
    "gdp_yoy": "https://www.stats.gov.cn/sj/zxfb/",
    "m2_yoy": "http://www.pbc.gov.cn/diaochatongjisi/116219/index.html",
    "sf_flow_12m_yoy": "http://www.pbc.gov.cn/diaochatongjisi/116219/index.html",
    "m2_gdp_ratio": "https://www.stats.gov.cn/sj/zxfb/",
    "lpr_1y": "https://www.chinamoney.org.cn/chinese/bklpr/",
    "lpr_1y_chg_12m": "https://www.chinamoney.org.cn/chinese/bklpr/",
    "shibor_3m": "https://www.chinamoney.com.cn/chinese/bkshibor/",
    "shibor_3m_chg_60d": "https://www.chinamoney.com.cn/chinese/bkshibor/",
    "fdr007": "https://www.chinamoney.com.cn/english/bmkfrr/",
}

_CAL: list[dt.date] = []
_CAL_SET: set[dt.date] = set()


# ---------------------------------------------------------------------------
# 期间与发布时刻
# ---------------------------------------------------------------------------
def _month_period(x) -> str:
    s = str(x).strip()
    if s.endswith(".0"):
        s = s[:-2]
    if "年" in s:
        y, rest = s.split("年")
        m = rest.replace("月份", "").replace("月", "")
        return f"{int(y)}-{int(m):02d}"
    if len(s) == 6 and s.isdigit():
        return f"{s[:4]}-{s[4:]}"
    raise ValueError(f"无法识别的月份：{x}")


def _quarter_period(x: str) -> str:
    y = int(str(x).split("年")[0])
    tail = str(x).split("第")[1].split("季度")[0]
    q = int(tail.split("-")[-1])
    return f"{y}-Q{q}"


def _period_end(period: str, freq: str) -> dt.date:
    if freq == "Q":
        y, q = period.split("-Q")
        m = int(q) * 3
        return dt.date(int(y), m, pycal.monthrange(int(y), m)[1])
    y, m = (int(x) for x in period.split("-")[:2])
    return dt.date(y, m, pycal.monthrange(y, m)[1])


def _add_months(year: int, month: int, k: int) -> tuple[int, int]:
    idx = year * 12 + (month - 1) + k
    return idx // 12, idx % 12 + 1


def _publish_dt(indicator: str, period: str, freq: str | None = None) -> tuple[dt.datetime, str]:
    """返回 (发布时刻, 规则来源)，规则来源 ∈ verified_actual / fallback_rule。"""
    freq = freq or config.INDICATORS[indicator]["freq"]
    end = _period_end(period, freq)
    rule = config.FALLBACK_RULE[indicator]
    verified = config.VERIFIED_RELEASES.get(indicator, {}).get(period)
    if verified:
        d = dt.date.fromisoformat(verified)
        return dt.datetime.combine(d, dt.time(rule["hour"], rule["minute"])), "verified_actual"
    if rule["day"] == "month_end":
        # PMI 固定于当月最后一日 09:30 发布，属官方固定日程而非保守兜底
        return dt.datetime.combine(end, dt.time(rule["hour"], rule["minute"])), "standing_schedule"
    y, m = _add_months(end.year, end.month, rule["month_offset"])
    day = min(int(rule["day"]), pycal.monthrange(y, m)[1])
    return dt.datetime(y, m, day, rule["hour"], rule["minute"]), "fallback_rule"


def _available_from(publish: dt.datetime) -> dt.date:
    """发布时刻 ≤ 当日 15:00 且当日为交易日 → 当日；否则顺延至下一交易日。

    超出矩阵末日的发布顺延到发布日次日（不在交易日历内，故永远不会被 as_of 取到）。
    """
    d = publish.date()
    same_day = publish.time() <= dt.time(config.CUTOFF_HOUR, 0)
    if same_day and d in _CAL_SET:
        return d
    target = d if same_day else d + dt.timedelta(days=1)
    j = bisect.bisect_left(_CAL, target)
    if j < len(_CAL):
        return _CAL[j]
    return target


# ---------------------------------------------------------------------------
# 解析
# ---------------------------------------------------------------------------
def _rows_monthly(df: pd.DataFrame, indicator: str, period_col: str, value_col: str,
                  unit: str | None = None, freq: str = "M",
                  rule_key: str | None = None) -> list[dict]:
    """rule_key：发布规则参照的指标键（内部中间量如 m2_level 借用 m2_yoy 的发布规则）。"""
    rule_key = rule_key or indicator
    freq = config.INDICATORS[rule_key]["freq"]
    out = []
    for _, r in df.iterrows():
        val = pd.to_numeric(r[value_col], errors="coerce")
        if pd.isna(val):
            continue
        period = _month_period(r[period_col])
        pub, rule = _publish_dt(rule_key, period, freq)
        out.append(dict(
            indicator=indicator, period=period, freq=freq,
            observation_date=_period_end(period, freq), value=float(val),
            unit=unit or config.INDICATORS[indicator]["unit"],
            publish_datetime=pub, available_from=_available_from(pub),
            rule=rule, source="official",
        ))
    return out


def _rows_gdp(df: pd.DataFrame) -> list[dict]:
    out = []
    for _, r in df.iterrows():
        val = pd.to_numeric(r["国内生产总值-同比增长"], errors="coerce")
        level = pd.to_numeric(r["国内生产总值-绝对值"], errors="coerce")
        if pd.isna(val):
            continue
        period = _quarter_period(r["季度"])
        pub, rule = _publish_dt("gdp_yoy", period)
        out.append(dict(
            indicator="gdp_yoy", period=period, freq="Q",
            observation_date=_period_end(period, "Q"), value=float(val), unit="percent",
            publish_datetime=pub, available_from=_available_from(pub),
            rule=rule, source="official", gdp_level=float(level) if not pd.isna(level) else None,
        ))
    return out


def _rows_daily(df: pd.DataFrame, indicator: str, date_col: str, value_col: str) -> list[dict]:
    rule = config.FALLBACK_RULE[indicator]
    out, seen = [], set()
    for _, r in df.iterrows():
        val = pd.to_numeric(r[value_col], errors="coerce")
        if pd.isna(val):
            continue
        d = pd.to_datetime(r[date_col]).date()
        if d in seen:
            continue
        seen.add(d)
        pub = dt.datetime.combine(d, dt.time(rule["hour"], rule["minute"]))
        out.append(dict(
            indicator=indicator, period=d.isoformat(), freq="D",
            observation_date=d, value=float(val), unit="percent",
            publish_datetime=pub, available_from=_available_from(pub),
            rule="standing_schedule", source="official",
        ))
    return out


# ---------------------------------------------------------------------------
# 派生指标
# ---------------------------------------------------------------------------
def _gdp_single_quarter(gdp_rows: list[dict]) -> tuple[dict[str, float], dict[str, dt.date]]:
    """累计值 → 单季值（亿元）；返回 (单季值, 各季度可得日)。"""
    levels = {r["period"]: r for r in gdp_rows}
    out: dict[str, float] = {}
    avail: dict[str, dt.date] = {}
    for period, r in sorted(levels.items()):
        y, q = period.split("-Q")
        q = int(q)
        if r["gdp_level"] is None:
            continue
        if q == 1:
            out[period] = r["gdp_level"]
        else:
            prev = levels.get(f"{y}-Q{q - 1}")
            if prev is None or prev["gdp_level"] is None:
                continue
            out[period] = r["gdp_level"] - prev["gdp_level"]
        avail[period] = r["available_from"]
    return out, avail


def _derive_m2_gdp_ratio(m2_level: list[dict], gdp_single: dict[str, float],
                         gdp_avail: dict[str, dt.date], gdp_rows: list[dict]) -> list[dict]:
    m2 = {r["period"]: r for r in m2_level}
    gdp_pub = {r["period"]: r["publish_datetime"] for r in gdp_rows}
    out = []
    for period, gdp_4q_last in gdp_single.items():
        y, q = period.split("-Q")
        m2_period = f"{y}-{int(q) * 3:02d}"
        m = m2.get(m2_period)
        if m is None:
            continue
        qidx = int(y) * 4 + int(q) - 1
        need = [f"{(qidx - k) // 4}-Q{(qidx - k) % 4 + 1}" for k in range(4)]
        if any(p not in gdp_single for p in need):
            continue
        gdp_4q = sum(gdp_single[p] for p in need)
        if gdp_4q <= 0 or m["value"] <= 0:
            continue
        avail = max([m["available_from"]] + [gdp_avail[p] for p in need])
        pub = max([m["publish_datetime"]] + [gdp_pub[p] for p in need])
        out.append(dict(
            indicator="m2_gdp_ratio", period=period, freq="Q",
            observation_date=_period_end(period, "Q"), value=round(m["value"] / gdp_4q, 4),
            unit="ratio", publish_datetime=pub, available_from=avail,
            rule="fallback_rule", source="official",
        ))
    return out


def _derive_sf_12m(sf_flow: list[dict]) -> list[dict]:
    flows = sorted(sf_flow, key=lambda r: r["period"])
    if len(flows) < 24:
        return []
    out = []
    for i in range(23, len(flows)):
        idx = [int(r["period"][:4]) * 12 + int(r["period"][5:]) - 1 for r in flows[i - 23:i + 1]]
        if idx != list(range(idx[0], idx[0] + 24)):
            continue
        cur = sum(r["value"] for r in flows[i - 11:i + 1])
        base = sum(r["value"] for r in flows[i - 23:i - 11])
        if base <= 0:
            continue
        out.append(dict(
            indicator="sf_flow_12m_yoy", period=flows[i]["period"], freq="M",
            observation_date=flows[i]["observation_date"],
            value=round((cur / base - 1) * 100, 4), unit="percent",
            publish_datetime=flows[i]["publish_datetime"],
            available_from=flows[i]["available_from"],
            rule=flows[i]["rule"], source="official",
        ))
    return out


def _derive_rate_changes(daily: list[dict], calendar: list[dt.date]) -> list[dict]:
    """交易日面板前向填充后计算变化量（bp）。

    LPR 为报价利率，跨月沿用属正常；SHIBOR 为日频报价，底层报价超过 10 天视为断档、不计算。
    派生值在观测日当天即可得，因此 available_from = observation_date。
    """
    out = []
    specs = (("lpr_1y", "lpr_1y_chg_12m", "days", 365, None),
             ("shibor_3m", "shibor_3m_chg_60d", "td", 60, 10))
    for src, name, mode, k, max_gap in specs:
        rows = sorted([r for r in daily if r["indicator"] == src], key=lambda r: r["available_from"])
        if not rows:
            continue
        avails = [r["available_from"] for r in rows]
        for i, d in enumerate(calendar):
            j_src = bisect.bisect_right(avails, d) - 1
            if j_src < 0:
                continue
            a_now = rows[j_src]["available_from"]
            if max_gap is not None and (d - a_now).days > max_gap:
                continue
            j = (bisect.bisect_right(calendar, d - dt.timedelta(days=k)) - 1) if mode == "days" else (i - k)
            if j < 0:
                continue
            j_prev = bisect.bisect_right(avails, calendar[j]) - 1
            if j_prev < 0:
                continue
            if max_gap is not None and (calendar[j] - rows[j_prev]["available_from"]).days > max_gap:
                continue
            out.append(dict(
                indicator=name, period=d.isoformat(), freq="D", observation_date=d,
                value=round((rows[j_src]["value"] - rows[j_prev]["value"]) * 100, 4), unit="bp",
                publish_datetime=dt.datetime.combine(d, dt.time(15, 0)),
                available_from=d, rule="standing_schedule", source="official",
            ))
    return out


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------
def build() -> dict:
    global _CAL, _CAL_SET
    _CAL = load_trading_calendar()
    _CAL_SET = set(_CAL)

    def rd(name: str) -> pd.DataFrame:
        return pd.read_csv(RAW / name, encoding="utf-8-sig")

    pmi, cpi, ppi = rd("pmi.csv"), rd("cpi.csv"), rd("ppi.csv")
    ind, ret, gdp = rd("industrial.csv"), rd("retail.csv"), rd("gdp.csv")
    m2, sf = rd("m2.csv"), rd("social_financing.csv")
    lpr, shibor, fdr = rd("lpr.csv"), rd("shibor.csv"), rd("fdr007.csv")

    monthly: list[dict] = []
    monthly += _rows_monthly(pmi, "pmi", "月份", "制造业-指数")
    monthly += _rows_monthly(cpi, "cpi_yoy", "月份", "全国-同比增长")
    monthly += _rows_monthly(ppi, "ppi_yoy", "月份", "当月同比增长")
    monthly += _rows_monthly(ind, "industrial_yoy", "月份", "同比增长")
    monthly += _rows_monthly(ret, "retail_yoy", "月份", "同比增长")
    monthly += _rows_monthly(m2, "m2_yoy", "月份", "货币和准货币(M2)-同比增长")
    gdp_rows = _rows_gdp(gdp)
    monthly += [{k: v for k, v in r.items() if k != "gdp_level"} for r in gdp_rows]

    # 派生用的中间量（不落底稿）
    m2_level = _rows_monthly(m2, "m2_level", "月份", "货币和准货币(M2)-数量(亿元)",
                             unit="亿元", rule_key="m2_yoy")
    sf_flow = _rows_monthly(sf, "sf_flow", "月份", "社会融资规模增量",
                            unit="亿元", rule_key="m2_yoy")

    gdp_single, gdp_avail = _gdp_single_quarter(gdp_rows)
    monthly += _derive_m2_gdp_ratio(m2_level, gdp_single, gdp_avail, gdp_rows)
    monthly += _derive_sf_12m(sf_flow)

    daily: list[dict] = []
    daily += _rows_daily(lpr, "lpr_1y", "日期", "1年期LPR")
    daily += _rows_daily(shibor, "shibor_3m", "报告日", "利率")
    daily += _rows_daily(fdr, "fdr007", "date", "FDR007")
    daily += _derive_rate_changes(list(daily), _CAL)

    keep_from = dt.date(2012, 1, 1)  # 保留窗口外历史用于差分/均线
    monthly = [r for r in monthly if r["observation_date"] >= keep_from]
    daily = [r for r in daily if r["observation_date"] >= keep_from]

    md = _dedupe(pd.DataFrame(monthly))
    dd = _dedupe(pd.DataFrame(daily))
    _validate(md, dd)

    with pd.ExcelWriter(MONTHLY_PATH, engine="openpyxl") as w:
        md.to_excel(w, sheet_name="月度指标", index=False)
    with pd.ExcelWriter(DAILY_PATH, engine="openpyxl") as w:
        dd.to_excel(w, sheet_name="日频指标", index=False)

    cal_df = md[["indicator", "period", "observation_date", "publish_datetime",
                 "available_from", "rule", "source"]].copy()
    cal_df["source_url"] = cal_df["indicator"].map(SOURCE_URL).fillna("")
    cal_df = cal_df.sort_values(["indicator", "period"])
    cal_df.to_csv(CALENDAR_PATH, index=False, encoding="utf-8-sig")

    panel = load_panel(_CAL)
    from . import macro_state
    state = pd.DataFrame([macro_state.build_row(panel, d) for d in _CAL])
    state.to_csv(STATE_PATH, index=False, encoding="utf-8-sig")

    hashes = {
        "monthly": _content_sha(md), "daily": _content_sha(dd),
        "state": _sha(STATE_PATH), "calendar": _sha(CALENDAR_PATH),
    }
    _quality(md, dd, state, hashes).to_csv(QUALITY_PATH, index=False, encoding="utf-8-sig")

    return {
        "monthly_rows": len(md), "daily_rows": len(dd), "state_rows": len(state),
        "calendar_rows": len(cal_df),
        # 内容哈希（对 DataFrame 的规范化 CSV 计算），避免 xlsx 压缩包时间戳导致哈希每日变化
        "sha_monthly": hashes["monthly"], "sha_daily": hashes["daily"],
        "sha_state": hashes["state"], "sha_calendar": hashes["calendar"],
    }


def _dedupe(df: pd.DataFrame) -> pd.DataFrame:
    dup = df[df.duplicated(subset=["indicator", "period"], keep=False)]
    if len(dup):
        conflict = dup.groupby(["indicator", "period"])["value"].nunique()
        if (conflict > 1).any():
            raise ValueError(f"同一指标同一期间出现不同取值（违反首发布值冻结）：\n"
                             f"{conflict[conflict > 1].head()}")
    df = df.drop_duplicates(subset=["indicator", "period"], keep="last")
    return df.sort_values(["indicator", "observation_date"]).reset_index(drop=True)


def _validate(md: pd.DataFrame, dd: pd.DataFrame) -> None:
    for name, df in (("monthly", md), ("daily", dd)):
        bad = df[df["available_from"] < df["observation_date"]]
        if len(bad):
            raise ValueError(f"{name} 存在 available_from 早于 observation_date：\n{bad.head()}")
        if df["value"].isna().any():
            raise ValueError(f"{name} 存在空值")
        dup = df.duplicated(subset=["indicator", "period"]).sum()
        if dup:
            raise ValueError(f"{name} 存在重复期间 {dup} 条")
        unknown = set(df["indicator"]) - set(config.INDICATORS)
        # m2_level / sf_flow 为内部中间量，不会写入底稿，所以这里应当为空
        if unknown:
            raise ValueError(f"{name} 出现未登记指标：{unknown}")


def _quality(md: pd.DataFrame, dd: pd.DataFrame, state: pd.DataFrame,
             hashes: dict | None = None) -> pd.DataFrame:
    rows = []
    for df, label in ((md, "月度/季度"), (dd, "日频")):
        for ind, g in df.groupby("indicator"):
            g = g.sort_values("observation_date")
            rows.append({
                "indicator": ind, "freq": label, "rows": len(g),
                "first_observation": g["observation_date"].min().isoformat(),
                "last_observation": g["observation_date"].max().isoformat(),
                "verified_actual_rows": int((g["rule"] == "verified_actual").sum()),
                "fallback_rule_rows": int((g["rule"] == "fallback_rule").sum()),
                "note": "" if (g["rule"] == "fallback_rule").sum() == 0
                        else "未逐期取证的期间按官方窗口上界兜底，只会推迟可得时点",
            })
    vc = state["strategic_status"].value_counts().to_dict()
    rows.append({
        "indicator": "__state_table__", "freq": "交易日", "rows": len(state),
        "first_observation": state["as_of_date"].iloc[0],
        "last_observation": state["as_of_date"].iloc[-1],
        "verified_actual_rows": int((state["quality_flag"] == "verified").sum()),
        "fallback_rule_rows": int((state["quality_flag"] == "fallback_rule").sum()),
        "note": "strategic_status 分布：" + str(vc),
    })
    if hashes:
        rows.append({
            "indicator": "__hashes__", "freq": "内容哈希", "rows": 0,
            "first_observation": "", "last_observation": "",
            "verified_actual_rows": 0, "fallback_rule_rows": 0,
            "note": ("月度底稿内容哈希 " + hashes["monthly"] +
                     "；日频底稿内容哈希 " + hashes["daily"] +
                     "；状态表 " + hashes["state"] + "；发布日历 " + hashes["calendar"] +
                     "（xlsx 为容器格式，哈希按规范化 CSV 内容计算，可跨机器复现）"),
        })
    return pd.DataFrame(rows)


def _sha(p: Path) -> str:
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()[:12]


def _content_sha(df: pd.DataFrame) -> str:
    """按规范化 CSV 内容计算哈希（与写入时间无关，可跨机器复现）。"""
    data = df.to_csv(index=False, lineterminator="\n").encode("utf-8")
    return hashlib.sha256(data).hexdigest()[:12]


if __name__ == "__main__":
    for k, v in build().items():
        print(f"{k:16s} {v}")
