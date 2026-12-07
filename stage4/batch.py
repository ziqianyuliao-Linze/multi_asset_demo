"""Stage-four formal batch backtest orchestration.

The decision/ledger loop itself lives in :mod:`stage3.multiperiod` and is reused
unchanged.  This module adds the operational layer required for a formal run:

* one independent output directory per run;
* explicit offline/live labels and real provider metadata;
* per-group checkpoints written as soon as a decision is complete;
* resume that rebuilds ledger plans from checkpoints and never re-calls the
  decision provider for completed ``(cycle, group)`` pairs;
* daily and per-group result files aligned with member 3 and member 4 formats.
"""

from __future__ import annotations

import json
import math
import os
import platform
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path

from backtest_engine.from_interface import load_returns
from backtest_engine.ledger import run_backtest
from interfaces.data_schema import ASSET_CODES
from llm_decision.prompt import PROMPT_VERSION
from performance.contract import DATA_SOURCE_DAILY, DATA_SOURCE_LEDGER
from performance.objective_label import label_table
from risk_metrics.risk_feedback import covariance_at

from stage3.integration import GROUPS, OFFLINE_MODE
from stage3.multiperiod import run_multiperiod

from .research_risk import compute_research_risk

from .config import (
    ablation_config,
    ablation_hash,
    build_run_id,
    config_hash,
    resolve_signal_dates,
    validate_config,
)

from .reporting import (
    atomic_write_json,
    sha256_file,
    write_daily_portfolio,
    write_group_outputs,
    write_holdings,
    write_market_state_labels,
    write_metrics_comparison,
    write_rebalance_risk,
    write_run_log,
)


STATE_VERSION = "stage4-state-v1"

# Environment variables owned by this process.  ``os.environ`` is process-wide,
# so plain ``setdefault`` would make a second live run in the same process keep
# writing its budget ledger and API audit into the first run's directory.
_OWNED_ENV: set[str] = set()


def _bind_run_env(name: str, value: str) -> None:
    """Point a run-scoped environment variable at this run.

    Variables supplied externally before the first run in the process still win;
    values bound by a previous run in this process are replaced so consecutive
    runs never share a ledger or audit file.
    """

    if name in _OWNED_ENV or name not in os.environ:
        os.environ[name] = str(value)
        _OWNED_ENV.add(name)


def _run_groups(config) -> tuple:
    """Return the arms this run executes, in canonical A-D order."""

    ablation = ablation_config(config)
    if ablation is None:
        return GROUPS
    return tuple(group for group in GROUPS if group in ablation["arms"])


def _ablation_args(config):
    """Translate the ablation block into ``run_multiperiod`` arguments."""

    ablation = ablation_config(config)
    if ablation is None:
        return GROUPS, None, None, False
    groups = tuple(group for group in GROUPS if group in ablation["arms"])
    layers = {
        group: tuple(values)
        for group, values in (ablation.get("state_layers") or {}).items()
    }
    profile = ablation.get("feedback_profile")
    profiles = {group: profile for group in groups} if profile else None
    return groups, (layers or None), profiles, bool(ablation.get("fallback_on_error", True))


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[1]


def _versions() -> dict:
    info = {"python": platform.python_version()}
    for name in ("numpy", "pandas", "scipy"):
        try:
            module = __import__(name)
            info[name] = getattr(module, "__version__", None)
        except Exception:
            info[name] = None
    return info


def _git_commit(root: Path) -> str | None:
    try:
        done = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=root,
            capture_output=True,
            text=True,
            timeout=10,
        )
        return done.stdout.strip() or None
    except Exception:
        return None


def _display_path(path: Path, root: Path) -> str:
    try:
        return Path(path).resolve().relative_to(root).as_posix()
    except ValueError:
        return str(Path(path).resolve())


def _provider_label(mode, decision_provider) -> str:
    if decision_provider is not None:
        return getattr(decision_provider, "__name__", "custom_provider")
    return "offline_mock" if mode == OFFLINE_MODE else "deepseek"


