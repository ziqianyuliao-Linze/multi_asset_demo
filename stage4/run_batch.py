"""Command-line entry for the stage-four formal batch backtest."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .batch import reexport_run, run_batch
from .config import load_config


def _parse_bounds(text):
    if text is None:
        return None
    parts = [item.strip() for item in text.split(",") if item.strip()]
    if len(parts) != 2:
        raise ValueError("--weight-bounds must be 'lower,upper'")
    return [float(parts[0]), float(parts[1])]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--config",
        default="config/stage4_backtest.json",
        help="JSON config path (default: config/stage4_backtest.json)",
    )
    parser.add_argument("--start", default=None, help="backtest start date YYYY-MM-DD")
    parser.add_argument("--end", default=None, help="backtest end date YYYY-MM-DD")
    parser.add_argument(
        "--first-signal", default=None, help="first month-end signal date YYYY-MM-DD"
    )
    parser.add_argument(
        "--last-signal", default=None, help="last month-end signal date YYYY-MM-DD"
    )
    parser.add_argument("--matrix", default=None, help="frozen return matrix path")
    parser.add_argument("--out", default=None, help="output root directory")
    parser.add_argument("--run-id", default=None, help="explicit run directory name")
    parser.add_argument("--resume", default=None, help="resume an interrupted run directory")
    parser.add_argument("--mode", choices=("offline", "live"), default=None)
    parser.add_argument(
        "--allow-live-api",
        action="store_true",
        help="required together with --mode live; may create paid API requests",
    )
    parser.add_argument(
        "--min-signal-history",
        type=int,
        default=None,
        help="minimum prior observations before a signal (default 500)",
    )
    parser.add_argument(
        "--solver-max-iter", type=int, default=None, help="risk-budget solver iterations"
    )
    parser.add_argument(
        "--weight-bounds", default=None, help="optional 'lower,upper' weight bounds"
    )
    parser.add_argument(
        "--re-export",
        default=None,
        help="re-export a completed run directory from its checkpoints (no decisions)",
    )
    args = parser.parse_args(argv)

    if args.re_export:
        try:
            summary = reexport_run(args.re_export, matrix_path=args.matrix)
        except (ValueError, FileNotFoundError, RuntimeError) as error:
            print(f"stage4 re-export failed: {error}", file=sys.stderr)
            return 2
        print(json.dumps({
            "run_id": summary["run_id"],
            "run_dir": summary["run_dir"],
            "mode": summary["mode"],
            "status": summary["status"],
            "reexported_at": summary.get("reexported_at"),
            "output_files_hashed": len(summary.get("outputs_sha256") or {}),
        }, ensure_ascii=False, indent=2))
        return 0

    overrides = {}
    if args.mode is not None:
        overrides["mode"] = args.mode
    if args.allow_live_api:
        overrides["allow_live_api"] = True
    backtest = {}
    if args.start is not None:
        backtest["start_date"] = args.start
    if args.end is not None:
        backtest["end_date"] = args.end
    if args.first_signal is not None:
        backtest["first_signal_date"] = args.first_signal
    if args.last_signal is not None:
        backtest["last_signal_date"] = args.last_signal
    if args.min_signal_history is not None:
        backtest["min_signal_history_observations"] = args.min_signal_history
    if args.solver_max_iter is not None:
        backtest["solver_max_iter"] = args.solver_max_iter
    if args.weight_bounds is not None:
        backtest["weight_bounds"] = _parse_bounds(args.weight_bounds)
    if backtest:
        overrides["backtest"] = backtest
    output = {}
    if args.out is not None:
        output["root"] = args.out
    if args.run_id is not None:
        output["run_id"] = args.run_id
    if output:
        overrides["output"] = output

    config_path = Path(args.config) if args.config else None
    stored_config = None
    if args.resume:
        frozen_path = Path(args.resume) / "run_config.json"
        if frozen_path.exists():
            try:
                with frozen_path.open(encoding="utf-8") as stream:
                    stored_config = json.load(stream).get("config")
            except (OSError, ValueError):
                stored_config = None
        if stored_config is not None:
            # The frozen config is authoritative for a resume; explicit CLI
            # flags are still applied and validated against state.json.
            config_path = None
    if config_path is not None and not config_path.exists():
        parser.error(f"config file not found: {config_path}")

    try:
        config = load_config(config_path, overrides, base=stored_config)
        summary, _ = run_batch(
            config,
            matrix_path=args.matrix,
            resume_dir=args.resume,
            run_id=args.run_id,
        )
    except KeyboardInterrupt:
        print(
            "interrupted; checkpoints are saved. Resume with:\n"
            f"  python -m stage4.run_batch --resume <run_dir>",
            file=sys.stderr,
        )
        return 130
    except (ValueError, FileNotFoundError, FileExistsError, RuntimeError) as error:
        print(f"stage4 batch failed: {error}", file=sys.stderr)
        return 2

    print(json.dumps({
        "run_id": summary["run_id"],
        "run_dir": summary["run_dir"],
        "mode": summary["mode"],
        "api_called": summary["api_called"],
        "decision_provider": summary["provider"],
        "cycles": summary["cycles"],
        "decisions": summary["decisions"],
        "restored_decisions": summary.get("restored_decisions", 0),
        "fallback_events": summary["fallback_events"],
        "initial_conditions_identical": summary["initial_conditions_identical"],
        "feedback_isolation_ok": summary["feedback_isolation_ok"],
        "carry_forward_ok": summary["carry_forward_ok"],
        "all_no_lookahead": summary["all_no_lookahead"],
        "formal_start_date": summary["formal_start_date"],
        "effective_end_date": summary["effective_end_date"],
        "elapsed_seconds": summary["elapsed_seconds"],
    }, ensure_ascii=False, indent=2, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
