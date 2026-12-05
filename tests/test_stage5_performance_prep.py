"""第五阶段 3 号绩效分析准备的离线单元测试。

测试不调用 API，不读取正式实验结果；只验证统计检验口径、确定性、离线输出
文件和分状态分析边界。
"""
from __future__ import annotations

import csv
import json
from pathlib import Path

import numpy as np
import pytest

from performance import analysis_prep, contract as C
from performance import statistical_tests as st


def _returns(n: int = 30) -> list[float]:
    rng = np.random.default_rng(7)
    base = rng.normal(0.0004, 0.008, size=n)
    return [float(x) for x in base]


def _grouped(returns: list[float]) -> dict[str, list[dict]]:
    dates = [f"2020-01-{index + 1:02d}" for index in range(len(returns))]
    out: dict[str, list[dict]] = {}
    for group, strategy in C.GROUP_STRATEGY.items():
        out[strategy] = [
            {
                "date": date,
                "strategy": strategy,
                "group": group,
                "evaluation_return": ret,
                "market_state_label": "risk_on" if index % 2 == 0 else "neutral",
            }
            for index, (date, ret) in enumerate(zip(dates, returns))
        ]
    return out


def test_frozen_comparisons_and_statistics_constants():
    assert st.BLOCK_LENGTH == 20
    assert st.PERIOD_BLOCK_LENGTH == 5
    assert st.BOOTSTRAP_REPEATS == 5_000
    assert st.BOOTSTRAP_SEED == 20261204
    assert st.ALPHA_LEVEL == 0.05
    assert st.ADJUSTMENT_METHOD == "holm"
    assert [item[0] for item in st.COMPARISONS] == ["B-A", "C-B", "D-C", "D-A"]
    assert [item[0] for item in st.EFFICIENCY_COMPARISONS] == ["D-A", "D-B", "D-C"]


def test_bootstrap_identical_strategies_has_zero_diff_and_is_deterministic():
    grouped = _grouped(_returns())
    first = st.bootstrap_sharpe_differences(grouped, repeats=st.BOOTSTRAP_REPEATS)
    second = st.bootstrap_sharpe_differences(grouped, repeats=st.BOOTSTRAP_REPEATS)

    assert [r.as_dict() for r in first] == [r.as_dict() for r in second]
    for result in first:
        assert result.observed_diff == pytest.approx(0.0, abs=1e-12)
        assert result.ci_low == pytest.approx(0.0, abs=1e-12)
        assert result.ci_high == pytest.approx(0.0, abs=1e-12)
        assert result.p_value == pytest.approx(1.0)
        assert result.holm_adjusted_p == pytest.approx(1.0)
        assert result.significant_at_5pct is False
        assert result.n_observations == len(grouped["A_no_feedback"])


def _identical_period_grouped(periods: int = 30) -> dict[str, list[dict]]:
    dates = [f"2020-01-{index + 1:02d}" for index in range(periods)]
    return {
        strategy: [
            {"signal_date": date, "strategy": strategy, "turnover": 0.10,
             "cost_amount": 100.0}
            for date in dates
        ]
        for strategy in C.MODEL_KEYS
    }


def test_bootstrap_identical_period_strategies_has_zero_diff_and_not_significant():
    grouped = _identical_period_grouped()
    results = st.bootstrap_period_differences(
        grouped, metric_field="turnover", metric_label="单边换手",
        repeats=st.BOOTSTRAP_REPEATS,
    )

    assert len(results) == 3
    for result in results:
        assert result.observed_mean_diff == pytest.approx(0.0, abs=1e-12)
        assert result.ci_low == pytest.approx(0.0, abs=1e-12)
        assert result.ci_high == pytest.approx(0.0, abs=1e-12)
        assert result.p_value == pytest.approx(1.0)
        assert result.holm_adjusted_p == pytest.approx(1.0)
        assert result.significant_at_5pct is False
        assert result.n_periods == len(grouped["A_no_feedback"])


def test_aligned_returns_reject_date_mismatch_instead_of_intersection():
    grouped = _grouped(_returns())
    del grouped["A_no_feedback"][-1]
    with pytest.raises(ValueError, match="禁止静默取交集"):
        st.aligned_returns(grouped, list(C.MODEL_KEYS))


def test_aligned_periods_reject_date_mismatch_instead_of_intersection():
    grouped = _identical_period_grouped()
    del grouped["B_return_feedback"][-1]
    with pytest.raises(ValueError, match="禁止静默取交集"):
        st.aligned_periods(grouped, list(C.MODEL_KEYS), "turnover")


