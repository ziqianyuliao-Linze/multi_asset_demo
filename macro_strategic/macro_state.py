"""战略层状态识别与 strategic 证据装配（内部审计 + 对外接口共用一套实现）。

- 内部四个维度（增长/通胀/政策/流动性）+ 投资钟复合状态：中文/英文枚举，仅用于审计与回测分组；
- 对外只输出事实证据 `state_context.strategic = {status, evidence[]}`，不传状态标签。

所有取值都经过 available_from ≤ as_of 过滤（点可得），并做陈旧检查。
"""
from __future__ import annotations

import bisect
import datetime as dt

from . import config
from .macro_loader import MacroPanel, Vintage


# ---------------------------------------------------------------------------
# 证据装配
# ---------------------------------------------------------------------------
def collect_evidence(panel: MacroPanel, as_of: dt.date) -> dict:
    """返回 {'evidence': [Vintage], 'missing': [...], 'stale': [...],
             'window_insufficient': [...], 'not_started': [...]}"""
    evidence: list[Vintage] = []
    missing: list[str] = []
    stale: list[str] = []
    window: list[str] = []
    not_started: list[str] = []
    for key, spec in config.INDICATORS.items():
        if not spec.get("enabled", True):
            continue
        v, reason = panel.evidence_for(key, as_of)
        if reason == "":
            evidence.append(v)  # type: ignore[arg-type]
        elif reason == "not_started":
            not_started.append(key)
        elif reason == "window_insufficient":
            window.append(key)
        elif reason == "stale":
            stale.append(key)
        else:
            missing.append(key)
    order = list(config.INDICATORS)
    evidence.sort(key=lambda v: order.index(v.indicator))
    return {"evidence": evidence, "missing": missing, "stale": stale,
            "window_insufficient": window, "not_started": not_started}


def strategic_status(evidence: list[Vintage]) -> str:
    """ok = 核心指标齐全；partial = 有证据但核心不全；missing = 无任何证据。"""
    if not evidence:
        return "missing"
    present = {v.indicator for v in evidence}
    return "ok" if all(k in present for k in config.CORE_INDICATORS) else "partial"


# ---------------------------------------------------------------------------
# 内部状态识别（v1，阈值见 config）
# ---------------------------------------------------------------------------
def _position(calendar: list[dt.date], d: dt.date) -> int:
    return bisect.bisect_right(calendar, d) - 1


def _value_n_trading_days_ago(panel: MacroPanel, indicator: str, as_of: dt.date, n: int) -> float | None:
    pos = _position(panel.calendar, as_of)
    if pos - n < 0:
        return None
    v = panel.latest(indicator, panel.calendar[pos - n])
    return v.value if v else None


def _value_days_ago(panel: MacroPanel, indicator: str, as_of: dt.date, days: int) -> float | None:
    target = as_of - dt.timedelta(days=days)
    v = panel.latest(indicator, target)
    return v.value if v else None


def growth_state(panel: MacroPanel, as_of: dt.date) -> dict:
    pmi = panel.latest("pmi", as_of)
    if pmi is None:
        return {"state": "uncertain", "score": None, "detail": {"reason": "pmi 缺失"}}
    c1 = 1 if pmi.value >= config.TH_PMI_HIGH else (-1 if pmi.value <= config.TH_PMI_LOW else 0)
    d_pmi = panel.delta_periods("pmi", as_of, 3)
    c2 = 0
    if d_pmi is not None:
        c2 = 1 if d_pmi >= config.TH_PMI_DELTA else (-1 if d_pmi <= -config.TH_PMI_DELTA else 0)
    d_ind = panel.delta_periods("industrial_yoy", as_of, 3)
    c3 = 0
    if d_ind is not None:
        c3 = 1 if d_ind >= config.TH_INDUSTRIAL_DELTA else (-1 if d_ind <= -config.TH_INDUSTRIAL_DELTA else 0)
    score = c1 + c2 + c3
    state = "扩张" if score >= 2 else ("收缩" if score <= -2 else "中性")
    return {
        "state": state,
        "score": score,
        "detail": {"c1": c1, "c2": c2, "c3": c3,
                   "d_pmi_3m": None if d_pmi is None else round(d_pmi, 4),
                   "d_industrial_3m": None if d_ind is None else round(d_ind, 4)},
    }


