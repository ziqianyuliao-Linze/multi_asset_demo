"""正式绩效补充分析：权重分化与事件敏感性的单元测试。"""
from __future__ import annotations

from performance import formal_supplement as fs


def _rebalance_row(date: str, strategy: str, weights: dict[str, float]) -> dict:
    row = {"signal_date": date, "strategy": strategy}
    for code, weight in weights.items():
        row[f"target_{code}"] = weight
    return row


def test_weight_divergence_uses_l1_and_equality_threshold() -> None:
    weights_a = {"510300": 0.1, "511010": 0.5, "518880": 0.4}
    weights_b = {"510300": 0.2, "511010": 0.5, "518880": 0.3}
    rows = {
        "A_no_feedback": [_rebalance_row("2025-01-01", "A_no_feedback", weights_a)],
        "B_return_feedback": [_rebalance_row("2025-01-01", "B_return_feedback", weights_b)],
        "C_risk_feedback": [_rebalance_row("2025-01-01", "C_risk_feedback", weights_a)],
        "D_attribution_feedback": [_rebalance_row("2025-01-01", "D_attribution_feedback", weights_b)],
    }

    summary, panel = fs.weight_divergence(rows)
    by_pair = {row["pair"]: row for row in summary}

    assert by_pair["A_no_feedback-C_risk_feedback"]["mean_l1"] == 0.0
    assert by_pair["A_no_feedback-C_risk_feedback"]["near_identical_count"] == 1
    assert abs(by_pair["A_no_feedback-B_return_feedback"]["mean_l1"] - 0.2) < 1e-12
    assert by_pair["A_no_feedback-B_return_feedback"]["near_identical_count"] == 0
    assert len(panel) == 6
    assert panel[0]["l1_distance"] >= 0


def test_sensitivity_rows_zero_only_event_date() -> None:
    rows = [
        {"date": "2016-12-15", "evaluation_return": 0.02, "net_return": 0.02, "daily_return": 0.02},
        {"date": "2016-12-16", "evaluation_return": 0.01, "net_return": 0.01, "daily_return": 0.01},
    ]

    altered = fs._sensitivity_rows(rows, fs.EVENT_DATE)

    assert altered[0]["evaluation_return"] == 0.0
    assert altered[0]["net_return"] == 0.0
    assert altered[0]["daily_return"] == 0.0
    assert altered[1]["evaluation_return"] == 0.01
    assert altered[1]["net_return"] == 0.01
    assert altered[1]["daily_return"] == 0.01
