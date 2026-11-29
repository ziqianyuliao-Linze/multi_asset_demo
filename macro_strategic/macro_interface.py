"""2号对外接口：把宏观模块输出统一成 `state_context.strategic`。

契约（组长 2026-11-29 确认口径）：
    state_context = {"strategic": {"status": "ok|partial|missing",
                                   "evidence": [ {name, value, unit, observation_date,
                                                  available_date, source} ]}}

- value 必须是有限数值，未公布指标不得以 null 出现在 evidence；
- 部分核心指标缺失 → status=partial；完全无可用证据 → status=missing + 空 evidence；
- macro_state / inflation_state / policy_state / liquidity_state / composite_regime
  只留在内部审计记录（get_macro_record）与回测分组，不进入模型输入。

命令行：
    python -m macro_strategic.macro_interface --as-of 2026-11-20 --out macro_strategic/examples/strategic_2026-11-20.json
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import math
import re
from pathlib import Path

from . import config, macro_state
from .macro_loader import (MacroPanel, load_panel, load_quality,
                           load_release_calendar, load_state_table)

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

_PANEL: MacroPanel | None = None
_DATES: set[str] | None = None


def _panel() -> MacroPanel:
    global _PANEL, _DATES
    if _PANEL is None:
        _PANEL = load_panel()
        _DATES = {d.isoformat() for d in _PANEL.calendar}
    return _PANEL


def _check_as_of(as_of: str) -> None:
    if not isinstance(as_of, str) or not _DATE_RE.match(as_of):
        raise ValueError(f"as_of 必须是严格 YYYY-MM-DD 字符串，收到：{as_of!r}")
    p = _panel()
    if as_of not in _DATES:
        raise ValueError(f"{as_of} 不是统一收益率矩阵的共同交易日，禁止外推生成宏观状态")


def _round(value: float, unit: str) -> float:
    if not math.isfinite(value):
        raise ValueError(f"evidence value 非法：{value}")
    if unit == "bp":
        return round(value, 2)
    if unit in ("percent", "ratio"):
        return round(value, 4)
    return round(value, 2)


def get_strategic_context(as_of: str) -> dict:
    """对外唯一入口：返回 {"strategic": {"status": ..., "evidence": [...]}}"""
    _check_as_of(as_of)
    d = dt.date.fromisoformat(as_of)
    ev = macro_state.collect_evidence(_panel(), d)
    evidence = []
    for v in ev["evidence"]:
        if v.unit not in config.UNIT_ENUM:
            raise ValueError(f"unit 不在枚举内：{v.indicator}={v.unit}")
        if v.source not in config.SOURCE_ENUM:
            raise ValueError(f"source 不在枚举内：{v.indicator}={v.source}")
        if v.available_from > d:
            raise ValueError(f"{v.indicator} 的 available_date {v.available_from} 晚于 as_of {as_of}")
        if v.observation_date > v.available_from:
            raise ValueError(f"{v.indicator} 的 observation_date 晚于 available_date")
        item = v.as_evidence()
        item["value"] = _round(float(item["value"]), v.unit)
        evidence.append(item)
    status = macro_state.strategic_status(ev["evidence"])
    if status not in config.STATUS_ENUM:
        raise ValueError(f"status 非法：{status}")
    return {"strategic": {"status": status, "evidence": evidence}}


def get_macro_record(as_of: str) -> dict:
    """内部审计记录：状态标签、四维明细、release_date、缺失情况（不进入模型输入）。"""
    _check_as_of(as_of)
    d = dt.date.fromisoformat(as_of)
    p = _panel()
    ev = macro_state.collect_evidence(p, d)
    dims = macro_state.identify(p, d)
    release_date = max((v.available_from for v in ev["evidence"]), default=None)
    return {
        "as_of_date": as_of,
        "macro_state": dims["growth"]["state"],
        "inflation_state": dims["inflation"]["state"],
        "policy_state": dims["policy"]["state"],
        "liquidity_state": dims["liquidity"]["state"],
        "composite_regime": dims["composite_regime"],
        "growth_score": dims["growth"]["score"],
        "release_date": release_date.isoformat() if release_date else None,
        "strategic_status": macro_state.strategic_status(ev["evidence"]),
        "evidence_count": len(ev["evidence"]),
        "missing": ev["missing"],
        "stale": ev["stale"],
        "detail": {
            "growth": dims["growth"]["detail"],
            "inflation": dims["inflation"]["detail"],
            "policy": dims["policy"]["detail"],
            "liquidity": dims["liquidity"]["detail"],
        },
        "note": "macro_state 及四维状态仅用于内部审计与回测分组，禁止作为模型输入",
    }


def strategic_json(as_of: str) -> dict:
    """交给1号/5号的完整 JSON 文档（只含事实证据与数据质量，不含状态标签）。"""
    ctx = get_strategic_context(as_of)
    rec = get_macro_record(as_of)
    d = dt.date.fromisoformat(as_of)
    used = macro_state.collect_evidence(_panel(), d)["evidence"]
    quality = {
        "release_date": rec["release_date"],
        "evidence_count": rec["evidence_count"],
        "missing": rec["missing"],
        "stale": rec["stale"],
        "status": ctx["strategic"]["status"],
        "source": "国家统计局/中国人民银行/中国货币网（经 AKShare 镜像取数，原始快照见 data/raw）",
        "fallback_rule": sorted({v.indicator for v in used if v.rule == "fallback_rule"}),
        "verified_actual": sorted({v.indicator for v in used if v.rule == "verified_actual"}),
    }
    return {"as_of_date": as_of, "state_context": ctx, "macro_data_quality": quality}


def get_state_table():
    """每日状态表（3236 行，内部审计/回测分组用）。"""
    return load_state_table()


def get_release_calendar():
    return load_release_calendar()


def get_quality():
    return load_quality()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="生成战略层 strategic JSON")
    ap.add_argument("--as-of", required=True, help="as_of 日期，严格 YYYY-MM-DD，须为共同交易日")
    ap.add_argument("--out", default="", help="输出文件路径；留空则打印到标准输出")
    ap.add_argument("--record", action="store_true", help="同时打印内部审计记录")
    args = ap.parse_args(argv)
    doc = strategic_json(args.as_of)
    text = json.dumps(doc, ensure_ascii=False, indent=2)
    if args.out:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text + "\n", encoding="utf-8")
        print(f"written {out}")
    else:
        print(text)
    if args.record:
        print(json.dumps(get_macro_record(args.as_of), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