def _resolved_snapshot(resolved) -> dict:
    keys = (
        "signals", "signal_count", "requested_start_date", "requested_end_date",
        "requested_first_signal_date", "requested_last_signal_date",
        "expected_signal_count",
        "effective_start_date", "effective_end_date", "first_signal_date",
        "last_signal_date", "first_trade_date", "last_trade_date",
        "data_start_date", "data_end_date", "trading_days",
        "min_signal_history_observations",
    )
    return {key: resolved[key] for key in keys}


def _checkpoint_name(cycle_index, signal_date, group) -> str:
    return f"cycle_{cycle_index:03d}_{signal_date}_{group}.json"


def _load_state(run_dir: Path) -> dict:
    path = run_dir / "state.json"
    if not path.exists():
        raise FileNotFoundError(f"resume state not found: {path}")
    with path.open(encoding="utf-8") as stream:
        state = json.load(stream)
    if state.get("schema_version") != STATE_VERSION:
        raise ValueError(
            f"unsupported state version {state.get('schema_version')!r}; "
            f"expected {STATE_VERSION!r}"
        )
    return state


def _load_restored(run_dir: Path, state: dict) -> list:
    restored = []
    for key, run_id in sorted(state.get("completed", {}).items()):
        try:
            cycle_text, group = key.split(":")
            cycle_index = int(cycle_text)
        except (ValueError, AttributeError) as error:
            raise ValueError(f"invalid completed checkpoint key: {key!r}") from error
        signals = state.get("signals") or []
        if cycle_index < 1 or cycle_index > len(signals):
            raise ValueError(f"checkpoint cycle {cycle_index} is outside the signal list")
        path = run_dir / "cycles" / _checkpoint_name(
            cycle_index, signals[cycle_index - 1], group
        )
        if not path.exists():
            raise FileNotFoundError(f"checkpoint listed in state is missing: {path}")
        with path.open(encoding="utf-8") as stream:
            record = json.load(stream)
        if record.get("run_id") != run_id:
            raise ValueError(
                f"checkpoint run_id mismatch for {key}: {record.get('run_id')!r} != {run_id!r}"
            )
        if record.get("cycle_index") != cycle_index or record.get("group") != group:
            raise ValueError(
                f"checkpoint identity mismatch for {key}: "
                f"cycle_index={record.get('cycle_index')!r}, group={record.get('group')!r}"
            )
        if record.get("signal_date") != signals[cycle_index - 1]:
            raise ValueError(
                f"checkpoint signal_date mismatch for {key}: "
                f"{record.get('signal_date')!r} != {signals[cycle_index - 1]!r}"
            )
        if record.get("mode") != state.get("mode"):
            raise ValueError(
                f"checkpoint mode mismatch for {key}: "
                f"{record.get('mode')!r} != {state.get('mode')!r}"
            )
        restored.append(record)
    restored.sort(key=lambda item: (item["cycle_index"], GROUPS.index(item["group"])))
    return restored


def _verify_resume_state(state, config, matrix_sha256, resolved) -> None:
    expected_hash = config_hash(config)
    checks = {
        "config_hash": (state.get("config_hash"), expected_hash),
        "ablation_hash": (state.get("ablation_hash"), ablation_hash(config)),
        "matrix_sha256": (state.get("matrix_sha256"), matrix_sha256),
        "mode": (state.get("mode"), config["mode"]),
        "signals": (state.get("signals"), resolved["signals"]),
        "initial_conditions": (
            state.get("initial_conditions"), config["initial_conditions"]
        ),
        "resolved.first_trade_date": (
            (state.get("resolved") or {}).get("first_trade_date"),
            resolved["first_trade_date"],
        ),
        "resolved.effective_end_date": (
            (state.get("resolved") or {}).get("effective_end_date"),
            resolved["effective_end_date"],
        ),
    }
    for label, (actual, expected) in checks.items():
        if actual != expected:
            raise ValueError(
                f"cannot resume: {label} changed (stored={actual!r}, requested={expected!r})"
            )


def _plans_from_records(records):
    plan = {}
    signals = []
    for record in sorted(records, key=lambda item: item["cycle_index"]):
        signals.append(record["signal_date"])
        if record["ledger_period_status"] != "applied":
            continue
        budget = record.get("smoothed_risk_budget")
        if budget is None:
            raise ValueError(f"applied record {record['run_id']} has no effective budget")
        plan[record["trade_date"]] = {
            "weights": dict(record["target_weights"]),
            "budget": dict(budget),
            "signal_date": record["signal_date"],
        }
    return plan, signals


