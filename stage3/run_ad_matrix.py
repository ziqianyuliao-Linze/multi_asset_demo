"""Command-line entry for the stage-three offline A-D integration."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from .integration import DEFAULT_SIGNAL_DATE, run_single_date


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--signal-date", default=DEFAULT_SIGNAL_DATE)
    parser.add_argument("--matrix", default=None)
    parser.add_argument("--out", default="stage3/out/single_date")
    args = parser.parse_args(argv)
    summary, _ = run_single_date(
        signal_date=args.signal_date,
        output_dir=Path(args.out),
        matrix_path=args.matrix,
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
