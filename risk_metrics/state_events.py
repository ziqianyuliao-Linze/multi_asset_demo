"""状态切换事件表与切换前后的风险归因（4 号，第三阶段）。

输入是纯数据：收益 records、每期状态标签、事件日。
不参与模型输入，也不改 A—D 反馈字段；结果只写文件与日志。

records 形态沿用第二阶段：[(日期字符串, [stock, bond, gold 收益]), ...]
"""

from __future__ import annotations

import csv
import math
from typing import Any, Dict, Iterable, List, Mapping, Sequence, Tuple

try:
    from . import risk_feedback as rf
except ImportError:                     # 以 risk_metrics 为根目录直接运行时
    import risk_feedback as rf

ASSETS = ("stock", "bond", "gold")
NAMES_CN = {"stock": "股票", "bond": "债券", "gold": "黄金"}


def detect_events(labels: Sequence[Tuple[str, str]], layer: str = "tactical") -> List[Dict[str, Any]]:
    """从 (日期, 标签) 序列里找切换点。

    返回 [{date, layer, previous, current, days_in_previous}]；首个日期不算切换。
    """
    if not labels:
        return []
    result: List[Dict[str, Any]] = []
    start = labels[0][0]
    previous = labels[0][1]
    for day, label in labels[1:]:
        if label != previous:
            result.append({
                "date": day,
                "layer": layer,
                "previous": previous,
                "current": label,
                "days_in_previous": _trading_days_between(start, day, labels),
            })
            start, previous = day, label
    return result


def _trading_days_between(start: str, end: str, labels: Sequence[Tuple[str, str]]) -> int:
    days = [d for d, _ in labels if start <= d < end]
    return len(days)


def _window(records, start: str, end: str):
    return [row for day, row in records if start <= day <= end]


def _portfolio_series(records, weights: Sequence[float], start: str, end: str) -> List[float]:
    out = []
    for day, row in records:
        if start <= day <= end:
            out.append(sum(w * r for w, r in zip(weights, row)))
    return out


def _max_drawdown(returns: Sequence[float]) -> float:
    nav, peak, worst = 1.0, 1.0, 0.0
    for r in returns:
        nav *= (1 + r)
        peak = max(peak, nav)
        worst = min(worst, nav / peak - 1)
    return float(worst)


def _window_risk(records, weights, start: str, end: str) -> Dict[str, float]:
    series = _portfolio_series(records, weights, start, end)
    if len(series) < 2:
        raise ValueError(f"{start}~{end} 观测不足，无法计算窗口风险")
    center = sum(series) / len(series)
    variance = sum((r - center) ** 2 for r in series) / (len(series) - 1)
    losses = sorted(-r for r in series)[: max(1, math.ceil(0.05 * len(series)))]
    return {
        "days": len(series),
        "annual_vol": math.sqrt(variance * 250),
        "max_drawdown": _max_drawdown(series),
        "cvar_95": sum(losses) / len(losses),
        "cum_return": math.prod(1 + r for r in series) - 1,
    }


def transition_attribution(records, weights: Sequence[float], event_date: str,
                           window: int = 60) -> Dict[str, Any]:
    """切换事件前后各 window 日的风险对比与风险贡献分解。

    前窗口止于事件日前一日，后窗口从事件日开始，避免跨期污染。
    """
    days = [day for day, _ in records]
    if event_date not in days:
        raise ValueError(f"事件日 {event_date} 不在收益序列中")
    index = days.index(event_date)
    before_days = days[max(0, index - window): index]
    after_days = days[index: index + window]
    if len(before_days) < 20 or len(after_days) < 20:
        raise ValueError("事件前后窗口不足 20 日，无法归因")

    before = _window_risk(records, weights, before_days[0], before_days[-1])
    after = _window_risk(records, weights, after_days[0], after_days[-1])

    cov_before, _ = rf.covariance_at(records, before_days[-1])
    cov_after, _ = rf.covariance_at(records, after_days[-1])
    rc_before = rf.risk_contributions(list(weights), cov_before)
    rc_after = rf.risk_contributions(list(weights), cov_after)
    decomposition = rf.change_attribution(list(weights), list(weights),
                                          cov_before, cov_after, before_days[-1])

    return {
        "event_date": event_date,
        "window": window,
        "before": {"start": before_days[0], "end": before_days[-1], **before},
        "after": {"start": after_days[0], "end": after_days[-1], **after},
        "rc_before": dict(zip(ASSETS, rc_before)),
        "rc_after": dict(zip(ASSETS, rc_after)),
        "rc_change": {a: rc_after[i] - rc_before[i] for i, a in enumerate(ASSETS)},
        "change_attribution": decomposition,
        "vol_change": after["annual_vol"] - before["annual_vol"],
        "dd_change": after["max_drawdown"] - before["max_drawdown"],
    }


def write_events_csv(events: Iterable[Mapping[str, Any]], path) -> str:
    rows = list(events)
    fields = ["date", "layer", "previous", "current", "days_in_previous"]
    with open(path, "w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        for row in rows:
            writer.writerow({k: row.get(k) for k in fields})
    return str(path)
