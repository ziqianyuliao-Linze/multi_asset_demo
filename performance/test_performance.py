"""performance 模块回归测试：指标公式、客观标签、加载、校验与标签回填。

跑法（仓库根目录）：
    python -m pytest performance/test_performance.py -q
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from performance import contract as C
from performance import loader, metrics, objective_label, validation


def _flat_row(date: str, ending: float = 1_000_000.0, net: float = 0.0) -> dict:
    return {"date": date, "strategy": "min_variance", "group": "传统基准",
            "beginning_nav": 1_000_000.0, "pre_trade_nav": 1_000_000.0,
            "ending_nav": ending, "gross_return": 0.0, "net_return": net,
            "daily_return": net, "evaluation_return": net,
            "cost_amount": 0.0, "cost_rate": 0.0, "turnover": 0.0,
            **{f"ret_{c}": 0.0 for c in C.ASSET_CODES},
            **{f"w_begin_{c}": 1 / 3 for c in C.ASSET_CODES},
            **{f"w_{c}": 1 / 3 for c in C.ASSET_CODES},
            **{f"budget_{c}": 1 / 3 for c in C.ASSET_CODES},
            **{f"rc_{c}": None for c in C.ASSET_CODES},
            **{f"dev_{c}": None for c in C.ASSET_CODES},
            "max_rc": None, "max_rc_asset": "", "neff": None, "hhi": None,
            "concentration_alert": None,
            "market_state": "", "market_state_label": ""}


def test_策略注册表共七种():
    assert len(C.STRATEGIES) == 7
    assert len(C.BENCHMARK_KEYS) == 3
    assert len(C.MODEL_KEYS) == 4


def test_零收益基准指标():
    rows = [_flat_row(f"2015-09-{d:02d}") for d in range(1, 21)]
    m = metrics.compute_metrics(rows, start="2015-09-01", strategy="min_variance",
                                mode=C.MODE_FORMAL)
    assert m["annual_return"] == pytest.approx(0.0, abs=1e-12)
    assert m["annual_vol"] == pytest.approx(0.0, abs=1e-12)
    assert m["max_drawdown"] == pytest.approx(0.0, abs=1e-12)
    assert m["sharpe"] == pytest.approx(0.0, abs=1e-12)
    assert m["cvar_95_recent250"] == pytest.approx(0.0, abs=1e-12)
    assert m["cvar_95_full_sample"] == pytest.approx(0.0, abs=1e-12)
    assert m["days"] == 20
    assert m["mode"] == C.MODE_FORMAL
    assert set(m) >= set(C.METRIC_FIELDS)


def test_固定日收益的净值与年化收益():
    daily = 0.0005
    rows = []
    nav = 1_000_000.0
    for d in range(1, 61):
        ending = nav * (1 + daily)
        rows.append({"date": f"2015-10-{d:02d}", "strategy": "risk_parity",
                     "beginning_nav": nav, "pre_trade_nav": nav, "ending_nav": ending,
                     "gross_return": daily, "net_return": daily, "cost_amount": 0.0,
                     "cost_rate": 0.0, "turnover": 0.0,
                     **{f"ret_{c}": daily for c in C.ASSET_CODES},
                     **{f"w_{c}": 1 / 3 for c in C.ASSET_CODES},
                     **{f"budget_{c}": 1 / 3 for c in C.ASSET_CODES},
                     **{f"rc_{c}": None for c in C.ASSET_CODES},
                     **{f"dev_{c}": None for c in C.ASSET_CODES},
                     "max_rc": None, "max_rc_asset": "", "neff": None, "hhi": None,
                     "concentration_alert": None,
                     "market_state": "", "market_state_label": ""})
        nav = ending
    m = metrics.compute_metrics(rows, start="2015-10-01", strategy="risk_parity")
    expected_end = (1 + daily) ** 60
    assert m["end_nav"] == pytest.approx(expected_end, abs=1e-9)
    expected_annual = expected_end ** (C.TRADING_DAYS / 60) - 1
    assert m["annual_return"] == pytest.approx(expected_annual, abs=1e-9)
    assert m["max_drawdown"] == pytest.approx(0.0, abs=1e-12)


def test_全样本CVaR按实际样本尾部厚度():
    rets = [0.0] * 95 + [-0.10] * 5
    result = metrics.cvar_95_full_sample(rets)
    assert result["days"] == 100
    assert result["tail_count"] == pytest.approx(5.0)
    assert result["value"] == pytest.approx(0.10, abs=1e-12)
    recent = metrics.cvar_95_recent250(rets)
    assert recent["days"] == 100
    assert recent["tail_count"] == pytest.approx(12.5)


def test_客观标签分类边界():
    assert objective_label.classify(0.06, 0.15)[0] == objective_label.LABEL_ON
    assert objective_label.classify(-0.06, 0.15)[0] == objective_label.LABEL_OFF
    assert objective_label.classify(0.02, 0.30)[0] == objective_label.LABEL_OFF
    assert objective_label.classify(0.01, 0.22)[0] == objective_label.LABEL_NEUTRAL
    assert objective_label.classify(None, 0.15)[0] == objective_label.LABEL_MISSING
    assert objective_label.classify(0.01, None)[0] == objective_label.LABEL_MISSING


def test_标签元数据与数量统计():
    rows = [
        {"signal_date": "2015-08-31", "market_state_label": objective_label.LABEL_ON},
        {"signal_date": "2015-09-30", "market_state_label": objective_label.LABEL_OFF},
        {"signal_date": "2015-10-30", "market_state_label": objective_label.LABEL_NEUTRAL},
    ]
    summary = objective_label.label_summary(rows)
    assert summary["reference_asset"] == "510300"
    assert summary["signal_count"] == 3
    assert summary["label_counts"][objective_label.LABEL_ON] == 1
    assert summary["label_shares"][objective_label.LABEL_OFF] == pytest.approx(1 / 3)
    assert summary["label_not_input"].startswith("market_state_label")


def test_标签表与信号日对齐(matrix_path=None):
    labels = objective_label.label_for_date("2026-10-30", matrix_path)
    assert labels["signal_date"] == "2026-10-30"
    assert labels["rule_version"] == objective_label.RULE_VERSION
    assert labels["market_state_label"] in (objective_label.LABEL_ON,
                                            objective_label.LABEL_OFF,
                                            objective_label.LABEL_NEUTRAL,
                                            objective_label.LABEL_MISSING)


def test_模拟模型行字段完整且可复现():
    base = [_flat_row(f"2015-09-{d:02d}") for d in range(1, 21)]
    rows1 = loader.mock_model_rows(base, "D_attribution_feedback", 14, 0.015, 0.003)
    rows2 = loader.mock_model_rows(base, "D_attribution_feedback", 14, 0.015, 0.003)
    assert [r["ending_nav"] for r in rows1] == [r["ending_nav"] for r in rows2]
    assert all(r["ending_nav"] > 0 for r in rows1)
    assert rows1[0]["strategy"] == "D_attribution_feedback"
    m = metrics.compute_metrics(rows1, start=C.EVAL_START, strategy="D_attribution_feedback")
    assert m["days"] == 20


def test_mock_rows_follow_unified_nav_and_evaluation_contract():
    base = [_flat_row(f"2015-09-{d:02d}") for d in range(1, 21)]
    rows = loader.mock_model_rows(base, "A_no_feedback", 11, 0.004, 0.0035)
    assert rows[0]["nav"] == pytest.approx(1.0)
    assert rows[0]["evaluation_return"] == pytest.approx(0.0)
    nav = 1.0
    for index, row in enumerate(rows):
        nav *= 1.0 + row["evaluation_return"]
        assert row["nav"] == pytest.approx(nav)
        if index:
            assert row["evaluation_return"] == pytest.approx(row["net_return"])
    assert metrics.nav_series(rows)["nav"][-1] == pytest.approx(nav)


def test_标签按最近信号日回填():
    signals = ["2015-08-31", "2015-09-30"]
    labels = {"2015-08-31": {"market_state_label": "risk_off"},
              "2015-09-30": {"market_state_label": "neutral"}}
    rows = [_flat_row("2015-08-31"), _flat_row("2015-09-15"), _flat_row("2015-10-15")]
    loader.attach_labels(rows, labels, signals)
    assert rows[0]["market_state_label"] == "risk_off"
    assert rows[1]["market_state_label"] == "risk_off"
    assert rows[2]["market_state_label"] == "neutral"


def test_正式模式缺策略立即报错且不补模拟():
    grouped = {k: [_flat_row("2015-09-01")] for k in C.BENCHMARK_KEYS}
    with pytest.raises(ValueError, match="缺少策略结果"):
        validation.validate_grouped(grouped, mode=C.MODE_FORMAL)


def test_完整性检查捕获重复日期与净值收益不一致():
    good = [_flat_row("2015-09-01", ending=1_001_000.0, net=0.001),
            _flat_row("2015-09-02", ending=1_002_001.0, net=0.001)]
    good[1]["beginning_nav"] = 1_001_000.0
    good[1]["pre_trade_nav"] = 1_001_000.0
    good[1]["gross_return"] = 0.0
    validation.validate_grouped({"min_variance": good}, mode=C.MODE_MOCK)

    duplicate = [good[0], good[0]]
    with pytest.raises(ValueError, match="日期重复"):
        validation.validate_grouped({"min_variance": duplicate}, mode=C.MODE_MOCK)

    mismatch = [_flat_row("2015-09-01", ending=1_002_000.0, net=0.001)]
    with pytest.raises(ValueError, match="期末净值与扣费后收益率不一致"):
        validation.validate_grouped({"min_variance": mismatch}, mode=C.MODE_MOCK)


def test_空值不填零并被校验识别():
    row = _flat_row("2015-09-01")
    row["w_510300"] = None
    with pytest.raises(ValueError, match="必要字段 w_510300 缺失"):
        validation.validate_grouped({"min_variance": [row]}, mode=C.MODE_FORMAL)