def _close(actual, expected, label) -> None:
    if not math.isclose(
        float(actual), float(expected), rel_tol=1e-9, abs_tol=1e-9
    ):
        raise RuntimeError(f"resume/output consistency check failed: {label} {actual} != {expected}")


def _same(actual, expected, label) -> None:
    if actual != expected:
        raise RuntimeError(
            f"resume/output consistency check failed: {label} {actual!r} != {expected!r}"
        )


def _rebuild_ledgers(group_records, config, matrix, resolved, groups=GROUPS) -> dict:
    dates, returns = load_returns(matrix)
    end_index = dates.index(resolved["effective_end_date"])
    dates_slice = dates[: end_index + 1]
    returns_slice = {code: values[: end_index + 1] for code, values in returns.items()}
    date_index = {day: i for i, day in enumerate(dates_slice)}
    initial = config["initial_conditions"]
    ledgers = {}
    for group in groups:
        plan, signals = _plans_from_records(group_records[group])
        ledger = run_backtest(
            returns_slice,
            plan,
            dates_slice,
            group=group,
            initial=initial["initial_nav"],
            bounds=config["backtest"]["weight_bounds"],
            warm_start=dict(initial["initial_weights"]),
            initial_budget=dict(initial["initial_risk_budget"]),
            signals=signals,
        )
        rows_by_date = {row["date"]: row for row in ledger.rows}
        for record in group_records[group]:
            row = rows_by_date.get(record["trade_date"])
            if row is None:
                raise RuntimeError(
                    f"rebuilt ledger misses {record['trade_date']} for group {group}"
                )
            _close(row["ending_nav"], record["state_after"]["nav"],
                   f"{group} {record['trade_date']} ending_nav")
            _same(row["fallback_status"], record["ledger_period_status"],
                  f"{group} {record['trade_date']} ledger status")
            # actual_weights is the pre-return weight, i.e. the previous close.
            # The post-trade holdings are therefore the next row's actual weights.
            trade_index = date_index[record["trade_date"]]
            next_row = (
                ledger.rows[trade_index + 1]
                if trade_index + 1 < len(ledger.rows)
                else None
            )
            for code in ASSET_CODES:
                if next_row is not None:
                    _close(
                        next_row["actual_weights"][code],
                        record["state_after"]["holdings"][code],
                        f"{group} {record['trade_date']} weight_{code}",
                    )
                _close(
                    row["effective_budget"][code],
                    record["state_after"]["effective_budget"][code],
                    f"{group} {record['trade_date']} budget_{code}",
                )
        ledgers[group] = ledger
    return ledgers


def _output_inventory(run_dir: Path) -> dict:
    inventory = {}
    skip = {"summary.json", "state.json"}
    for path in sorted(run_dir.rglob("*")):
        if not path.is_file() or path.name in skip:
            continue
        inventory[path.relative_to(run_dir).as_posix()] = sha256_file(path)
    return inventory


def _prepare_research(records, matrix) -> dict:
    """Independent ex-post research risk for all four groups.

    It never enters model_input / feedback / decision state; feedback isolation
    is untouched.
    """

    all_dates, all_returns = load_returns(matrix)
    market_records = list(zip(
        all_dates,
        [[all_returns[code][index] for code in ASSET_CODES]
         for index in range(len(all_dates))],
    ))
    covariance_cache = {}
    research = {}
    for record in records:
        signal_date = record["signal_date"]
        cov = covariance_cache.get(signal_date)
        if cov is None:
            cov, _ = covariance_at(market_records, signal_date)
            covariance_cache[signal_date] = cov
        w_before = record["state_before"]["closing_weights"]
        if record.get("ledger_period_status") == "applied":
            w_after = record["target_weights"]
        else:
            w_after = record["state_after"]["holdings"]
        budget = record["state_after"]["effective_budget"]
        research[(record["group"], signal_date)] = compute_research_risk(
            cov, w_before, w_after, budget
        )
    return research


