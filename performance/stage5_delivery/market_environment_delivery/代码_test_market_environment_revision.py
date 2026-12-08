"""修订版分环境分析的口径与统计入口回归测试。

测试不读取正式结果，也不调用 API；只校验周期归属、Holm 校正和 Bootstrap
输出结构，防止 T+1 对齐、标签—差值联合抽样或命令行入口被回归破坏。
"""
from __future__ import annotations

import pandas as pd

from performance import market_environment_analysis as mea


def _mini_inputs() -> tuple[pd.DataFrame, pd.DataFrame]:
    daily_rows = []
    risk_rows = []
    schedule = [
        ("2026-01-31", "2026-02-02", "neutral"),
        ("2026-02-28", "2026-03-02", "risk_on"),
    ]
    strategies = ["A_no_feedback", "B_return_feedback"]
    for strategy in strategies:
        for index, (signal, trade, label) in enumerate(schedule):
            daily_rows.append({
                "date": trade,
                "signal_date": signal,
                "strategy": strategy,
                "market_state_label": label,
                "market_state": label,
                "beginning_nav": 1.0,
                "pre_trade_nav": 1.0,
                "ending_nav": 1.01,
                "evaluation_return": 0.01,
                "net_return": 0.01,
                "turnover": 0.1,
                "cost_amount": 1.0,
            })
            # 旧表把月末信号日当天错标为下一期；修正后仍应归入上一执行周期。
            if index == 0:
                daily_rows.append({
                    "date": "2026-02-28",
                    "signal_date": "2026-02-28",
                    "strategy": strategy,
                    "market_state_label": "risk_on",
                    "market_state": "risk_on",
                    "beginning_nav": 1.01,
                    "pre_trade_nav": 1.01,
                    "ending_nav": 1.02,
                    "evaluation_return": 0.0099,
                    "net_return": 0.0099,
                    "turnover": 0.0,
                    "cost_amount": 0.0,
                })
            risk_rows.append({
                "signal_date": signal,
                "trade_date": trade,
                "strategy": strategy,
                "market_state_label": label,
                "market_state": label,
                "turnover": 0.1,
                "cost_amount": 1.0,
                "cost_rate": 0.0003,
                "budget_deviation": 0.01,
                "max_rc": 0.4,
                "max_rc_asset": "510300",
                "risk_neff": 2.5,
                "weight_neff": 2.5,
                "neff": 2.5,
                "hhi": 0.2,
                "rc_510300": 0.4,
                "rc_511010": 0.3,
                "rc_518880": 0.3,
                "rc_before_510300": 0.4,
                "rc_before_511010": 0.3,
                "rc_before_518880": 0.3,
            })
    return pd.DataFrame(daily_rows), pd.DataFrame(risk_rows)


def test_period_assignment_uses_t_plus_one_trade_date() -> None:
    daily, risk = _mini_inputs()
    assigned, audit = mea.assign_periods(daily, risk)
    feb28 = assigned[assigned["date"] == "2026-02-28"]
    assert set(feb28["corrected_signal_date"]) == {"2026-01-31"}
    assert set(feb28["corrected_market_state_label"]) == {"neutral"}
    assert audit["rows_reassigned_to_previous_period"] == 2
    assert audit["label_changed_trade_signal_dates"] == 1


def test_period_panel_uses_anchored_first_return_and_nav() -> None:
    daily, risk = _mini_inputs()
    panel, audit = mea.build_period_panel(daily, risk)
    assert len(panel) == 4
    first = panel[(panel["strategy"] == "A_no_feedback") & (panel["signal_date"] == "2026-01-31")].iloc[0]
    assert first["period_initial_nav"] > 0
    assert -0.5 <= first["period_max_drawdown"] <= 0.0
    assert audit["periods"] == 2


def test_holm_adjustment_does_not_reset_running_adjustment() -> None:
    adjusted = mea.holm_adjust([0.0002, 0.2, 0.7])
    assert adjusted[0] < 0.01
    assert adjusted[1] < 0.5
    assert adjusted[2] == 0.7


def test_joint_block_bootstrap_returns_state_specific_sensitivity_rows() -> None:
    daily, risk = _mini_inputs()
    panel, _ = mea.build_period_panel(daily, risk)
    # 补足第二个策略和第二期差值，避免全零差值触发 p=1 的短路口径。
    panel.loc[panel["strategy"] == "B_return_feedback", "period_return"] += 0.002
    rows = mea.bootstrap_comparison(panel, "B_return_feedback", "A_no_feedback", "period_return", repeats=5, seed=1)
    assert len(rows) == 2
    for row in rows:
        assert row["n_periods"] >= 1
        assert 0.0 <= row["p_value_raw_main"] <= 1.0
        assert row["p_value_raw_block3"] == row["p_value_raw_block3"]
        assert row["p_value_raw_block8"] == row["p_value_raw_block8"]
        assert row["null_centering"]
