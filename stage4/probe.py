"""One-cycle A-D probe configuration for thinking-mode evidence.

The probe reuses the formal configuration and the frozen return matrix, keeps a
single month-end signal, and writes to a dedicated output root.  No JSON file
has to be edited by hand.
"""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime
from pathlib import Path

from backtest_engine.from_interface import load_returns

from .config import resolve_signal_dates, validate_config


PROBE_OUTPUT_ROOT = "results/stage5_probe"
PROBE_RUN_PREFIX = "stage5_probe"


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[1]


def build_probe_config(
    base_config,
    matrix_path=None,
    signal_date=None,
    output_root=PROBE_OUTPUT_ROOT,
    run_id=None,
):
    """Return a live config with exactly one signal (four groups).

    ``signal_date`` defaults to the last signal resolved by the base config.
    The returned config always targets ``output_root`` so formal results in
    ``results/stage5`` are never touched.
    """

    matrix = (
        Path(matrix_path).resolve()
        if matrix_path is not None
        else (_repo_root() / "data" / "unified_returns.xlsx").resolve()
    )
    dates, _ = load_returns(matrix)
    index = {day: position for position, day in enumerate(dates)}

    if signal_date is None:
        signal_date = resolve_signal_dates(base_config, matrix)["signals"][-1]
    if signal_date not in index:
        raise ValueError(f"probe signal date not in the frozen calendar: {signal_date!r}")
    trade_index = index[signal_date] + 1
    if trade_index >= len(dates):
        raise ValueError(f"probe signal date has no next trading day: {signal_date!r}")
    trade_date = dates[trade_index]

    config = deepcopy(base_config)
    config["mode"] = "live"
    config["allow_live_api"] = True
    config["backtest"].update({
        "start_date": trade_date,
        "end_date": trade_date,
        "first_signal_date": signal_date,
        "last_signal_date": signal_date,
        "expected_signal_count": 1,
    })
    config["output"].update({
        "root": output_root,
        "run_id": run_id or (
            f"{PROBE_RUN_PREFIX}_{signal_date.replace('-', '')}_"
            f"{datetime.now().strftime('%Y%m%d_%H%M%S')}"
        ),
    })

    validate_config(config)
    resolved = resolve_signal_dates(config, matrix)
    if resolved["signals"] != [signal_date] or resolved["signal_count"] != 1:
        raise ValueError(
            "probe config must resolve to exactly one signal: "
            f"{resolved['signals']!r}"
        )
    return config
