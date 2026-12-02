"""Stage-4 事后研究风险评价（四组统一口径，不进入模型反馈）。

本模块只做导出前的独立计算：

* ``rc_before_*``：信号日收盘持仓（成交前）在信号日协方差下的风险贡献；
* ``rc_*``：成交后实际持仓在**同一信号日协方差**下的风险贡献；
* ``dev_*``：``rc_* - budget_*``（实际生效风险预算）；
* 资金/风险集中度与预算偏差。

这些字段只写入结果表，供 3 号绩效与 4 号风险分析使用，绝不进入
``model_input``、``feedback`` 或后续决策状态。A-D 反馈隔离机制保持不变。
"""

from __future__ import annotations

from performance.contract import ASSET_CODES
from risk_metrics.risk_feedback import risk_contributions

CONCENTRATION_ALERT_MAX_RC = 0.55
CONCENTRATION_ALERT_MIN_NEFF = 1.5


def _vector(weights) -> list[float]:
    return [float(weights[code]) for code in ASSET_CODES]


def weight_concentration(weights) -> dict:
    """资金权重集中度：有效资产数与最大单资产资金权重。"""

    values = _vector(weights)
    hhi = sum(value * value for value in values)
    neff = 1.0 / hhi if hhi > 1e-12 else float(len(values))
    return {
        "weight_neff": neff,
        "max_weight": max(values),
    }


def risk_concentration(rc: dict) -> dict:
    """风险贡献集中度，阈值与 4 号/基准 `_concentration` 保持一致。"""

    values = [float(rc[code]) for code in ASSET_CODES]
    hhi = sum(value * value for value in values)
    neff = 1.0 / hhi if hhi > 1e-12 else float(len(values))
    top = max(ASSET_CODES, key=lambda code: float(rc[code]))
    return {
        "max_rc": float(rc[top]),
        "max_rc_asset": top,
        "neff": neff,
        "risk_neff": neff,
        "hhi": hhi,
        "concentration_alert": bool(
            float(rc[top]) > CONCENTRATION_ALERT_MAX_RC
            or neff < CONCENTRATION_ALERT_MIN_NEFF
        ),
    }


def compute_research_risk(cov, w_before, w_after, budget=None) -> dict:
    """计算一组调仓的研究风险字段。

    ``cov`` 为信号日协方差；``w_before`` 为信号日收盘（成交前）持仓；
    ``w_after`` 为成交后实际持仓；``budget`` 为实际生效风险预算（可为 None）。
    """

    rc_before = dict(zip(ASSET_CODES, risk_contributions(_vector(w_before), cov)))
    rc_after = dict(zip(ASSET_CODES, risk_contributions(_vector(w_after), cov)))
    dev = {}
    for code in ASSET_CODES:
        if budget is None or budget.get(code) is None:
            dev[code] = None
        else:
            dev[code] = rc_after[code] - float(budget[code])
    known = [value for value in dev.values() if value is not None]

    result = {f"rc_before_{code}": rc_before[code] for code in ASSET_CODES}
    result.update({f"rc_{code}": rc_after[code] for code in ASSET_CODES})
    result.update({f"dev_{code}": dev[code] for code in ASSET_CODES})
    result["budget_deviation"] = max(abs(value) for value in known) if known else None
    result.update(risk_concentration(rc_after))
    result.update(weight_concentration(w_after))
    return result


def empty_research_risk() -> dict:
    """基准或缺数据时使用的空字段集合；不填 0，避免伪造。"""

    result = {}
    for prefix in ("rc_before_", "rc_", "dev_"):
        result.update({prefix + code: None for code in ASSET_CODES})
    result.update({
        "budget_deviation": None, "weight_neff": None, "risk_neff": None,
        "max_weight": None, "max_rc": None, "max_rc_asset": None,
        "neff": None, "hhi": None, "concentration_alert": None,
    })
    return result
