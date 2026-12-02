"""统一结果表的加载与拼装：基准策略账本 ↔ 5 号 CSV 同一行结构。

基准策略输入是 ``results/baseline/ledger_<strategy>.jsonl`` 与
``results/baseline/rebalance_risk_<strategy>.csv``（backtest_engine 账本和统一调仓
风险表）；模型策略输入是 5 号输出的 ``daily_portfolio.csv`` 与
``rebalance_risk.csv``。两者在这里被规范成 ``contract`` 一致的行列表，后续绩效与
绘图只认这一种结构。

没有正式模型结果时，``mock_model_rows`` 用基准策略收益加确定性扰动生成四条
**明确标注 synthetic_mock** 的模拟曲线，仅用于打通绩效与绘图流水线；正式结果
出来后直接把 5 号 CSV 放进输入目录即可，不需要改本模块。

字段对齐原则：本模块只做字段映射和缺失保留，不重新定义 5 号公共接口；风险预算
``budget``、风险贡献 ``rc``、预算偏差 ``dev`` 与资金权重 ``w`` 分列保存。
"""
from __future__ import annotations

import csv
import json
import math
from pathlib import Path

import numpy as np

from performance import contract as C


def _num(value):
    """转有限数值；空值、空字符串、NaN/Inf 一律保留 None，不填 0。"""
    if value in ("", None):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


