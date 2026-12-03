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
    assert st.BOOTSTRAP_REPEATS == 5_000
    assert st.BOOTSTRAP_SEED == 20261124
    assert st.FDR_LEVEL == 0.05
    assert [item[0] for item in st.COMPARISONS] == ["B-A", "C-B", "D-C", "D-A"]


def test_bootstrap_identical_strategies_has_zero_diff_and_is_deterministic():
    grouped = _grouped(_returns())
    first = st.bootstrap_sharpe_differences(grouped, repeats=20)
    second = st.bootstrap_sharpe_differences(grouped, repeats=20)

    assert [r.as_dict() for r in first] == [r.as_dict() for r in second]
    for result in first:
        assert result.observed_diff == pytest.approx(0.0, abs=1e-12)
        assert result.ci_low == pytest.approx(0.0, abs=1e-12)
        assert result.ci_high == pytest.approx(0.0, abs=1e-12)
        assert result.p_value == pytest.approx(1.0)
        assert result.bh_adjusted_p == pytest.approx(1.0)
        assert result.significant_at_5pct is False
        assert result.n_days == len(grouped["A_no_feedback"])


def test_benjamini_hochberg_is_monotone_and_capped():
    adjusted = st.benjamini_hochberg([0.20, 0.01, 0.03, 0.05])
    assert adjusted == pytest.approx([0.2, 0.04, 0.06, 1 / 15], abs=1e-12)
    assert all(0.0 <= x <= 1.0 for x in adjusted)


def test_aligned_returns_reject_missing_strategy():
    grouped = _grouped(_returns())
    del grouped["C_risk_feedback"]
    with pytest.raises(ValueError, match="缺少策略"):
        st.bootstrap_sharpe_differences(grouped, repeats=5)


def test_run_preparation_writes_offline_tables_and_charts(tmp_path: Path):
    returns = _returns(30)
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

    out = tmp_path / "stage5_prep"
    summary = analysis_prep.run_preparation(daily, out, repeats=10, horizon=5)

    assert (out / "sharpe_bootstrap_comparison.csv").exists()
    assert (out / "market_state_performance.csv").exists()
    assert (out / "sharpe_bootstrap_ci.png").exists()
    assert (out / "market_state_performance.png").exists()
    summary_path = out / "preparation_summary.json"
    assert summary_path.exists()

    saved = json.loads(summary_path.read_text(encoding="utf-8"))
    assert saved["mode"] == C.MODE_OFFLINE
    assert saved["warning"]
    assert saved["frozen_statistics"]["seed"] == 20261124
    assert saved["input"]["strategy_count"] == 4
    assert saved["state_analysis"]["rows"] > 0
    assert "3 号负责绩效对比" in saved["boundary"]

    metrics = list(csv.DictReader((out / "sharpe_bootstrap_comparison.csv").open(encoding="utf-8-sig")))
    assert len(metrics) == 4
    assert {row["comparison_id"] for row in metrics} == {"B-A", "C-B", "D-C", "D-A"}
