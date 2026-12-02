"""状态条件下的风险画像（4 号，第三阶段）。

术语规范（第三阶段统一）：
  market_state        DeepSeek 自主判断的市场状态，属于模型输出；
  market_state_label  3 号提供的独立客观市场状态标签，用于七策略横向比较，不进入模型输入；
  strategic_status / tactical_status  战略层、战术层的数据完整性状态（ok/partial/missing）；
  rule_state_label    本模块的临时开发标签（组合 60 日波动分位三档），不进入正式结果；
                      仅在 3 号标签就绪前用于跑通链路与自测。

回答一个问题：处在某个状态时，组合的风险指标通常是什么水平。
只读现有收益矩阵，不进入模型输入，不改 A—D 反馈字段。

records 形态沿用第二阶段：[(日期字符串, [stock, bond, gold 收益]), ...]
"""

from __future__ import annotations

import csv
import math
from typing import Any, Dict, Iterable, List, Mapping, Sequence, Tuple

ASSETS = ("stock", "bond", "gold")
STATE_ORDER = ("low_vol", "mid_vol", "high_vol")
LABEL_KIND = "rule_state_label"      # 4 号占位口径；3 号正式标签记作 market_state_label


def _portfolio_series(records, weights) -> List[Tuple[str, float]]:
    return [(day, sum(w * r for w, r in zip(weights, row))) for day, row in records]


def _rolling_vol(series: List[Tuple[str, float]], window: int) -> List[Tuple[str, float]]:
    values = [v for _, v in series]
    out = []
    for i in range(window - 1, len(values)):
        chunk = values[i - window + 1: i + 1]
        center = sum(chunk) / len(chunk)
        variance = sum((x - center) ** 2 for x in chunk) / (len(chunk) - 1)
        out.append((series[i][0], math.sqrt(variance * 250)))
    return out


def rule_state_labels(records, weights, window: int = 60,
                      low: float = 1 / 3, high: float = 2 / 3,
                      min_history: int = 120) -> List[Tuple[str, str]]:
    """规则版状态标签（占位，等 3 号正式接口）。

    用组合 60 日年化波动的**历史分位**切三档，分位只用当日及以前的数据，
    因此不会引入未来信息。三档：low_vol / mid_vol / high_vol。

    历史不足 min_history 个波动观测时不打标签（避免开头几天因样本过少被误判为
    高波动），返回的标签起点会比收益序列晚 window-1+min_history 个交易日。
    """
    series = _portfolio_series(records, weights)
    vols = _rolling_vol(series, window)
    labels: List[Tuple[str, str]] = []
    history: List[float] = []
    for day, vol in vols:
        history.append(vol)
        if len(history) < min_history:
            continue
        ordered = sorted(history)
        rank = sum(1 for v in ordered if v <= vol) / len(ordered)
        label = "low_vol" if rank <= low else ("high_vol" if rank >= high else "mid_vol")
        labels.append((day, label))
    return labels


def smooth_labels(labels: Sequence[Tuple[str, str]], min_duration: int = 5
                  ) -> List[Tuple[str, str]]:
    """最短停留期平滑：停留不足 min_duration 日的状态并回上一状态，抑制来回跳。

    默认不启用；状态切换过频导致换手失控时使用。只改标签，不改原始数据。
    """
    if min_duration <= 1 or not labels:
        return list(labels)
    out: List[Tuple[str, str]] = [(labels[0][0], labels[0][1])]
    start = 0
    for i in range(1, len(labels)):
        if labels[i][1] != out[-1][1]:
            if i - start < min_duration and len(out) > 1:
                out.append((labels[i][0], out[-1][1]))   # 并回上一状态
            else:
                start = i
                out.append((labels[i][0], labels[i][1]))
        else:
            out.append((labels[i][0], labels[i][1]))
    return out


def _window_stats(series: Sequence[float]) -> Dict[str, float]:
    center = sum(series) / len(series)
    variance = sum((x - center) ** 2 for x in series) / (len(series) - 1)
    nav, peak, worst = 1.0, 1.0, 0.0
    for r in series:
        nav *= (1 + r)
        peak = max(peak, nav)
        worst = min(worst, nav / peak - 1)
    losses = sorted(-r for r in series)[: max(1, math.ceil(0.05 * len(series)))]
    return {
        "annual_vol": math.sqrt(variance * 250),
        "max_drawdown": worst,
        "cvar_95": sum(losses) / len(losses),
        "cum_return": nav - 1,
    }


def state_risk_profile(records, weights, labels: Sequence[Tuple[str, str]],
                       horizon: int = 20) -> Dict[str, Dict[str, float]]:
    """按状态统计组合在随后 horizon 日的风险表现。

    状态标签在 t 日确定，风险只看 t+1..t+horizon，避免用同一天的信息解释同一天。
    """
    series = _portfolio_series(records, weights)
    values = [v for _, v in series]
    dates = [d for d, _ in series]
    position = {d: i for i, d in enumerate(dates)}

    buckets: Dict[str, List[Dict[str, float]]] = {s: [] for s in STATE_ORDER}
    for day, label in labels:
        i = position.get(day)
        if i is None or label not in buckets:
            continue
        window = values[i + 1: i + 1 + horizon]
        if len(window) < horizon:
            continue
        buckets[label].append(_window_stats(window))

    result: Dict[str, Dict[str, float]] = {}
    total = sum(len(v) for v in buckets.values())
    for state, rows in buckets.items():
        if not rows:
            result[state] = {"days": 0, "share": 0.0}
            continue
        result[state] = {
            "days": len(rows),
            "share": len(rows) / total if total else 0.0,
            "annual_vol_median": _median([r["annual_vol"] for r in rows]),
            "max_drawdown_mean": sum(r["max_drawdown"] for r in rows) / len(rows),
            "cvar_95_mean": sum(r["cvar_95"] for r in rows) / len(rows),
            "cum_return_mean": sum(r["cum_return"] for r in rows) / len(rows),
        }
    return result


def _median(values: Sequence[float]) -> float:
    ordered = sorted(values)
    n = len(ordered)
    mid = n // 2
    return ordered[mid] if n % 2 else (ordered[mid - 1] + ordered[mid]) / 2


def write_profile_csv(profile: Mapping[str, Mapping[str, float]], path) -> str:
    fields = ["state", "days", "share", "annual_vol_median",
              "max_drawdown_mean", "cvar_95_mean", "cum_return_mean"]
    with open(path, "w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        for state in STATE_ORDER:
            row = dict(profile.get(state, {}))
            row["state"] = state
            writer.writerow({k: row.get(k) for k in fields})
    return str(path)
