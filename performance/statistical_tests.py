"""第五阶段 3 号：配对 Sharpe 差异的移动区块 Bootstrap 与 FDR 校正。

统计口径（统一数据口径说明第十二节，冻结）：

- 移动区块长度：20 个交易日；
- Bootstrap 重复次数：5,000；
- 随机种子：20261124；
- 预设比较：B−A、C−B、D−C、D−A；
- 四项比较属于同一检验族，采用 Benjamini-Hochberg 方法控制 5% 错误发现率；
- 输出成对 Sharpe 差的 95% 置信区间。

本模块只读收益序列，不调用模型 API，不修改实验参数。
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Mapping, Sequence

import numpy as np

from performance import contract as C

BLOCK_LENGTH = 20
BOOTSTRAP_REPEATS = 5_000
BOOTSTRAP_SEED = 20261124
FDR_LEVEL = 0.05

# 比较方向：strategy_b 的 Sharpe 减去 strategy_a 的 Sharpe。
COMPARISONS: tuple[tuple[str, str, str], ...] = (
    ("B-A", "B_return_feedback", "A_no_feedback"),
    ("C-B", "C_risk_feedback", "B_return_feedback"),
    ("D-C", "D_attribution_feedback", "C_risk_feedback"),
    ("D-A", "D_attribution_feedback", "A_no_feedback"),
)

_RETURN_FIELDS = ("evaluation_return", "daily_return", "net_return")


@dataclass(frozen=True)
class ComparisonResult:
    comparison_id: str
    strategy_b: str
    strategy_a: str
    sharpe_a: float
    sharpe_b: float
    observed_diff: float
    bootstrap_mean_diff: float
    ci_low: float
    ci_high: float
    p_value: float
    bh_adjusted_p: float
    significant_at_5pct: bool
    repeats: int
    block_length: int
    seed: int
    n_days: int

    def as_dict(self) -> dict:
        return {
            "comparison_id": self.comparison_id,
            "strategy_b": self.strategy_b,
            "strategy_a": self.strategy_a,
            "direction": f"{self.strategy_b} - {self.strategy_a}",
            "sharpe_a": self.sharpe_a,
            "sharpe_b": self.sharpe_b,
            "observed_sharpe_diff": self.observed_diff,
            "bootstrap_mean_diff": self.bootstrap_mean_diff,
            "ci_low_95": self.ci_low,
            "ci_high_95": self.ci_high,
            "p_value": self.p_value,
            "bh_adjusted_p": self.bh_adjusted_p,
            "significant_at_5pct": self.significant_at_5pct,
            "repeats": self.repeats,
            "block_length": self.block_length,
            "seed": self.seed,
            "n_days": self.n_days,
        }


def _daily_rf(rf_annual: float = C.RISK_FREE_ANNUAL) -> float:
    return (1.0 + rf_annual) ** (1.0 / C.TRADING_DAYS) - 1.0


def sharpe_ratio(returns: Sequence[float], rf_annual: float = C.RISK_FREE_ANNUAL) -> float:
    """Sharpe：超额收益均值 / 超额收益样本标准差 × sqrt(250)。"""
    values = np.asarray(returns, dtype=float)
    if values.ndim != 1 or values.size < 2:
        raise ValueError("Sharpe 比率至少需要两个收益观测")
    if not np.all(np.isfinite(values)):
        raise ValueError("收益序列存在缺失或非有限值，不能进行 Sharpe 统计检验")
    excess = values - _daily_rf(rf_annual)
    excess_vol = float(np.std(excess, ddof=1))
    if excess_vol <= 0.0:
        return 0.0
    return float(np.mean(excess) / excess_vol * math.sqrt(C.TRADING_DAYS))


def _return_value(row: Mapping, strategy: str) -> float:
    for field in _RETURN_FIELDS:
        value = row.get(field)
        if value is not None:
            number = float(value)
            if not math.isfinite(number):
                raise ValueError(f"策略 {strategy} 的 {field} 不是有限数值")
            return number
    raise ValueError(f"策略 {strategy} 缺少 evaluation_return / daily_return / net_return")


def aligned_returns(grouped_rows: Mapping[str, Sequence[Mapping]],
                    required_strategies: Sequence[str]) -> tuple[list[str], dict[str, np.ndarray]]:
    """按交易日交集对齐所需策略；缺失日期或缺失收益直接报错，不用 0 填充。"""
    missing = [key for key in required_strategies if key not in grouped_rows]
    if missing:
        raise ValueError(f"统计检验缺少策略：{', '.join(missing)}")

    date_sets: list[list[str]] = []
    for strategy in required_strategies:
        rows = sorted(grouped_rows[strategy], key=lambda row: str(row["date"]))
        dates = [str(row["date"])[:10] for row in rows]
        if len(set(dates)) != len(dates):
            raise ValueError(f"策略 {strategy} 存在重复交易日")
        date_sets.append(dates)

    dates = sorted(set(date_sets[0]).intersection(*(set(x) for x in date_sets[1:])))
    if len(dates) < 2:
        raise ValueError("对齐后的有效交易日不足两个，不能进行统计检验")

    out: dict[str, np.ndarray] = {}
    by_date: dict[str, dict[str, float]] = {}
    for strategy in required_strategies:
        ordered = sorted(grouped_rows[strategy], key=lambda row: str(row["date"]))
        by_date[strategy] = {
            str(row["date"])[:10]: _return_value(row, strategy) for row in ordered
        }
    for strategy in required_strategies:
        out[strategy] = np.asarray([by_date[strategy][date] for date in dates], dtype=float)
    return dates, out


def _resampled_indices(n_days: int, block_length: int, repeats: int,
                       rng: np.random.Generator) -> list[np.ndarray]:
    if block_length < 1:
        raise ValueError("区块长度必须为正整数")
    if block_length > n_days:
        raise ValueError(f"区块长度 {block_length} 超过交易日数量 {n_days}")
    blocks = int(math.ceil(n_days / block_length))
    indices: list[np.ndarray] = []
    for _ in range(repeats):
        block_starts = rng.integers(0, n_days - block_length + 1, size=blocks)
        blocks_index = np.concatenate([
            np.arange(start, start + block_length) for start in block_starts
        ])[:n_days]
        indices.append(blocks_index)
    return indices


def benjamini_hochberg(p_values: Sequence[float]) -> list[float]:
    """BH FDR 校正；返回与输入同序的调整后 p 值。"""
    p = np.asarray(p_values, dtype=float)
    if p.size == 0:
        return []
    if not np.all(np.isfinite(p)) or np.any(p < 0.0) or np.any(p > 1.0):
        raise ValueError("p 值必须是 [0, 1] 内的有限数值")
    m = p.size
    order = np.argsort(p)
    adjusted = np.empty(m)
    previous = 1.0
    for rank_from_end, strategy_order in enumerate(reversed(order), start=1):
        rank = m - rank_from_end + 1
        value = min(previous, float(p[strategy_order]) * m / rank)
        adjusted[strategy_order] = min(1.0, value)
        previous = adjusted[strategy_order]
    return [float(x) for x in adjusted]


def bootstrap_sharpe_differences(
    grouped_rows: Mapping[str, Sequence[Mapping]],
    comparisons: Sequence[tuple[str, str, str]] = COMPARISONS,
    block_length: int = BLOCK_LENGTH,
    repeats: int = BOOTSTRAP_REPEATS,
    seed: int = BOOTSTRAP_SEED,
    rf_annual: float = C.RISK_FREE_ANNUAL,
) -> list[ComparisonResult]:
    """对预设 A—D 比较做配对移动区块 Bootstrap，并输出 BH 校正后的 p 值。"""
    required = sorted({b for _, b, _ in comparisons} | {a for _, _, a in comparisons})
    dates, returns = aligned_returns(grouped_rows, required)
    n_days = len(dates)
    rng = np.random.default_rng(seed)
    resamples = _resampled_indices(n_days, block_length, repeats, rng)

    observed_sharpe = {key: sharpe_ratio(returns[key], rf_annual) for key in required}
    bootstrap_diffs: dict[str, np.ndarray] = {
        comparison_id: np.empty(repeats, dtype=float)
        for comparison_id, _, _ in comparisons
    }

    for repeat, idx in enumerate(resamples):
        boot_sharpe = {
            key: sharpe_ratio(values[idx], rf_annual) for key, values in returns.items()
        }
        for comparison_id, strategy_b, strategy_a in comparisons:
            bootstrap_diffs[comparison_id][repeat] = boot_sharpe[strategy_b] - boot_sharpe[strategy_a]

    raw_p: list[float] = []
    observed: dict[str, float] = {}
    for comparison_id, strategy_b, strategy_a in comparisons:
        observed[comparison_id] = observed_sharpe[strategy_b] - observed_sharpe[strategy_a]
        boot = bootstrap_diffs[comparison_id]
        extreme = np.sum(np.abs(boot) >= abs(observed[comparison_id]))
        raw_p.append(float((extreme + 1) / (repeats + 1)))

    adjusted_p = benjamini_hochberg(raw_p)
    results: list[ComparisonResult] = []
    for (comparison_id, strategy_b, strategy_a), p_value, adj_p in zip(
        comparisons, raw_p, adjusted_p
    ):
        boot = bootstrap_diffs[comparison_id]
        results.append(ComparisonResult(
            comparison_id=comparison_id,
            strategy_b=strategy_b,
            strategy_a=strategy_a,
            sharpe_a=observed_sharpe[strategy_a],
            sharpe_b=observed_sharpe[strategy_b],
            observed_diff=observed[comparison_id],
            bootstrap_mean_diff=float(np.mean(boot)),
            ci_low=float(np.quantile(boot, 0.025)),
            ci_high=float(np.quantile(boot, 0.975)),
            p_value=p_value,
            bh_adjusted_p=adj_p,
            significant_at_5pct=bool(adj_p < FDR_LEVEL),
            repeats=repeats,
            block_length=block_length,
            seed=seed,
            n_days=n_days,
        ))
    return results
