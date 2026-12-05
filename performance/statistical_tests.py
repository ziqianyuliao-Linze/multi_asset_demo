"""第五阶段 3 号：配对 Bootstrap、Holm 校正与交易效率检验。

统计口径（与 4 号 2026-12-04 清单统一）：

- Sharpe 绩效检验：日频配对；移动区块长度 20 个交易日；
- 换手 / 成本检验：调仓期配对；移动区块长度 5 个调仓期；
- Bootstrap 重复次数：5,000；随机种子：20261204；
- p 值：双侧，``2 * (min(below, above) + 1) / (N + 1)``；
- 多重检验：同一指标比较族使用 Holm 方法控制 5% 显著性水平；
- Sharpe 预设比较：B−A、C−B、D−C、D−A；
- 交易效率预设比较：D−A、D−B、D−C（D 为风险归因反馈组）。

本模块只读收益或调仓期指标序列，不调用模型 API，不修改实验参数。
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Mapping, Sequence

import numpy as np

from performance import contract as C

BLOCK_LENGTH = 20
PERIOD_BLOCK_LENGTH = 5
BOOTSTRAP_REPEATS = 5_000
BOOTSTRAP_SEED = 20261204
ALPHA_LEVEL = 0.05
ADJUSTMENT_METHOD = "holm"

# 比较方向：strategy_b 减去 strategy_a。
COMPARISONS: tuple[tuple[str, str, str], ...] = (
    ("B-A", "B_return_feedback", "A_no_feedback"),
    ("C-B", "C_risk_feedback", "B_return_feedback"),
    ("D-C", "D_attribution_feedback", "C_risk_feedback"),
    ("D-A", "D_attribution_feedback", "A_no_feedback"),
)

EFFICIENCY_COMPARISONS: tuple[tuple[str, str, str], ...] = (
    ("D-A", "D_attribution_feedback", "A_no_feedback"),
    ("D-B", "D_attribution_feedback", "B_return_feedback"),
    ("D-C", "D_attribution_feedback", "C_risk_feedback"),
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
    holm_adjusted_p: float
    significant_at_5pct: bool
    repeats: int
    block_length: int
    seed: int
    n_observations: int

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
            "holm_adjusted_p": self.holm_adjusted_p,
            "significant_at_5pct": self.significant_at_5pct,
            "repeats": self.repeats,
            "block_length": self.block_length,
            "seed": self.seed,
            "n_days": self.n_observations,
        }


@dataclass(frozen=True)
class PeriodComparisonResult:
    comparison_id: str
    strategy_b: str
    strategy_a: str
    metric_field: str
    metric_label: str
    observed_mean_diff: float
    bootstrap_mean_diff: float
    ci_low: float
    ci_high: float
    p_value: float
    holm_adjusted_p: float
    significant_at_5pct: bool
    repeats: int
    block_length: int
    seed: int
    n_periods: int

    def as_dict(self) -> dict:
        return {
            "comparison_id": self.comparison_id,
            "strategy_b": self.strategy_b,
            "strategy_a": self.strategy_a,
            "direction": f"{self.strategy_b} - {self.strategy_a}",
            "metric_field": self.metric_field,
            "metric_label": self.metric_label,
            "observed_mean_diff": self.observed_mean_diff,
            "bootstrap_mean_diff": self.bootstrap_mean_diff,
            "ci_low_95": self.ci_low,
            "ci_high_95": self.ci_high,
            "p_value": self.p_value,
            "holm_adjusted_p": self.holm_adjusted_p,
            "significant_at_5pct": self.significant_at_5pct,
            "repeats": self.repeats,
            "block_length": self.block_length,
            "seed": self.seed,
            "n_periods": self.n_periods,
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


def validate_shared_dates(grouped_rows: Mapping[str, Sequence[Mapping]],
                          required_strategies: Sequence[str], date_field: str,
                          expected_count: int | None = None,
                          label: str = "观测") -> None:
    """校验策略日期集合完全一致；正式模式还校验冻结期数，禁止静默取交集。"""
    missing = [key for key in required_strategies if key not in grouped_rows]
    if missing:
        raise ValueError(f"统计检验缺少策略：{', '.join(missing)}")

    date_sets: list[tuple[str, list[str], set[str]]] = []
    for strategy in required_strategies:
        rows = sorted(grouped_rows[strategy], key=lambda row: str(row.get(date_field, "")))
        dates = [str(row.get(date_field, ""))[:10] for row in rows]
        if not dates:
            raise ValueError(f"策略 {strategy} 没有{label}")
        if len(set(dates)) != len(dates):
            raise ValueError(f"策略 {strategy} 存在重复{label}")
        date_sets.append((strategy, dates, set(dates)))

    base_key, base_dates, base_set = date_sets[0]
    for strategy, dates, dateset in date_sets[1:]:
        if dateset != base_set:
            missing_only = sorted(base_set - dateset)[:3]
            extra_only = sorted(dateset - base_set)[:3]
            raise ValueError(
                f"{label}日期集合不一致，禁止静默取交集：{strategy} 与 {base_key} "
                f"缺失={missing_only}，多出={extra_only}"
            )
    if expected_count is not None and len(base_set) != expected_count:
        raise ValueError(
            f"正式{label}数量为 {len(base_set)}，与冻结口径 {expected_count} 不符；"
            "不得通过日期交集静默排除缺失记录"
        )


def aligned_returns(grouped_rows: Mapping[str, Sequence[Mapping]],
                    required_strategies: Sequence[str],
                    expected_days: int | None = None) -> tuple[list[str], dict[str, np.ndarray]]:
    """按共同交易日对齐所需策略；日期不一致、缺失收益或非有限值直接报错。"""
    validate_shared_dates(grouped_rows, required_strategies, "date", expected_days, "交易日")

    date_sets: list[list[str]] = []
    by_date: dict[str, dict[str, float]] = {}
    for strategy in required_strategies:
        rows = sorted(grouped_rows[strategy], key=lambda row: str(row["date"]))
        dates = [str(row["date"])[:10] for row in rows]
        date_sets.append(dates)
        by_date[strategy] = {
            str(row["date"])[:10]: _return_value(row, strategy) for row in rows
        }

    dates = sorted(base_set := date_sets[0])
    if len(dates) < 2:
        raise ValueError("对齐后的有效交易日不足两个，不能进行统计检验")

    out: dict[str, np.ndarray] = {
        strategy: np.asarray([by_date[strategy][date] for date in dates], dtype=float)
        for strategy in required_strategies
    }
    return dates, out


def aligned_periods(grouped_rows: Mapping[str, Sequence[Mapping]],
                    required_strategies: Sequence[str], metric_field: str,
                    expected_periods: int | None = None
                    ) -> tuple[list[str], dict[str, np.ndarray]]:
    """按共同信号日对齐调仓期指标；日期不一致、缺失或非有限值直接报错。"""
    validate_shared_dates(grouped_rows, required_strategies, "signal_date",
                          expected_periods, "调仓期")

    date_sets: list[list[str]] = []
    by_date: dict[str, dict[str, float]] = {}
    for strategy in required_strategies:
        ordered = sorted(grouped_rows[strategy], key=lambda row: str(row.get("signal_date", "")))
        dates = [str(row.get("signal_date", ""))[:10] for row in ordered]
        date_sets.append(dates)
        metric_by_date: dict[str, float] = {}
        for row in ordered:
            date = str(row.get("signal_date", ""))[:10]
            value = row.get(metric_field)
            if value is None:
                raise ValueError(f"策略 {strategy} 的 {metric_field} 缺失")
            number = float(value)
            if not math.isfinite(number):
                raise ValueError(f"策略 {strategy} 的 {metric_field} 不是有限数值")
            metric_by_date[date] = number
        by_date[strategy] = metric_by_date

    dates = sorted(date_sets[0])
    if len(dates) < 2:
        raise ValueError("对齐后的有效调仓期不足两个，不能进行交易效率检验")
    out = {strategy: np.asarray([by_date[strategy][date] for date in dates], dtype=float)
           for strategy in required_strategies}
    return dates, out


def _resampled_indices(n_observations: int, block_length: int, repeats: int,
                       rng: np.random.Generator) -> list[np.ndarray]:
    if block_length < 1:
        raise ValueError("区块长度必须为正整数")
    if block_length > n_observations:
        raise ValueError(f"区块长度 {block_length} 超过观测数量 {n_observations}")
    blocks = int(math.ceil(n_observations / block_length))
    indices: list[np.ndarray] = []
    for _ in range(repeats):
        block_starts = rng.integers(0, n_observations - block_length + 1, size=blocks)
        blocks_index = np.concatenate([
            np.arange(start, start + block_length) for start in block_starts
        ])[:n_observations]
        indices.append(blocks_index)
    return indices


def holm_adjust(p_values: Sequence[float]) -> list[float]:
    """Holm 分步校正；返回与输入同序的调整后 p 值。"""
    p = np.asarray(p_values, dtype=float)
    if p.size == 0:
        return []
    if not np.all(np.isfinite(p)) or np.any(p < 0.0) or np.any(p > 1.0):
        raise ValueError("p 值必须是 [0, 1] 内的有限数值")
    m = p.size
    order = np.argsort(p)
    adjusted = np.empty(m)
    running = 0.0
    for rank, idx in enumerate(order):
        value = min(1.0, float(p[idx]) * (m - rank))
        running = max(running, value)
        adjusted[idx] = running
    return [float(x) for x in adjusted]


def _two_sided_p(bootstrap: np.ndarray) -> float:
    """双侧 Bootstrap p 值：以 0 为原假设中心，保留 +1 连续性校正。

    若两组完全相同、所有重抽样差值都为 0，则观测差异和 Bootstrap 分布都落在
    原假设中心 0，不应由连续性校正推出过小 p 值；此时直接返回 p=1。Bootstrap
    中为 0 的样本属于方向中性差异，双侧符号检验时同时计入负向和正向尾部计数，
    避免零值被静默排除后把少量同号样本误判为显著。
    """
    values = np.asarray(bootstrap, dtype=float)
    if values.size == 0:
        raise ValueError("Bootstrap 差值序列为空，不能计算双侧 p 值")
    if np.all(values == 0.0):
        return 1.0
    zero_count = int(np.sum(values == 0.0))
    below = int(np.sum(values < 0.0)) + zero_count
    above = int(np.sum(values > 0.0)) + zero_count
    return min(1.0, 2.0 * (min(below, above) + 1.0) / (len(values) + 1.0))


def bootstrap_sharpe_differences(
    grouped_rows: Mapping[str, Sequence[Mapping]],
    comparisons: Sequence[tuple[str, str, str]] = COMPARISONS,
    block_length: int = BLOCK_LENGTH,
    repeats: int = BOOTSTRAP_REPEATS,
    seed: int = BOOTSTRAP_SEED,
    rf_annual: float = C.RISK_FREE_ANNUAL,
    expected_days: int | None = None,
) -> list[ComparisonResult]:
    """对预设 A—D 比较做配对移动区块 Bootstrap，并输出 Holm 校正后的 p 值。"""
    required = sorted({b for _, b, _ in comparisons} | {a for _, _, a in comparisons})
    dates, returns = aligned_returns(grouped_rows, required, expected_days=expected_days)
    rng = np.random.default_rng(seed)
    resamples = _resampled_indices(len(dates), block_length, repeats, rng)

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
        raw_p.append(_two_sided_p(boot))

    adjusted_p = holm_adjust(raw_p)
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
            holm_adjusted_p=adj_p,
            significant_at_5pct=bool(adj_p < ALPHA_LEVEL),
            repeats=repeats,
            block_length=block_length,
            seed=seed,
            n_observations=len(dates),
        ))
    return results


def bootstrap_period_differences(
    grouped_rows: Mapping[str, Sequence[Mapping]],
    metric_field: str,
    metric_label: str,
    comparisons: Sequence[tuple[str, str, str]] = EFFICIENCY_COMPARISONS,
    block_length: int = PERIOD_BLOCK_LENGTH,
    repeats: int = BOOTSTRAP_REPEATS,
    seed: int = BOOTSTRAP_SEED,
    expected_periods: int | None = None,
) -> list[PeriodComparisonResult]:
    """对调仓期配对指标（换手 / 成本）做移动区块 Bootstrap。"""
    required = sorted({b for _, b, _ in comparisons} | {a for _, _, a in comparisons})
    dates, metrics = aligned_periods(grouped_rows, required, metric_field,
                                    expected_periods=expected_periods)
    rng = np.random.default_rng(seed)
    resamples = _resampled_indices(len(dates), block_length, repeats, rng)

    observed = {
        comparison_id: float(np.mean(metrics[strategy_b] - metrics[strategy_a]))
        for comparison_id, strategy_b, strategy_a in comparisons
    }
    bootstrap_diffs: dict[str, np.ndarray] = {
        comparison_id: np.empty(repeats, dtype=float)
        for comparison_id, _, _ in comparisons
    }

    for repeat, idx in enumerate(resamples):
        for comparison_id, strategy_b, strategy_a in comparisons:
            boot_diff = metrics[strategy_b][idx] - metrics[strategy_a][idx]
            bootstrap_diffs[comparison_id][repeat] = float(np.mean(boot_diff))

    raw_p = [_two_sided_p(bootstrap_diffs[comparison_id])
             for comparison_id, _, _ in comparisons]
    adjusted_p = holm_adjust(raw_p)
    results: list[PeriodComparisonResult] = []
    for (comparison_id, strategy_b, strategy_a), p_value, adj_p in zip(
        comparisons, raw_p, adjusted_p
    ):
        boot = bootstrap_diffs[comparison_id]
        results.append(PeriodComparisonResult(
            comparison_id=comparison_id,
            strategy_b=strategy_b,
            strategy_a=strategy_a,
            metric_field=metric_field,
            metric_label=metric_label,
            observed_mean_diff=observed[comparison_id],
            bootstrap_mean_diff=float(np.mean(boot)),
            ci_low=float(np.quantile(boot, 0.025)),
            ci_high=float(np.quantile(boot, 0.975)),
            p_value=p_value,
            holm_adjusted_p=adj_p,
            significant_at_5pct=bool(adj_p < ALPHA_LEVEL),
            repeats=repeats,
            block_length=block_length,
            seed=seed,
            n_periods=len(dates),
        ))
    return results
