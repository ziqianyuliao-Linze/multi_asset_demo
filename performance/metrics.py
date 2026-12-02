"""统一绩效计算：七种策略同一区间、同一成本、同一公式。

口径与 ``backtest_engine.ledger.summarize_formal`` 完全对齐，只是输入从 Ledger
对象换成统一结果表（daily_portfolio.csv 的行），便于 5 号模型策略与 3 号基准策略
走同一条绩效流水线：

- 起点：start 日成交前净值归一为 1.0，首日收益 = 当日期末净值 / 成交前净值 − 1
  （不把成交前的市场收益算进正式区间）；
- 年化：250 个交易日；夏普扣 1.5% 年化无风险利率；
- CVaR95：最近 250 日净收益，12 笔全额 + 第 13 笔半额，除以 12.5（口径 7.4）；
- 换手率：单边 Σ|TradeAmount| / (2V⁻)，年化换手 = 累计换手 × 250 / 天数；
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


def _cvar_95(rets: list[float]) -> float:
    """口径 7.4：最近 250 日，12 笔全额 + 第 13 笔半额，除以 12.5。"""
    window = rets[-C.TRADING_DAYS:]
    losses = sorted(-r for r in window)[::-1]
    if len(losses) < 13:
        return 0.0
    return (math.fsum(losses[:12]) + 0.5 * losses[12]) / 12.5


def _aligned_rows(rows: list[dict], start: str) -> list[dict]:
    picked = [r for r in rows if str(r["date"]) >= start]
    return sorted(picked, key=lambda r: str(r["date"]))


def nav_series(rows: list[dict], start: str = C.EVAL_START) -> dict:
    """返回归一净值序列与回撤序列，供绘图与一致性核对。

    返回 {"dates", "nav", "drawdown", "net_return"}；起点日成交前净值 = 1.0。
    """
    rows = _aligned_rows(rows, start)
    if not rows:
        raise ValueError(f"绩效区间 {start} 之后没有交易日数据")
    base = rows[0].get("pre_trade_nav") or rows[0].get("beginning_nav")
    if base is None or not math.isfinite(base) or base <= 0:
        raise ValueError("起点日缺少有效的成交前/期初净值，无法归一")

    rets = [rows[0]["ending_nav"] / base - 1.0]
    navs = [1.0, 1.0 * (1.0 + rets[0])]
    dates = [rows[0]["date"], rows[0]["date"]]
    for r in rows[1:]:
        rets.append(float(r["net_return"]))
        navs.append(navs[-1] * (1.0 + r["net_return"]))
        dates.append(r["date"])

    peak, dd = navs[0], [0.0]
    for nav in navs[1:]:
        peak = max(peak, nav)
        dd.append(nav / peak - 1.0)
    return {"dates": dates, "nav": navs, "drawdown": dd, "net_return": rets}


def compute_metrics(rows: list[dict], start: str = C.EVAL_START,
                    strategy: str = "", data_source: str = "") -> dict:
    """计算单一策略的正式绩效指标。

    rows: daily_portfolio.csv 行（见 contract.DAILY_PORTFOLIO_FIELDS）。
    返回字段与 contract.METRIC_FIELDS 对齐；未取到的权重记 None。
    """
    rows = _aligned_rows(rows, start)
    if not rows:
        raise ValueError(f"绩效区间 {start} 之后没有交易日数据")
    base = rows[0].get("pre_trade_nav") or rows[0].get("beginning_nav")
    if base is None or not math.isfinite(base) or base <= 0:
        raise ValueError("起点日缺少有效的成交前/期初净值，无法归一")

    rets = [rows[0]["ending_nav"] / base - 1.0]
    navs = [1.0, 1.0 * (1.0 + rets[0])]
    for r in rows[1:]:
        rets.append(float(r["net_return"]))
        navs.append(navs[-1] * (1.0 + r["net_return"]))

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

    last = rows[-1]
    final_w = {c: last.get(f"w_{c}") for c in C.ASSET_CODES}

    meta = C.STRATEGIES.get(strategy, {"label": strategy, "group": "", "kind": ""})
    return {
        "strategy": strategy,
        "label": meta["label"], "group": meta["group"], "kind": meta["kind"],
        "start_date": rows[0]["date"], "end_date": rows[-1]["date"], "days": n,
        "end_nav": navs[-1], "total_return": navs[-1] - 1.0,
        "annual_return": annual, "annual_vol": vol,
        "sharpe": (math.fsum(excess) / n / excess_vol * math.sqrt(C.TRADING_DAYS)
                   if excess_vol > 0 else 0.0),
        "max_drawdown": mdd,
        "calmar": (annual / abs(mdd)) if mdd < 0 else 0.0,
        "cvar_95": _cvar_95(rets),
        "monthly_win_rate": win_rate,
        "total_cost": total_cost, "total_turnover": total_turnover,
        "annual_turnover": total_turnover * C.TRADING_DAYS / n,
        "rebalances": rebalances,
        "final_weight_510300": final_w["510300"],
        "final_weight_511010": final_w["511010"],
        "final_weight_518880": final_w["518880"],
        "data_source": data_source,
    }
