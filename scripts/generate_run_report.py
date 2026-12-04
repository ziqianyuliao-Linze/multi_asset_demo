#!/usr/bin/env python3
"""Generate a formal Stage 4/5 experiment report from a run directory.

The generator is read-only with respect to the run directory and the repository.
It never reads ``.env`` files, environment variables, or credentials, and it does
not call the network.  Every number in the report comes from the run directory
(or, for the LLM parameter snapshot, from the repository's config file when the
run itself does not carry the parameters).

Usage::

    python scripts/generate_run_report.py results/stage4/<run_id> --out /path/to/report_dir
    python scripts/generate_run_report.py results/stage5/<run_id> --out . \
        --warn-cny 10 --hard-cny 40

The output is a Markdown file named ``run_report_<run_id>.md``.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import statistics
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path

SCRIPT_VERSION = "1.0"
DEFAULT_GROUPS = ("A", "B", "C", "D")
ASSETS = ("510300", "511010", "518880")

# DeepSeek-V4.1-Flash-1017, CNY per million tokens (2026-12-03).
# These are pricing policy constants, not run results.  They can be overridden
# on the command line via --warn-cny / --hard-cny; pricing itself is fixed by
# contract for this experiment.
PEAK = {"input_miss": 2.0, "input_hit": 0.04, "output": 8.0}
OFFPEAK = {"input_miss": 1.0, "input_hit": 0.02, "output": 4.0}
DEFAULT_USD_CNY = 6.7
DEFAULT_WARN_CNY = 10.0
DEFAULT_HARD_CNY = 40.0

MECHANISMS = (
    ("无未来数据", "all_no_lookahead"),
    ("跨期预算延续", "carry_forward_ok"),
    ("A-D 反馈隔离", "feedback_isolation_ok"),
    ("初始条件一致", "initial_conditions_identical"),
)


# ---------------------------------------------------------------------------
# small helpers
# ---------------------------------------------------------------------------


def read_json(path: Path):
    try:
        with path.open(encoding="utf-8") as stream:
            return json.load(stream)
    except (OSError, ValueError):
        return None


def read_jsonl(path: Path) -> tuple[list[dict], int]:
    records: list[dict] = []
    bad = 0
    if not path.exists():
        return records, bad
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            text = line.strip()
            if not text:
                continue
            try:
                value = json.loads(text)
            except ValueError:
                bad += 1
                continue
            if isinstance(value, dict):
                records.append(value)
            else:
                bad += 1
    return records, bad


def read_csv_rows(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def csv_row_count(path: Path) -> int | None:
    if not path.exists():
        return None
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return max(sum(1 for _ in stream) - 1, 0)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def num(value) -> float:
    if isinstance(value, bool):
        return 0.0
    if isinstance(value, (int, float)):
        return float(value)
    return 0.0


def int_num(value) -> int:
    if isinstance(value, bool):
        return 0
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)
    return 0


def to_float(value):
    try:
        if value is None or value == "":
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def mean(values: list[float]):
    return statistics.fmean(values) if values else None


def fmt_pct(value, digits: int = 2) -> str:
    if value is None:
        return "—"
    return f"{num(value) * 100:.{digits}f}%"


def fmt_num(value, digits: int = 3) -> str:
    if value is None:
        return "—"
    return f"{num(value):.{digits}f}"


def fmt_money(value) -> str:
    if value is None:
        return "—"
    return f"¥{num(value):,.2f}"


def fmt_int(value) -> str:
    if value is None:
        return "—"
    return f"{int_num(value):,}"


def fmt_bool(value) -> str:
    if value is True:
        return "true"
    if value is False:
        return "false"
    return "未记录"


def status_of(value) -> str:
    if value is True:
        return "PASS"
    if value is False:
        return "FAIL"
    return "N/A"


def fmt_duration(seconds) -> str:
    value = to_float(seconds)
    if value is None:
        return "—"
    total = int(round(value))
    if total < 60:
        return f"{value:.1f} 秒"
    minutes, sec = divmod(total, 60)
    hours, minutes = divmod(minutes, 60)
    if hours:
        return f"{hours} 小时 {minutes} 分 {sec} 秒"
    return f"{minutes} 分 {sec} 秒"


def table(headers: list[str], rows: list[list]) -> str:
    lines = [
        "| " + " | ".join(headers) + " |",
        "| " + " | ".join("---" for _ in headers) + " |",
    ]
    for row in rows:
        cells = [
            "" if cell is None else str(cell).replace("|", "\\|").replace("\n", "<br>")
            for cell in row
        ]
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines)


def bullet_list(items: list[str]) -> str:
    return "\n".join(f"- {item}" for item in items)


# ---------------------------------------------------------------------------
# repository metadata (parameter snapshot only)
# ---------------------------------------------------------------------------


def guess_repo(run_dir: Path | None = None) -> Path:
    here = Path(__file__).resolve()
    candidates = [here.parent, here.parent.parent]
    for base in (run_dir, Path.cwd()):
        if base is None:
            continue
        resolved = Path(base).resolve()
        candidates.append(resolved)
        candidates.extend(resolved.parents)
    for candidate in candidates:
        if (candidate / "llm_decision").is_dir() or (
            candidate / "config" / "llm_params.json"
        ).exists():
            return candidate
    return Path.cwd()


def detect_prompt_version(repo: Path, run_config: dict) -> tuple[str, str]:
    configured = run_config.get("prompt_version")
    if configured:
        return str(configured), "run_config.json"
    path = repo / "llm_decision" / "prompt.py"
    if path.exists():
        try:
            text = path.read_text(encoding="utf-8")
            match = re.search(
                r"PROMPT_VERSION\s*=\s*[\"']([^\"']+)[\"']", text
            )
            if match:
                return match.group(1), str(path)
        except OSError:
            pass
    return "未记录", "—"


def load_llm_params(repo: Path, run_config: dict) -> tuple[dict, str]:
    for key in ("llm_params", "llm"):
        value = run_config.get(key)
        if isinstance(value, dict) and value:
            return value, f"run_config.json:{key}"
    config_block = run_config.get("config")
    if isinstance(config_block, dict):
        for key in ("llm_params", "llm"):
            value = config_block.get(key)
            if isinstance(value, dict) and value:
                return value, f"run_config.json:config.{key}"
    path = repo / "config" / "llm_params.json"
    value = read_json(path)
    if isinstance(value, dict):
        return value, str(path)
    return {}, "—"


# ---------------------------------------------------------------------------
# collection
# ---------------------------------------------------------------------------


def load_cycle_records(run_dir: Path):
    cycles_dir = run_dir / "cycles"
    records: list[dict] = []
    invalid: list[str] = []
    files: list[Path] = []
    if cycles_dir.is_dir():
        files = sorted(
            path
            for path in cycles_dir.glob("cycle_*.json")
            if path.is_file() and not path.name.startswith(".tmp-")
        )
    for path in files:
        value = read_json(path)
        if isinstance(value, dict):
            value["__checkpoint_file__"] = path.name
            records.append(value)
        else:
            invalid.append(path.name)
    return records, invalid, files


def collect_tokens(summary: dict, records: list[dict]) -> dict:
    summary_tokens = summary.get("token_totals") or {}
    if not isinstance(summary_tokens, dict):
        summary_tokens = {}
    summary_prompt = num(summary_tokens.get("prompt_tokens"))
    summary_completion = num(summary_tokens.get("completion_tokens"))
    summary_total = num(summary_tokens.get("total_tokens"))

    cycle_prompt = cycle_completion = cycle_total = 0.0
    for record in records:
        metadata = record.get("decision_metadata") or {}
        if not isinstance(metadata, dict):
            metadata = {}
        cycle_prompt += num(metadata.get("prompt_tokens"))
        cycle_completion += num(metadata.get("completion_tokens"))
        cycle_total += num(metadata.get("total_tokens"))

    use_summary = summary_prompt > 0 or summary_completion > 0 or summary_total > 0
    prompt = summary_prompt if use_summary else cycle_prompt
    completion = summary_completion if use_summary else cycle_completion
    total = summary_total if use_summary else cycle_total
    if total <= 0:
        total = prompt + completion

    mismatch = False
    if use_summary and (cycle_prompt or cycle_completion):
        cycle_sum = cycle_prompt + cycle_completion
        summary_sum = summary_prompt + summary_completion
        base = max(cycle_sum, summary_sum, 1.0)
        mismatch = abs(summary_sum - cycle_sum) / base > 0.05

    return {
        "prompt": prompt,
        "completion": completion,
        "total": total,
        "source": "summary.json token_totals" if use_summary else "cycles/*.json 汇总",
        "summary": {
            "prompt": summary_prompt,
            "completion": summary_completion,
            "total": summary_total,
        },
        "cycles": {
            "prompt": cycle_prompt,
            "completion": cycle_completion,
            "total": cycle_total,
        },
        "mismatch": mismatch,
    }


def cost_at(prompt_tokens: float, completion_tokens: float, cache_hit: float,
            price: dict) -> float:
    miss = prompt_tokens * (1.0 - cache_hit)
    hit = prompt_tokens * cache_hit
    return (
        miss * price["input_miss"]
        + hit * price["input_hit"]
        + completion_tokens * price["output"]
    ) / 1_000_000.0


def load_metrics(summary: dict, run_dir: Path, groups: list[str]) -> dict:
    metrics = summary.get("metrics")
    result: dict[str, dict] = {}
    if isinstance(metrics, dict):
        result = {
            group: metrics.get(group)
            for group in groups
            if isinstance(metrics.get(group), dict)
        }
    for group in groups:
        if group in result:
            continue
        value = read_json(run_dir / f"metrics_{group}.json")
        if isinstance(value, dict):
            result[group] = value

    if len(result) < len(groups):
        rows = read_csv_rows(run_dir / "metrics_comparison.csv")
        by_group = {str(row.get("group")): row for row in rows}
        for group in groups:
            if group in result or group not in by_group:
                continue
            converted = {}
            for key, value in by_group[group].items():
                number = to_float(value)
                converted[key] = number if number is not None else value
            result[group] = converted
    return {group: result.get(group, {}) for group in groups}


def analyze_daily(run_dir: Path, groups: list[str]) -> dict | None:
    path = run_dir / "daily_portfolio.csv"
    rows = read_csv_rows(path)
    if not rows:
        return None
    dates = [str(row.get("date")) for row in rows if row.get("date")]
    by_group = Counter(str(row.get("group")) for row in rows if row.get("group"))
    return {
        "rows": len(rows),
        "first_date": min(dates) if dates else None,
        "last_date": max(dates) if dates else None,
        "by_group": {group: by_group.get(group, 0) for group in groups},
    }


def analyze_risk(run_dir: Path, groups: list[str]) -> dict | None:
    rows = read_csv_rows(run_dir / "rebalance_risk.csv")
    if not rows:
        return None

    by_group = Counter(str(row.get("group")) for row in rows if row.get("group"))
    portfolio = {}
    for group in groups:
        group_rows = [row for row in rows if str(row.get("group")) == group]
        if not group_rows:
            continue
        volatility = [
            value
            for value in (to_float(row.get("portfolio_volatility_d20")) for row in group_rows)
            if value is not None
        ]
        drawdowns = [
            value
            for value in (to_float(row.get("current_drawdown")) for row in group_rows)
            if value is not None
        ]
        cvar = [
            value
            for value in (to_float(row.get("cvar_95")) for row in group_rows)
            if value is not None
        ]
        triggers = {
            "drawdown": sum(
                1 for row in group_rows
                if str(row.get("trigger_flags_drawdown")).strip().lower() == "true"
            ),
            "volatility": sum(
                1 for row in group_rows
                if str(row.get("trigger_flags_volatility")).strip().lower() == "true"
            ),
            "correlation": sum(
                1 for row in group_rows
                if str(row.get("trigger_flags_correlation")).strip().lower() == "true"
            ),
        }
        portfolio[group] = {
            "vol_mean": mean(volatility),
            "dd_mean": mean(drawdowns),
            "dd_min": min(drawdowns) if drawdowns else None,
            "cvar_mean": mean(cvar),
            "triggers": triggers,
            "has_portfolio_risk": bool(volatility or drawdowns or cvar),
        }

    d_rows = [row for row in rows if str(row.get("group")) == "D"]
    d_block = None
    if d_rows:
        asset_stats = []
        for code in ASSETS:
            rc_values = [
                value
                for value in (
                    to_float(row.get(f"risk_contribution_{code}")) for row in d_rows
                )
                if value is not None
            ]
            dev_values = [
                value
                for value in (
                    to_float(row.get(f"budget_deviation_{code}")) for row in d_rows
                )
                if value is not None
            ]
            asset_stats.append({
                "asset": code,
                "rc_mean": mean(rc_values),
                "rc_max": max(rc_values) if rc_values else None,
                "rc_last": rc_values[-1] if rc_values else None,
                "dev_mean_signed": mean(dev_values),
                "dev_mean_abs": mean([abs(value) for value in dev_values]),
                "dev_max_abs": max((abs(value) for value in dev_values), default=None),
                "dev_last": dev_values[-1] if dev_values else None,
            })

        neff = [
            value
            for value in (
                to_float(row.get("concentration_state_neff")) for row in d_rows
            )
            if value is not None
        ]
        single_rc = []
        row_sums = []
        for row in d_rows:
            values = [
                to_float(row.get(f"risk_contribution_{code}")) for code in ASSETS
            ]
            values = [value for value in values if value is not None]
            if values:
                single_rc.append(max(values))
            if len(values) == len(ASSETS):
                row_sums.append(sum(values))
        d_block = {
            "rows": len(d_rows),
            "assets": asset_stats,
            "neff_mean": mean(neff),
            "neff_min": min(neff) if neff else None,
            "neff_last": neff[-1] if neff else None,
            "max_single_rc": max(single_rc) if single_rc else None,
            "rc_sum_mean": mean(row_sums),
            "rc_sum_max_dev": (
                max(abs(value - 1.0) for value in row_sums) if row_sums else None
            ),
        }

    return {
        "rows": len(rows),
        "by_group": {group: by_group.get(group, 0) for group in groups},
        "portfolio": portfolio,
        "d": d_block,
    }


def verify_inventory(run_dir: Path, summary: dict) -> dict:
    inventory = summary.get("outputs_sha256")
    source = "summary.json:outputs_sha256"
    if not isinstance(inventory, dict) or not inventory:
        alt = summary.get("output_sha256")
        if isinstance(alt, dict) and alt:
            inventory, source = alt, "summary.json:output_sha256"
        else:
            inventory = {}
    root = run_dir.resolve()
    verified = 0
    missing: list[str] = []
    mismatched: list[str] = []
    invalid: list[str] = []
    for relative, expected in inventory.items():
        try:
            candidate = (run_dir / str(relative)).resolve()
            if not candidate.is_relative_to(root):
                invalid.append(str(relative))
                continue
        except (OSError, ValueError):
            invalid.append(str(relative))
            continue
        if not candidate.exists():
            missing.append(str(relative))
            continue
        actual = sha256_file(candidate)
        if actual == expected:
            verified += 1
        else:
            mismatched.append(str(relative))
    return {
        "available": bool(inventory),
        "source": source,
        "total": len(inventory),
        "verified": verified,
        "missing": missing,
        "mismatched": mismatched,
        "invalid": invalid,
    }


def collect(run_dir: Path, repo: Path) -> dict:
    summary = read_json(run_dir / "summary.json") or {}
    state = read_json(run_dir / "state.json") or {}
    run_config = read_json(run_dir / "run_config.json") or {}
    if not isinstance(summary, dict):
        summary = {}
    if not isinstance(state, dict):
        state = {}
    if not isinstance(run_config, dict):
        run_config = {}

    records, invalid_cycles, cycle_files = load_cycle_records(run_dir)

    signals: list[str] = []
    for candidate in (
        summary.get("signal_dates"),
        state.get("signals"),
        (run_config.get("resolved") or {}).get("signals"),
    ):
        if isinstance(candidate, list) and candidate:
            signals = [str(item) for item in candidate]
            break

    groups = summary.get("groups")
    if not isinstance(groups, list) or not groups:
        found = sorted({str(record.get("group")) for record in records if record.get("group")})
        groups = found or list(DEFAULT_GROUPS)
    else:
        groups = [str(group) for group in groups]

    run_id = (
        summary.get("run_id")
        or state.get("run_id")
        or run_config.get("run_id")
        or run_dir.name
    )
    mode = (
        summary.get("mode")
        or state.get("mode")
        or (run_config.get("config") or {}).get("mode")
        or run_config.get("mode")
        or "unknown"
    )
    provider = (
        summary.get("provider")
        or state.get("provider")
        or run_config.get("provider")
        or "unknown"
    )
    status = summary.get("status") or state.get("status") or "unknown"

    config_block = run_config.get("config") if isinstance(run_config.get("config"), dict) else {}
    backtest_block = config_block.get("backtest") if isinstance(config_block.get("backtest"), dict) else {}
    formal_start = (
        summary.get("formal_start_date")
        or (run_config.get("resolved") or {}).get("first_trade_date")
        or backtest_block.get("start_date")
    )
    effective_end = (
        summary.get("effective_end_date")
        or (run_config.get("resolved") or {}).get("effective_end_date")
        or backtest_block.get("end_date")
    )

    expected_decisions = None
    if signals:
        expected_decisions = len(signals) * len(groups)
    elif summary.get("cycles"):
        expected_decisions = int_num(summary.get("cycles")) * len(groups)
    cycle_indices = {
        int(record["cycle_index"])
        for record in records
        if isinstance(record.get("cycle_index"), int)
    }
    pairs = [
        (record.get("cycle_index"), str(record.get("group")))
        for record in records
        if isinstance(record.get("cycle_index"), int) and record.get("group")
    ]
    pair_counts = Counter(pairs)
    duplicates = [
        {"cycle_index": pair[0], "group": pair[1], "count": count}
        for pair, count in pair_counts.items()
        if count > 1
    ]
    missing_pairs = []
    if signals:
        expected_pairs = {
            (index, group)
            for index in range(1, len(signals) + 1)
            for group in groups
        }
        missing_pairs = sorted(expected_pairs - set(pairs))

    attempts: Counter = Counter()
    finish_reasons: Counter = Counter()
    decision_statuses: Counter = Counter()
    models: set[str] = set()
    retry_calls = 0
    no_lookahead_bad = []
    fallback_records = []
    token_api_calls = 0
    for record in records:
        metadata = record.get("decision_metadata")
        if not isinstance(metadata, dict):
            metadata = {}
        attempt = metadata.get("attempt")
        attempts[attempt if isinstance(attempt, int) and not isinstance(attempt, bool) else 1] += 1
        if isinstance(attempt, int) and not isinstance(attempt, bool) and attempt > 1:
            retry_calls += attempt - 1
        reason = metadata.get("finish_reason")
        finish_reasons[str(reason) if reason is not None else "未记录"] += 1
        if metadata.get("model"):
            models.add(str(metadata["model"]))
        if record.get("api_called") or metadata.get("api_called"):
            token_api_calls += 1
        decision = record.get("decision")
        decision_status = (
            decision.get("decision_status") if isinstance(decision, dict) else None
        )
        decision_statuses[str(decision_status) if decision_status is not None else "未记录"] += 1
        if record.get("no_lookahead") is not True:
            no_lookahead_bad.append(record)
        if record.get("fallback_used"):
            fallback_records.append({
                "cycle_index": record.get("cycle_index"),
                "group": record.get("group"),
                "signal_date": record.get("signal_date"),
                "action": record.get("fallback_action"),
                "reason": record.get("fallback_reason"),
            })

    run_log_records, run_log_bad_lines = read_jsonl(run_dir / "run_log.jsonl")
    run_log_count = len(run_log_records)
    run_log_pairs = [
        (record.get("cycle_index"), str(record.get("group")))
        for record in run_log_records
        if isinstance(record.get("cycle_index"), int) and record.get("group")
    ]
    run_log_duplicates = [
        {"cycle_index": pair[0], "group": pair[1], "count": count}
        for pair, count in Counter(run_log_pairs).items()
        if count > 1
    ]
    run_log_no_lookahead_bad = sum(
        1 for record in run_log_records if record.get("no_lookahead") is not True
    )
    run_log_fallback = sum(
        1 for record in run_log_records if record.get("fallback_used")
    )

    state_completed = state.get("completed")
    state_completed_count = len(state_completed) if isinstance(state_completed, dict) else 0

    tokens = collect_tokens(summary, records)
    summary_api_calls = summary.get("api_call_count")
    api_calls = (
        int_num(summary_api_calls)
        if isinstance(summary_api_calls, int) and not isinstance(summary_api_calls, bool)
        else token_api_calls
    )
    summary_models = summary.get("models")
    if isinstance(summary_models, list):
        models.update(str(item) for item in summary_models if item)
    models = sorted(models)

    fallback_count = summary.get("fallback_events")
    if not isinstance(fallback_count, int) or isinstance(fallback_count, bool):
        fallback_count = len(fallback_records)
    else:
        fallback_count = max(fallback_count, len(fallback_records))
    summary_fallback = summary.get("fallback_events")
    if not isinstance(summary_fallback, int) or isinstance(summary_fallback, bool):
        summary_fallback = None

    restored_decisions = summary.get("restored_decisions")
    if not isinstance(restored_decisions, int) or isinstance(restored_decisions, bool):
        restored_decisions = 0
    resumed = bool(
        summary.get("resumed")
        or run_config.get("resumed_at")
        or state.get("resumed")
    )
    resumed_at = run_config.get("resumed_at")

    started_at = summary.get("started_at") or run_config.get("created_at")
    finished_at = summary.get("finished_at") or run_config.get("finished_at")
    elapsed_seconds = summary.get("elapsed_seconds")
    if to_float(elapsed_seconds) is None and started_at and finished_at:
        try:
            start = datetime.fromisoformat(str(started_at))
            end = datetime.fromisoformat(str(finished_at))
            elapsed_seconds = (end - start).total_seconds()
        except ValueError:
            pass

    metrics = load_metrics(summary, run_dir, groups)
    daily = analyze_daily(run_dir, groups)
    risk = analyze_risk(run_dir, groups)
    inventory = verify_inventory(run_dir, summary)

    prompt_version, prompt_source = detect_prompt_version(repo, run_config)
    llm_params, llm_source = load_llm_params(repo, run_config)

    trades_rows = {
        group: csv_row_count(run_dir / f"trades_{group}.csv") for group in groups
    }
    metrics_comparison_rows = csv_row_count(run_dir / "metrics_comparison.csv")

    # Mechanism booleans from summary.
    mechanism_values = {
        key: summary.get(key) for _, key in MECHANISMS
    }
    mechanisms_ok = all(value is True for value in mechanism_values.values())

    finish_anomalies = sum(
        count for reason, count in finish_reasons.items()
        if reason not in ("stop", "mock", "未记录")
    )
    decision_anomalies = sum(
        count for status_value, count in decision_statuses.items()
        if status_value not in ("ok", "未记录")
    )

    completed_run = status == "completed"
    core_counts_ok = True
    if expected_decisions is not None:
        core_counts_ok = (
            len(records) == expected_decisions
            and len(pairs) == expected_decisions
            and len(set(pairs)) == expected_decisions
            and not missing_pairs
        )
    audit_ok = (
        run_log_bad_lines == 0
        and not run_log_duplicates
        and (expected_decisions is None or run_log_count == expected_decisions)
        and (expected_decisions is None or state_completed_count == expected_decisions)
    )
    records_ok = len(no_lookahead_bad) == 0 and run_log_no_lookahead_bad == 0
    if completed_run:
        counts_ok = core_counts_ok and audit_ok and records_ok
    else:
        counts_ok = (
            not duplicates and not missing_pairs and records_ok
        )
    hashes_ok = (
        inventory["available"]
        and not inventory["missing"]
        and not inventory["mismatched"]
        and not inventory["invalid"]
    )
    if completed_run and mechanisms_ok and counts_ok and hashes_ok:
        integrity_status = "PASS"
    elif (
        any(value is False for value in mechanism_values.values())
        or not counts_ok
        or inventory["missing"]
        or inventory["mismatched"]
        or inventory["invalid"]
    ):
        integrity_status = "FAIL"
    else:
        integrity_status = "PARTIAL"

    return {
        "run_dir": run_dir,
        "summary": summary,
        "state": state,
        "run_config": run_config,
        "run_id": run_id,
        "mode": mode,
        "provider": provider,
        "status": status,
        "signals": signals,
        "groups": groups,
        "formal_start": formal_start,
        "effective_end": effective_end,
        "records": records,
        "invalid_cycle_files": invalid_cycles,
        "cycle_file_count": len(cycle_files),
        "cycle_count": len(cycle_indices),
        "decision_count": len(records),
        "unique_pair_count": len(set(pairs)),
        "duplicates": duplicates,
        "missing_pairs": missing_pairs,
        "expected_decisions": expected_decisions,
        "attempts": dict(attempts),
        "retry_calls": retry_calls,
        "finish_reasons": dict(finish_reasons),
        "decision_statuses": dict(decision_statuses),
        "finish_anomalies": finish_anomalies,
        "decision_anomalies": decision_anomalies,
        "models": models,
        "no_lookahead_bad": len(no_lookahead_bad),
        "fallback_records": fallback_records,
        "fallback_count": fallback_count,
        "summary_fallback": summary_fallback,
        "run_log_count": run_log_count,
        "run_log_bad_lines": run_log_bad_lines,
        "run_log_duplicates": run_log_duplicates,
        "run_log_no_lookahead_bad": run_log_no_lookahead_bad,
        "run_log_fallback": run_log_fallback,
        "state_completed_count": state_completed_count,
        "tokens": tokens,
        "api_calls": api_calls,
        "cycle_api_calls": token_api_calls,
        "restored_decisions": restored_decisions,
        "resumed": resumed,
        "resumed_at": resumed_at,
        "started_at": started_at,
        "finished_at": finished_at,
        "elapsed_seconds": elapsed_seconds,
        "metrics": metrics,
        "daily": daily,
        "risk": risk,
        "inventory": inventory,
        "prompt_version": prompt_version,
        "prompt_source": prompt_source,
        "llm_params": llm_params,
        "llm_source": llm_source,
        "trades_rows": trades_rows,
        "metrics_comparison_rows": metrics_comparison_rows,
        "mechanism_values": mechanism_values,
        "integrity_status": integrity_status,
        "hashes_ok": hashes_ok,
        "counts_ok": counts_ok,
    }


# ---------------------------------------------------------------------------
# rendering
# ---------------------------------------------------------------------------


def render(data: dict, warn_cny: float, hard_cny: float, cache_hit: float,
           usd_cny: float) -> str:
    summary = data["summary"]
    mode = data["mode"]
    groups = data["groups"]
    tokens = data["tokens"]
    peak_cost = cost_at(tokens["prompt"], tokens["completion"], cache_hit, PEAK)
    offpeak_cost = cost_at(tokens["prompt"], tokens["completion"], cache_hit, OFFPEAK)
    offline = mode == "offline" or str(data["provider"]).lower() == "offline_mock"
    if offline:
        peak_cost = offpeak_cost = 0.0

    if peak_cost >= hard_cny:
        cost_status = "BREACH（超过硬停止阈值）"
    elif peak_cost >= warn_cny:
        cost_status = "WARN（超过告警阈值）"
    else:
        cost_status = "OK（未超阈值）" if not offline else "OFFLINE（无付费调用）"

    progress = None
    if data["expected_decisions"]:
        progress = data["decision_count"] / data["expected_decisions"]
    projected_peak = None
    if offline:
        projected_peak = 0.0
    elif (
        data["status"] != "completed"
        and progress is not None
        and 0 < progress < 1
    ):
        projected_peak = peak_cost / progress

    lines: list[str] = []
    lines.append("# Stage 4/5 正式实验运行报告")
    lines.append("")
    lines.append(f"- 运行 ID：`{data['run_id']}`")
    lines.append(f"- 运行模式：`{mode}` ｜ 状态：`{data['status']}` ｜ Provider：`{data['provider']}`")
    lines.append(f"- 运行目录：`{data['run_dir']}`")
    lines.append(f"- 报告生成时间：{datetime.now().astimezone().isoformat(timespec='seconds')}")
    lines.append(f"- 报告生成器：`scripts/generate_run_report.py` v{SCRIPT_VERSION}")
    lines.append("- 数据来源：仅读取运行目录内的 JSON/CSV/JSONL；不读取凭据文件、环境变量或任何密钥。")
    lines.append("")
    if offline:
        lines.append("> **重要提示：本报告为 OFFLINE 离线/模拟运行结果。offline 结果只能用于系统联调、口径与流程验证，不能作为科研结论，也不得与 Live 结果混用。**")
    else:
        lines.append("> **提示：本报告为 LIVE 运行结果。使用范围与限制见第 8 节。**")
    lines.append("")

    # 1. overview
    lines.append("## 1. 运行概览")
    lines.append("")
    signal_range = (
        f"{data['signals'][0]} 至 {data['signals'][-1]}" if data["signals"] else "—"
    )
    expected_text = (
        f"（期望 {data['expected_decisions']}）"
        if data["expected_decisions"] is not None
        else ""
    )
    overview_rows = [
        ["run_id", f"`{data['run_id']}`"],
        ["模式 / Provider", f"`{mode}` / `{data['provider']}`"],
        ["状态", f"`{data['status']}`"],
        ["评价区间", f"{data['formal_start'] or '—'} 至 {data['effective_end'] or '—'}"],
        ["信号区间", signal_range],
        ["周期数", f"{data['cycle_count']}（信号日 {len(data['signals'])}）"],
        ["决策数", f"{data['decision_count']}{expected_text}"],
        ["实验组", "、".join(groups)],
        ["开始时间", str(data["started_at"] or "—")],
        ["结束时间", str(data["finished_at"] or "—")],
        ["耗时", fmt_duration(data["elapsed_seconds"])],
        ["fallback 次数", fmt_int(data["fallback_count"])],
        ["恢复决策数", fmt_int(data["restored_decisions"])],
        ["恢复次数（可观测）", "1（由 resumed / resumed_at 推断）" if data["resumed"] else "0"],
        ["是否恢复运行", "是" if data["resumed"] else "否"],
    ]
    lines.append(table(["项目", "值"], overview_rows))
    lines.append("")

    # 2. parameters
    lines.append("## 2. 参数快照")
    lines.append("")
    params = data["llm_params"] if isinstance(data["llm_params"], dict) else {}
    binding = params.get("model_version_binding")
    if isinstance(binding, dict):
        observed = binding.get("observed")
        binding_text = (
            f"已回填：`{observed}`"
            if observed
            else "未回填（PENDING_PRE_EXPERIMENT）"
        )
    else:
        binding_text = "未记录"
    observed_models = "、".join(f"`{model}`" for model in data["models"]) or "—"
    matrix = data["run_config"].get("matrix") or {}
    versions = data["run_config"].get("versions") or {}
    version_text = "，".join(
        f"{name} {value}" for name, value in versions.items() if value
    ) or "—"
    param_rows = [
        ["模型名", f"`{params.get('model', '—')}`"],
        ["模型版本绑定", binding_text],
        ["运行内观测模型", observed_models],
        ["temperature", str(params.get("temperature", "—"))],
        ["max_tokens", str(params.get("max_tokens", "—"))],
        ["thinking_mode", str(params.get("thinking_mode", "—"))],
        ["Prompt 版本", f"`{data['prompt_version']}`"],
        ["LLM 参数状态", str(params.get("_status", "—"))],
        ["参数来源", f"`{data['llm_source']}`"],
        ["Prompt 来源", f"`{data['prompt_source']}`"],
        ["config_hash", f"`{data['run_config'].get('config_hash') or '—'}`"],
        ["矩阵 SHA256", f"`{matrix.get('sha256') or '—'}`"],
        ["Git commit", f"`{data['run_config'].get('git_commit') or '—'}`"],
        ["运行环境", version_text],
    ]
    lines.append(table(["项目", "值"], param_rows))
    lines.append("")
    lines.append(
        "说明：模型参数优先取自运行目录自带的 `llm_params`；若运行目录未携带，则读取仓库 `config/llm_params.json` 作为快照。"
        "参数状态不是 `FROZEN` 时，不得把模型版本绑定写成已冻结。"
    )
    if offline:
        lines.append("")
        lines.append("本次为 offline_mock 运行，上述模型参数未实际生效，仅作为正式 Live 运行的配置快照。")
    lines.append("")

    # 3. cost
    lines.append("## 3. 费用与调用")
    lines.append("")
    cost_rows = [
        ["API 调用次数", fmt_int(data["api_calls"])],
        ["API 调用记录（cycles api_called）", fmt_int(data["cycle_api_calls"])],
        ["决策数", fmt_int(data["decision_count"])],
        ["输入 tokens", fmt_int(tokens["prompt"])],
        ["输出 tokens", fmt_int(tokens["completion"])],
        ["总 tokens", fmt_int(tokens["total"])],
        ["token 来源", tokens["source"]],
        ["运行内模型", observed_models],
        ["attempt 分布", "，".join(f"{key}: {value}" for key, value in sorted(data["attempts"].items(), key=lambda item: str(item[0]))) or "—"],
        ["重试调用数（attempt>1 的额外次数）", fmt_int(data["retry_calls"])],
        ["高峰估算费用", fmt_money(peak_cost)],
        ["空闲估算费用", fmt_money(offpeak_cost)],
        ["高峰费用（USD 近似）", f"${peak_cost / usd_cny:,.2f}" if usd_cny else "—"],
        ["缓存命中假设", f"{cache_hit * 100:.0f}%（未命中部分按输入价计）"],
        ["告警阈值", fmt_money(warn_cny)],
        ["硬停止阈值", fmt_money(hard_cny)],
        ["预算判定（高峰口径）", cost_status],
    ]
    lines.append(table(["项目", "值"], cost_rows))
    lines.append("")
    if data["tokens"]["mismatch"]:
        lines.append("- 注意：`summary.json` 与 `cycles/*.json` 的 token 汇总相差超过 5%，请核对失败/重试请求。")
    if data["api_calls"] != data["cycle_api_calls"]:
        lines.append(
            f"- 注意：`summary.api_call_count={data['api_calls']}` 与 cycles 中 `api_called` 记录 "
            f"{data['cycle_api_calls']} 不一致，请核对运行记录。"
        )
    if not offline and data["api_calls"] > 0 and tokens["total"] <= 0:
        lines.append("- 警告：`api_call_count>0` 但本地 token=0，请检查 `summary.json` / `cycles/*.json` 的元数据。")
    if not offline and data["status"] == "completed" and data["api_calls"] < data["decision_count"]:
        lines.append(f"- 警告：完成运行的 API 调用数 {data['api_calls']} 小于决策数 {data['decision_count']}，结果可能不完整。")
    if not offline and data["api_calls"] > data["decision_count"]:
        lines.append(f"- 说明：API 调用数 {data['api_calls']} 大于决策数 {data['decision_count']}，存在重试或中断在途重放；费用已按实际调用计入。")
    if offline:
        lines.append("- offline/mock 运行 `api_called=false`，本地费用为 ¥0；以上金额仅为计费口径演示。")
    else:
        lines.append("- 本地 token 只统计成功落盘的决策，是费用下界；限流、超时、截断等失败请求可能已产生 token，最终以官方账单为准。")
    lines.append(
        f"- 预算对比：高峰口径 {fmt_money(peak_cost)}，空闲口径 {fmt_money(offpeak_cost)}；"
        f"告警阈值 {fmt_money(warn_cny)}，硬停止阈值 {fmt_money(hard_cny)}。"
    )
    lines.append(
        "- 价格口径（人民币/百万 tokens）：高峰输入未命中 ¥2.00、输出 ¥8.00；"
        "空闲输入未命中 ¥1.00、输出 ¥4.00；缓存命中输入按 ¥0.04 / ¥0.02 计。"
    )
    if projected_peak is not None and data["status"] != "completed":
        lines.append(f"- 运行未完成，按当前均速外推高峰费用约 {fmt_money(projected_peak)}。")
    lines.append("")

    # 4. exceptions and recovery
    lines.append("## 4. 异常与恢复")
    lines.append("")
    interruption_floor = 0
    if data["resumed"]:
        interruption_floor += 1
    if data["status"] in ("interrupted", "failed"):
        interruption_floor += 1
    error_text = data["state"].get("error")
    exception_rows = [
        ["运行状态", f"`{data['status']}`"],
        ["state.error", f"`{error_text}`" if error_text else "null"],
        ["中断次数（可观测下限）", f"{interruption_floor} 次"],
        ["恢复事件", "1 次（由 resumed / resumed_at 推断）" if data["resumed"] else "0 次"],
        ["最后一次恢复时间", str(data["resumed_at"] or "—")],
        ["恢复决策数", fmt_int(data["restored_decisions"])],
        ["重试调用数", fmt_int(data["retry_calls"])],
        ["fallback 事件", fmt_int(data["fallback_count"])],
        ["summary.fallback_events", fmt_int(data["summary_fallback"]) if data["summary_fallback"] is not None else "未记录"],
        ["异常 finish_reason", fmt_int(data["finish_anomalies"])],
        ["非 ok decision_status", fmt_int(data["decision_anomalies"])],
        ["失败请求记录", "运行目录不保存失败请求明细（仅保存成功决策）"],
        ["finish_reason 分布", "，".join(f"{key}: {value}" for key, value in sorted(data["finish_reasons"].items())) or "—"],
        ["decision_status 分布", "，".join(f"{key}: {value}" for key, value in sorted(data["decision_statuses"].items())) or "—"],
        ["summary.warnings", fmt_int(len(summary.get("warnings") or []))],
    ]
    lines.append(table(["项目", "值"], exception_rows))
    lines.append("")
    if (
        data["summary_fallback"] is not None
        and data["summary_fallback"] != len(data["fallback_records"])
    ):
        lines.append(
            f"- 注意：`summary.fallback_events={data['summary_fallback']}` 与 cycles 中 "
            f"`fallback_used=true` 记录 {len(data['fallback_records'])} 条不一致。"
        )
        lines.append("")
    if data["fallback_records"]:
        lines.append("### fallback / 降级记录")
        lines.append("")
        fallback_rows = [
            [
                item.get("cycle_index"),
                item.get("signal_date"),
                item.get("group"),
                item.get("action") or "—",
                item.get("reason") or "—",
            ]
            for item in data["fallback_records"][:50]
        ]
        lines.append(table(["cycle", "signal_date", "组", "动作", "原因"], fallback_rows))
        if len(data["fallback_records"]) > 50:
            lines.append("")
            lines.append(f"（仅展示前 50 条，共 {len(data['fallback_records'])} 条。）")
        lines.append("")
    warnings = summary.get("warnings")
    if isinstance(warnings, list) and warnings:
        lines.append("### summary.warnings")
        lines.append("")
        for item in warnings[:20]:
            lines.append(f"- `{json.dumps(item, ensure_ascii=False)}`")
        if len(warnings) > 20:
            lines.append(f"- …（共 {len(warnings)} 条，仅展示前 20 条）")
        lines.append("")
    lines.append(
        "说明：运行目录只持久化成功落盘的决策；失败请求本身可能没有独立的错误记录。"
        "若运行期间发生多次中断，本目录仅保留最后一次 `resumed_at`，精确中断次数需结合运维日志。"
    )
    lines.append("")

    # 5. integrity
    lines.append("## 5. 完整性核验")
    lines.append("")
    lines.append("### 5.1 四项机制")
    lines.append("")
    mechanism_rows = []
    for label, key in MECHANISMS:
        value = data["mechanism_values"].get(key)
        mechanism_rows.append([label, f"`{key}`", fmt_bool(value), status_of(value)])
    lines.append(table(["机制", "summary 字段", "值", "结果"], mechanism_rows))
    lines.append("")
    warmup_hash = summary.get("warmup_history_sha256")
    lines.append(f"- `warmup_history_sha256`：`{warmup_hash or '—'}`")
    lines.append("")

    lines.append("### 5.2 数量与唯一性")
    lines.append("")
    expected_text = (
        fmt_int(data["expected_decisions"])
        if data["expected_decisions"] is not None
        else "—"
    )
    count_rows = [
        ["信号日数", fmt_int(len(data["signals"]))],
        ["周期数（唯一 cycle_index）", fmt_int(data["cycle_count"])],
        ["决策数（cycles 文件）", fmt_int(data["decision_count"])],
        ["决策数（summary.decisions）", fmt_int(summary.get("decisions"))],
        ["期望决策数（信号日 × 组数）", expected_text],
        ["唯一 (cycle, group) 对数", fmt_int(data["unique_pair_count"])],
        ["重复 (cycle, group)", fmt_int(len(data["duplicates"]))],
        ["缺失 (cycle, group)", fmt_int(len(data["missing_pairs"]))],
        ["cycles 文件数", fmt_int(data["cycle_file_count"])],
        ["无效 cycles 文件数", fmt_int(len(data["invalid_cycle_files"]))],
        ["state.completed 条数", fmt_int(data["state_completed_count"])],
        ["run_log.jsonl 条数", fmt_int(data["run_log_count"])],
        ["run_log 无效行数", fmt_int(data["run_log_bad_lines"])],
        ["run_log 重复 (cycle, group)", fmt_int(len(data["run_log_duplicates"]))],
        ["rebalance_risk.csv 行数", fmt_int((data["risk"] or {}).get("rows"))],
        ["metrics_comparison.csv 行数", fmt_int(data["metrics_comparison_rows"])],
    ]
    for group in groups:
        count_rows.append([f"trades_{group}.csv 行数", fmt_int(data["trades_rows"].get(group))])
    lines.append(table(["项目", "值"], count_rows))
    lines.append("")
    if data["duplicates"]:
        lines.append("重复记录：")
        for item in data["duplicates"][:20]:
            lines.append(f"- cycle {item['cycle_index']} / {item['group']}：{item['count']} 次")
        lines.append("")
    if data["missing_pairs"]:
        lines.append("缺失记录（前 20 条）：")
        for cycle, group in data["missing_pairs"][:20]:
            lines.append(f"- cycle {cycle} / {group}")
        lines.append("")

    lines.append("### 5.3 输出文件 SHA256 一致性")
    lines.append("")
    inventory = data["inventory"]
    hash_rows = [
        ["哈希清单来源", f"`{inventory['source']}`"],
        ["清单文件数", fmt_int(inventory["total"])],
        ["校验通过", fmt_int(inventory["verified"])],
        ["缺失文件", fmt_int(len(inventory["missing"]))],
        ["哈希不一致", fmt_int(len(inventory["mismatched"]))],
        ["非法路径", fmt_int(len(inventory["invalid"]))],
        ["结果", status_of(data["hashes_ok"]) if inventory["available"] else "N/A（无清单）"],
    ]
    lines.append(table(["项目", "值"], hash_rows))
    lines.append("")
    lines.append("说明：按运行器设计，`summary.json` 与 `state.json` 不进入 `outputs_sha256` 清单；"
                 "其余产物（含 `run_config.json`、`run_log.jsonl`、`cycles/` 与结果 CSV/JSON）均逐文件校验。")
    lines.append("")
    for label, items in (
        ("缺失", inventory["missing"]),
        ("哈希不一致", inventory["mismatched"]),
        ("非法路径", inventory["invalid"]),
    ):
        if items:
            lines.append(f"{label}（前 20 条）：")
            for item in items[:20]:
                lines.append(f"- `{item}`")
            lines.append("")

    lines.append("### 5.4 逐条机制检查")
    lines.append("")
    per_record_rows = [
        ["cycles 中 no_lookahead != true", fmt_int(data["no_lookahead_bad"])],
        ["run_log 中 no_lookahead != true", fmt_int(data["run_log_no_lookahead_bad"])],
        ["run_log 中 fallback_used=true", fmt_int(data["run_log_fallback"])],
        ["cycles 与 run_log 条数一致", "是" if data["cycle_file_count"] == data["run_log_count"] else "否"],
        ["cycles 与 state.completed 条数一致", "是" if data["cycle_file_count"] == data["state_completed_count"] else "否"],
    ]
    lines.append(table(["检查项", "值"], per_record_rows))
    lines.append("")
    lines.append(f"**完整性总判定：`{data['integrity_status']}`**")
    lines.append("")
    if data["daily"]:
        daily = data["daily"]
        lines.append(
            f"- `daily_portfolio.csv`：{fmt_int(daily['rows'])} 行，"
            f"{daily['first_date'] or '—'} 至 {daily['last_date'] or '—'}，"
            + "，".join(f"{group} 组 {fmt_int(count)} 行" for group, count in daily["by_group"].items())
        )
    lines.append("")

    # 6. performance
    lines.append("## 6. A–D 四组绩效")
    lines.append("")
    performance_rows = []
    for group in groups:
        metric = data["metrics"].get(group) or {}
        strategy = metric.get("strategy") or f"stage4_group_{group}"
        performance_rows.append([
            group,
            f"`{strategy}`",
            fmt_pct(metric.get("total_return")),
            fmt_pct(metric.get("annual_return")),
            fmt_pct(metric.get("annual_vol")),
            fmt_num(metric.get("sharpe"), 3),
            fmt_pct(metric.get("max_drawdown")),
            fmt_pct(metric.get("annual_turnover")),
            f"{fmt_money(metric.get('total_cost'))} / {fmt_num(metric.get('cost_bps_of_initial'), 2)} bps",
        ])
    lines.append(table(
        ["组", "策略", "总收益", "年化", "年化波动", "Sharpe", "最大回撤", "年化换手", "成本（金额 / 初始 bps）"],
        performance_rows,
    ))
    lines.append("")
    lines.append("口径：绩效指标来自 `summary.metrics`（或 `metrics_<组>.json` / `metrics_comparison.csv`）；"
                 "收益与波动为评价区间 `evaluation_return` 口径，成本为区间累计交易成本。")
    if offline:
        lines.append("")
        lines.append("> 上表为 **Offline 离线联调结果**，仅用于验证链路与口径，不能作为科研结论。")
    lines.append("")

    # 7. risk
    lines.append("## 7. 风险侧摘要（供 4 号）")
    lines.append("")
    risk = data["risk"]
    if not risk:
        lines.append("未找到 `rebalance_risk.csv`，无法生成风险侧摘要。")
        lines.append("")
    else:
        risk_rows = []
        for group in groups:
            item = risk["portfolio"].get(group) or {}
            if not item.get("has_portfolio_risk"):
                risk_rows.append([group, "无（按组设计隔离）", "—", "—", "—", "—", "—", "—"])
                continue
            triggers = item.get("triggers") or {}
            risk_rows.append([
                group,
                "组合级风险反馈",
                fmt_pct(item.get("vol_mean")),
                fmt_pct(item.get("dd_min")),
                fmt_pct(item.get("cvar_mean")),
                fmt_int(triggers.get("drawdown")),
                fmt_int(triggers.get("volatility")),
                fmt_int(triggers.get("correlation")),
            ])
        lines.append("### 7.1 组合级风险")
        lines.append("")
        lines.append(table(
            ["组", "风险反馈", "平均 d20 波动", "最深当前回撤", "平均 CVaR95", "回撤触发", "波动触发", "相关性触发"],
            risk_rows,
        ))
        lines.append("")
        lines.append("说明：A/B 组按反馈隔离设计不写风险字段；C 组提供组合级风险反馈；D 组提供组合风险 + 风险贡献/预算偏差/归因。"
                     "表中“当前回撤”来自 `current_drawdown` 字段；`max_drawdown` 字段是含预热期的历史最大回撤，"
                     "与第 6 节绩效区间的最大回撤口径不同，故未在此混用。")
        lines.append("")

        d_block = risk.get("d")
        if d_block:
            lines.append("### 7.2 D 组风险贡献与预算偏差")
            lines.append("")
            asset_rows = []
            for item in d_block["assets"]:
                asset_rows.append([
                    f"`{item['asset']}`",
                    fmt_pct(item.get("rc_mean")),
                    fmt_pct(item.get("rc_max")),
                    fmt_pct(item.get("rc_last")),
                    fmt_pct(item.get("dev_mean_signed")),
                    fmt_pct(item.get("dev_mean_abs")),
                    fmt_pct(item.get("dev_max_abs")),
                    fmt_pct(item.get("dev_last")),
                ])
            lines.append(table(
                ["资产", "平均风险贡献", "最大风险贡献", "最新风险贡献",
                 "平均预算偏差（有符号）", "平均绝对偏差", "最大绝对偏差", "最新偏差"],
                asset_rows,
            ))
            lines.append("")
            lines.append("### 7.3 D 组集中度")
            lines.append("")
            concentration_rows = [
                ["平均有效资产数 Neff", fmt_num(d_block.get("neff_mean"), 3)],
                ["最小有效资产数 Neff", fmt_num(d_block.get("neff_min"), 3)],
                ["最新有效资产数 Neff", fmt_num(d_block.get("neff_last"), 3)],
                ["最大单资产风险贡献", fmt_pct(d_block.get("max_single_rc"))],
                ["风险贡献合计均值", fmt_num(d_block.get("rc_sum_mean"), 4)],
                ["风险贡献合计最大偏离 1", fmt_num(d_block.get("rc_sum_max_dev"), 4)],
            ]
            lines.append(table(["集中度指标", "值"], concentration_rows))
            lines.append("")
            lines.append("数据来源：`rebalance_risk.csv` 的 `risk_contribution_*`、`budget_deviation_*`、`concentration_state_*` 字段。")
            lines.append("")
    if offline:
        lines.append("> 以上风险侧指标同样来自 Offline 离线联调运行，供接口与计算口径验收，不作为正式研究结论。")
        lines.append("")

    # 8. conclusion and limitations
    lines.append("## 8. 结论与限制")
    lines.append("")
    conclusion: list[str] = []
    if offline:
        conclusion.append(
            "本报告对应 offline/mock 运行（`api_called=false`、`provider=offline_mock`）。"
            "**offline 结果不能作为科研结论**，只能用于系统联调、字段口径、绩效/风险分析与交付流程验证。"
        )
        conclusion.append(
            "正式研究结论必须使用 `mode=live`、`api_called=true`、`provider=deepseek` 且通过完整性核验的运行结果。"
        )
    else:
        conclusion.append(
            "本报告对应 live 运行，可用于 3 号/4 号的正式实验分析；任何引用都必须同时标注运行 ID、模型版本、Prompt 版本与数据指纹。"
        )
        conclusion.append(
            "live 结果的使用范围限于本次冻结参数、本数据矩阵与本次模型版本；不得外推到其他模型版本、其他数据区间或其他资产池。"
        )
    conclusion.append(
        f"完整性核验总判定为 `{data['integrity_status']}`；"
        + ("四项机制、数量唯一性与输出哈希均通过。" if data["integrity_status"] == "PASS"
           else "存在未通过或不可核验项，引用结果前必须先处理第 5 节列出的问题。")
    )
    lines.append(bullet_list(conclusion))
    lines.append("")
    lines.append("### 限制")
    lines.append("")
    limitations = [
        "结果基于单条历史路径，不能据此推断统计显著性；A–D 之间的差异应结合研究设计与置信区间解读。",
        "交易成本按冻结的单边 0.0003 计，未单独建模滑点、冲击成本、涨跌停/停牌等执行约束。",
        "本地 token 仅统计成功落盘决策，是费用下界；最终费用以 DeepSeek 官方账单为准。",
        "运行目录不保存每次请求的 response id；无法逐请求对账，只能做汇总对账。",
        "耗时取自 `summary.elapsed_seconds`；若发生过恢复，通常只反映最后一段运行，不是跨中断的总墙钟时间。",
        "精确中断次数需结合运维日志；运行目录仅保留最后一次恢复时间与恢复决策数。",
        "若 `config/llm_params.json` 的模型版本绑定仍为 `PENDING_PRE_EXPERIMENT`，不得声称模型版本已冻结。",
    ]
    lines.append(bullet_list(limitations))
    lines.append("")

    lines.append("---")
    lines.append("")
    lines.append("复现命令：")
    lines.append("")
    lines.append("```bash")
    lines.append(
        f"python scripts/generate_run_report.py {data['run_dir']} --out <报告输出目录>"
    )
    lines.append("```")
    lines.append("")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_dir", help="Stage 4/5 run 目录（含 summary.json/state.json/cycles/）")
    parser.add_argument("--out", default=".", help="报告输出目录（默认当前目录）")
    parser.add_argument("--repo", default=None, help="仓库根目录（默认自动推断）")
    parser.add_argument("--warn-cny", type=float, default=DEFAULT_WARN_CNY,
                        help=f"费用告警阈值（默认 ¥{DEFAULT_WARN_CNY:.0f}）")
    parser.add_argument("--hard-cny", type=float, default=DEFAULT_HARD_CNY,
                        help=f"费用硬停止阈值（默认 ¥{DEFAULT_HARD_CNY:.0f}）")
    parser.add_argument("--cache-hit-ratio", type=float, default=0.0,
                        help="输入缓存命中比例 0–1（默认 0，全部按未命中保守估算）")
    parser.add_argument("--usd-cny", type=float, default=DEFAULT_USD_CNY,
                        help=f"USD/CNY 换算汇率（默认 {DEFAULT_USD_CNY}）")
    args = parser.parse_args(argv)

    run_dir = Path(args.run_dir).resolve()
    if not run_dir.is_dir():
        print(f"run dir not found: {run_dir}", file=sys.stderr)
        return 2
    if not (run_dir / "state.json").exists() and not (run_dir / "summary.json").exists():
        print(f"not a run directory (missing state.json/summary.json): {run_dir}", file=sys.stderr)
        return 2
    if not 0.0 <= args.cache_hit_ratio <= 1.0:
        parser.error("--cache-hit-ratio must be within [0, 1]")
    if args.warn_cny < 0 or args.hard_cny < 0 or args.hard_cny < args.warn_cny:
        parser.error("thresholds must satisfy 0 <= warn <= hard")

    repo = Path(args.repo).resolve() if args.repo else guess_repo(run_dir)
    data = collect(run_dir, repo)
    text = render(data, args.warn_cny, args.hard_cny,
                  args.cache_hit_ratio, args.usd_cny)

    out_dir = Path(args.out).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    filename = f"run_report_{data['run_id']}.md"
    output = out_dir / filename
    output.write_text(text, encoding="utf-8")

    print(f"report written: {output}")
    print(f"run_id={data['run_id']} mode={data['mode']} status={data['status']} "
          f"integrity={data['integrity_status']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
