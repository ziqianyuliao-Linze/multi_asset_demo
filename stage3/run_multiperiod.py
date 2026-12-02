"""CLI for continuous stage-three A-D experiments."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from .integration import LIVE_MODE, OFFLINE_MODE
from .multiperiod import DEFAULT_THREE_CYCLES, run_multiperiod


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--signals", default=",".join(DEFAULT_THREE_CYCLES))
    parser.add_argument("--matrix", default=None)
    parser.add_argument("--out", default="stage3/out/multiperiod")
    parser.add_argument("--mode", choices=(OFFLINE_MODE, LIVE_MODE), default=OFFLINE_MODE)
    parser.add_argument("--allow-live-api", action="store_true")
    args = parser.parse_args(argv)
    signals = [item.strip() for item in args.signals.split(",") if item.strip()]
    summary, _ = run_multiperiod(
        signals,
        output_dir=Path(args.out),
        matrix_path=args.matrix,
        mode=args.mode,
        allow_live_api=args.allow_live_api,
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
