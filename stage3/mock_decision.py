"""mock 决策：本轮不调真实 DeepSeek，用固定合法决策跑通闭环。

固定决策就是那组：510300 40% / 511010 35% / 518880 25%，
三项都大于 0、和为 1，decision_status 取 ok。
"""

MOCK_RISK_BUDGET = {"510300": 0.4, "511010": 0.35, "518880": 0.25}


def mock_decision(market_data, group, feedback, state_context):
    """签名与 generate_decision 一致，将来原样换回真实入口即可。"""
    return {
        "decision_status": "ok",
        "risk_budget": dict(MOCK_RISK_BUDGET),
        "failure_assumption": None,
        "note": "mock decision, group={}".format(group),
    }


def build_feedback(group, prev_round=None):
    """按实验组决定传什么反馈。

    A 组不传反馈；B/C/D 各传一种。第一轮没有上一轮的真实结果，
    所以用一份固定构造的反馈值：这样四组的输入差异只来自「反馈」这一项，
    比较起来才说得清。
    """
    if group == "A":
        return None
    if prev_round is None:
        prev_round = fixture_prev_round()
    if group == "B":
        return prev_round["return_feedback"]
    if group == "C":
        return prev_round["risk_feedback"]
    if group == "D":
        return prev_round["risk_attribution_feedback"]
    raise ValueError("未知实验组: {}".format(group))


def fixture_prev_round():
    """固定构造的上一轮结果。

    待核对 9：这三段反馈的字段名要与 4 号 risk_metrics 的真实输出对齐。
    在对齐之前这里只放最小占位，目的是让 A—D 四条链都能跑通、日志都能落盘；
    占位里出现 status / as_of / values 这三个键，不代表 4 号的真实字段就叫这个。
    """
    return {
        "return_feedback": {"status": "mock", "as_of": None, "values": {}},
        "risk_feedback": {"status": "mock", "as_of": None, "values": {}},
        "risk_attribution_feedback": {"status": "mock", "as_of": None, "values": {}},
    }
