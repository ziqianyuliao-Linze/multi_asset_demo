"""统一绩效计算：七种策略同一区间、同一成本、同一公式。

口径与 ``backtest_engine.ledger.summarize_formal`` 完全对齐，只是输入从 Ledger
对象换成统一结果表（daily_portfolio.csv 的行），便于 5 号模型策略与 3 号基准策略
走同一条绩效流水线：

- 起点：start 日成交前净值归一为 1.0，首日评价收益 = 当日期末净值 / 成交前净值 − 1
  （不把成交前的市场收益算进正式区间）；其后使用 ``evaluation_return``，缺失时
  回退真实账本 ``net_return``，保证全区间累计收益与归一化 NAV 完全一致；
- 年化：250 个交易日；夏普扣 1.5% 年化无风险利率；
- CVaR95 保留两套口径：
  * ``cvar_95_recent250``：反馈口径，最近 250 日净收益，12 笔全额 + 第 13 笔半额，
    除以 12.5（口径 7.4）；
  * ``cvar_95_full_sample``：全样本口径，按实际样本数量 n 取 5% 尾部，尾部厚度
    k = 0.05n；不足一笔时取最劣一笔，完整尾部笔数全额计入、剩余小数笔按权重计入，
    再除以 k；该指标只用于正式样本尾部对比，不替代反馈窗口 CVaR。
- 换手率：单边 Σ|TradeAmount| / (2V⁻)；公共冻结年化换手 = 累计换手 × 250 / 交易日数；
  调仓期月频年化换手仅作为补充指标 = 累计换手 × 12 / 调仓期数，不替代公共口径；
- 最大回撤、Calmar、月度胜率均在归一净值序列上计算。

本模块不读 xlsx、不调优化器，只做表上计算；任何策略只要按
``performance.contract.DAILY_PORTFOLIO_FIELDS`` 给逐日行，就能得到同一套指标。
"""
from __future__ import annotations

import math
from collections import OrderedDict

from performance import contract as C


def _stdev(values: list[float]) -> float:
    n = len(values)
    if n < 2:
        return 0.0
    mean = math.fsum(values) / n
    var = math.fsum((v - mean) ** 2 for v in values) / (n - 1)
    return math.sqrt(var) if var > 0 else 0.0


def _max_drawdown(navs: list[float]) -> float:
    peak, mdd = navs[0], 0.0
    for nav in navs:
        peak = max(peak, nav)
        mdd = min(mdd, nav / peak - 1.0)
    return mdd


def _cvar_tail(losses: list[float], tail_count: float) -> tuple[float, float]:
    """按给定尾部厚度计算 CVaR；losses 已按损失从大到小排序。"""
    losses = [max(0.0, float(x)) for x in losses]
    if not losses or tail_count <= 0:
        return 0.0, 0.0
    tail_count = min(tail_count, float(len(losses)))
    full = math.floor(tail_count)
    partial = tail_count - full
    if full == 0:
        weighted = partial * losses[0]
        used = 1
    else:
        weighted = math.fsum(losses[:full])
        used = full
        if partial > 1e-12 and full < len(losses):
            weighted += partial * losses[full]
            used += partial
    return weighted / tail_count, used


def cvar_95_recent250(rets: list[float]) -> dict:
    """口径 7.4：最近 250 日，12 笔全额 + 第 13 笔半额，除以 12.5。"""
    window = rets[-C.TRADING_DAYS:]
    losses = sorted(-r for r in window)[::-1]
    if len(losses) < 13:
        return {"value": 0.0, "days": len(window), "tail_count": 0.0}
    value, used = _cvar_tail(losses, 12.5)
    return {"value": value, "days": len(window), "tail_count": used}


def cvar_95_full_sample(rets: list[float]) -> dict:
    """全样本 CVaR95：尾部厚度按实际样本数量 n × 5% 计算。"""
    losses = sorted(-r for r in rets)[::-1]
    tail_count = max(1.0, 0.05 * len(losses))
    value, used = _cvar_tail(losses, tail_count)
    return {"value": value, "days": len(losses), "tail_count": used}


def _aligned_rows(rows: list[dict], start: str) -> list[dict]:
    picked = [r for r in rows if str(r["date"]) >= start]
    return sorted(picked, key=lambda r: str(r["date"]))


def _anchored_returns(rows: list[dict]) -> list[float]:
    """评价收益序列：起点日成交前净值归一为 1.0。

    首日使用 ``evaluation_return``（缺失时回退为 ``ending_nav / pre_trade_nav - 1``），
    其余交易日优先使用 ``evaluation_return``，缺失时回退账本 ``net_return``。
    ``pre_trade_nav`` 缺失时才回退 ``beginning_nav``，保证与
    ``backtest_engine.ledger.summarize_formal`` 同一锚点口径。
    """

    first = rows[0]
    base = first.get("pre_trade_nav")
    if base is None:
        base = first.get("beginning_nav")
    if base is None or not math.isfinite(base) or base <= 0:
        raise ValueError("起点日缺少有效的成交前净值，无法归一")
    value = first.get("evaluation_return")
    if value is None:
        value = float(first["ending_nav"]) / float(base) - 1.0
    rets = [float(value)]
    for row in rows[1:]:
        value = row.get("evaluation_return")
        if value is None:
            value = row["net_return"]
        rets.append(float(value))
    return rets


