# -*- coding: utf-8 -*-
"""正式历史回测·宏观数据覆盖检查（2号，只读核验，不改模块）。

在仓库根目录运行：python3 <本脚本> --repo <仓库路径> --out <输出目录>
复用 macro_strategic 自身加载链，输出 coverage_audit.json 供报告与统计表使用。
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from collections import Counter
from pathlib import Path


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    repo = Path(args.repo).resolve()
    out = Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    sys.path.insert(0, str(repo))

    import pandas as pd
    from macro_strategic import config
    from macro_strategic import macro_interface as mi
    from macro_strategic.macro_loader import (
        load_panel, load_release_calendar, load_state_table,
        load_trading_calendar, calendar_sha256_12,
    )

    R: dict = {}
    cal = load_trading_calendar(repo / "data/unified_returns.xlsx")
    panel = load_panel(cal)
    state = load_state_table()
    release = load_release_calendar()

    # ---------- E0. 矩阵对齐 ----------
    dates_iso = [d.isoformat() for d in cal]
    assert len(cal) == config.RETURNS_ROWS == 3236
    assert dates_iso[0] == config.RETURNS_START and dates_iso[-1] == config.RETURNS_END
    assert list(state["as_of_date"]) == dates_iso, "状态表与矩阵日期未逐行对齐"
    R["matrix"] = dict(rows=len(cal), start=dates_iso[0], end=dates_iso[-1],
                       sha256_12=calendar_sha256_12(repo / "data/unified_returns.xlsx"),
                       state_table_aligned=True)

    # ---------- A. 指标覆盖与缺失 ----------
    def month_range(p1: str, p2: str) -> list[str]:
        y1, m1 = int(p1[:4]), int(p1[5:7]); y2, m2 = int(p2[:4]), int(p2[5:7])
        return [f"{y:04d}-{m:02d}" for y in range(y1, y2 + 1)
                for m in range(1, 13) if (y, m) >= (y1, m1) and (y, m) <= (y2, m2)]

    def quarter_range(p1: str, p2: str) -> list[str]:
        outq = []
        for y in range(int(p1[:4]), int(p2[:4]) + 1):
            for q in range(1, 5):
                p = f"{y}-Q{q}"
                if p1 <= p <= p2:
                    outq.append(p)
        return outq

    indicators = []
    for ind, cfg in config.INDICATORS.items():
        if not cfg.get("enabled", True):
            indicators.append(dict(indicator=ind, tier=cfg["tier"], freq=cfg["freq"],
                                   enabled=False, note="预留未启用（无稳定公开历史接口）"))
            continue
        s = panel.series[ind]
        rows = s.rows
        periods = [v.period for v in rows]
        freq = panel.freq[ind]
        rec = dict(indicator=ind, label=cfg["label"], tier=cfg["tier"], freq=freq,
                   enabled=True, enabled_from=cfg["enabled_from"], n_vintages=len(rows),
                   first_period=periods[0], last_period=periods[-1],
                   first_observation=rows[0].observation_date.isoformat(),
                   last_observation=max(v.observation_date for v in rows).isoformat(),
                   first_available=min(v.available_from for v in rows).isoformat(),
                   last_available=max(v.available_from for v in rows).isoformat())
        if freq in ("M", "Q"):
            expect = month_range(periods[0], periods[-1]) if freq == "M" else quarter_range(periods[0], periods[-1])
            missing = [p for p in expect if p not in set(periods)]
            rec["expected_periods"] = len(expect)
            rec["missing_periods"] = missing
            rec["missing_count"] = len(missing)
            if ind in ("industrial_yoy", "retail_yoy"):
                janfeb = [p for p in missing if p[5:7] in ("01", "02")]
                rec["missing_janfeb_merged"] = len(janfeb)
                rec["missing_other"] = [p for p in missing if p not in janfeb]
        else:
            # 日频：与矩阵日历对照（LPR 为每月报价，单独处理）
            if ind == "lpr_1y":
                months = month_range(periods[0][:7], periods[-1][:7])
                have = {p[:7] for p in periods}
                rec["expected_periods"] = len(months)
                rec["missing_periods"] = [m for m in months if m not in have]
                rec["missing_count"] = len(rec["missing_periods"])
            else:
                d0 = rows[0].observation_date; d1 = max(v.observation_date for v in rows)
                expect_days = [d.isoformat() for d in cal if d0 <= d <= d1]
                have_days = {v.observation_date.isoformat() for v in rows}
                miss = [d for d in expect_days if d not in have_days]
                rec["expected_periods"] = len(expect_days)
                rec["missing_count"] = len(miss)
                rec["missing_periods"] = miss if len(miss) <= 40 else miss[:20] + ["…"]
                gaps = []
                prev = None
                for v in sorted(rows, key=lambda r: r.observation_date):
                    if prev and (v.observation_date - prev).days > 10:
                        gaps.append([prev.isoformat(), v.observation_date.isoformat(),
                                     (v.observation_date - prev).days])
                    prev = v.observation_date
                rec["gaps_gt10d"] = gaps
        indicators.append(rec)
    R["indicators"] = indicators

    # 社融原始流量覆盖（派生指标的上游）
    sf = pd.read_csv(repo / "data/raw/social_financing.csv")
    R["sf_raw"] = dict(rows=len(sf), columns=list(sf.columns)[:4])

    # ---------- B. 发布日历规则分布 ----------
    rule_stats = []
    for ind, grp in release.groupby("indicator"):
        c = Counter(grp["rule"])
        ver = grp[grp["rule"] == "verified_actual"]
        rule_stats.append(dict(indicator=ind, n_periods=len(grp),
                               verified_actual=c.get("verified_actual", 0),
                               standing_schedule=c.get("standing_schedule", 0),
                               fallback_rule=c.get("fallback_rule", 0),
                               verified_range=(f"{ver['period'].min()}~{ver['period'].max()}" if len(ver) else "")))
    R["release_rules"] = rule_stats
    R["release_calendar_rows"] = len(release)

    # ---------- C. 状态表统计 ----------
    sc = Counter(state["strategic_status"])
    partial = state[state["strategic_status"] == "partial"]
    def token_counts(col):
        c = Counter()
        for v in state[col].fillna(""):
            for t in str(v).split(";"):
                if t:
                    c[t] += 1
        return dict(c)
    ec = state["evidence_count"]
    first_by_count = {}
    for k in sorted(ec.unique()):
        first_by_count[int(k)] = state.loc[ec == k, "as_of_date"].iloc[0]
    R["state_stats"] = dict(
        status_counts=dict(sc),
        partial_range=[partial["as_of_date"].min(), partial["as_of_date"].max()] if len(partial) else None,
        evidence_count_min=int(ec.min()), evidence_count_max=int(ec.max()),
        first_date_by_evidence_count=first_by_count,
        stale_days_by_indicator=token_counts("stale"),
        insufficient_window_by_indicator=token_counts("insufficient_window"),
        missing_by_indicator=token_counts("missing"),
        release_date_le_asof=bool((state["release_date"] <= state["as_of_date"]).all()),
    )

    # ---------- D. 全区间防未来逐日复核 ----------
    bad = []
    n_ev = 0
    status_mismatch = []
    st_map = dict(zip(state["as_of_date"], state["strategic_status"]))
    for d in cal:
        iso = d.isoformat()
        sctx = mi.get_strategic_context(iso)["strategic"]
        if sctx["status"] != st_map[iso]:
            status_mismatch.append(iso)
        for e in sctx["evidence"]:
            n_ev += 1
            if e["available_date"] > iso or e["observation_date"] > e["available_date"]:
                bad.append([iso, e["name"], e["observation_date"], e["available_date"]])
    R["lookahead_audit"] = dict(days=len(cal), evidence_items=n_ev, violations=bad,
                                status_mismatch=status_mismatch)

    # ---------- E. 回测起点测算 ----------
    month_ends = []
    for i, d in enumerate(cal):
        if i == len(cal) - 1 or cal[i + 1].month != d.month:
            month_ends.append((d, i))
    first_idx500 = cal[500]
    feasible = [(d, i) for d, i in month_ends if i >= 500]
    s0, i0 = feasible[0]
    t0 = cal[i0 + 1]
    last_sig, last_i = [(d, i) for d, i in month_ends if i < len(cal) - 1][-1]
    last_trade = cal[last_i + 1]
    s0_ctx = mi.get_strategic_context(s0.isoformat())["strategic"]
    base_d = cal[i0 - 250]
    R["backtest_window"] = dict(
        guard_prior_obs=500, first_date_with_500_prior=first_idx500.isoformat(),
        covariance_window=250, groupD_base_date_at_first_signal=base_d.isoformat(),
        groupD_base_has_250_obs=(i0 - 250) >= 249,
        first_feasible_signal=s0.isoformat(), first_trade=t0.isoformat(),
        first_signal_index=i0,
        first_signal_status=s0_ctx["status"],
        first_signal_evidence=[e["name"] for e in s0_ctx["evidence"]],
        last_feasible_signal=last_sig.isoformat(), last_trade=last_trade.isoformat(),
        evaluation_end=dates_iso[-1],
        n_monthly_signals=len([1 for d, i in feasible if i < len(cal) - 1]),
        baseline_formal_start="2014-12-01", baseline_first_signal="2014-11-28",
    )
    # 起点处各指标可得性
    avail_at_s0 = {}
    for ind in config.INDICATORS:
        if not config.INDICATORS[ind].get("enabled", True):
            continue
        v, reason = panel.evidence_for(ind, s0)
        avail_at_s0[ind] = reason or "ok"
    R["availability_at_first_signal"] = avail_at_s0

    (out / "coverage_audit.json").write_text(json.dumps(R, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({k: R[k] for k in ("matrix", "state_stats", "lookahead_audit", "backtest_window")},
                     ensure_ascii=False, indent=1)[:3500])
    print("indicator rows:")
    for r in indicators:
        if r.get("enabled"):
            print(f"  {r['indicator']:18s} {r['freq']} n={r['n_vintages']:5d} "
                  f"{r['first_period']}~{r['last_period']} miss={r.get('missing_count')}")
    print("OK ->", out / "coverage_audit.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())