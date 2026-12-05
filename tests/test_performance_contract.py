"""统一结果表契约、研究风险、客观标签与门禁的离线专项测试。

全部为离线单元测试：不调用任何外部 API，不读取真实模型输出，只使用仓库内
冻结收益矩阵、合成小样本与临时 CSV。
"""
from __future__ import annotations

import csv
import hashlib
import json
import math
from pathlib import Path

import pytest

from backtest_engine import ledger as lg
from backtest_engine.from_interface import formal_signals, load_returns
from baseline_strategies.backtest import BASELINE_START
from performance import contract as C
from performance import loader, metrics, validation
from performance.objective_label import RULE_VERSION, label_table
from risk_metrics import group_risk_analysis as gra
from risk_metrics.risk_feedback import risk_contributions
from stage4.config import load_config
from stage4.reporting import _end_weights
from stage4.research_risk import compute_research_risk, empty_research_risk

# 日频量纲的正定协方差（三资产），用于风险贡献计算。
COV = [
    [0.000400, 0.000020, 0.000030],
    [0.000020, 0.000010, 0.000002],
    [0.000030, 0.000002, 0.000250],
]
BUDGET = {code: 1.0 / 3.0 for code in C.ASSET_CODES}


# --------------------------------------------------------------------------- #
# 1. 七策略名称与字段映射
# --------------------------------------------------------------------------- #
def test_seven_strategies_and_group_mapping():
    assert len(C.STRATEGIES) == 7
    assert C.BENCHMARK_KEYS == ("equal_weight", "min_variance", "risk_parity")
    assert C.MODEL_KEYS == (
        "A_no_feedback", "B_return_feedback",
        "C_risk_feedback", "D_attribution_feedback",
    )
    assert C.GROUP_STRATEGY == {
        "A": "A_no_feedback",
        "B": "B_return_feedback",
        "C": "C_risk_feedback",
        "D": "D_attribution_feedback",
    }
    for group, strategy in C.GROUP_STRATEGY.items():
        assert C.STRATEGY_GROUP[strategy] == group

    # 三个传统基准各自独立标识，不能合并成同一个 group 后丢失区分度。
    assert len({C.STRATEGIES[k]["label"] for k in C.BENCHMARK_KEYS}) == 3
    assert all(C.STRATEGIES[k]["kind"] == "benchmark" for k in C.BENCHMARK_KEYS)
    assert all(C.STRATEGIES[k]["kind"] == "model" for k in C.MODEL_KEYS)


def test_contract_declares_required_result_fields():
    for field in (
        "date", "strategy", "group", "beginning_nav", "pre_trade_nav",
        "ending_nav", "nav", "gross_return", "net_return", "daily_return",
        "evaluation_return",
        "cost_amount", "cost_rate", "turnover", "is_rebalance",
        "signal_date", "market_state", "market_state_label", "mode", "data_source",
    ):
        assert field in C.DAILY_PORTFOLIO_FIELDS
    for prefix in ("ret_", "w_begin_", "w_", "budget_", "rc_", "dev_"):
        for code in C.ASSET_CODES:
            assert prefix + code in C.DAILY_PORTFOLIO_FIELDS

    for field in (
        "as_of_date", "signal_date", "trade_date", "strategy", "group",
        "decision_status", "ledger_period_status", "status",
        "market_state", "market_state_label", "strategic_status",
        "tactical_status", "confidence", "pre_trade_nav", "turnover",
        "cost_amount", "cost_rate", "budget_deviation",
        "fallback_used", "fallback_action", "fallback_reason", "mode", "data_source",
    ):
        assert field in C.REBALANCE_RISK_FIELDS
    for prefix in ("target_budget_", "smoothed_budget_", "budget_", "target_",
                   "w_", "amount_", "rc_before_", "rc_", "dev_"):
        for code in C.ASSET_CODES:
            assert prefix + code in C.REBALANCE_RISK_FIELDS


