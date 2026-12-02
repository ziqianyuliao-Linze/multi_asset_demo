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
import platform
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path

from backtest_engine.from_interface import load_returns
from backtest_engine.ledger import run_backtest
from interfaces.data_schema import ASSET_CODES

from stage3.integration import GROUPS, OFFLINE_MODE
from stage3.multiperiod import run_multiperiod

from .config import (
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
    write_metrics_comparison,
    write_rebalance_risk,
    write_run_log,
)


STATE_VERSION = "stage4-state-v1"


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
        restored.append(record)
    restored.sort(key=lambda item: (item["cycle_index"], GROUPS.index(item["group"])))
    return restored


def _verify_resume_state(state, config, matrix_sha256, resolved) -> None:
    expected_hash = config_hash(config)
    checks = {
        "config_hash": (state.get("config_hash"), expected_hash),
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


def _rebuild_ledgers(group_records, config, matrix, resolved) -> dict:
    dates, returns = load_returns(matrix)
    end_index = dates.index(resolved["effective_end_date"])
    dates_slice = dates[: end_index + 1]
    returns_slice = {code: values[: end_index + 1] for code, values in returns.items()}
    date_index = {day: i for i, day in enumerate(dates_slice)}
    initial = config["initial_conditions"]
    ledgers = {}
    for group in GROUPS:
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
        atomic_write_json(run_dir / "state.json", state)
        write_run_log([], run_dir / "run_log.jsonl")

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
        "matrix": {
            "path": _display_path(matrix, root),
            "sha256": matrix_sha256,
            "rows": None,
        },
        "resolved": _resolved_snapshot(resolved),
        "versions": _versions(),
        "git_commit": _git_commit(root),
    }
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
        )
    except BaseException as error:
        state["status"] = (
            "interrupted" if isinstance(error, KeyboardInterrupt) else "failed"
        )
        state["error"] = f"{type(error).__name__}: {error}"
        state["updated_at"] = _utc_now()
        atomic_write_json(state_path, state)
        raise

    ledgers = _rebuild_ledgers(group_records, config, matrix, resolved)
    formal_start = resolved["first_trade_date"]
    effective_end = resolved["effective_end_date"]

    records = [record for group in GROUPS for record in group_records[group]]
    records.sort(key=lambda item: (item["cycle_index"], GROUPS.index(item["group"])))
    write_run_log(records, run_dir / "run_log.jsonl")

    initial = config["initial_conditions"]
    meta = {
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

    metrics = {}
    if config["output"]["save_per_group"]:
        for group in GROUPS:
            metrics[group] = write_group_outputs(
                ledgers[group], group, group_records[group], run_dir,
                formal_start, effective_end, meta,
            )
        write_metrics_comparison(list(metrics.values()), run_dir)
    if config["output"]["save_daily"]:
        write_daily_portfolio(ledgers, records, run_dir, formal_start, effective_end)
        write_rebalance_risk(records, run_dir)
    write_holdings(ledgers, run_dir)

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
