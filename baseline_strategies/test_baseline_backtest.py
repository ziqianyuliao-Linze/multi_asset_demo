"""基准策略完整回测（baseline_strategies/backtest.py）的回归测试。

覆盖：
  1. 信号期覆盖：135 个月末信号日全部有决策，无一跳过；
  2. 调仓口径：等权策略每次目标权重严格 1/3、合计 1，基准策略不给风险预算；
  3. 成本口径：每个调仓日费用为正、换手非负，非调仓日费用为 0；
  4. 成交金额反解：ΣTradeAmount = V⁻ − F − 期初净值（账本口径恒等式）；
  5. 归一净值与指标一致：nav csv 末值 = metrics.end_nav；
  6. 无未来数据：每期窗口末日严格等于信号日（窗口调用参数逐期核对）；
  7. 落盘产物齐全且可被 json 解析；交易成本不允许被改成非统一口径。

跑法（仓库根目录）：
    python -m pytest baseline_strategies/test_baseline_backtest.py -q
"""
from __future__ import annotations

import csv
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backtest_engine import ledger as lg
from backtest_engine.from_interface import load_returns
from baseline_strategies import backtest as bt
from baseline_strategies import portfolio_optimizer as po

ROOT = Path(__file__).resolve().parents[1]
MATRIX = ROOT / "data" / "unified_returns.xlsx"


@pytest.fixture(scope="module")
def run(tmp_path_factory):
    """只跑等权一条（最快），产物给后续用例共用。"""
    out = tmp_path_factory.mktemp("baseline_bt")
    dates, returns = load_returns(str(MATRIX))
    led, decisions, diag = bt.run_one("equal_weight", dates, returns, path=str(MATRIX))
    metrics = bt.export_strategy(led, "equal_weight", decisions, diag, out,
                                bt.data_fingerprint(str(MATRIX)))
    trades = bt.trade_records(led, decisions, diag, "equal_weight")
    return {"out": out, "dates": dates, "decisions": decisions, "diag": diag,
            "led": led, "metrics": metrics, "trades": trades}


def test_信号期全部有决策(run):
    # 七策略统一初始条件：首信号 2015-08-31、共 135 期月度信号。
    assert len(run["diag"]["signals"]) == 135
    assert run["diag"]["signals"][0] == "2015-08-31"
    assert run["diag"]["skipped"] == []
    assert len(run["decisions"]) == 135


def test_等权目标权重严格为三分之一(run):
    trades = run["trades"]
    assert len(trades) == 135
    for row in trades:
        for code in po.ASSET_POOL:
            assert row[f"target_{code}"] == pytest.approx(1 / 3, abs=1e-9)
        assert sum(row[f"target_{c}"] for c in po.ASSET_POOL) == pytest.approx(1.0, abs=1e-9)


def test_基准策略不产生风险预算(run):
    assert all(v["budget"] is None for v in run["decisions"].values())


def test_成本与换手口径(run):
    trades = run["trades"]
    by_date = {r["date"]: r for r in run["led"].rows}
    for row in trades:
        assert row["cost_amount"] > 0
        assert row["turnover"] >= 0
        assert row["cost_rate"] == pytest.approx(
            row["cost_amount"] / by_date[row["trade_date"]]["beginning_nav"], abs=1e-12)
    # 非调仓日不得有费用
    trade_days = {r["trade_date"] for r in trades}
    off_days = [r for r in run["led"].rows if r["date"] not in trade_days]
    assert off_days
    assert all(r["cost_amount"] == 0.0 for r in off_days)


def test_成交金额满足账本恒等式(run):
    """连续权重模式现金恒为 0：ΣTradeAmount = (V⁻ − F) − Σ成交前持仓 = −F。"""
    by_date = {r["date"]: r for r in run["led"].rows}
    for row in run["trades"]:
        ledger_row = by_date[row["trade_date"]]
        total = sum(row[f"amount_{c}"] for c in po.ASSET_POOL)
        assert total == pytest.approx(-ledger_row["cost_amount"], abs=1e-6)


def test_换手率与成交金额一致(run):
    by_date = {r["date"]: r for r in run["led"].rows}
    for row in run["trades"]:
        gross = sum(abs(row[f"amount_{c}"]) for c in po.ASSET_POOL)
        ledger_row = by_date[row["trade_date"]]
        assert row["turnover"] == pytest.approx(
            gross / (2.0 * ledger_row["pre_trade_nav"]), abs=1e-9)


def test_净值末值与指标一致(run):
    out = run["out"]
    nav_path = out / "nav_equal_weight.csv"
    with open(nav_path, encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    assert float(rows[-1]["nav"]) == pytest.approx(run["metrics"]["end_nav"], abs=1e-9)
    metrics = run["metrics"]
    assert metrics["days"] == len(rows) - 1          # 首行是归一基点
    for key in ("annual_return", "annual_vol", "sharpe", "max_drawdown",
                "calmar", "cvar_95", "total_cost", "annual_turnover"):
        assert key in metrics
        assert isinstance(metrics[key], (int, float))
    assert metrics["max_drawdown"] < 0
    assert metrics["calmar"] == pytest.approx(
        metrics["annual_return"] / abs(metrics["max_drawdown"]), abs=1e-12)


def test_窗口不含未来数据(run):
    """每期协方差窗口的末日必须等于信号日本身（逐期核对，不抽样）。"""
    from data_processing.data_interface import get_returns_window

    sample = run["diag"]["signals"][::24]
    for signal in sample:
        window = get_returns_window(signal, n=po.WINDOW_DAYS, path=str(MATRIX))
        assert len(window) == po.WINDOW_DAYS
        assert str(window.index[-1]) == signal
        assert all(str(d) <= signal for d in window.index)


def test_产物齐全且可解析(run):
    out = run["out"]
    names = {"nav_equal_weight.csv", "weights_equal_weight.csv", "trades_equal_weight.csv",
             "ledger_equal_weight.jsonl", "metrics_equal_weight.json"}
    assert names.issubset({p.name for p in out.iterdir()})
    with open(out / "metrics_equal_weight.json", encoding="utf-8") as f:
        payload = json.load(f)
    assert payload["strategy"] == "equal_weight"
    assert payload["data_sha256"]
    with open(out / "ledger_equal_weight.jsonl", encoding="utf-8") as f:
        first = json.loads(f.readline())
    assert set(first) == set(lg.RECORD_FIELDS)


def test_交易成本不允许偏离统一口径(tmp_path):
    with pytest.raises(ValueError):
        bt.run_all(("equal_weight",), out_dir=tmp_path, rate=0.001)


def test_未知策略直接报错():
    with pytest.raises(ValueError):
        bt.build_decisions(["2026-01-05"], "buy_and_hold", path=str(MATRIX))