def test_two_sided_p_all_zero_returns_one():
    assert st._two_sided_p(np.zeros(st.BOOTSTRAP_REPEATS)) == pytest.approx(1.0)
    mixed = np.r_[np.zeros(2_500), np.ones(2_500)]
    assert st._two_sided_p(mixed) == pytest.approx(1.0)


def test_holm_is_monotone_and_capped():
    adjusted = st.holm_adjust([0.20, 0.01, 0.03, 0.05])
    assert adjusted == pytest.approx([0.20, 0.04, 0.09, 0.10], abs=1e-12)
    assert all(0.0 <= x <= 1.0 for x in adjusted)


def test_aligned_returns_reject_missing_strategy():
    grouped = _grouped(_returns())
    del grouped["C_risk_feedback"]
    with pytest.raises(ValueError, match="缺少策略"):
        st.bootstrap_sharpe_differences(grouped, repeats=5)


def _write_daily(tmp_path: Path, returns: list[float]) -> Path:
    daily = tmp_path / "daily_portfolio.csv"
    with daily.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(
            stream,
            fieldnames=("date", "group", "evaluation_return", "market_state_label"),
        )
        writer.writeheader()
        dates = [f"2020-01-{index + 1:02d}" for index in range(len(returns))]
        for group in C.GROUP_STRATEGY:
            for index, ret in enumerate(returns):
                writer.writerow({
                    "date": dates[index],
                    "group": group,
                    "evaluation_return": ret,
                    "market_state_label": "risk_on" if index % 2 == 0 else "neutral",
                })
    return daily


def _write_rebalance(tmp_path: Path, periods: int) -> Path:
    rebalance = tmp_path / "rebalance_risk_all.csv"
    with rebalance.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(
            stream,
            fieldnames=("signal_date", "group", "turnover", "cost_amount"),
        )
        writer.writeheader()
        dates = [f"2020-01-{index + 1:02d}" for index in range(periods)]
        for group in C.GROUP_STRATEGY:
            for index, date in enumerate(dates):
                writer.writerow({
                    "signal_date": date,
                    "group": group,
                    "turnover": 0.10,
                    "cost_amount": 100.0,
                })
    return rebalance


def test_run_preparation_writes_offline_tables_and_charts(tmp_path: Path):
    returns = _returns(30)
    daily = _write_daily(tmp_path, returns)
    rebalance = _write_rebalance(tmp_path, len(returns))

    out = tmp_path / "stage5_prep"
    summary = analysis_prep.run_preparation(
        daily, out, repeats=10, horizon=5, rebalance_csv=rebalance,
    )

    assert (out / "sharpe_bootstrap_comparison.csv").exists()
    assert (out / "market_state_performance.csv").exists()
    assert (out / "sharpe_bootstrap_ci.png").exists()
    assert (out / "market_state_performance.png").exists()
    assert (out / "trading_efficiency_bootstrap.csv").exists()
    assert (out / "turnover_efficiency_ci.png").exists()
    assert (out / "transaction_cost_efficiency_ci.png").exists()
    summary_path = out / "preparation_summary.json"
    assert summary_path.exists()

    saved = json.loads(summary_path.read_text(encoding="utf-8"))
    assert saved["mode"] == C.MODE_OFFLINE
    assert saved["warning"]
    assert saved["frozen_statistics"]["seed"] == 20261204
    assert saved["frozen_statistics"]["adjustment_method"] == "holm"
    assert saved["frozen_statistics"]["period_block_length"] == 5
    assert saved["input"]["strategy_count"] == 4
    assert saved["state_analysis"]["rows"] > 0
    assert saved["efficiency_analysis"]["rows"] == 6
    assert "3 号负责绩效对比" in saved["boundary"]

    metrics = list(csv.DictReader((out / "sharpe_bootstrap_comparison.csv").open(encoding="utf-8-sig")))
    assert len(metrics) == 4
    assert {row["comparison_id"] for row in metrics} == {"B-A", "C-B", "D-C", "D-A"}

    efficiency = list(csv.DictReader(
        (out / "trading_efficiency_bootstrap.csv").open(encoding="utf-8-sig")
    ))
    assert len(efficiency) == 6
    assert {row["metric_field"] for row in efficiency} == {"turnover", "cost_amount"}
    assert {row["comparison_id"] for row in efficiency} == {"D-A", "D-B", "D-C"}


def test_formal_prep_rejects_non_frozen_trading_day_count(tmp_path: Path):
    daily = _write_daily(tmp_path, _returns(30))
    with pytest.raises(ValueError, match="2724"):
        analysis_prep.run_preparation(
            daily, tmp_path / "formal_out", mode=C.MODE_FORMAL, repeats=5,
        )