def _meta_from_config(config, provider_label, matrix_sha256, summary) -> dict:
    initial = config["initial_conditions"]
    return {
        "mode": config["mode"],
        "api_called": config["mode"] != OFFLINE_MODE,
        "provider": provider_label,
        "initial_nav": initial["initial_nav"],
        "initial_conditions": initial,
        "risk_window_days": config["execution"]["risk_window_days"],
        "matrix_sha256": matrix_sha256,
        "api_metadata": {
            "api_call_count": summary.get("api_call_count", 0),
            "token_totals": summary.get("token_totals", {}),
            "models": summary.get("models", []),
        },
    }


def _write_results(ledgers, records, research, label_rows, labels, run_dir,
                   config, meta, formal_start, effective_end, groups=GROUPS) -> dict:
    metrics = {}
    if config["output"]["save_per_group"]:
        for group in groups:
            metrics[group] = write_group_outputs(
                ledgers[group], group,
                [record for record in records if record["group"] == group],
                run_dir, formal_start, effective_end, meta,
            )
        write_metrics_comparison(list(metrics.values()), run_dir)
    if config["output"]["save_daily"]:
        write_daily_portfolio(
            ledgers, records, run_dir, formal_start, effective_end,
            labels=labels, mode=config["mode"], data_source=DATA_SOURCE_DAILY,
        )
        write_rebalance_risk(
            records, run_dir, research=research, labels=labels,
            mode=config["mode"], data_source=DATA_SOURCE_LEDGER,
        )
        write_market_state_labels(label_rows, run_dir)
    write_holdings(ledgers, run_dir)
    return metrics


