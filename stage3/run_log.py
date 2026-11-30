"""五、日志落盘：每次运行至少保存任务书列出的那些项。"""

import json
import os
from datetime import datetime

from stage3.config import OUT_DIR

# 缺任何一个都不许落盘，直接在跑的时候报错，别让一份缺字段的日志混过去。
REQUIRED_KEYS = [
    "run_id",
    "group",
    "signal_date",
    "trade_date",
    "state_context_digest",
    "state_context_hash",
    "model_decision",
    "risk_budget",
    "target_weights",
    "fallback_used",
    "fallback_action",
    "fallback_reason",
    "holdings",
    "trades",
    "trade_cost",
    "portfolio_return",
    "risk_feedback",
    "feedback_used_next_round",
]

ALLOWED_STATUS = ("ok", "insufficient_data")


def make_run_id(as_of, group):
    """run_id 带上信号日、组别和时间戳，便于一眼看出是哪一轮。"""
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    return "{}-{}-{}".format(as_of, group, stamp)


def write_run_log(record):
    """校验 + 落盘，返回写出来的文件路径。"""
    missing = [key for key in REQUIRED_KEYS if key not in record]
    if missing:
        raise ValueError("run_log 缺字段: {}".format(missing))

    status = (record.get("model_decision") or {}).get("decision_status")
    if status not in ALLOWED_STATUS:
        raise ValueError(
            "decision_status 只能是 ok / insufficient_data，收到: {}".format(status)
        )

    os.makedirs(OUT_DIR, exist_ok=True)
    path = os.path.join(OUT_DIR, "run_log_{}.json".format(record["run_id"]))
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(record, handle, ensure_ascii=False, indent=2, default=str)
    return path