# --------------------------------------------------------------------------- #
# 2. A–D 四组研究风险齐全（不依赖 D 组 feedback）
# --------------------------------------------------------------------------- #
def test_all_four_groups_get_complete_research_risk():
    weights_after = {
        "A": {"510300": 0.40, "511010": 0.30, "518880": 0.30},
        "B": {"510300": 0.30, "511010": 0.40, "518880": 0.30},
        "C": {"510300": 0.20, "511010": 0.40, "518880": 0.40},
        "D": {"510300": 0.10, "511010": 0.50, "518880": 0.40},
    }
    before = {"510300": 0.34, "511010": 0.33, "518880": 0.33}
    for group, after in weights_after.items():
        risk = compute_research_risk(COV, before, after, BUDGET)
        for code in C.ASSET_CODES:
            for prefix in ("rc_before_", "rc_", "dev_"):
                assert math.isfinite(risk[prefix + code]), (group, prefix, code)
        for field in (
            "weight_neff", "risk_neff", "max_weight", "max_rc",
            "max_rc_asset", "neff", "hhi", "budget_deviation",
        ):
            assert field in risk
        assert risk["max_rc_asset"] in C.ASSET_CODES
        assert math.isfinite(risk["budget_deviation"])


def test_empty_research_risk_keeps_none_not_zero():
    empty = empty_research_risk()
    for value in empty.values():
        assert value is None


# --------------------------------------------------------------------------- #
# 3. 调仓前后风险贡献正确区分
# --------------------------------------------------------------------------- #
def test_rc_before_and_after_match_direct_calculation_and_differ():
    before = [0.60, 0.20, 0.20]
    after = [0.20, 0.60, 0.20]
    risk = compute_research_risk(
        COV,
        dict(zip(C.ASSET_CODES, before)),
        dict(zip(C.ASSET_CODES, after)),
        BUDGET,
    )
    direct_before = risk_contributions(before, COV)
    direct_after = risk_contributions(after, COV)
    for index, code in enumerate(C.ASSET_CODES):
        assert risk[f"rc_before_{code}"] == pytest.approx(direct_before[index])
        assert risk[f"rc_{code}"] == pytest.approx(direct_after[index])
        assert risk[f"dev_{code}"] == pytest.approx(
            risk[f"rc_{code}"] - BUDGET[code])
    assert sum(risk[f"rc_{c}"] for c in C.ASSET_CODES) == pytest.approx(1.0)
    assert sum(risk[f"rc_before_{c}"] for c in C.ASSET_CODES) == pytest.approx(1.0)
    # 前后持仓不同，风险贡献不得被当成同一个字段直接复用。
    assert any(
        abs(risk[f"rc_before_{c}"] - risk[f"rc_{c}"]) > 1e-6
        for c in C.ASSET_CODES
    )
    assert risk["budget_deviation"] == pytest.approx(
        max(abs(risk[f"dev_{c}"]) for c in C.ASSET_CODES))


# --------------------------------------------------------------------------- #
# 4. 期初与日末权重
# --------------------------------------------------------------------------- #
def test_end_weights_use_target_on_rebalance_and_drift_otherwise():
    row = {
        "date": "2015-09-02",
        "gross_return": 0.008,
        "asset_returns": {"510300": 0.02, "511010": 0.00, "518880": -0.01},
        "actual_weights": {"510300": 0.50, "511010": 0.30, "518880": 0.20},
    }
    drifted = _end_weights(row)
    assert sum(drifted.values()) == pytest.approx(1.0)
    expected_stock = 0.50 * 1.02 / 1.008
    assert drifted["510300"] == pytest.approx(expected_stock)

    target = {"510300": 0.20, "511010": 0.40, "518880": 0.40}
    assert _end_weights(row, target) == target


def _write_ledger(path: Path, records: list[dict]) -> None:
    with open(path, "w", encoding="utf-8") as stream:
        for record in records:
            stream.write(json.dumps(record, ensure_ascii=False) + "\n")


