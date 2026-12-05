#!/usr/bin/env python3
"""Run the one-cycle A-D thinking-mode probe without editing any config file.

The probe keeps the formal configuration and frozen matrix, reduces the run to
one month-end signal (four groups), and writes to ``results/stage5_probe`` so
the formal ``results/stage5`` directory is never touched.

Examples::

    # Offline check of the resolved probe plan (no API, no key needed)
    python scripts/run_stage5_probe.py --dry-run

    # Real probe: four paid API calls
    python scripts/run_stage5_probe.py --allow-live-api
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from stage3.integration import GROUPS
from stage4.batch import run_batch
from stage4.config import load_config, resolve_signal_dates
from stage4.probe import PROBE_OUTPUT_ROOT, build_probe_config


def _display(run_dir: Path, root: Path) -> str:
    try:
        return run_dir.resolve().relative_to(root).as_posix()
    except ValueError:
        return str(run_dir.resolve())


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--config", default="config/stage4_backtest.json",
        help="base formal config (default: config/stage4_backtest.json)",
    )
    parser.add_argument("--matrix", default=None, help="frozen return matrix path")
    parser.add_argument(
        "--signal", default=None,
        help="signal date YYYY-MM-DD (default: last signal of the base config)",
    )
    parser.add_argument(
        "--out", default=PROBE_OUTPUT_ROOT,
        help=f"probe output root (default: {PROBE_OUTPUT_ROOT})",
    )
    parser.add_argument("--run-id", default=None, help="explicit probe run directory name")
    parser.add_argument(
        "--allow-live-api",
        action="store_true",
        help="confirm that the probe makes four paid API calls",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="print the resolved probe plan without calling the API",
    )
    args = parser.parse_args(argv)

    if not args.dry_run and not args.allow_live_api:
        parser.error("the probe calls the real API; pass --allow-live-api to confirm")

    config_path = Path(args.config)
    if not config_path.exists():
        parser.error(f"config file not found: {config_path}")

    matrix = (
        Path(args.matrix).resolve()
        if args.matrix is not None
        else (ROOT / "data" / "unified_returns.xlsx").resolve()
    )
    if not matrix.exists():
        parser.error(f"frozen return matrix not found: {matrix}")

    base = load_config(config_path)
    config = build_probe_config(
        base,
        matrix_path=matrix,
        signal_date=args.signal,
        output_root=args.out,
        run_id=args.run_id,
    )
    resolved = resolve_signal_dates(config, matrix)
    run_dir = (ROOT / config["output"]["root"] / config["output"]["run_id"]).resolve()

    if args.dry_run:
        print(json.dumps({
            "mode": config["mode"],
            "signal": resolved["signals"][0],
            "trade_date": resolved["first_trade_date"],
            "signal_count": resolved["signal_count"],
            "groups": list(GROUPS),
            "expected_decisions": resolved["signal_count"] * len(GROUPS),
            "run_id": config["output"]["run_id"],
            "run_dir": _display(run_dir, ROOT),
            "budget_ledger": _display(run_dir / "budget_ledger.json", ROOT),
            "api_audit": _display(run_dir / "api_audit.jsonl", ROOT),
        }, ensure_ascii=False, indent=2))
        return 0

    summary, _ = run_batch(config, matrix_path=matrix)
    print(json.dumps({
        "run_id": summary["run_id"],
        "run_dir": summary["run_dir"],
        "mode": summary["mode"],
        "decisions": summary["decisions"],
        "api_called": summary["api_called"],
        "fallback_events": summary["fallback_events"],
    }, ensure_ascii=False, indent=2, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
