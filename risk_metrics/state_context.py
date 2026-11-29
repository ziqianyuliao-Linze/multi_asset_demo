"""状态上下文（state_context）的只读校验与哈希留档。

第三阶段 1 号提案把双层状态作为独立参数传入，不并入 market_data。
本文件只做校验与留档，不改变任何已冻结的公共接口。

约定（与 1 号草案一致，冲突以团队确认稿为准）：
  - 两层：strategic / tactical；
  - 每层 status ∈ {ok, partial, missing}；
  - 每条证据必须含 name/value/unit/observation_date/available_date/source；
  - available_date 不得晚于 as_of_date，observation_date 不得晚于 available_date。
"""

from __future__ import annotations

import hashlib
import json
import math
from datetime import date
from typing import Any, Dict, Iterable, List

LAYERS = ("strategic", "tactical")
STATUSES = ("ok", "partial", "missing")
UNITS = ("percent", "index", "ratio", "bp")
SOURCES = ("official", "media", "synthetic")
EVIDENCE_FIELDS = ("name", "value", "unit", "observation_date",
                   "available_date", "source")


def _is_date(value: Any) -> bool:
    try:
        return (isinstance(value, str)
                and date.fromisoformat(value).isoformat() == value)
    except (ValueError, TypeError):
        return False


def _is_number(value: Any) -> bool:
    return (isinstance(value, (int, float)) and not isinstance(value, bool)
            and math.isfinite(value))


def validate_state_context(context: Any, as_of_date: str) -> List[str]:
    """返回问题清单；空列表表示通过。不抛异常，便于调用方记录后决定是否使用。"""
    problems: List[str] = []

    if not isinstance(context, dict):
        return ["state_context 必须是 JSON 对象"]
    if set(context) != {"as_of_date", *LAYERS}:
        problems.append(f"state_context 顶层字段应为 as_of_date/strategic/tactical，实际 {sorted(context)}")
        return problems
    if not _is_date(context["as_of_date"]):
        problems.append("as_of_date 格式须为 YYYY-MM-DD")
    elif _is_date(as_of_date) and context["as_of_date"] != as_of_date:
        problems.append(f"state_context.as_of_date={context['as_of_date']} 与决策日 {as_of_date} 不一致")

    for layer in LAYERS:
        block = context[layer]
        if not isinstance(block, dict) or set(block) != {"status", "evidence"}:
            problems.append(f"{layer} 应为 status/evidence 两个字段")
            continue
        status = block["status"]
        evidence = block["evidence"]
        if status not in STATUSES:
            problems.append(f"{layer}.status 须为 {STATUSES}，实际 {status!r}")
            continue
        if not isinstance(evidence, list):
            problems.append(f"{layer}.evidence 须为数组")
            continue
        if status == "ok" and not evidence:
            problems.append(f"{layer}.status=ok 但 evidence 为空")
        if status == "missing" and evidence:
            problems.append(f"{layer}.status=missing 但仍有 evidence")
        if status == "partial" and not evidence:
            problems.append(f"{layer}.status=partial 但 evidence 为空（应说明缺什么）")

        for index, item in enumerate(evidence):
            tag = f"{layer}.evidence[{index}]"
            if not isinstance(item, dict):
                problems.append(f"{tag} 须为对象")
                continue
            missing = [f for f in EVIDENCE_FIELDS if f not in item]
            if missing:
                problems.append(f"{tag} 缺字段 {missing}")
                continue
            extra = [f for f in item if f not in EVIDENCE_FIELDS]
            if extra:
                problems.append(f"{tag} 有未登记字段 {extra}")
            if not isinstance(item["name"], str) or not item["name"].strip():
                problems.append(f"{tag}.name 须为非空字符串")
            if not _is_number(item["value"]):
                problems.append(f"{tag}.value 须为有限数字")
            if item["unit"] not in UNITS:
                problems.append(f"{tag}.unit 须为 {UNITS}")
            if item["source"] not in SOURCES:
                problems.append(f"{tag}.source 须为 {SOURCES}")
            if not _is_date(item["observation_date"]) or not _is_date(item["available_date"]):
                problems.append(f"{tag} 日期格式须为 YYYY-MM-DD")
                continue
            if item["observation_date"] > item["available_date"]:
                problems.append(f"{tag} observation_date 不得晚于 available_date")
            if _is_date(as_of_date) and item["available_date"] > as_of_date:
                problems.append(f"{tag}.available_date={item['available_date']} 晚于决策日，属于未来信息")
    return problems


def is_valid(context: Any, as_of_date: str) -> bool:
    return not validate_state_context(context, as_of_date)


def context_hash(context: Any) -> str:
    """给决策日志用的稳定哈希，便于逐日复现。"""
    payload = json.dumps(context, ensure_ascii=False, sort_keys=True,
                         separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def summarize(context: Any) -> Dict[str, Any]:
    """写日志用的紧凑摘要，不参与模型输入。"""
    if not isinstance(context, dict):
        return {"hash": context_hash(context), "valid_shape": False}
    return {
        "as_of_date": context.get("as_of_date"),
        "strategic_status": (context.get("strategic") or {}).get("status"),
        "tactical_status": (context.get("tactical") or {}).get("status"),
        "strategic_items": len((context.get("strategic") or {}).get("evidence") or []),
        "tactical_items": len((context.get("tactical") or {}).get("evidence") or []),
        "hash": context_hash(context),
    }