def run_batch(
    config,
    matrix_path=None,
    resume_dir=None,
    run_id=None,
    decision_provider=None,
    base_dir=None,
):
    """Execute (or resume) one formal batch backtest and write all artifacts."""

    config = validate_config(config)
    root = Path(base_dir).resolve() if base_dir else _repo_root()
    matrix = (
        Path(matrix_path).resolve()
        if matrix_path is not None
        else (root / "data" / "unified_returns.xlsx").resolve()
    )
    if not matrix.exists():
        raise FileNotFoundError(f"frozen return matrix not found: {matrix}")
    matrix_sha256 = sha256_file(matrix)
    resolved = resolve_signal_dates(config, matrix)
    run_hash = config_hash(config)
    ablation_digest = ablation_hash(config)
    run_groups, state_layers, feedback_profiles, fallback_on_error = _ablation_args(config)
    provider_label = _provider_label(config["mode"], decision_provider)

    started_at = _utc_now()
    created_at = started_at
    began = time.perf_counter()
    resumed = resume_dir is not None

    if resumed:
        run_dir = Path(resume_dir).resolve()
        state = _load_state(run_dir)
        _verify_resume_state(state, config, matrix_sha256, resolved)
        if state.get("status") == "completed":
            raise ValueError(
                f"run {state.get('run_id')!r} is already completed; "
                "starting a new run instead of resuming"
            )
        restored = _load_restored(run_dir, state)
        previous_config = run_dir / "run_config.json"
        if previous_config.exists():
            try:
                with previous_config.open(encoding="utf-8") as stream:
                    created_at = json.load(stream).get("created_at", created_at)
            except (OSError, ValueError):
                pass
        state["status"] = "running"
        state["updated_at"] = _utc_now()
        state["error"] = None
        atomic_write_json(run_dir / "state.json", state)
        cycles_dir = run_dir / "cycles"
        cycles_dir.mkdir(parents=True, exist_ok=True)
        write_run_log(restored, run_dir / "run_log.jsonl")
    else:
        output_root = Path(config["output"]["root"])
        if not output_root.is_absolute():
            output_root = (root / output_root).resolve()
        effective_run_id = run_id or build_run_id(config, resolved, matrix_sha256)
        run_dir = output_root / effective_run_id
        if run_dir.exists() and any(run_dir.iterdir()):
            raise FileExistsError(
                f"output directory already exists and is not empty: {run_dir}; "
                "use --resume to continue it or --run-id to choose another name"
            )
        cycles_dir = run_dir / "cycles"
        cycles_dir.mkdir(parents=True, exist_ok=True)
        restored = []
        state = {
            "schema_version": STATE_VERSION,
            "run_id": effective_run_id,
            "status": "running",
            "created_at": started_at,
            "updated_at": started_at,
            "mode": config["mode"],
            "provider": provider_label,
            "matrix_path": _display_path(matrix, root),
            "matrix_sha256": matrix_sha256,
            "config_hash": run_hash,
            "signals": resolved["signals"],
            "resolved": _resolved_snapshot(resolved),
            "initial_conditions": config["initial_conditions"],
            "completed": {},
            "last_record": None,
            "error": None,
        }
        if ablation_digest is not None:
            state["ablation_hash"] = ablation_digest
        atomic_write_json(run_dir / "state.json", state)
        write_run_log([], run_dir / "run_log.jsonl")

    if config["mode"] != OFFLINE_MODE:
        # Every live run owns its budget ledger and API audit log.  Variables
        # supplied externally before the first run still win, but values bound
        # by a previous run in the same process are replaced so consecutive
        # runs never share one ledger or audit file.
        _bind_run_env("STAGE5_BUDGET_LEDGER", run_dir / "budget_ledger.json")
        _bind_run_env("STAGE5_API_AUDIT", run_dir / "api_audit.jsonl")

    # Write the frozen run config before any decision, so an interrupted run is
    # still self-describing and auditable.
    run_config = {
        "schema_version": "stage4-run-config-v1",
        "run_id": state["run_id"],
        "created_at": created_at,
        "resumed_at": started_at if resumed else None,
        "mode": config["mode"],
        "api_called": config["mode"] != OFFLINE_MODE,
        "provider": provider_label,
        "config": config,
        "config_hash": run_hash,
        "prompt_version": PROMPT_VERSION,
        "matrix": {
            "path": _display_path(matrix, root),
            "sha256": matrix_sha256,
            "rows": None,
        },
        "resolved": _resolved_snapshot(resolved),
        "versions": _versions(),
        "git_commit": _git_commit(root),
    }
    if ablation_digest is not None:
        run_config["ablation_hash"] = ablation_digest
    atomic_write_json(run_dir / "run_config.json", run_config)

    state_path = run_dir / "state.json"

    def on_record(record) -> None:
        name = _checkpoint_name(record["cycle_index"], record["signal_date"], record["group"])
        atomic_write_json(cycles_dir / name, record)
        state["completed"][f"{record['cycle_index']}:{record['group']}"] = record["run_id"]
        state["last_record"] = {
            "cycle_index": record["cycle_index"],
            "group": record["group"],
            "signal_date": record["signal_date"],
            "run_id": record["run_id"],
        }
        state["updated_at"] = _utc_now()
        atomic_write_json(state_path, state)
        with (run_dir / "run_log.jsonl").open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(record, ensure_ascii=False, allow_nan=False) + "\n")
            stream.flush()

    try:
        summary, group_records = run_multiperiod(
            signal_dates=resolved["signals"],
            output_dir=None,
            matrix_path=matrix,
            decision_provider=decision_provider,
            mode=config["mode"],
            allow_live_api=config["allow_live_api"],
            initial_weights=config["initial_conditions"]["initial_weights"],
            initial_budget=config["initial_conditions"]["initial_risk_budget"],
            initial_nav=config["initial_conditions"]["initial_nav"],
            weight_bounds=config["backtest"]["weight_bounds"],
            solver_max_iter=config["backtest"]["solver_max_iter"],
            min_signal_history=config["backtest"]["min_signal_history_observations"],
            restored_records=restored,
            on_record=on_record,
            run_prefix="stage4",
            groups=run_groups,
            state_layers_by_group=state_layers,
            feedback_profile_by_group=feedback_profiles,
            fallback_on_error=fallback_on_error,
        )
    except BaseException as error:
        state["status"] = (
            "interrupted" if isinstance(error, KeyboardInterrupt) else "failed"
        )
        state["error"] = f"{type(error).__name__}: {error}"
        state["updated_at"] = _utc_now()
        atomic_write_json(state_path, state)
        raise

    ledgers = _rebuild_ledgers(group_records, config, matrix, resolved, run_groups)
    formal_start = resolved["first_trade_date"]
    effective_end = resolved["effective_end_date"]

    records = [record for group in run_groups for record in group_records[group]]
    records.sort(
        key=lambda item: (item["cycle_index"], run_groups.index(item["group"]))
    )
    write_run_log(records, run_dir / "run_log.jsonl")

    research = _prepare_research(records, matrix)
    label_rows = label_table(resolved["signals"], path=matrix)
    labels = {row["signal_date"]: row["market_state_label"] for row in label_rows}

    meta = _meta_from_config(config, provider_label, matrix_sha256, summary)
    metrics = _write_results(
        ledgers, records, research, label_rows, labels, run_dir, config, meta,
        formal_start, effective_end, run_groups,
    )

    warnings = [
        {
            "signal_date": record["signal_date"],
            "group": record["group"],
            "reason": record.get("fallback_reason"),
        }
        for record in records
        if record.get("fallback_used")
    ]

    finished_at = _utc_now()
    elapsed = round(time.perf_counter() - began, 3)
    run_config["matrix"]["rows"] = summary.get("matrix_rows")
    if config["mode"] != OFFLINE_MODE:
        # Response-level model identifiers, captured from response.model (and
        # mirrored per attempt in api_audit.jsonl).  This is the frozen model
        # version evidence for the formal run.
        run_config["model_versions"] = list(summary.get("models") or [])
        run_config["model_version_recorded_at"] = finished_at
    run_config["finished_at"] = finished_at
    atomic_write_json(run_dir / "run_config.json", run_config)

    summary.update({
        "run_id": state["run_id"],
        "run_dir": _display_path(run_dir, root),
        "status": "completed",
        "resumed": resumed,
        "provider": provider_label,
        "formal_start_date": formal_start,
        "effective_end_date": effective_end,
        "api_metadata": meta["api_metadata"],
        "metrics": metrics,
        "warnings": warnings,
        "started_at": started_at,
        "finished_at": finished_at,
        "elapsed_seconds": elapsed,
        "versions": run_config["versions"],
        "git_commit": run_config["git_commit"],
    })
    state["status"] = "completed"
    state["updated_at"] = _utc_now()
    state["finished_at"] = summary["finished_at"]
    atomic_write_json(state_path, state)
    summary["outputs_sha256"] = _output_inventory(run_dir)
    atomic_write_json(run_dir / "summary.json", summary)
    return summary, ledgers


