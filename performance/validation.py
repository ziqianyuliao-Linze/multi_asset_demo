"""正式模式的数据完整性校验。

校验原则（对应评审意见 3）：
    - 七种策略必须使用相同起止日期与共同交易日历；
    - 每个策略内部日期不得重复；
    - 必要数值字段不得缺失、不得为 NaN/Inf，缺失不得默认填 0；
    - 净值序列必须与扣费后收益率一致：
      ending_nav ≈ beginning_nav × (1 + net_return)
      pre_trade_nav ≈ beginning_nav × (1 + gross_return)；
    - 校验失败直接抛 ``ValueError``，由调用方决定是否中断，不静默修正。

Mock 模式只校验已提供的数据；正式模式还要求七种策略齐全，缺任一策略即报错，
不允许自动生成模拟曲线补齐。
"""
from __future__ import annotations

import math
from collections import Counter

from performance import contract as C

NAV_TOL = 1e-6
WEIGHT_SUM_TOL = 1e-5


def _is_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value))


def _check_row(rows: list[dict], strategy: str, errors: list[str]) -> None:
    dates = [str(r.get("date", "")) for r in rows]
    duplicates = [d for d, n in Counter(dates).items() if n > 1]
    if duplicates:
        errors.append(f"{strategy}：日期重复 {duplicates[:3]}")

    prev_ending = None
    for row in rows:
        date = row.get("date", "<无日期>")
        for field in C.REQUIRED_DAILY_NUMERIC:
            value = row.get(field)
            if value is None:
                errors.append(f"{strategy} {date}：必要字段 {field} 缺失")
            elif not _is_number(value):
                errors.append(f"{strategy} {date}：字段 {field} 不是有限数值：{value!r}")

        beginning = row.get("beginning_nav")
        pre_trade = row.get("pre_trade_nav")
        ending = row.get("ending_nav")
        gross = row.get("gross_return")
        net = row.get("net_return")
        if all(_is_number(x) for x in (beginning, ending, net)):
            expected_ending = beginning * (1.0 + net)
            if abs(ending - expected_ending) > NAV_TOL * max(1.0, abs(beginning)):
                errors.append(
                    f"{strategy} {date}：期末净值与扣费后收益率不一致，"
                    f"ending={ending:.6f}，beginning×(1+net)={expected_ending:.6f}")
        if all(_is_number(x) for x in (beginning, pre_trade, gross)):
            expected_pre = beginning * (1.0 + gross)
            if abs(pre_trade - expected_pre) > NAV_TOL * max(1.0, abs(beginning)):
                errors.append(
                    f"{strategy} {date}：成交前净值与毛收益率不一致，"
                    f"pre_trade={pre_trade:.6f}，beginning×(1+gross)={expected_pre:.6f}")

        weights = [row.get(f"w_{code}") for code in C.ASSET_CODES]
        if all(_is_number(w) for w in weights):
            total = math.fsum(float(w) for w in weights)
            if abs(total - 1.0) > WEIGHT_SUM_TOL:
                errors.append(f"{strategy} {date}：资金权重合计 {total:.6f}，不等于 1")

        if prev_ending is not None and _is_number(beginning):
            if abs(beginning - prev_ending) > NAV_TOL * max(1.0, abs(prev_ending)):
                errors.append(
                    f"{strategy} {date}：期初净值 {beginning:.6f} 与上一期末净值 "
                    f"{prev_ending:.6f} 不一致")
        if _is_number(ending):
            prev_ending = float(ending)


def validate_grouped(grouped: dict[str, list[dict]], mode: str = C.MODE_FORMAL) -> None:
    """校验七策略分组结果；``mode`` 为 formal 时要求七策略齐全。"""
    errors: list[str] = []
    if mode not in (C.MODE_MOCK, C.MODE_FORMAL):
        raise ValueError(f"未知运行模式：{mode!r}，仅支持 mock / formal")

    if mode == C.MODE_FORMAL:
        missing = [k for k in C.STRATEGIES if k not in grouped]
        if missing:
            errors.append(f"正式模式缺少模型策略结果，禁止自动补模拟曲线：{missing}")

    present = [k for k in C.STRATEGIES if k in grouped]
    for key in present:
        rows = grouped[key]
        if not rows:
            errors.append(f"{key}：结果表为空")
            continue
        _check_row(rows, key, errors)

    calendars: dict[str, list[str]] = {}
    for key in present:
        calendars[key] = sorted(str(r["date"]) for r in grouped[key])
    if calendars:
        base = next(iter(calendars.values()))
        for key, dates in calendars.items():
            if dates != base:
                errors.append(
                    f"{key} 的交易日历与基准不一致：start={dates[0] if dates else None}，"
                    f"end={dates[-1] if dates else None}，days={len(dates)}")
                break

    if errors:
        raise ValueError("绩效输入完整性检查未通过：\n- " + "\n- ".join(errors[:30]))
