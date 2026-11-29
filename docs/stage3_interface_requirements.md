第三阶段实验接口及数据需求说明
版本： V1.0 | 日期： 2026-11-29 | 阶段： 第三阶段（2026-11-29 至 2026-12-03） | 维护： 5 号 lys
代码基线： main（PR #8 合并后的最新提交）。第二阶段冻结的接口、资产代码、回测成本与数据口径保持不变。

适用范围：

本文件仅定义接口规范、字段结构、文件格式与运行规则。

宏观状态指标、市场状态算法、Prompt 内容由 1—4 号各自独立负责。

本文件不修改既有研究方案。若参数有冲突，以第一阶段最终版《实验设计方案》为准。

扩展原则：

interfaces/data_schema.py 中的已有字段一律不准修改。

新增字段必须设为可选（NotRequired）；若新增字段过多，单独建立 interfaces/stage3_schema.py。

任何公共字段的变更，必须由 1 号在 PR 中确认。

基线引用：

docs/第二阶段开发分工与接口规范.md

docs/统一数据口径说明.md

docs/第一阶段最《实验设计方案》.docx（附录 B 管账本字段）

一、 统一口径与时间轴 (第 3 节)
项目	取值	说明
资产代码	510300、511010、518880	仅使用代码作键，名称只作展示
初始资金	1,000,000 元	与第二阶段一致
交易成本	买入 0.03%、卖出 0.03%	双边万三，含在净值中扣除
收益矩阵	data/unified_returns.xlsx	3237 个交易日，起点 2013-07-29
信号日	当月最后一个共同交易日	模型仅可见截至信号日收盘的信息
成交日	信号日的下一个交易日收盘	严禁用成交日信息反推权重
暖启动	2013-07-29 收盘等权建仓	绩效起点以代码常量为准（当前 2014-12-01）
窗口	250 日主口径	500 日仅作稳健性对照
反馈窗口	20 日、60 日	与现有 risk_metrics 保持一致
权重与预算	权重 0—1 且和为 1；预算三项为正且和为 1	预算≠资金权重，两者独立传递
时间轴：

12-01 20:00 前：至少跑通一轮完整实验。

12-02 20:00 前：完成 A—D 组与三基准回测。

12-03 20:00 前：提交结果、图表与阶段报告。

二、 各模块输入需求 (第 4—7 节)
2.1 1 号（模型决策）输入
字段	类型	示例	约束
as_of_date	string	2026-10-30	必须等于当月最后一个共同交易日
decision_status      string   ok / insufficient_data                   只取 ok / insufficient_data，不用 fallback
market_state	string	risk_elevated	枚举：normal、risk_elevated、risk_transition、uncertain
risk_budget          object   {"510300":0.4,"511010":0.35,"518880":0.25}  三项>0且和=1；非资金权重；数据不足时为 null
confidence	float	0.62	0—1
decision_summary	string	股债性价比回落，压低权益预算	<200字
key_evidence	array	["沪深300 20日 -3.1%","股债相关性升至 0.6"]	每条须能回溯至输入
failure_assumption   string   模型不可用时沿用上期预算                  数据不足或回退时填写
附带要求：

A—D 四份决策表 decisions_A.csv 至 decisions_D.csv。列名固定：date,510300,511010,518880,budget_510300,budget_511010,budget_518880。预算三列必须同时填或同时空。

提供 Prompt 文件路径与版本号（或哈希）。

提供日志样例（输入 JSON、原始回复、解析后 JSON）。A—D 的差异仅限 feedback 字段，严禁将组别标签写入 Prompt。
fallback 不属于 decision_status 的取值，也不是模型输出。回退情况记录在 run_log 的 fallback_used、fallback_action、fallback_reason 三个字段，见 5.4。

2.2 2 号（宏观数据）输入
字段	类型	示例	约束
as_of_date	string	2026-10-30	与交易日历口径一致
macro_state	string	扩张 / 中性 / 收缩	仅限表内枚举值
macro_indicators	object	{"gdp_yoy":5.2,"cpi_yoy":0.3,"policy_rate":1.5}	仅放当日已公布值
release_date	string	2026-10-20	实际可得日期，不得晚于 as_of_date
data_quality	object	{"missing":[],"source":"统计局"}	缺失即标注，禁止插值/回填
对齐规则：

月度/季度值根据 release_date 向后填充至交易日。严禁使用修订后数据回填历史。

窗口不足的指标记入 data_quality.insufficient_windows，不得静默丢弃。

交付文件： data/macro_state_stage3.csv（含 date、macro_state、各指标、release_date）。参照 data_processing/examples 格式，每日输出一份 MarketDataInput JSON。

2.3 3 号（基准策略）输入
3 号的市场状态通过 state_context.tactical 接入，字段只有 status 与 evidence 两个：

    "tactical": {"status": "partial", "evidence": [...]}

