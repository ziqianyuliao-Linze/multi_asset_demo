"""基准与组合的风险绩效口径（4 号，第三阶段）。

【用途声明】本文件只用于**指标交叉核验**，帮助确认风险模块计算是否自洽；
正式七策略绩效口径由 3 号统一负责，本文件不构成另一套正式评价标准。

给 3 号的传统基准和 5 号的回测结果提供同一套风险绩效计算，
避免每个模块各写一份、口径漂移。只读，不修改任何已冻结接口。

records：[(日期, [stock, bond, gold 收益]), ...]
weights：长度 3 的权重，或 {日期: [w1,w2,w3]} 的逐日权重。
"""

from __future__ import annotations

import math
from typing import Any, Callable, Dict, List, Mapping, Sequence, Tuple

ASSETS = ("stock", "bond", "gold")
RISK_FREE_RATE = 0.015


def portfolio_returns(records, weights) -> List[Tuple[str, float]]:
    """把逐日权重换成组合日收益序列。"""
    if isinstance(weights, Mapping):
        series = []
        for day, row in records:
            w = weights.get(day)
            if w is None:
                continue
            series.append((day, sum(wi * ri for wi, ri in zip(w, row))))
        return series
    w = list(weights)
    return [(day, sum(wi * ri for wi, ri in zip(w, row))) for day, row in records]


def max_drawdown(returns: Sequence[float]) -> float:
    nav = peak = 1.0
    worst = 0.0
    for r in returns:
        nav *= (1 + r)
        peak = max(peak, nav)
        worst = min(worst, nav / peak - 1)
    return float(worst)


def cvar(returns: Sequence[float], level: float = 0.95) -> float:
    """正数表示损失，250 日口径由调用方截取。"""
    if not returns:
        raise ValueError("收益序列为空")
    k = max(1, math.ceil((1 - level) * len(returns) - 1e-9))
    losses = sorted((-r for r in returns), reverse=True)[:k]
    return float(sum(losses) / k)


def performance(returns: Sequence[float], periods: int = 250) -> Dict[str, float]:
    """年化收益、年化波动、最大回撤、Sharpe、Calmar、CVaR95。"""
    if len(returns) < 2:
        raise ValueError("至少需要 2 个收益观测")
    count = len(returns)
    nav = 1.0
    for r in returns:
        nav *= (1 + r)
    years = count / periods
    annual_return = nav ** (1 / years) - 1 if years > 0 else 0.0
    center = sum(returns) / count
    variance = sum((r - center) ** 2 for r in returns) / (count - 1)
    annual_vol = math.sqrt(variance * periods)
    drawdown = max_drawdown(returns)
    sharpe = (annual_return - RISK_FREE_RATE) / annual_vol if annual_vol > 0 else float("nan")
    calmar = annual_return / abs(drawdown) if drawdown < 0 else float("nan")
    return {
        "days": count,
        "nav": nav,
        "annual_return": annual_return,
        "annual_vol": annual_vol,
        "max_drawdown": drawdown,
        "sharpe": sharpe,
        "calmar": calmar,
        "cvar_95": cvar(returns[-250:] if count >= 250 else returns),
    }


def evaluate(records, weights) -> Dict[str, float]:
    series = [r for _, r in portfolio_returns(records, weights)]
    return performance(series)


def risk_contribution_average(records, weights, window: int = 250) -> Dict[str, float]:
    """最近 window 日的平均风险贡献占比，用于基准与组合的风险结构对照。"""
    try:
        from . import risk_feedback as rf
    except ImportError:                     # 以 risk_metrics 为根目录运行
        import risk_feedback as rf          # type: ignore[no-redef]

    tail = records[-window:]
    if len(tail) < 3:
        raise ValueError("样本不足，无法计算风险贡献")
    cov = rf.covariance([row for _, row in tail])
    w = list(weights)
    rc = rf.risk_contributions(w, cov)
    return dict(zip(ASSETS, rc))
