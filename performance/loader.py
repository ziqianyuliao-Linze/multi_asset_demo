"""统一结果表的加载与拼装：基准策略账本 ↔ 5 号 daily_portfolio.csv 同一行结构。

基准策略输入是 ``results/baseline/ledger_<strategy>.jsonl``（backtest_engine 账本），
模型策略输入是 5 号输出的 ``daily_portfolio.csv``。两者在这里被规范成
``contract.DAILY_PORTFOLIO_FIELDS`` 一致的行列表，后续绩效与绘图只认这一种结构。

没有正式模型结果时，``mock_model_rows`` 用基准策略收益加确定性扰动生成四条
**明确标注 synthetic** 的模拟曲线，仅用于打通绩效与绘图流水线；正式结果出来后
直接把 5 号 CSV 放进输入目录即可，不需要改本模块。
"""
from __future__ import annotations

import csv
import json
import math
from pathlib import Path

import numpy as np

from performance import contract as C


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
            row = {
                "date": rec["date"], "strategy": strategy,
                "group": C.STRATEGIES[strategy]["group"],
                "beginning_nav": rec["beginning_nav"],
                "pre_trade_nav": rec["pre_trade_nav"],
                "ending_nav": rec["ending_nav"],
                "gross_return": rec["gross_return"], "net_return": rec["net_return"],
                "cost_amount": rec["cost_amount"], "turnover": rec["turnover"],
                "market_state": "", "market_state_label": "",
            }
            for code in C.ASSET_CODES:
                row[f"w_{code}"] = weights[code]
                row[f"budget_{code}"] = budget[code]
            rows.append(row)
    return rows


def load_benchmark_dir(backtest_dir: Path,
                       strategies=C.BENCHMARK_KEYS) -> dict[str, list[dict]]:
    out = {}
    for key in strategies:
        path = Path(backtest_dir) / f"ledger_{key}.jsonl"
        if not path.exists():
            raise FileNotFoundError(f"缺少基准策略账本：{path}")
        out[key] = benchmark_rows(path, key)
    return out


# --------------------------------------------------------------------------- #
# 二、5 号 daily_portfolio.csv → 统一行
# --------------------------------------------------------------------------- #
def read_daily_portfolio(path: Path) -> dict[str, list[dict]]:
    """读 5 号统一输出，按 strategy 分组；缺列时补空，数值列容错。"""
    grouped: dict[str, list[dict]] = {}
    with open(path, encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        for raw in reader:
            row = {k: raw.get(k, "") for k in C.DAILY_PORTFOLIO_FIELDS}
            for num in ("beginning_nav", "pre_trade_nav", "ending_nav", "gross_return",
                        "net_return", "cost_amount", "turnover"):
                row[num] = float(row[num]) if row[num] not in ("", None) else 0.0
            for code in C.ASSET_CODES:
                for prefix in ("w", "budget"):
                    col = f"{prefix}_{code}"
                    row[col] = float(row[col]) if row[col] not in ("", None) else 0.0
            grouped.setdefault(row["strategy"], []).append(row)
    for rows in grouped.values():
        rows.sort(key=lambda r: r["date"])
    return grouped


# --------------------------------------------------------------------------- #
# 三、模拟模型策略（仅测试流水线，明确标注 synthetic）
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
        pre_trade = beginning
        ending = pre_trade * (1.0 + float(ret[t]))
        turnover = 0.03 if t > 0 and row["date"][:7] != rows[t - 1]["date"][:7] else 0.0
        cost = 2.0 * C.COST_RATE * pre_trade * turnover
        new = dict(row)
        new.update({
            "strategy": strategy, "group": C.STRATEGIES[strategy]["group"],
            "beginning_nav": beginning, "pre_trade_nav": pre_trade, "ending_nav": ending,
            "gross_return": float(ret[t]), "net_return": float(ret[t]),
            "cost_amount": cost, "turnover": turnover,
            "market_state": "", "market_state_label": "",
        })
        out.append(new)
        nav = ending
    return out


# --------------------------------------------------------------------------- #
# 四、客观标签回填（同一信号日七种策略一致，不进模型输入）
# --------------------------------------------------------------------------- #
def attach_labels(rows: list[dict], labels: dict[str, dict], signals: list[str]) -> None:
    """就地回填 market_state_label：取不晚于当日的最近信号日标签。"""
    signals = sorted(signals)
    for row in rows:
        date = row["date"]
        current = None
        for sig in signals:
            if sig <= date:
                current = sig
            else:
                break
        if current and current in labels:
            row["market_state_label"] = labels[current]["market_state_label"]