def _ledger_record(date, beginning, gross, net, weights, returns, turnover=0.0,
                   cost=0.0):
    pre_trade = beginning * (1.0 + gross)
    return {
        "date": date, "group": "A",
        "beginning_nav": beginning, "pre_trade_nav": pre_trade,
        "ending_nav": pre_trade - cost, "gross_return": gross,
        "net_return": net, "cost_amount": cost, "cost_rate": lg.COST_RATE if cost else 0.0,
        "turnover": turnover, "asset_returns": returns,
        "actual_weights": weights, "effective_budget": dict(weights),
    }


def test_benchmark_loader_uses_next_day_weights_and_keeps_risk_fields_empty(tmp_path):
    weights = {"510300": 0.4, "511010": 0.3, "518880": 0.3}
    next_weights = {"510300": 0.5, "511010": 0.2, "518880": 0.3}
    returns = {"510300": 0.01, "511010": 0.0, "518880": -0.01}
    records = [
        _ledger_record("2015-09-01", 1_000_000.0, 0.001, 0.001, weights, returns),
        _ledger_record("2015-09-02", 1_001_000.0, 0.002, 0.002, next_weights, returns),
    ]
    path = tmp_path / "ledger_equal_weight.jsonl"
    _write_ledger(path, records)

    rows = loader.benchmark_rows(path, "equal_weight")
    assert len(rows) == 2
    assert rows[0]["w_begin_510300"] == pytest.approx(0.4)
    # 日末权重取下一交易日 actual_weights，而不是收益前权重。
    assert rows[0]["w_510300"] == pytest.approx(0.5)
    last = rows[-1]
    assert sum(last[f"w_{c}"] for c in C.ASSET_CODES) == pytest.approx(1.0)
    for row in rows:
        assert row["daily_return"] == row["net_return"]
        assert row["budget_510300"] is None
        assert row["rc_510300"] is None
        assert row["dev_510300"] is None
        assert row["data_source"] == C.DATA_SOURCE_BENCHMARK

    # 首个评价日以成交前净值为 1.0 锚点，评价收益不得含隔夜毛收益。
    base = float(records[0]["pre_trade_nav"])
    expected_first = float(records[0]["ending_nav"]) / base - 1.0
    assert rows[0]["nav"] == pytest.approx(1.0 + expected_first)
    assert rows[0]["evaluation_return"] == pytest.approx(expected_first)
    assert rows[0]["evaluation_return"] != pytest.approx(float(records[0]["net_return"]))
    assert rows[1]["evaluation_return"] == pytest.approx(float(records[1]["net_return"]))


def test_annual_turnover_keeps_frozen_daily_formula_and_adds_period_supplement():
    rows: list[dict] = []
    nav = 1.0
    for index in range(10):
        turnover = 0.25 if index in (3, 7) else 0.0
        cost = 1.0 if turnover > 0 else 0.0
        beginning = nav
        pre_trade = beginning * 1.001
        ending = pre_trade - cost
        net = ending / beginning - 1.0
        rows.append({
            "date": f"2015-09-{index + 1:02d}",
            "beginning_nav": beginning,
            "pre_trade_nav": pre_trade,
            "ending_nav": ending,
            "gross_return": 0.001,
            "net_return": net,
            "daily_return": net,
            "evaluation_return": net,
            "cost_amount": cost,
            "turnover": turnover,
        })
        nav = ending

    metric = metrics.compute_metrics(rows, strategy="equal_weight", mode="offline")
    assert metric["annual_turnover"] == pytest.approx(0.5 * 250 / 10)
    assert metric["annual_turnover_by_rebalance"] == pytest.approx(0.5 * 12 / 2)
    assert "annual_turnover" in C.METRIC_FIELDS
    assert "annual_turnover_by_rebalance" in C.METRIC_FIELDS


