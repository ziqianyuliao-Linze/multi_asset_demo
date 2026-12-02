"""3号 performance：七种策略统一绩效计算、客观标签与绘图的公共契约。

本文件只放常量与字段名，不含计算逻辑；公共接口保持不变，新增字段仅用于
结果输出和研究分析（第三阶段分工约定）。

统一比较口径（组长 2026-12-02 确认）
    - 评价区间：2015-09-01 至 2026-11-20；
    - 首个信号日 2015-08-31，最后信号日 2026-10-30，共 135 次月度调仓；
    - 主实验不新增单资产资金权重上下限；5% 下限 / 60% 上限仅作为独立稳健性分析；
    - 交易成本双边各 0.03%，成交时点与绩效计算方法与 backtest_engine 一致；
    - 同一信号日七种策略使用一致的客观标签 market_state_label；该标签由 3 号
      按独立规则生成，**不进入模型输入**；market_state（模型自主判断）与
      market_state_label（独立客观分类）严格分开。
"""
from __future__ import annotations

# --------------------------------------------------------------------------- #
# 一、统一评价区间
# --------------------------------------------------------------------------- #
EVAL_START = "2015-09-01"            # 正式绩效起点（当日成交前净值归一）
EVAL_END = "2026-11-20"
EVAL_FIRST_SIGNAL = "2015-08-31"
EVAL_LAST_SIGNAL = "2026-10-30"
EVAL_REBALANCES = 135                # 月度调仓次数

TRADING_DAYS = 250                   # 年化交易日（与 backtest_engine.ledger 一致）
RISK_FREE_ANNUAL = 0.015             # 夏普使用的年化无风险利率
COST_RATE = 0.0003                   # 买卖双边各 0.03%
ASSET_CODES = ("510300", "511010", "518880")

# --------------------------------------------------------------------------- #
# 二、七种策略注册表
# --------------------------------------------------------------------------- #
# key = 5 号 daily_portfolio.csv / rebalance_risk.csv 中的 strategy 字段取值；
# label 用于图表与对比表显示。
STRATEGIES = {
    "equal_weight": {"label": "等权", "group": "传统基准", "kind": "benchmark"},
    "min_variance": {"label": "最小方差", "group": "传统基准", "kind": "benchmark"},
    "risk_parity": {"label": "风险平价", "group": "传统基准", "kind": "benchmark"},
    "A_no_feedback": {"label": "A 无反馈", "group": "大模型实验", "kind": "model"},
    "B_return_feedback": {"label": "B 收益反馈", "group": "大模型实验", "kind": "model"},
    "C_risk_feedback": {"label": "C 整体风险反馈", "group": "大模型实验", "kind": "model"},
    "D_attribution_feedback": {"label": "D 风险归因反馈", "group": "大模型实验", "kind": "model"},
}
BENCHMARK_KEYS = tuple(k for k, v in STRATEGIES.items() if v["kind"] == "benchmark")
MODEL_KEYS = tuple(k for k, v in STRATEGIES.items() if v["kind"] == "model")

# --------------------------------------------------------------------------- #
# 三、统一结果表字段（与 5 号对齐；新增字段仅用于结果输出与研究分析）
# --------------------------------------------------------------------------- #
# daily_portfolio.csv：逐日组合结果，一行 = 一个策略 × 一个交易日。
DAILY_PORTFOLIO_FIELDS = (
    "date", "strategy", "group",
    "beginning_nav", "pre_trade_nav", "ending_nav",
    "gross_return", "net_return", "cost_amount", "turnover",
    *("w_" + c for c in ASSET_CODES),
    *("budget_" + c for c in ASSET_CODES),
    "market_state",            # 模型自主判断（可选；缺省为空）
    "market_state_label",      # 3 号独立客观标签（可选；缺省由本模块回填）
)

# rebalance_risk.csv：一次调仓一行，供 4 号风险归因与 3 号分状态对比使用。
REBALANCE_RISK_FIELDS = (
    "trade_date", "signal_date", "strategy", "group",
    "target_510300", "target_511010", "target_518880",
    "amount_510300", "amount_511010", "amount_518880",
    "pre_trade_nav", "cost_amount", "turnover",
    "market_state", "market_state_label",
)

# 绩效对比表列（performance_comparison.csv）
METRIC_FIELDS = (
    "strategy", "label", "group", "kind",
    "start_date", "end_date", "days", "end_nav", "total_return",
    "annual_return", "annual_vol", "sharpe", "max_drawdown", "calmar",
    "cvar_95", "monthly_win_rate", "total_cost", "total_turnover",
    "annual_turnover", "rebalances", "final_weight_510300",
    "final_weight_511010", "final_weight_518880", "data_source",
)
