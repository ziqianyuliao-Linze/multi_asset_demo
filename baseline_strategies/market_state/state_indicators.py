"""战术层（tactical）市场状态证据计算（3号模块）。

只做规则化计算、输出可复核的事实证据，不做判断、不接大模型。
接口按 1 号《第三阶段_双层感知与决策方案》的 state_context 约定：
tactical 只保留 status 与 evidence，state 标签留在本模块自己的回测记录里，
避免与大模型最终输出的四类 market_state 混淆。

时间口径：月末收盘价 15:00 收盘后即确定，日收益率当日可算出，故
available_date = observation_date = as_of_date；下一交易日只作为调仓执行日。
若上游改为 T+1 入库，须把 available_date 改到下一共同交易日。

非有限值口径：某项证据算出 NaN/Inf（如零方差导致相关系数无定义）时，
该证据不写入 evidence；status 降级为 partial；全部无效时 status=missing 且
evidence 为空列表。输出保证可被 json.dumps(..., allow_nan=False) 序列化。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
from pathlib import Path

import numpy as np

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from data_processing.data_interface import (get_returns_window,
                                            month_end_signal_dates,
                                            next_trading_day)

WINDOW_DAYS = 250
UNIT = "ratio"          # 统一按 ratio 传递，百分比按小数，如 28% -> 0.28
SOURCE_PATH = "data/unified_returns.xlsx"
EVIDENCE_NAMES = ("mom_60d", "ma_gap_120d", "vol_20d_ann",
                  "corr_60d_stock_bond", "corr_60d_stock_gold")
STOCK, BOND, GOLD = "510300", "511010", "518880"


def data_source_tag(path=None) -> str:
    """数据来源标记：文件路径 + sha256 前 12 位，便于复核同一份矩阵。"""
    p = Path(path) if path else Path(__file__).resolve().parents[2] / SOURCE_PATH
    digest = hashlib.sha256(p.read_bytes()).hexdigest()[:12]
    return f"{SOURCE_PATH}#sha256:{digest}"


def _finite(value) -> float | None:
    """转成 float；NaN/Inf/无法转换一律返回 None。"""
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    return num if math.isfinite(num) else None


def _compute_values(rets) -> dict:
    """五项指标原始计算。零方差等情形会自然产生 NaN，由调用方过滤。"""
    stock = rets[STOCK]
    bond = rets[BOND]
    gold = rets[GOLD]

    nav = (1.0 + stock).cumprod()
    nav.iloc[0] = 1.0

    with np.errstate(divide="ignore", invalid="ignore"):
        values = {
            "mom_60d": np.prod(1.0 + stock.iloc[-60:].to_numpy()) - 1.0,
            "ma_gap_120d": nav.iloc[-1] / nav.iloc[-120:].mean() - 1.0,
            "vol_20d_ann": stock.iloc[-20:].std(ddof=1) * math.sqrt(250),
            "corr_60d_stock_bond": stock.iloc[-60:].corr(bond.iloc[-60:]),
            "corr_60d_stock_gold": stock.iloc[-60:].corr(gold.iloc[-60:]),
        }
    return values


def build_evidence(rets, as_of_date: str, source: str) -> dict:
    """由收益率窗口组装 tactical 段；无效证据剔除并降级 status。"""
    values = _compute_values(rets)
    evidence = []
    for name in EVIDENCE_NAMES:
        num = _finite(values.get(name))
        if num is None:                      # 零方差、单点样本等情形
            continue
        evidence.append({
            "name": name,
            "value": num,
            "unit": UNIT,
            "observation_date": as_of_date,
            "available_date": as_of_date,
            "source": source,
        })
    if not evidence:
        status = "missing"
    elif len(evidence) < len(EVIDENCE_NAMES):
        status = "partial"
    else:
        status = "ok"
    return {"status": status, "evidence": evidence}


def compute_evidence(as_of_date: str, path=None,
                     window: int = WINDOW_DAYS) -> dict:
    """取 250 日窗口并计算 tactical 段。窗口不足由上游抛 ValueError。"""
    rets = get_returns_window(as_of_date, n=window, path=path)
    return build_evidence(rets, as_of_date, data_source_tag(path))


def build_state_context(as_of_date: str, path=None) -> dict:
    """完整 state_context 样例（strategic 由2号负责，这里占位 missing）。"""
    return {
        "as_of_date": as_of_date,
        "strategic": {"status": "missing", "evidence": []},
        "tactical": compute_evidence(as_of_date, path=path),
    }


def dumps_context(context: dict, decimals: int | None = None) -> str:
    """序列化：严格 allow_nan=False，非有限值到此为止必须已被剔除。"""
    payload = json.loads(json.dumps(context, allow_nan=False))
    if decimals is not None:
        for item in payload["tactical"]["evidence"]:
            item["value"] = round(item["value"], decimals)
    return json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="输出战术层 tactical 证据 JSON")
    parser.add_argument("--as-of", dest="as_of", default=None,
                        help="信号日 YYYY-MM-DD；省略取最后一个完整月末信号日")
    parser.add_argument("--decimals", type=int, default=6,
                        help="数值保留小数位，默认 6")
    parser.add_argument("--next-trading-day", action="store_true",
                        help="附打印调仓执行日（不属于 state_context）")
    args = parser.parse_args(argv)

    as_of = args.as_of or month_end_signal_dates()[-1]
    print(dumps_context(build_state_context(as_of), decimals=args.decimals))
    if args.next_trading_day:
        print(f"# 调仓执行日（不属于 state_context）: {next_trading_day(as_of)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