def test_benchmark_loader_anchors_first_formal_day_despite_warmup_rows(tmp_path):
    """预热行曾被 append 进 ``rows``，导致首日错误地按 net_return 累乘。"""

    weights = {"510300": 0.4, "511010": 0.3, "518880": 0.3}
    returns = {"510300": 0.01, "511010": 0.0, "518880": -0.01}
    warmup = _ledger_record("2015-08-31", 1_000_000.0, 0.002, 0.002, weights, returns)
    first = _ledger_record("2015-09-01", 1_002_000.0, 0.001, -0.0005, weights, returns)
    second = _ledger_record("2015-09-02", 1_003_000.0, 0.0, 0.001, weights, returns)
    path = tmp_path / "ledger_equal_weight.jsonl"
    _write_ledger(path, [warmup, first, second])

    rows = loader.benchmark_rows(path, "equal_weight")
    assert [row["date"] for row in rows] == ["2015-09-01", "2015-09-02"]
    base = float(first["pre_trade_nav"])
    expected_first = float(first["ending_nav"]) / base - 1.0
    assert rows[0]["nav"] == pytest.approx(1.0 + expected_first)
    assert rows[0]["evaluation_return"] == pytest.approx(expected_first)
    # 若错误地使用预热行判断，会把首日算成 1 + net_return。
    assert rows[0]["nav"] != pytest.approx(1.0 + float(first["net_return"]))
    assert rows[1]["nav"] == pytest.approx(rows[0]["nav"] * (1.0 + float(second["net_return"])))


def test_metrics_use_pre_trade_anchor_and_evaluation_series():
    rows = []
    day0 = {
        "date": "2015-09-01", "beginning_nav": 99.9, "pre_trade_nav": 100.0,
        "ending_nav": 100.5, "net_return": 100.5 / 99.9 - 1.0,
        "cost_amount": 0.0, "turnover": 0.0,
    }
    # 缺失 evaluation_return 时回退 ending/pre_trade − 1，锚点仍是成交前净值。
    day1 = {
        "date": "2015-09-02", "beginning_nav": 100.5, "pre_trade_nav": 100.5,
        "ending_nav": 100.0, "net_return": 100.0 / 100.5 - 1.0,
        "evaluation_return": 100.0 / 100.5 - 1.0, "cost_amount": 0.0,
        "turnover": 0.0,
    }
    rows = [day0, day1]

    series = metrics.nav_series(rows, start=C.EVAL_START)
    computed = metrics.compute_metrics(
        rows, start=C.EVAL_START, strategy="A_no_feedback")

    expected = (1.0 + 0.005) * (100.0 / 100.5)
    assert series["net_return"][0] == pytest.approx(0.005)
    assert series["net_return"][0] != pytest.approx(day0["net_return"])
    assert series["nav"][-1] == pytest.approx(expected)
    assert computed["end_nav"] == pytest.approx(expected)
    assert computed["total_return"] == pytest.approx(expected - 1.0)
    assert computed["end_nav"] == pytest.approx(series["nav"][-1])


# --------------------------------------------------------------------------- #
# 5. 七策略预热与初始条件一致
# --------------------------------------------------------------------------- #
def test_baseline_and_model_share_warmup_and_initial_conditions():
    assert BASELINE_START == C.EVAL_START == "2015-09-01"
    assert lg.WARM_START_DATE == "2013-07-29"
    assert lg.FORMAL_START == "2014-12-01"  # 历史默认值不被本轮改动破坏

    dates, _ = load_returns()
    signals = formal_signals(dates, BASELINE_START)
    assert len(signals) == C.EVAL_REBALANCES
    assert signals[0] == C.EVAL_FIRST_SIGNAL == "2015-08-31"
    assert signals[-1] == C.EVAL_LAST_SIGNAL == "2026-10-30"

    initial = load_config(None)["initial_conditions"]
    assert initial["initial_nav"] == pytest.approx(1_000_000.0)
    for code in C.ASSET_CODES:
        assert initial["initial_weights"][code] == pytest.approx(1.0 / 3.0)
        assert initial["initial_risk_budget"][code] == pytest.approx(1.0 / 3.0)