status 取 ok / partial / missing；ok 与 partial 必须至少含一条有效 evidence，完全无证据时才写 missing 加空数组。evidence 每条含 name、value、unit、observation_date、available_date、source。

原来的 market_state 加 state_evidence 结构作废，不再出现在接口定义里。3 号的六类标签只写进回测记录与分组统计，不进入模型 Prompt。

2.4 4 号（风险反馈）输入
字段	A组	B组	C组	D组
portfolio_return (d20, d60)	—	需	需	需
portfolio_volatility (d20, d60)	—	—	需	需
current_drawdown, max_drawdown	—	—	需	需
cvar_95	—	—	需	需
trigger_flags (drawdown, volatility, correlation)	—	—	需	需
risk_contribution, budget_deviation	—	—	—	需
drawdown_attribution, risk_change_attribution	—	—	—	需
concentration_state (含 neff)	—	—	—	需
字段与文件规范：

严格遵循 interfaces/data_schema.py 中的 RiskFeedback 字段名，禁止自创命名。

每个信号日、每组输出一份 JSON，命名：risk_feedback_{组}_{日期}.json。

硬约束：C 组不得提前获取归因与集中度字段。

三、 5 号（回测执行）输出内容 (第 8 节)
文件路径	内容	核心字段或列
results/backtest_ledger_{A—D}.jsonl	逐日账本	date, group, beginning_nav, pre_trade_nav, ending_nav, gross_return, net_return, cost_amount, cost_rate, turnover, asset_returns, actual_weights, effective_budget
results/holdings_{A—D}.csv	每日持仓	与 risk_metrics.risk_feedback 的 HOLDING_COLUMNS 一致
results/nav_{A—D}.csv	净值序列	date, nav
results/backtest_summary_{A—D}.json	绩效指标	年化收益率、年化波动率、最大回撤、夏普、Calmar、CVaR95、交易成本、换手率
results/decisions_{A—D}.csv	实际决策留档	date, 三个资金权重, 三个风险预算
results/run_log_{run_id}.jsonl	运行日志	run_id, 开始/结束时间, 输入文件与哈希, 各组状态, 异常原文
追溯要求：

每轮实验必须保证数据链条闭合：Prompt/原始回复（1号归档）↔ run_log 中的路径/版本号 ↔ 当天输入、权重、成交记录与净值。

一次运行必须产出整套文件，严禁手动单点修改 results 下的任何数字。

四、 失败重跑与记录规则 (第 10 节)
异常情况	处理方式	记录内容
DeepSeek 超时/限流	1号重试至多2次；仍失败则 fallback，沿用上期有效预算	status 标 fallback，写明原因
某一期缺决策	不得静默跳过；按上期权重持有，并在账本打标	missing_signals 列表
数据缺列/缺失值	停跑，找2号补齐；禁止插值或更换数据源	报错原文与文件版本
测试失败	禁止提交、禁止推 PR，先修复	失败用例与堆栈信息
需要重跑	整组重跑，不补单日；生成新 run_id	旧 run_id 结果保留，不得覆盖
组别开关错误	立即停跑，检查 feedback 字段	写明错用了哪组字段
命名规则： stage3-20261129-0930-A（阶段-日期-时间-组别）。同组重跑时间不同即为新 ID。
日志与结果： 日志只追加不覆盖；results 仅按整组进行整体替换。
五、决策入口与 state_context 组装（5 号）

5.1 入口函数

    def generate_dual_decision(market_data, group, feedback, state_context=None) -> tuple[dict, dict]

原 generate_decision 保留，作为单层对照路径；state_context 为 None 时内部退回单层逻辑，保证与旧结果可比。

5.2 state_context 结构

独立入参，不并入 market_data：

    {
      "as_of_date": "2026-11-29",
      "strategic": {"status": "ok", "data_quality": {"missing": [], "source": "统计局"}, "evidence": []}
      "tactical":  {"status": "partial", "evidence": []}
    }

status 取值 ok / partial / missing；evidence 每条含 name、value、unit、observation_date、available_date、source。context 由 5 号组装，模型侧只读不写入,data_quality 不复用 MarketDataInput 的校验字段，逐指标记录实际发布日期与可用状态。。

5.3 返回与 metadata

返回 (decision, metadata)。decision 八字段与 market_state 枚举保持不变；metadata 至少含 decision_path（dual / single / fallback）与 state_context_hash，其余字段待 1 号确认。

5.4 run_log 追加字段

model、prompt 版本或哈希、state_context 来源与哈希、decision_path、fallback 原因。

5.5 对照组

D 组做双层对照时单列 D0 组，输出 decisions_D0.csv，避免覆盖 decisions_D.csv 的固定列名。