def reexport_run(run_dir, config=None, matrix_path=None, base_dir=None):
    """Re-export every result artifact from an existing completed run.

    Checkpoints, the frozen run config and the completed state are reused as-is;
    the decision provider is never called, so strategy algorithms, prompts,
    risk budgets and the frozen experiment stay unchanged.  All outputs are
    rewritten from the restored ledgers and the output hash inventory is
    refreshed so the result files stay bound to this run record.
    """

    root = Path(base_dir).resolve() if base_dir else _repo_root()
    run_dir = Path(run_dir).resolve()
    for name in ("run_config.json", "summary.json", "state.json"):
        if not (run_dir / name).exists():
            raise FileNotFoundError(f"run file not found: {run_dir / name}")
    with (run_dir / "run_config.json").open(encoding="utf-8") as stream:
        run_config = json.load(stream)
    with (run_dir / "state.json").open(encoding="utf-8") as stream:
        state = json.load(stream)
    with (run_dir / "summary.json").open(encoding="utf-8") as stream:
        summary = json.load(stream)

    if state.get("status") != "completed":
        raise ValueError(
            f"re-export requires a completed run, state.status={state.get('status')!r}"
        )
    if run_config.get("mode") != state.get("mode"):
        raise ValueError("run_config 与 state 的运行模式不一致，拒绝重新导出")

    if config is None:
        frozen_config = run_config.get("config") or {}
        if not frozen_config:
            raise ValueError("run_config.json 缺少冻结配置，无法重新导出")
        config = validate_config(dict(frozen_config))
    else:
        config = validate_config(dict(config))

    # Recompute both hashes from the same normalized config.  Every comparison
    # must pass before any result file is written; otherwise a tampered
    # run_config/state could be silently re-certified by --re-export.
    recomputed_config_hash = config_hash(config)
    recomputed_ablation_hash = ablation_hash(config)
    for label, recomputed in (
        ("config_hash", recomputed_config_hash),
        ("ablation_hash", recomputed_ablation_hash),
    ):
        if recomputed != run_config.get(label):
            raise ValueError(
                f"重新计算的 {label} 与 run_config.json 不一致，拒绝重新导出"
            )
        if recomputed != state.get(label):
            raise ValueError(
                f"重新计算的 {label} 与 state.json 不一致，拒绝重新导出"
            )

    run_groups = _run_groups(config)

    matrix_cfg = run_config.get("matrix") or {}
    if matrix_path is not None:
        matrix = Path(matrix_path).resolve()
    else:
        stored_path = matrix_cfg.get("path")
        if not stored_path:
            raise ValueError("run_config.json 缺少冻结数据矩阵路径")
        matrix = Path(stored_path)
        if not matrix.is_absolute():
            matrix = (root / matrix).resolve()
    if not matrix.exists():
        raise FileNotFoundError(f"frozen return matrix not found: {matrix}")
    matrix_sha256 = sha256_file(matrix)
    if (matrix_sha256 != matrix_cfg.get("sha256")
            or matrix_sha256 != state.get("matrix_sha256")):
        raise ValueError("数据矩阵指纹与运行记录不一致，拒绝重新导出")

    resolved = run_config.get("resolved") or {}
    for field in ("signals", "first_trade_date", "effective_end_date"):
        if not resolved.get(field):
            raise ValueError(f"run_config.resolved 缺少 {field}，无法重新导出")
    formal_start = resolved["first_trade_date"]
    effective_end = resolved["effective_end_date"]

    expected_records = len(resolved["signals"]) * len(run_groups)
    completed = state.get("completed") or {}
    if len(completed) != expected_records:
        raise ValueError(
            f"state.completed 记录 {len(completed)} 条，应为 {expected_records} 条，"
            "拒绝重新认证不完整运行"
        )
    if list(state.get("signals") or []) != list(resolved["signals"]):
        raise ValueError("state.signals 与 run_config.resolved.signals 不一致，拒绝重新导出")
    if run_config.get("config_hash") != state.get("config_hash"):
        raise ValueError("run_config 与 state 的 config_hash 不一致，拒绝重新导出")

    restored = _load_restored(run_dir, state)
    if len(restored) != expected_records:
        raise ValueError(
            f"checkpoint 记录 {len(restored)} 条，应为 {expected_records} 条，"
            "拒绝重新认证不完整运行"
        )
    group_records = {
        group: [record for record in restored if record["group"] == group]
        for group in run_groups
    }
    for group in run_groups:
        if not group_records[group]:
            raise ValueError(f"checkpoint 缺少 {group} 组记录，无法重新导出")
    ledgers = _rebuild_ledgers(group_records, config, matrix, resolved, run_groups)

    records = [record for group in run_groups for record in group_records[group]]
    records.sort(
        key=lambda item: (item["cycle_index"], run_groups.index(item["group"]))
    )
    write_run_log(records, run_dir / "run_log.jsonl")

    research = _prepare_research(records, matrix)
    label_rows = label_table(resolved["signals"], path=matrix)
    labels = {row["signal_date"]: row["market_state_label"] for row in label_rows}

    provider_label = run_config.get("provider") or _provider_label(
        config["mode"], None
    )
    meta = _meta_from_config(config, provider_label, matrix_sha256, summary)
    metrics = _write_results(
        ledgers, records, research, label_rows, labels, run_dir, config, meta,
        formal_start, effective_end, run_groups,
    )

    summary.update({
        "status": "completed",
        "metrics": metrics,
        "formal_start_date": formal_start,
        "effective_end_date": effective_end,
        "reexported_at": _utc_now(),
    })
    summary["outputs_sha256"] = _output_inventory(run_dir)
    atomic_write_json(run_dir / "summary.json", summary)
    return summary
