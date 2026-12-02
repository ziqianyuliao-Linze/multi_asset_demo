"""3 号独立客观市场标签 market_state_label（不是模型输入）。

分工约定
    - market_state：模型自主判断的状态，由 1 号决策链路产生；
    - market_state_label：3 号按固定规则给出的独立客观分类，同一信号日七种策略
      使用一致的标签，仅用于事后分组对比与风险归因；
    - **本标签不得进入模型输入**，也不随 ModelInput 下发；它只出现在结果输出表
      （daily_portfolio.csv / rebalance_risk.csv）和研究分析里。

规则（objective-rules-v1，可追溯、可复算）
    输入取 state_indicators 的两项战术证据：
      mom_60d：近 60 日动量（ratio，正为上涨）；vol_20d_ann：近 20 日年化波动。
    - risk_on（偏多）：mom_60d ≥ +5% 且 vol_20d_ann < 20%；
    - risk_off（偏空）：mom_60d ≤ −5% 或 vol_20d_ann ≥ 25%；
    - neutral（中性）：其余情形；
    - missing：证据缺失 / 非有限值 / 窗口不足（与战术层 partial/missing 降级一致，
      不把空值当 0）。

阈值是稳健性默认值，后续若做敏感性分析，应作为独立参数实验，不在正式口径里改动。
"""
from __future__ import annotations

from pathlib import Path

if __package__ in (None, ""):
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

RULE_VERSION = "objective-rules-v1"

MOM_BEAR = -0.05      # 动量 ≤ −5% 判偏空
MOM_BULL = 0.05       # 动量 ≥ +5% 且波动不高才判偏多
VOL_HIGH = 0.25       # 年化波动 ≥ 25% 判偏空（波动冲击）
VOL_LOW = 0.20        # 年化波动 < 20% 才满足偏多的波动条件

LABEL_ON = "risk_on"
LABEL_OFF = "risk_off"
LABEL_NEUTRAL = "neutral"
LABEL_MISSING = "missing"


def _evidence_value(evidence: list[dict], name: str) -> float | None:
    for item in evidence:
        if item.get("name") == name:
            value = item.get("value")
            if isinstance(value, (int, float)) and value == value and value not in (float("inf"), float("-inf")):
                return float(value)
    return None


def classify(mom_60d: float | None, vol_20d_ann: float | None) -> tuple[str, str]:
    """返回 (标签, 规则说明)。阈值判定顺序先看偏空，再看偏多。"""
    if mom_60d is None or vol_20d_ann is None:
        return LABEL_MISSING, "证据缺失或非有限值"
    if mom_60d <= MOM_BEAR or vol_20d_ann >= VOL_HIGH:
        return LABEL_OFF, f"mom_60d={mom_60d:.4f} ≤ {MOM_BEAR} 或 vol={vol_20d_ann:.4f} ≥ {VOL_HIGH}"
    if mom_60d >= MOM_BULL and vol_20d_ann < VOL_LOW:
        return LABEL_ON, f"mom_60d={mom_60d:.4f} ≥ {MOM_BULL} 且 vol={vol_20d_ann:.4f} < {VOL_LOW}"
    return LABEL_NEUTRAL, "动量与波动均处于中性区间"


def label_for_date(as_of_date: str, path=None) -> dict:
    """单个信号日的客观标签 + 证据快照。窗口不足时标签为 missing，不抛断流程。"""
    from baseline_strategies import state_indicators as si

    try:
        evidence = si.compute_evidence(as_of_date, path=path)
        items = evidence.get("evidence", [])
        mom = _evidence_value(items, "mom_60d")
        vol = _evidence_value(items, "vol_20d_ann")
        source = items[0]["source"] if items else ""
        label, reason = classify(mom, vol)
        return {
            "signal_date": as_of_date,
            "market_state_label": label,
            "rule_version": RULE_VERSION,
            "mom_60d": mom, "vol_20d_ann": vol,
            "evidence_source": source, "rule_note": reason,
            "evidence_status": evidence.get("status", "missing"),
        }
    except ValueError as exc:
        return {"signal_date": as_of_date, "market_state_label": LABEL_MISSING,
                "rule_version": RULE_VERSION, "mom_60d": None, "vol_20d_ann": None,
                "evidence_source": "", "rule_note": f"窗口不足：{exc}",
                "evidence_status": "missing"}


def label_table(signal_dates: list[str], path=None) -> list[dict]:
    """批量生成信号日标签表；顺序与输入一致。"""
    return [label_for_date(d, path=path) for d in signal_dates]
