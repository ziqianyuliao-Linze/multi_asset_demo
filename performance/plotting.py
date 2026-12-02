"""统一绘图：累计净值对比、回撤对比、核心绩效指标对比。

绘图只消费 metrics.nav_series 与 metrics.compute_metrics 的结果，不接触账本或
xlsx；正式模型结果接入后，换输入即可出同一张图。Mock 模式下标题显式标注模拟。
"""
from __future__ import annotations

import datetime as dt

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import matplotlib.dates as mdates  # noqa: E402

from performance import contract as C  # noqa: E402

plt.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei", "Arial Unicode MS", "DejaVu Sans"]
plt.rcParams["axes.unicode_minus"] = False

_BENCH_COLORS = {"equal_weight": "#4C78A8", "min_variance": "#72B7B2", "risk_parity": "#54A24B"}
_MODEL_COLORS = {"A_no_feedback": "#E45756", "B_return_feedback": "#F58518",
                 "C_risk_feedback": "#B279A2", "D_attribution_feedback": "#FF9DA6"}


def _color(key: str) -> str:
    return (_BENCH_COLORS if C.STRATEGIES[key]["kind"] == "benchmark" else _MODEL_COLORS)[key]


def _label(key: str) -> str:
    return C.STRATEGIES[key]["label"]


def _mode_prefix(mode: str | None) -> str:
    if mode == C.MODE_MOCK:
        return "[Mock 模拟结果] "
    if mode == C.MODE_OFFLINE:
        return "[Offline 离线联调结果] "
    if mode == C.MODE_FORMAL:
        return "[Formal 正式结果] "
    return ""


def _to_dates(dates: list[str]) -> list[dt.date]:
    return [dt.date.fromisoformat(d) for d in dates]


def _format_time_axis(ax):
    ax.xaxis.set_major_locator(mdates.YearLocator(2))
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%Y"))
    ax.tick_params(axis="x", labelsize=8)


def plot_nav(series: dict[str, dict], out_path, title: str = "累计净值对比（起点归一 = 1.0）",
             mode: str | None = None):
    fig, ax = plt.subplots(figsize=(10, 5.5))
    for key in C.STRATEGIES:
        if key not in series:
            continue
        s = series[key]
        ax.plot(_to_dates(s["dates"]), s["nav"], label=_label(key),
                color=_color(key), linewidth=1.8)
    ax.set_title(_mode_prefix(mode) + title)
    ax.set_ylabel("净值（起点 1.0）")
    ax.grid(alpha=0.3)
    ax.legend(fontsize=8, ncol=2)
    _format_time_axis(ax)
    fig.tight_layout()
    fig.savefig(out_path, dpi=150)
    plt.close(fig)


def plot_drawdown(series: dict[str, dict], out_path, title: str = "回撤对比",
                  mode: str | None = None):
    fig, ax = plt.subplots(figsize=(10, 5.5))
    for key in C.STRATEGIES:
        if key not in series:
            continue
        s = series[key]
        x = _to_dates(s["dates"])
        ax.fill_between(x, s["drawdown"], 0, alpha=0.12, color=_color(key))
        ax.plot(x, s["drawdown"], label=_label(key), color=_color(key), linewidth=1.3)
    ax.set_title(_mode_prefix(mode) + title)
    ax.set_ylabel("回撤")
    ax.grid(alpha=0.3)
    ax.legend(fontsize=8, ncol=2)
    ax.yaxis.set_major_formatter(plt.FuncFormatter(lambda v, _: f"{v:.0%}"))
    _format_time_axis(ax)
    fig.tight_layout()
    fig.savefig(out_path, dpi=150)
    plt.close(fig)


_METRIC_PANELS = [
    ("annual_return", "年化收益", "{:.1%}"),
    ("annual_vol", "年化波动", "{:.1%}"),
    ("sharpe", "夏普比率", "{:.2f}"),
    ("max_drawdown", "最大回撤", "{:.1%}"),
    ("calmar", "Calmar", "{:.2f}"),
    ("cvar_95_recent250", "CVaR95 近250日", "{:.2%}"),
    ("cvar_95_full_sample", "CVaR95 全样本", "{:.2%}"),
    ("annual_turnover", "年化换手", "{:.1%}"),
]


def plot_metrics_bar(metrics: list[dict], out_path, title: str = "核心绩效指标对比",
                     mode: str | None = None):
    keys = [m["strategy"] for m in metrics]
    fig, axes = plt.subplots(2, 4, figsize=(15, 7.5))
    for ax, (field, name, fmt) in zip(axes.flat, _METRIC_PANELS):
        values = [m[field] if m[field] is not None else 0.0 for m in metrics]
        bars = ax.bar(keys, values, color=[_color(k) for k in keys])
        ax.set_title(name, fontsize=10)
        ax.grid(alpha=0.3, axis="y")
        ax.tick_params(axis="x", labelrotation=55, labelsize=7)
        for bar, v in zip(bars, values):
            ax.annotate(fmt.format(v), (bar.get_x() + bar.get_width() / 2, bar.get_height()),
                        ha="center", va="bottom", fontsize=7)
    fig.suptitle(_mode_prefix(mode) + title)
    fig.tight_layout()
    fig.savefig(out_path, dpi=150)
    plt.close(fig)
