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
FORMAL_TRADING_DAYS = 2724           # 正式评价区间实际交易日数（2015-09-01 至 2026-11-20）

TRADING_DAYS = 250                   # 年化交易日（与 backtest_engine.ledger 一致）
RISK_FREE_ANNUAL = 0.015             # 夏普使用的年化无风险利率
COST_RATE = 0.0003                   # 买卖双边各 0.03%
ASSET_CODES = ("510300", "511010", "518880")
ASSET_NAMES = {"510300": "沪深300ETF", "511010": "国债ETF", "518880": "黄金ETF"}

MODE_MOCK = "mock"                   # 合成模拟曲线，仅用于绘图流水线测试
MODE_OFFLINE = "offline"             # 真实市场数据 + 离线模拟模型决策
MODE_FORMAL = "formal"               # 真实市场数据 + 真实 Live 模型决策
MODE_LIVE = "live"                   # Stage4 账本内的真实调用模式标识
DATA_SOURCE_BENCHMARK = "benchmark_ledger"
DATA_SOURCE_DAILY = "daily_portfolio.csv"
DATA_SOURCE_LEDGER = "stage4_ledger"
DATA_SOURCE_OFFLINE = "stage4_offline_ledger"
DATA_SOURCE_MOCK = "synthetic_mock"

# --------------------------------------------------------------------------- #
# 二、七种策略注册表
# --------------------------------------------------------------------------- #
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

# 模型实验组 A/B/C/D 与唯一策略标识的映射；Stage4 导出与 3 号加载共用。
GROUP_STRATEGY = {
    "A": "A_no_feedback",
    "B": "B_return_feedback",
    "C": "C_risk_feedback",
    "D": "D_attribution_feedback",
}
STRATEGY_GROUP = {value: key for key, value in GROUP_STRATEGY.items()}

# --------------------------------------------------------------------------- #
# 三、统一结果表字段（与 5 号对齐；新增字段仅用于结果输出与研究分析）
# --------------------------------------------------------------------------- #
# 字段分组：核心账本字段、资产持仓/预算/风险贡献、集中度、状态标签。
# 风险预算 budget_i、风险贡献 rc_i、预算偏差 dev_i = RC_i% - b_i 三者分开，
# 不得把资金权重 w_i 当作风险预算。
_CORE_FIELDS = (
    "date", "strategy", "group",
    "beginning_nav", "pre_trade_nav", "ending_nav", "nav",
    "gross_return", "net_return", "daily_return", "evaluation_return",
    "cost_amount", "cost_rate", "turnover", "is_rebalance",
)
_ASSET_DAILY_FIELDS = tuple(
    prefix + "_" + code
    for prefix in ("ret", "w_begin", "w", "budget", "rc", "dev")
    for code in ASSET_CODES
)
_CONCENTRATION_FIELDS = (
    "weight_neff", "risk_neff", "max_weight",
    "max_rc", "max_rc_asset", "neff", "hhi", "concentration_alert",
    "budget_deviation",
)
_STATE_FIELDS = ("signal_date", "market_state", "market_state_label")
_OUTPUT_FIELDS = ("mode", "data_source")

# daily_portfolio.csv：一行 = 一个策略 × 一个交易日。
DAILY_PORTFOLIO_FIELDS = (
    *_CORE_FIELDS,
    *_ASSET_DAILY_FIELDS,
    *_CONCENTRATION_FIELDS,
    *_STATE_FIELDS,
    *_OUTPUT_FIELDS,
)

# rebalance_risk.csv：一次调仓一行，供 4 号风险归因与 3 号分状态对比使用。
# 预算三口径：target_budget_*（模型原始）、smoothed_budget_*（平滑后）、
# budget_*（实际生效）；风险贡献两口径：rc_before_*（信号日收盘持仓）与
# rc_*（成交后持仓），两者都使用同一信号日协方差。
_REBALANCE_CORE_FIELDS = (
    "as_of_date", "signal_date", "trade_date", "strategy", "group",
    "decision_status", "ledger_period_status", "status",
    "market_state", "market_state_label", "strategic_status",
    "tactical_status", "confidence",
)
REBALANCE_RISK_FIELDS = (
    *_REBALANCE_CORE_FIELDS,
    *("target_budget_" + c for c in ASSET_CODES),
    *("smoothed_budget_" + c for c in ASSET_CODES),
    *("budget_" + c for c in ASSET_CODES),
    *("target_" + c for c in ASSET_CODES),
    *("w_" + c for c in ASSET_CODES),
    *("amount_" + c for c in ASSET_CODES),
    "pre_trade_nav", "turnover", "cost_amount", "cost_rate",
    *("rc_before_" + c for c in ASSET_CODES),
    *("rc_" + c for c in ASSET_CODES),
    *("dev_" + c for c in ASSET_CODES),
    *_CONCENTRATION_FIELDS,
    "fallback_used", "fallback_action", "fallback_reason",
    *_OUTPUT_FIELDS,
)

# 绩效对比表列（performance_comparison.csv）
METRIC_FIELDS = (
    "strategy", "label", "group", "kind", "mode", "data_source",
    "start_date", "end_date", "days", "end_nav", "total_return",
    "annual_return", "annual_vol", "sharpe", "max_drawdown", "calmar",
    "cvar_95_recent250", "cvar_95_full_sample",
    "cvar_recent_days", "cvar_recent_tail_count",
    "cvar_full_days", "cvar_full_tail_count",
    "monthly_win_rate", "total_cost", "total_turnover",
    "annual_turnover", "annual_turnover_by_rebalance", "rebalances",
    *("final_weight_" + c for c in ASSET_CODES),
)

# 正式模式必须存在的核心数值字段；风险分解字段在实验组不适用时可留空，
# 但一旦给出就必须是有限值，不得用 0 静默填补。
REQUIRED_DAILY_NUMERIC = (
    "beginning_nav", "pre_trade_nav", "ending_nav",
    "gross_return", "net_return", "daily_return", "evaluation_return",
    "cost_amount", "turnover",
    *("ret_" + c for c in ASSET_CODES),
    *("w_begin_" + c for c in ASSET_CODES),
    *("w_" + c for c in ASSET_CODES),
)

# 调仓表正式模式必须存在的数值字段；benchmark 不适用风险预算时允许为空，
# 但 model 策略（A-D）一旦缺 rc_before_*/rc_*/dev_* 即视为结果不完整。
REQUIRED_REBALANCE_NUMERIC = (
    "pre_trade_nav", "cost_amount", "turnover",
    *("target_" + c for c in ASSET_CODES),
    *("w_" + c for c in ASSET_CODES),
    *("amount_" + c for c in ASSET_CODES),
    *("rc_before_" + c for c in ASSET_CODES),
    *("rc_" + c for c in ASSET_CODES),
    *("dev_" + c for c in ASSET_CODES),
)