def inflation_state(panel: MacroPanel, as_of: dt.date) -> dict:
    cpi = panel.latest("cpi_yoy", as_of)
    if cpi is None:
        return {"state": "uncertain", "detail": {"reason": "cpi 缺失"}}
    d_cpi = panel.delta_periods("cpi_yoy", as_of, 3)
    if d_cpi is None:
        state = "uncertain"
    elif d_cpi >= config.TH_CPI_DELTA:
        state = "rising"
    elif d_cpi <= -config.TH_CPI_DELTA:
        state = "falling"
    else:
        state = "stable"
    level = "high" if cpi.value >= config.TH_CPI_HIGH else ("low" if cpi.value < config.TH_CPI_LOW else "moderate")
    return {"state": state, "detail": {"cpi_yoy": cpi.value,
                                       "d_cpi_3m": None if d_cpi is None else round(d_cpi, 4),
                                       "cpi_level": level}}


def policy_state(panel: MacroPanel, as_of: dt.date) -> dict:
    now = panel.latest("lpr_1y", as_of)
    ago = _value_days_ago(panel, "lpr_1y", as_of, config.POLICY_WINDOW_DAYS)
    if now is None or ago is None:
        return {"state": "uncertain", "detail": {"reason": "lpr 或其 90 天前值缺失"}}
    chg_bp = round((now.value - ago) * 100, 4)
    state = "easing" if chg_bp < 0 else ("tightening" if chg_bp > 0 else "neutral")
    return {"state": state, "detail": {"lpr_1y": now.value, "chg_90d_bp": chg_bp}}


def liquidity_state(panel: MacroPanel, as_of: dt.date) -> dict:
    now = panel.latest("shibor_3m", as_of)
    ago = _value_n_trading_days_ago(panel, "shibor_3m", as_of, 20)
    if now is None or ago is None:
        return {"state": "uncertain", "detail": {"reason": "shibor 或其 20 个交易日前值缺失"}}
    chg_bp = round((now.value - ago) * 100, 4)
    state = "ample" if chg_bp <= -config.TH_LIQUIDITY_DELTA else ("tight" if chg_bp >= config.TH_LIQUIDITY_DELTA else "neutral")
    return {"state": state, "detail": {"shibor_3m": now.value, "chg_20d_bp": chg_bp}}


def composite_regime(growth: dict, inflation: dict) -> str:
    if growth["state"] == "uncertain" or inflation["state"] == "uncertain":
        return "uncertain"
    pmi = growth["detail"].get("pmi_value")
    score = growth["score"]
    expanding = (score is not None and score > 0) or (score == 0 and (pmi is None or pmi >= 50.0))
    d_cpi = inflation["detail"].get("d_cpi_3m")
    if d_cpi is None:
        return "uncertain"
    if expanding and d_cpi > 0:
        return "过热"
    if expanding and d_cpi <= 0:
        return "复苏"
    if (not expanding) and d_cpi > 0:
        return "滞胀"
    return "衰退"


def identify(panel: MacroPanel, as_of: dt.date) -> dict:
    g = growth_state(panel, as_of)
    i = inflation_state(panel, as_of)
    p = policy_state(panel, as_of)
    l = liquidity_state(panel, as_of)
    pmi = panel.latest("pmi", as_of)
    if pmi is not None:
        g["detail"]["pmi_value"] = pmi.value
    return {
        "growth": g,
        "inflation": i,
        "policy": p,
        "liquidity": l,
        "composite_regime": composite_regime(g, i),
    }


# ---------------------------------------------------------------------------
# 每日状态行（写 data/macro_state_stage3.csv）
# ---------------------------------------------------------------------------
def build_row(panel: MacroPanel, as_of: dt.date) -> dict:
    ev = collect_evidence(panel, as_of)
    evidence = ev["evidence"]
    dims = identify(panel, as_of)
    release_date = max((v.available_from for v in evidence), default=None)
    if release_date is not None and release_date > as_of:
        raise AssertionError(f"release_date {release_date} 晚于 as_of {as_of}")
    used_rules = {v.rule for v in evidence if v.rule in ("verified_actual", "fallback_rule")}
    row = {
        "as_of_date": as_of.isoformat(),
        "macro_state": dims["growth"]["state"],
        "inflation_state": dims["inflation"]["state"],
        "policy_state": dims["policy"]["state"],
        "liquidity_state": dims["liquidity"]["state"],
        "composite_regime": dims["composite_regime"],
        "release_date": release_date.isoformat() if release_date else "",
        "missing": ";".join(ev["missing"]),
        "stale": ";".join(ev["stale"]),
        "insufficient_window": ";".join(ev["window_insufficient"]),
        "strategic_status": strategic_status(evidence),
        "evidence_count": len(evidence),
        "growth_score": dims["growth"]["score"] if dims["growth"]["score"] is not None else "",
        "quality_flag": "fallback_rule" if "fallback_rule" in used_rules else "verified",
    }
    return row
