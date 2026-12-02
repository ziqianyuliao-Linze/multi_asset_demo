"""3 号独立客观市场标签 market_state_label（不是模型输入）。

分工约定
    - market_state：模型自主判断的状态，由 1 号决策链路产生；
    - market_state_label：3 号按固定规则给出的独立客观分类，同一信号日七种策略
      使用一致的标签，仅用于事后分组对比与风险归因；
    - **本标签不得进入模型输入**，也不随 ModelInput 下发；它只出现在结果输出表
      （daily_portfolio.csv / rebalance_risk.csv）和研究分析里。

规则（objective-rules-v1，可追溯、可复算）
    参考资产：510300（沪深300ETF，股票资产代理）。动量与波动证据均取自该参考资产，
    不使用债券、黄金或模型反馈信息；标签规则在正式实验前固定，不根据正式结果事后
    调整阈值。

    指标定义：
      - mom_60d：参考资产近 60 个交易日含现金分红日简单收益的连乘累计收益；
      - vol_20d_ann：参考资产近 20 个交易日日收益样本标准差 × √250 的年化波动。

    阈值依据：
      - +5% / −5% 动量边界：把近 60 日累计涨跌超过 ±5% 视为有趋势方向，±5% 以内
        视为方向不明确；该区间是避免短期噪声触发状态切换的稳健性默认带；
      - 20% / 25% 波动边界：年化波动低于 20% 才满足偏多的低波动条件；达到或超过
        25% 视为波动冲击并判偏空；20%—25% 为中性缓冲带。阈值只在独立敏感性实验中
        调整，正式口径保持 v1 不变。

    分类：
      - risk_on（偏多）：mom_60d ≥ +5% 且 vol_20d_ann < 20%；
      - risk_off（偏空）：mom_60d ≤ −5% 或 vol_20d_ann ≥ 25%；
      - neutral（中性）：其余情形；
      - missing：证据缺失 / 非有限值 / 窗口不足（与战术层 partial/missing 降级一致，
        不把空值当 0）。
"""
from __future__ import annotations

from collections import Counter
from pathlib import Path

if __package__ in (None, ""):
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

RULE_VERSION = "objective-rules-v1"
REFERENCE_ASSET = "510300"
REFERENCE_ASSET_NAME = "沪深300ETF"

MOM_BEAR = -0.05      # 动量 ≤ −5% 判偏空
MOM_BULL = 0.05       # 动量 ≥ +5% 且波动不高才判偏多
VOL_HIGH = 0.25       # 年化波动 ≥ 25% 判偏空（波动冲击）
VOL_LOW = 0.20        # 年化波动 < 20% 才满足偏多的波动条件

LABEL_ON = "risk_on"
LABEL_OFF = "risk_off"
LABEL_NEUTRAL = "neutral"
LABEL_MISSING = "missing"

LABEL_METADATA = {
    "rule_version": RULE_VERSION,
    "reference_asset": REFERENCE_ASSET,
    "reference_asset_name": REFERENCE_ASSET_NAME,
    "mom_60d_definition": "参考资产近60个交易日含现金分红日简单收益连乘累计收益",
    "vol_20d_ann_definition": "参考资产近20个交易日日收益样本标准差×sqrt(250)的年化波动",
    "mom_bull_threshold": MOM_BULL,
    "mom_bear_threshold": MOM_BEAR,
    "vol_low_threshold": VOL_LOW,
    "vol_high_threshold": VOL_HIGH,
    "threshold_basis": "阈值为正式实验前固定的稳健性默认带；不根据正式实验结果事后调整，敏感性分析须独立编号",
    "label_not_input": "market_state_label 仅用于事后分组与风险归因，不进入模型输入",
}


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
            "reference_asset": REFERENCE_ASSET,
            "reference_asset_name": REFERENCE_ASSET_NAME,
            "mom_60d": mom, "vol_20d_ann": vol,
            "evidence_source": source, "rule_note": reason,
            "evidence_status": evidence.get("status", "missing"),
        }
    except ValueError as exc:
        return {"signal_date": as_of_date, "market_state_label": LABEL_MISSING,
                "rule_version": RULE_VERSION, "reference_asset": REFERENCE_ASSET,
                "reference_asset_name": REFERENCE_ASSET_NAME,
                "mom_60d": None, "vol_20d_ann": None,
                "evidence_source": "", "rule_note": f"窗口不足：{exc}",
                "evidence_status": "missing"}


def label_table(signal_dates: list[str], path=None) -> list[dict]:
    """批量生成信号日标签表；顺序与输入一致。"""
    return [label_for_date(d, path=path) for d in signal_dates]


def label_summary(rows: list[dict]) -> dict:
    """汇总各状态期数、占比与规则元数据，供 4 号后续分析。"""
    counts = Counter(r["market_state_label"] for r in rows)
    total = len(rows)
    return {
        **LABEL_METADATA,
        "signal_count": total,
        "label_counts": {label: counts.get(label, 0)
                         for label in (LABEL_ON, LABEL_OFF, LABEL_NEUTRAL, LABEL_MISSING)},
        "label_shares": {label: (counts.get(label, 0) / total if total else None)
                         for label in (LABEL_ON, LABEL_OFF, LABEL_NEUTRAL, LABEL_MISSING)},
        "signal_dates": [r["signal_date"] for r in rows],
    }