# --------------------------------------------------------------------------- #
# 一、基准策略账本 → 统一行
# --------------------------------------------------------------------------- #
def benchmark_rows(ledger_path: Path, strategy: str) -> list[dict]:
    """读 backtest_engine 账本 JSONL，输出统一 daily_portfolio 行。"""
    rows: list[dict] = []
    with open(ledger_path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            rec = json.loads(line)
            weights = rec["actual_weights"]
            budget = rec["effective_budget"]
            asset_returns = rec.get("asset_returns", {})
            row = {
                "date": rec["date"], "strategy": strategy,
                "group": C.STRATEGIES[strategy]["group"],
                "beginning_nav": float(rec["beginning_nav"]),
                "pre_trade_nav": float(rec["pre_trade_nav"]),
                "ending_nav": float(rec["ending_nav"]),
                "gross_return": float(rec["gross_return"]),
                "net_return": float(rec["net_return"]),
                "cost_amount": float(rec["cost_amount"]),
                "cost_rate": float(rec.get("cost_rate", 0.0)),
                "turnover": float(rec["turnover"]),
                "market_state": "", "market_state_label": "",
            }
            for code in C.ASSET_CODES:
                row[f"ret_{code}"] = _num(asset_returns.get(code))
                row[f"w_{code}"] = float(weights[code])
                row[f"budget_{code}"] = float(budget[code])
                row[f"rc_{code}"] = None
                row[f"dev_{code}"] = None
            for field in C._CONCENTRATION_FIELDS:
                row[field] = None
            rows.append(row)
    return [r for r in rows if r["date"] >= C.EVAL_START]


def load_benchmark_dir(backtest_dir: Path,
                       strategies=C.BENCHMARK_KEYS) -> dict[str, list[dict]]:
    out = {}
    for key in strategies:
        path = Path(backtest_dir) / f"ledger_{key}.jsonl"
        if not path.exists():
            raise FileNotFoundError(f"缺少基准策略账本：{path}")
        out[key] = benchmark_rows(path, key)
    return out


def _read_unified_csv(path: Path, fields: tuple[str, ...], strategy_field: str,
                      date_field: str) -> dict[str, list[dict]]:
    grouped: dict[str, list[dict]] = {}
    with open(path, encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        for raw in reader:
            row: dict = {}
            for field in fields:
                if field in ("strategy", "group", "status", "max_rc_asset",
                              "market_state", "market_state_label", "mode",
                              "data_source", "signal_date", "trade_date", "date"):
                    row[field] = raw.get(field, "")
                else:
                    row[field] = _num(raw.get(field))
            strategy = row[strategy_field]
            grouped.setdefault(strategy, []).append(row)
    for rows in grouped.values():
        rows.sort(key=lambda r: str(r[date_field]))
    return grouped


def read_daily_portfolio(path: Path) -> dict[str, list[dict]]:
    """读 5 号统一逐日结果，按 strategy 分组；缺列保留 None，数值列不填 0。"""
    return _read_unified_csv(Path(path), C.DAILY_PORTFOLIO_FIELDS, "strategy", "date")


def read_rebalance_risk(path: Path) -> dict[str, list[dict]]:
    """读 5 号统一调仓风险表，按 strategy 分组。"""
    return _read_unified_csv(Path(path), C.REBALANCE_RISK_FIELDS, "strategy", "trade_date")


def load_benchmark_rebalance_dir(backtest_dir: Path,
                                 strategies=C.BENCHMARK_KEYS) -> dict[str, list[dict]]:
    out = {}
    for key in strategies:
        path = Path(backtest_dir) / f"rebalance_risk_{key}.csv"
        if not path.exists():
            raise FileNotFoundError(f"缺少基准策略调仓风险表：{path}")
        grouped = read_rebalance_risk(path)
        if key not in grouped:
            raise FileNotFoundError(f"{path} 中没有策略 {key}")
        out[key] = grouped[key]
    return out


# --------------------------------------------------------------------------- #
# 二、模拟模型策略（仅测试流水线，明确标注 synthetic）
# --------------------------------------------------------------------------- #
def mock_model_rows(base_rows: list[dict], strategy: str, seed: int,
                    alpha: float, noise_vol: float) -> list[dict]:
    """用基准收益加确定性扰动生成模拟模型策略的逐日行。

    参数：alpha 为年化超额（小数，如 0.02），noise_vol 为日收益扰动波动。
    成本与换手按账本同口径近似：cost ≈ 2·rate·V⁻·turnover。
    """
    rng = np.random.default_rng(seed)
    rows = [r for r in base_rows if r["date"] >= C.EVAL_START]
    if not rows:
        raise ValueError("基准区间内没有可用于模拟的行")
    base_ret = np.array([r["net_return"] for r in rows], dtype=float)
    ar = 0.3
    eps = np.zeros(len(rows))
    for t in range(1, len(rows)):
        eps[t] = ar * eps[t - 1] + math.sqrt(noise_vol ** 2 * (1 - ar ** 2)) * rng.standard_normal()
    ret = base_ret + alpha / C.TRADING_DAYS + eps

    nav = 1.0
    out: list[dict] = []
    for t, row in enumerate(rows):
        beginning = nav
        gross = float(ret[t])
        pre_trade = beginning * (1.0 + gross)
        turnover = 0.03 if t > 0 and row["date"][:7] != rows[t - 1]["date"][:7] else 0.0
        cost = 2.0 * C.COST_RATE * pre_trade * turnover
        ending = pre_trade - cost
        net = ending / beginning - 1.0
        new = dict(row)
        new.update({
            "strategy": strategy, "group": C.STRATEGIES[strategy]["group"],
            "beginning_nav": beginning, "pre_trade_nav": pre_trade, "ending_nav": ending,
            "gross_return": gross, "net_return": net,
            "cost_amount": cost, "cost_rate": C.COST_RATE if turnover > 0 else 0.0,
            "turnover": turnover,
            "market_state": "", "market_state_label": "",
        })
        for code in C.ASSET_CODES:
            new[f"rc_{code}"] = None
            new[f"dev_{code}"] = None
        for field in C._CONCENTRATION_FIELDS:
            new[field] = None
        out.append(new)
        nav = ending
    return out


# --------------------------------------------------------------------------- #
# 三、客观标签回填（同一信号日七种策略一致，不进模型输入）
# --------------------------------------------------------------------------- #
def _attach_label(rows: list[dict], labels: dict[str, dict], signals: list[str],
                  date_field: str) -> None:
    signals = sorted(signals)
    for row in rows:
        date = row[date_field]
        current = None
        for sig in signals:
            if sig <= date:
                current = sig
            else:
                break
        if current and current in labels:
            row["market_state_label"] = labels[current]["market_state_label"]


def attach_labels(rows: list[dict], labels: dict[str, dict], signals: list[str]) -> None:
    """就地回填逐日表 market_state_label：取不晚于当日的最近信号日标签。"""
    _attach_label(rows, labels, signals, "date")


def attach_rebalance_labels(rows: list[dict], labels: dict[str, dict],
                            signals: list[str]) -> None:
    """就地回填调仓风险表标签：信号日与标签一一对应。"""
    _attach_label(rows, labels, signals, "signal_date")
