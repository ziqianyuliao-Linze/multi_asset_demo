"""宏观数据读取、交易日历与点可得（point-in-time）查询。

运行期只读本地文件，不联网：
- data/macro_monthly.xlsx  月度/季度指标（含 available_from）
- data/macro_daily.xlsx    日频利率（含 available_from）
"""
from __future__ import annotations

import bisect
import datetime as dt
import hashlib
from dataclasses import dataclass
from pathlib import Path

import pandas as pd

from . import config

ROOT = Path(__file__).resolve().parents[1]
MONTHLY_PATH = ROOT / "data" / "macro_monthly.xlsx"
DAILY_PATH = ROOT / "data" / "macro_daily.xlsx"
CALENDAR_PATH = ROOT / "data" / "macro_release_calendar.csv"
STATE_PATH = ROOT / "data" / "macro_state_stage3.csv"
QUALITY_PATH = ROOT / "data" / "macro_data_quality.csv"


# ---------------------------------------------------------------------------
# 交易日历：直接用冻结矩阵的日期列，保证 3236 行严格一致
# ---------------------------------------------------------------------------
def load_trading_calendar(path: str | Path | None = None) -> list[dt.date]:
    xlsx = Path(path) if path else ROOT / config.RETURNS_XLSX
    df = pd.read_excel(xlsx, sheet_name=config.RETURNS_SHEET, engine="openpyxl")
    dates = [dt.date.fromisoformat(s) for s in df["日期"].astype(str).str.slice(0, 10)]
    if len(dates) != config.RETURNS_ROWS:
        raise ValueError(f"交易日历行数 {len(dates)} != 冻结口径 {config.RETURNS_ROWS}")
    if dates[0].isoformat() != config.RETURNS_START or dates[-1].isoformat() != config.RETURNS_END:
        raise ValueError(f"交易日历区间异常：{dates[0]} ~ {dates[-1]}")
    if dates != sorted(dates) or len(set(dates)) != len(dates):
        raise ValueError("交易日历非严格递增或含重复日期")
    return dates


def calendar_sha256_12(path: str | Path | None = None) -> str:
    xlsx = Path(path) if path else ROOT / config.RETURNS_XLSX
    h = hashlib.sha256(Path(xlsx).read_bytes()).hexdigest()
    return h[:12]


# ---------------------------------------------------------------------------
# 单指标时间序列（按 available_from 升序，支持 as-of 二分查找）
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class Vintage:
    indicator: str
    period: str
    observation_date: dt.date
    value: float
    unit: str
    available_from: dt.date
    rule: str
    source: str

    def as_evidence(self) -> dict:
        return {
            "name": self.indicator,
            "value": self.value,
            "unit": self.unit,
            "observation_date": self.observation_date.isoformat(),
            "available_date": self.available_from.isoformat(),
            "source": self.source,
        }


class _Series:
    """一个指标的 vintage 序列；avail 必须随 period 单调不减。"""

    def __init__(self, rows: list[Vintage]):
        rows = sorted(rows, key=lambda v: (v.available_from, v.observation_date))
        self.rows = rows
        self._avail = [v.available_from for v in rows]
        self._by_period = {v.period: v for v in rows}

    def latest(self, as_of: dt.date) -> Vintage | None:
        i = bisect.bisect_right(self._avail, as_of) - 1
        return self.rows[i] if i >= 0 else None

    def at_period(self, period: str) -> Vintage | None:
        return self._by_period.get(period)

    def latest_usable(self, as_of: dt.date, stale_days: int) -> tuple[Vintage | None, str]:
        """返回 (vintage, 不可用原因)。

        原因 ∈ {'', 'not_started', 'window_insufficient', 'stale', 'absent'}：
        - not_started：该指标在 as_of 时尚未开始发布；
        - window_insufficient：指标已有数据，但 as_of 之前尚无可用观测（如差分窗口不够）；
        - stale：有观测但超出陈旧阈值；
        - absent：序列中完全没有 as_of 之前的观测。
        """
        ind = self.rows[0].indicator if self.rows else ""
        start = config.INDICATORS.get(ind, {}).get("enabled_from")
        if start and as_of < dt.date.fromisoformat(start):
            return None, "not_started"
        v = self.latest(as_of)
        if v is None:
            if self.rows and self.rows[0].available_from > as_of:
                return None, "window_insufficient"
            return None, "absent"
        age = (as_of - v.observation_date).days
        if age > stale_days:
            return v, "stale"
        return v, ""