# --------------------------------------------------------------------------- #
# 6. 客观标签：冻结规则、七策略一致、缺失不进统计
# --------------------------------------------------------------------------- #
def test_objective_labels_are_frozen_and_shared():
    dates, _ = load_returns()
    signals = formal_signals(dates, C.EVAL_START)
    sample = signals[:5]
    rows = label_table(sample)
    assert [row["signal_date"] for row in rows] == sample
    allowed = {"risk_on", "risk_off", "neutral", "missing"}
    for row in rows:
        assert row["rule_version"] == RULE_VERSION == "objective-rules-v1"
        assert row["market_state_label"] in allowed

    # 同一信号日对不同策略回填同一标签；逐日表取“不晚于当日最近信号日”。
    labels = {row["signal_date"]: row for row in rows}
    daily = [{"date": sample[1]}, {"date": signals[1][:8] + "15"}]
    loader.attach_labels(daily, labels, sample)
    assert daily[0]["market_state_label"] == rows[1]["market_state_label"]
    assert daily[1]["signal_date"] == sample[0]


def _write_daily_csv(path: Path, rows: list[dict]) -> None:
    fields = ("date", "strategy", "group", "daily_return", "market_state_label")
    with open(path, "w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        for row in rows:
            writer.writerow({key: row.get(key, "") for key in fields})


def test_state_analysis_excludes_nan_windows_and_missing_labels(tmp_path):
    rows = []
    for index in range(30):
        day = f"2020-01-{index + 1:02d}"
        rows.append({
            "date": day,
            "strategy": "A_no_feedback",
            "group": "A",
            "daily_return": "nan" if index == 20 else "0.001",
            "market_state_label": ("" if index == 10
                                   else "missing" if index == 11
                                   else "risk_on"),
        })
    path = tmp_path / "daily_portfolio.csv"
    _write_daily_csv(path, rows)

    result = gra.state_performance_from_daily(str(path), horizon=5)
    assert len(result) == 1
    row = result[0]
    assert row["strategy"] == "A_no_feedback"
    # 空标签与 literal missing 都不得作为正常状态参与统计。
    assert row["excluded_missing_label"] == 2
    assert row["excluded_nan_windows"] == 5
    # 30 天 - 5 天窗口长度 = 25 个窗口；排除 2 个缺标签与 5 个含 NaN 窗口。
    assert row["windows"] == 18


# --------------------------------------------------------------------------- #
# 7. 4 号接口：只认新 rc_*，缺失不填 0，旧 feedback 不得当别名
# --------------------------------------------------------------------------- #
def _write_rebalance_csv(path: Path, fields, rows) -> None:
    with open(path, "w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        for row in rows:
            writer.writerow({key: row.get(key, "") for key in fields})


def test_group_risk_analysis_does_not_alias_old_feedback_and_keeps_nan(tmp_path):
    daily = tmp_path / "daily_portfolio.csv"
    with open(daily, "w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(
            stream, fieldnames=(
                "date", "strategy", "group", "daily_return", "market_state_label",
                "w_510300", "w_511010", "w_518880",
            ))
        writer.writeheader()
        writer.writerow({
            "date": "2020-01-02", "strategy": "A_no_feedback", "group": "A",
            "daily_return": "0.001", "market_state_label": "risk_on",
            "w_510300": "0.4", "w_511010": "0.3", "w_518880": "0.3",
        })

    rebalance = tmp_path / "rebalance_risk.csv"
    fields = (
        "signal_date", "trade_date", "strategy", "group", "turnover",
        "cost_amount", "risk_contribution_510300", "risk_contribution_511010",
        "risk_contribution_518880",
    )
    _write_rebalance_csv(rebalance, fields, [{
        "signal_date": "2019-12-31", "trade_date": "2020-01-02",
        "strategy": "A_no_feedback", "group": "A", "turnover": "0.1",
        "cost_amount": "30.0", "risk_contribution_510300": "0.5",
        "risk_contribution_511010": "0.3", "risk_contribution_518880": "0.2",
    }])

    rows = gra.load_unified_tables(str(daily), str(rebalance))
    assert len(rows) == 1
    row = rows[0]
    assert row["strategy"] == "A_no_feedback"
    assert row["signal_date"] == "2019-12-31"
    assert row["trade_date"] == "2020-01-02"
    assert row["matched"] is True
    # 旧 feedback.risk_contribution 不得被当成成交后 rc_*。
    assert math.isnan(row["rc_stock"])
    assert math.isnan(row["rc_before_stock"])
    assert math.isnan(row["max_budget_deviation"])
    # 成交后权重回退到逐日表成交日行。
    assert row["w_stock"] == pytest.approx(0.4)


def test_group_risk_analysis_requires_trade_date(tmp_path):
    daily = tmp_path / "daily_portfolio.csv"
    _write_daily_csv(daily, [{
        "date": "2020-01-02", "strategy": "A_no_feedback", "group": "A",
        "daily_return": "0.001", "market_state_label": "risk_on",
    }])
    rebalance = tmp_path / "rebalance_risk.csv"
    _write_rebalance_csv(
        rebalance, ("signal_date", "strategy", "group"),
        [{"signal_date": "2019-12-31", "strategy": "A_no_feedback", "group": "A"}],
    )
    with pytest.raises(ValueError, match="trade_date"):
        gra.load_unified_tables(str(daily), str(rebalance))


# --------------------------------------------------------------------------- #
# 8. Formal 门禁拒绝 Offline / 不完整结果
# --------------------------------------------------------------------------- #
def test_formal_gate_rejects_offline_run(tmp_path):
    (tmp_path / "run_config.json").write_text(json.dumps({
        "mode": "offline", "api_called": False, "provider": "offline_mock",
        "prompt_version": "2.0",
        "config": {"backtest": {}, "initial_conditions": {}},
        "matrix": {"sha256": "0" * 64},
        "config_hash": "run-hash", "resolved": {"signals": []},
    }), encoding="utf-8")
    (tmp_path / "state.json").write_text(json.dumps({
        "mode": "offline", "provider": "offline_mock",
        "config_hash": "state-hash", "matrix_sha256": "1" * 64,
        "completed": {},
    }), encoding="utf-8")
    (tmp_path / "summary.json").write_text(json.dumps({
        "status": "completed", "provider": "offline_mock",
    }), encoding="utf-8")

    with pytest.raises(ValueError) as excinfo:
        validation.validate_formal_run(tmp_path, {}, {}, [])
    message = str(excinfo.value)
    assert "Formal 门禁未通过" in message
    assert "offline" in message
    assert "offline_mock" in message


def test_offline_validation_requires_all_seven_strategies():
    with pytest.raises(ValueError, match="缺少策略"):
        validation.validate_grouped({}, mode=C.MODE_OFFLINE)


def _write_formal_gate_files(run_dir: Path, signals=(), outputs=None) -> None:
    (run_dir / "run_config.json").write_text(json.dumps({
        "mode": "live", "api_called": True, "provider": "deepseek",
        "prompt_version": "2.1",
        "config": {"backtest": {}, "initial_conditions": {}},
        "matrix": {"sha256": "0" * 64},
        "config_hash": "hash", "resolved": {"signals": list(signals)},
    }), encoding="utf-8")
    (run_dir / "state.json").write_text(json.dumps({
        "mode": "live", "provider": "deepseek", "config_hash": "hash",
        "matrix_sha256": "0" * 64, "completed": {},
    }), encoding="utf-8")
    summary = {"status": "completed", "provider": "deepseek"}
    if outputs is not None:
        summary["outputs_sha256"] = outputs
    (run_dir / "summary.json").write_text(json.dumps(summary), encoding="utf-8")


def test_formal_gate_short_signal_list_is_rejected_without_indexerror(tmp_path):
    _write_formal_gate_files(tmp_path, signals=())
    cycles = tmp_path / "cycles"
    cycles.mkdir()
    (cycles / "cycle_001_2015-08-31_A.json").write_text(json.dumps({
        "group": "A", "cycle_index": 1, "signal_date": "2015-08-31",
        "mode": "live", "api_called": True, "run_id": None,
        "decision": {"decision_status": "ok"}, "trade_date": "2015-09-01",
    }), encoding="utf-8")

    with pytest.raises(ValueError) as excinfo:
        validation.validate_formal_run(tmp_path, {}, {}, [])
    # 旧实现会在这里抛 IndexError；现在必须是可读的门禁错误。
    assert "超出冻结信号日数量" in str(excinfo.value)


def test_formal_gate_rejects_same_day_different_batch_csv(tmp_path):
    daily = tmp_path / "daily_portfolio.csv"
    daily.write_text(
        "date,strategy\n2015-09-01,A_no_feedback\n", encoding="utf-8")
    rebalance = tmp_path / "rebalance_risk.csv"
    rebalance.write_text(
        "signal_date,strategy\n2015-08-31,A_no_feedback\n", encoding="utf-8")
    _write_formal_gate_files(tmp_path, outputs={
        "daily_portfolio.csv": "0" * 64,
        "rebalance_risk.csv": hashlib.sha256(rebalance.read_bytes()).hexdigest(),
    })

    with pytest.raises(ValueError) as excinfo:
        validation.validate_formal_run(tmp_path, {}, {}, [])
    assert "哈希与运行记录不一致" in str(excinfo.value)


def test_formal_gate_binds_analysis_csv_to_run_record(tmp_path):
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    daily = run_dir / "daily_portfolio.csv"
    daily.write_text(
        "date,strategy\n2015-09-01,A_no_feedback\n", encoding="utf-8")
    rebalance = run_dir / "rebalance_risk.csv"
    rebalance.write_text(
        "signal_date,strategy\n2015-08-31,A_no_feedback\n", encoding="utf-8")
    _write_formal_gate_files(run_dir, signals=(), outputs={
        "daily_portfolio.csv": hashlib.sha256(daily.read_bytes()).hexdigest(),
        "rebalance_risk.csv": hashlib.sha256(rebalance.read_bytes()).hexdigest(),
    })
    other_batch = tmp_path / "other_batch_daily.csv"
    other_batch.write_text(
        "date,strategy\n2015-09-01,B_return_feedback\n", encoding="utf-8")

    with pytest.raises(ValueError) as excinfo:
        validation.validate_formal_run(
            run_dir, {}, {}, [], daily_csv=other_batch)
    assert "分析模块传入的 daily_portfolio.csv" in str(excinfo.value)


def test_offline_chart_prefix_is_explicit():
    from performance import plotting

    assert plotting._mode_prefix(C.MODE_OFFLINE) == "[Offline 离线联调结果] "
    assert plotting._mode_prefix(C.MODE_MOCK) == "[Mock 模拟结果] "
    assert plotting._mode_prefix(C.MODE_FORMAL) == "[Formal 正式结果] "


# --------------------------------------------------------------------------- #
# 9. 旧接口兼容：旧表只有 group 时补 strategy
# --------------------------------------------------------------------------- #
def test_loader_maps_legacy_group_only_table(tmp_path):
    path = tmp_path / "daily_portfolio.csv"
    with open(path, "w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(
            stream, fieldnames=("date", "group", "daily_return"))
        writer.writeheader()
        writer.writerow({"date": "2015-09-01", "group": "B", "daily_return": "0.001"})
    grouped = loader.read_daily_portfolio(path)
    assert list(grouped) == ["B_return_feedback"]
    assert grouped["B_return_feedback"][0]["strategy"] == "B_return_feedback"