def _cumulative_nav(rets: list[float]) -> list[float]:
    navs = [1.0]
    for ret in rets:
        navs.append(navs[-1] * (1.0 + ret))
    return navs


def nav_series(rows: list[dict], start: str = C.EVAL_START) -> dict:
    """返回归一净值序列与回撤序列，供绘图与一致性核对。

    返回 {"dates", "nav", "drawdown", "net_return"}；起点日期初净值 = 1.0。
    """
    rows = _aligned_rows(rows, start)
    if not rows:
        raise ValueError(f"绩效区间 {start} 之后没有交易日数据")
    rets = _anchored_returns(rows)
    navs = _cumulative_nav(rets)
    dates = [rows[0]["date"]] + [row["date"] for row in rows]

    peak, dd = navs[0], [0.0]
    for nav in navs[1:]:
        peak = max(peak, nav)
        dd.append(nav / peak - 1.0)
    return {"dates": dates, "nav": navs, "drawdown": dd, "net_return": rets}


def compute_metrics(rows: list[dict], start: str = C.EVAL_START,
                    strategy: str = "", data_source: str = "", mode: str = C.MODE_MOCK) -> dict:
    """计算单一策略的正式绩效指标。

    rows: daily_portfolio.csv 行（见 contract.DAILY_PORTFOLIO_FIELDS）。
    返回字段与 contract.METRIC_FIELDS 对齐；未取到的权重记 None。
    """
    rows = _aligned_rows(rows, start)
    if not rows:
        raise ValueError(f"绩效区间 {start} 之后没有交易日数据")
    rets = _anchored_returns(rows)
    navs = _cumulative_nav(rets)

    n = len(rets)
    rf_daily = (1.0 + C.RISK_FREE_ANNUAL) ** (1.0 / C.TRADING_DAYS) - 1.0
    excess = [r - rf_daily for r in rets]
    vol = _stdev(rets) * math.sqrt(C.TRADING_DAYS)
    excess_vol = _stdev(excess)
    annual = navs[-1] ** (C.TRADING_DAYS / n) - 1.0
    mdd = _max_drawdown(navs)

    months: "OrderedDict[str, float]" = OrderedDict()
    for r, ret in zip(rows, rets):
        months.setdefault(str(r["date"])[:7], 1.0)
        months[str(r["date"])[:7]] *= 1.0 + ret
    win_rate = sum(1 for v in months.values() if v > 1.0) / len(months) if months else 0.0

    total_cost = math.fsum(float(r["cost_amount"]) for r in rows)
    total_turnover = math.fsum(float(r["turnover"]) for r in rows)
    rebalances = sum(1 for r in rows
                     if float(r["turnover"]) > 1e-12 or float(r["cost_amount"]) > 0)

    cvar_recent = cvar_95_recent250(rets)
    cvar_full = cvar_95_full_sample(rets)

    last = rows[-1]
    final_w = {c: last.get(f"w_{c}") for c in C.ASSET_CODES}

    meta = C.STRATEGIES.get(strategy, {"label": strategy, "group": "", "kind": ""})
    return {
        "strategy": strategy,
        "label": meta["label"], "group": meta["group"], "kind": meta["kind"],
        "mode": mode, "data_source": data_source,
        "start_date": rows[0]["date"], "end_date": rows[-1]["date"], "days": n,
        "end_nav": navs[-1], "total_return": navs[-1] - 1.0,
        "annual_return": annual, "annual_vol": vol,
        "sharpe": (math.fsum(excess) / n / excess_vol * math.sqrt(C.TRADING_DAYS)
                   if excess_vol > 0 else 0.0),
        "max_drawdown": mdd,
        "calmar": (annual / abs(mdd)) if mdd < 0 else 0.0,
        "cvar_95_recent250": cvar_recent["value"],
        "cvar_95_full_sample": cvar_full["value"],
        "cvar_recent_days": cvar_recent["days"],
        "cvar_recent_tail_count": cvar_recent["tail_count"],
        "cvar_full_days": cvar_full["days"],
        "cvar_full_tail_count": cvar_full["tail_count"],
        "monthly_win_rate": win_rate,
        "total_cost": total_cost, "total_turnover": total_turnover,
        "annual_turnover": total_turnover * C.TRADING_DAYS / n if n else 0.0,
        "annual_turnover_by_rebalance": total_turnover * 12 / rebalances if rebalances else 0.0,
        "rebalances": rebalances,
        "final_weight_510300": final_w["510300"],
        "final_weight_511010": final_w["511010"],
        "final_weight_518880": final_w["518880"],
    }