class MacroPanel:
    def __init__(self, monthly: pd.DataFrame, daily: pd.DataFrame, calendar: list[dt.date]):
        self.calendar = calendar
        self.series: dict[str, _Series] = {}
        self.freq: dict[str, str] = {}
        for df in (monthly, daily):
            for ind, grp in df.groupby("indicator", sort=False):
                rows = [
                    Vintage(
                        indicator=ind,
                        period=str(r.period),
                        observation_date=_as_date(r.observation_date),
                        value=float(r.value),
                        unit=str(r.unit),
                        available_from=_as_date(r.available_from),
                        rule=str(r.rule),
                        source=str(r.source),
                    )
                    for r in grp.itertuples(index=False)
                ]
                self.series[ind] = _Series(rows)
                self.freq[ind] = str(grp["freq"].iloc[0])

    # -- 查询 ---------------------------------------------------------------
    def latest(self, indicator: str, as_of: dt.date) -> Vintage | None:
        s = self.series.get(indicator)
        return s.latest(as_of) if s else None

    def evidence_for(self, indicator: str, as_of: dt.date) -> tuple[Vintage | None, str]:
        s = self.series.get(indicator)
        if s is None:
            return None, "absent"
        stale = config.INDICATORS.get(indicator, {}).get("stale_days")
        if stale is None:
            stale = config.STALE_DAYS[self.freq[indicator]]
        return s.latest_usable(as_of, stale)

    def delta_periods(self, indicator: str, as_of: dt.date, k: int) -> float | None:
        """最新可得期间与 k 期前之差（月度 k=3 即 3 个月，季度 k=1 即 1 个季度）。

        与 evidence 同口径：最新一期若已超出陈旧阈值，返回 None（不拿过期值算趋势）。
        """
        s = self.series.get(indicator)
        if s is None:
            return None
        stale = config.INDICATORS.get(indicator, {}).get("stale_days")
        if stale is None:
            stale = config.STALE_DAYS[self.freq[indicator]]
        v, reason = s.latest_usable(as_of, stale)
        if v is None or reason != "":
            return None
        p0 = _period_index(v.period, self.freq[indicator])
        prev = s.at_period(_index_period(p0 - k, self.freq[indicator]))
        if prev is None:
            return None
        # 前值必须同样在 as_of 前可得，否则视为不可用（防未来）
        if prev.available_from > as_of:
            return None
        return v.value - prev.value


def _as_date(x) -> dt.date:
    if isinstance(x, dt.date):
        return x
    return dt.date.fromisoformat(str(x)[:10])


def _period_index(period: str, freq: str) -> int:
    if freq == "Q":
        y, q = period.split("-Q")
        return int(y) * 4 + int(q) - 1
    y, m = period.split("-")[:2]
    return int(y) * 12 + int(m) - 1


def _index_period(idx: int, freq: str) -> str:
    if freq == "Q":
        return f"{idx // 4}-Q{idx % 4 + 1}"
    return f"{idx // 12}-{idx % 12 + 1:02d}"


# ---------------------------------------------------------------------------
# 载入
# ---------------------------------------------------------------------------
def load_panel(calendar: list[dt.date] | None = None) -> MacroPanel:
    cal = calendar if calendar is not None else load_trading_calendar()
    monthly = pd.read_excel(MONTHLY_PATH, sheet_name="月度指标", engine="openpyxl")
    daily = pd.read_excel(DAILY_PATH, sheet_name="日频指标", engine="openpyxl")
    for df in (monthly, daily):
        df["observation_date"] = pd.to_datetime(df["observation_date"]).dt.date
        df["available_from"] = pd.to_datetime(df["available_from"]).dt.date
        df["period"] = df["period"].astype(str)
        df["indicator"] = df["indicator"].astype(str)
        df["value"] = pd.to_numeric(df["value"], errors="coerce")
    return MacroPanel(monthly, daily, cal)


def load_release_calendar() -> pd.DataFrame:
    return pd.read_csv(CALENDAR_PATH, encoding="utf-8-sig")


def load_state_table() -> pd.DataFrame:
    return pd.read_csv(STATE_PATH, encoding="utf-8-sig")


def load_quality() -> pd.DataFrame:
    return pd.read_csv(QUALITY_PATH, encoding="utf-8-sig")
