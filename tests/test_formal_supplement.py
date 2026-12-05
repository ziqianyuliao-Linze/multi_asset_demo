"""第五阶段 3 号正式绩效补充复核的离线测试。"""
from __future__ import annotations

import csv
import json
from pathlib import Path

import numpy as np
import pytest

from performance import formal_supplement


def _daily_rows(tmp_path: Path) -> Path:
    rng = np.random.default_rng(11)
    dates = [f"2016-{month:02d}-{day:02d}" for month, day in
             ((11, 9), (11, 10), (11, 11), (12, 14), (12, 15), (12, 16))]
    bond_weights = {"A": 0.8247, "B": 0.8168, "C": 0.8379, "D": 0.8196}
    daily = tmp_path / "daily_portfolio.csv"
    fields = (
        "date", "strategy", "group", "evaluation_return", "net_return", "gross_return",
        "beginning_nav", "pre_trade_nav", "ending_nav", "nav", "cost_amount", "turnover",
        "w_begin_510300", "w_begin_511010", "w_begin_518880",
        "w_510300", "w_511010", "w_518880",
    )
    with daily.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        for group, strategy in zip(("A", "B", "C", "D"),
                                    ("A_no_feedback", "B_return_feedback",
                                     "C_risk_feedback", "D_attribution_feedback")):
            returns = rng.normal(0.0002, 0.006, size=len(dates))
            returns[4] = -0.016
            for index, date in enumerate(dates):
                ret = float(returns[index])
                writer.writerow({
                    "date": date,
                    "strategy": strategy,
                    "group": group,
                    "evaluation_return": ret,
                    "net_return": ret,
                    "gross_return": ret,
                    "beginning_nav": 1.0,
                    "pre_trade_nav": 1.0,
                    "ending_nav": 1.0 + ret,
                    "nav": 1.0 + ret,
                    "cost_amount": 0.0,
                    "turnover": 0.0,
                    "w_begin_510300": 0.08,
                    "w_begin_511010": bond_weights[group],
                    "w_begin_518880": 1 - 0.08 - bond_weights[group],
                    "w_510300": 0.08,
                    "w_511010": bond_weights[group] - 0.0007,
                    "w_518880": 1 - 0.08 - bond_weights[group] + 0.0007,
                })
    return daily


def _rebalance_rows(tmp_path: Path) -> Path:
    rebalance = tmp_path / "rebalance_risk.csv"
    fields = (
        "signal_date", "strategy", "group", "turnover", "cost_amount",
        "target_510300", "target_511010", "target_518880",
        "w_510300", "w_511010", "w_518880",
    )
    with rebalance.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        for group, strategy in zip(("A", "B", "C", "D"),
                                    ("A_no_feedback", "B_return_feedback",
                                     "C_risk_feedback", "D_attribution_feedback")):
            writer.writerow({
                "signal_date": "2016-12-15",
                "strategy": strategy,
                "group": group,
                "turnover": 0.02,
                "cost_amount": 50.0,
                "target_510300": 0.08,
                "target_511010": 0.82,
                "target_518880": 0.10,
                "w_510300": 0.081,
                "w_511010": 0.819,
                "w_518880": 0.100,
            })
    return rebalance


def test_supplement_writes_event_and_weight_divergence_outputs(tmp_path: Path):
    daily = _daily_rows(tmp_path)
    rebalance = _rebalance_rows(tmp_path)
    out = tmp_path / "supplement"

    summary = formal_supplement.run_supplement(daily, out, rebalance, mode="offline")
    saved = json.loads((out / "supplement_summary.json").read_text(encoding="utf-8"))

    assert saved["event_bond_weight_begin_min"] == 0.8168
    assert saved["event_bond_weight_begin_max"] == 0.8379
    assert (out / "event_20161215_sensitivity.csv").exists()
    assert (out / "weight_divergence_summary.csv").exists()
    assert (out / "weight_divergence_panel.csv").exists()
    assert (out / "weight_divergence_l1.png").exists()

    with (out / "event_20161215_sensitivity.csv").open(encoding="utf-8-sig") as stream:
        events = list(csv.DictReader(stream))
    assert len(events) == 4
    for row in events:
        assert row["event_day_return_share_of_mdd"] != ""
        assert row["non_event_drawdown_depth_pp"] != ""
        assert row["mdd_peak_date"] <= row["mdd_trough_date"]

    with (out / "weight_divergence_summary.csv").open(encoding="utf-8-sig") as stream:
        weights = list(csv.DictReader(stream))
    assert len(weights) == 6
    for row in weights:
        for threshold_pct in (1, 2, 5):
            assert row[f"l1_below_{threshold_pct}pct_count"] == "1"
            assert float(row[f"l1_below_{threshold_pct}pct_share"]) == pytest.approx(1.0)
