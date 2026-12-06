"""Configuration loading and validation for the stage-four batch backtest.

All research parameters that are still being finalised upstream (the backtest
range from member 2 and the weight bounds from member 4) live here as explicit,
overridable configuration keys.  Nothing in this module writes hard-coded final
research values into the runner.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from copy import deepcopy
from pathlib import Path

from backtest_engine.from_interface import load_returns
from backtest_engine.from_interface import (
    month_end_signal_dates as month_end_signal_dates_from_dates,
)
from backtest_engine.ledger import COST_RATE
from interfaces.data_schema import ASSET_CODES


SCHEMA_VERSION = "stage4-v1"
_SAFE_ID = re.compile(r"^[A-Za-z0-9._-]+$")
_DATE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")
_GROUPS = ("A", "B", "C", "D")
_STATE_LAYERS = ("strategic", "tactical")

DEFAULT_CONFIG = {
    "version": SCHEMA_VERSION,
    "mode": "offline",
    "allow_live_api": False,
    "backtest": {
        # 净值评价区间；null 表示使用冻结矩阵的可用范围。
        "start_date": None,
        "end_date": None,
        # 可选：显式限定信号日。首/末信号日可以早于或等于净值评价起点。
        "first_signal_date": None,
        "last_signal_date": None,
        # 可选：正式区间预期的月度调仓次数，用于运行前校验。
        "expected_signal_count": None,
        "min_signal_history_observations": 500,
        # 主实验为 null（仅 0 <= w <= 1、预算和 1）；
        # [0.05, 0.60] 等上下限只放在独立的稳健性预设文件中。
        "weight_bounds": None,
        "solver_max_iter": 200,
    },
    "initial_conditions": {
        "initial_nav": 1_000_000.0,
        "initial_weights": {code: 1.0 / 3.0 for code in ASSET_CODES},
        "initial_risk_budget": {code: 1.0 / 3.0 for code in ASSET_CODES},
    },
    "execution": {
        "cost_rate_one_way": COST_RATE,
        "risk_window_days": 250,
        "t_plus_one": True,
    },
    "output": {
        "root": "results/stage4",
        "run_id": None,
        "save_daily": True,
        "save_per_group": True,
        "checkpoint_every_group": True,
    },
}


def _validate_ablation(config):
    """Validate the optional ablation block in place.

    The block is deliberately kept outside :func:`canonical_config`, so adding
    it never changes ``config_hash`` and D still hashes to the formal-run value.
    """

    block = config.get("ablation")
    if block is None:
        return None
    if not isinstance(block, dict):
        raise ValueError("ablation must be a JSON object")
    enabled = block.get("enabled")
    if not isinstance(enabled, bool):
        raise ValueError("ablation.enabled must be a boolean")
    if not enabled:
        return block

    arms = block.get("arms")
    if not isinstance(arms, dict) or not arms:
        raise ValueError("ablation.arms must be a non-empty mapping of group -> arm label")
    for group, arm in arms.items():
        if group not in _GROUPS:
            raise ValueError(f"ablation.arms has unknown group: {group!r}")
        if not isinstance(arm, str) or not arm.strip():
            raise ValueError(f"ablation.arms[{group!r}] must be a non-empty string")
    if len(set(arms.values())) != len(arms):
        raise ValueError("ablation.arms must use unique arm labels")

    layers = block.setdefault("state_layers", {})
    if not isinstance(layers, dict):
        raise ValueError("ablation.state_layers must be a JSON object")
    for group, value in layers.items():
        if group not in arms:
            raise ValueError(f"ablation.state_layers has group outside arms: {group!r}")
        if not isinstance(value, (list, tuple)):
            raise ValueError(f"ablation.state_layers[{group!r}] must be a list")
        if len(set(value)) != len(value):
            raise ValueError(f"ablation.state_layers[{group!r}] has duplicates")
        invalid = [layer for layer in value if layer not in _STATE_LAYERS]
        if invalid:
            raise ValueError(
                f"ablation.state_layers[{group!r}] has unknown layers: {invalid}"
            )
        layers[group] = list(value)

    profile = block.get("feedback_profile")
    if profile is not None and profile not in _GROUPS:
        raise ValueError("ablation.feedback_profile must be one of A/B/C/D")

    fallback = block.get("fallback_on_error", True)
    if not isinstance(fallback, bool):
        raise ValueError("ablation.fallback_on_error must be a boolean")
    block["fallback_on_error"] = fallback
    return block


def ablation_config(config):
    """Return a deep copy of the enabled ablation block, else ``None``."""

    block = config.get("ablation")
    if not isinstance(block, dict) or not block.get("enabled"):
        return None
    return deepcopy(block)


def ablation_hash(config):
    """Stable hash of the ablation block, deliberately separate from config_hash."""

    block = ablation_config(config)
    if block is None:
        return None
    payload = json.dumps(
        block,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _merge(base, override):
    result = deepcopy(base)
    for key, value in (override or {}).items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _merge(result[key], value)
        else:
            result[key] = deepcopy(value)
    return result


def _require_date(value, label):
    if value is None:
        return None
    if not isinstance(value, str) or _DATE.fullmatch(value) is None:
        raise ValueError(f"{label} must be YYYY-MM-DD or null, got {value!r}")
    return value


def _validate_allocation(values, label, positive):
    if not isinstance(values, dict) or set(values) != set(ASSET_CODES):
        raise ValueError(f"{label} must contain exactly {list(ASSET_CODES)}")
    numbers = []
    for code in ASSET_CODES:
        value = values[code]
        if (
            not isinstance(value, (int, float))
            or isinstance(value, bool)
            or not math.isfinite(float(value))
        ):
            raise ValueError(f"{label}.{code} must be a finite number")
        value = float(value)
        if value < 0 or value > 1:
            raise ValueError(f"{label}.{code} must be within [0, 1]")
        if positive and value <= 0:
            raise ValueError(f"{label}.{code} must be strictly positive")
        numbers.append(value)
    if abs(math.fsum(numbers) - 1.0) > 1e-6:
        raise ValueError(f"{label} must sum to 1, got {math.fsum(numbers)!r}")
    return {code: float(values[code]) for code in ASSET_CODES}


def validate_config(config):
    """Validate the merged configuration in place and return it."""

    if not isinstance(config, dict):
        raise ValueError("config must be a JSON object")
    if config.get("version") != SCHEMA_VERSION:
        raise ValueError(
            f"unsupported config version {config.get('version')!r}, expected {SCHEMA_VERSION!r}"
        )
    if config.get("mode") not in {"offline", "live"}:
        raise ValueError("mode must be 'offline' or 'live'")
    if not isinstance(config.get("allow_live_api"), bool):
        raise ValueError("allow_live_api must be a boolean")
    if config["mode"] == "live" and not config["allow_live_api"]:
        raise ValueError("live mode requires allow_live_api=true")

    backtest = config.setdefault("backtest", {})
    backtest["start_date"] = _require_date(backtest.get("start_date"), "backtest.start_date")
    backtest["end_date"] = _require_date(backtest.get("end_date"), "backtest.end_date")
    backtest["first_signal_date"] = _require_date(
        backtest.get("first_signal_date"), "backtest.first_signal_date"
    )
    backtest["last_signal_date"] = _require_date(
        backtest.get("last_signal_date"), "backtest.last_signal_date"
    )
    if (
        backtest["start_date"] is not None
        and backtest["end_date"] is not None
        and backtest["start_date"] > backtest["end_date"]
    ):
        raise ValueError("backtest.start_date must not be later than backtest.end_date")
    if (
        backtest["first_signal_date"] is not None
        and backtest["last_signal_date"] is not None
        and backtest["first_signal_date"] > backtest["last_signal_date"]
    ):
        raise ValueError(
            "backtest.first_signal_date must not be later than backtest.last_signal_date"
        )

    expected_count = backtest.get("expected_signal_count")
    if expected_count is not None and (
        isinstance(expected_count, bool)
        or not isinstance(expected_count, int)
        or expected_count < 1
    ):
        raise ValueError("backtest.expected_signal_count must be null or a positive integer")

    min_history = backtest.get("min_signal_history_observations")
    if isinstance(min_history, bool) or not isinstance(min_history, int) or min_history < 1:
        raise ValueError("backtest.min_signal_history_observations must be a positive integer")

    max_iter = backtest.get("solver_max_iter")
    if isinstance(max_iter, bool) or not isinstance(max_iter, int) or max_iter < 1:
        raise ValueError("backtest.solver_max_iter must be a positive integer")

    bounds = backtest.get("weight_bounds")
    if bounds is not None:
        if not isinstance(bounds, (list, tuple)) or len(bounds) != 2:
            raise ValueError("backtest.weight_bounds must be null or [lower, upper]")
        low, high = float(bounds[0]), float(bounds[1])
        if not (0.0 <= low <= high <= 1.0):
            raise ValueError("backtest.weight_bounds must satisfy 0 <= lower <= upper <= 1")
        backtest["weight_bounds"] = [low, high]

    initial = config.setdefault("initial_conditions", {})
    nav = initial.get("initial_nav")
    if (
        not isinstance(nav, (int, float))
        or isinstance(nav, bool)
        or not math.isfinite(float(nav))
        or float(nav) <= 0
    ):
        raise ValueError("initial_conditions.initial_nav must be a positive finite number")
    initial["initial_nav"] = float(nav)
    initial["initial_weights"] = _validate_allocation(
        initial.get("initial_weights"), "initial_conditions.initial_weights", positive=False
    )
    initial["initial_risk_budget"] = _validate_allocation(
        initial.get("initial_risk_budget"),
        "initial_conditions.initial_risk_budget",
        positive=True,
    )

    execution = config.setdefault("execution", {})
    rate = execution.get("cost_rate_one_way")
    if not isinstance(rate, (int, float)) or not math.isclose(
        float(rate), COST_RATE, rel_tol=0.0, abs_tol=1e-12
    ):
        raise ValueError(
            f"execution.cost_rate_one_way is frozen at {COST_RATE}; got {rate!r}"
        )
    if execution.get("risk_window_days") != 250:
        raise ValueError("execution.risk_window_days is frozen at 250")
    if execution.get("t_plus_one") is not True:
        raise ValueError("execution.t_plus_one must be true (signal day + next trading day)")

    output = config.setdefault("output", {})
    root = output.get("root")
    if not isinstance(root, str) or not root.strip():
        raise ValueError("output.root must be a non-empty path string")
    run_id = output.get("run_id")
    if run_id is not None and (
        not isinstance(run_id, str) or _SAFE_ID.fullmatch(run_id) is None
    ):
        raise ValueError("output.run_id may only contain letters, digits, '.', '_' and '-'")
    for key in ("save_daily", "save_per_group", "checkpoint_every_group"):
        if not isinstance(output.get(key), bool):
            raise ValueError(f"output.{key} must be a boolean")

    _validate_ablation(config)
    return config


def load_config(path=None, overrides=None, base=None):
    """Load the JSON config (optional), merge defaults/overrides, validate.

    ``base`` lets a resumed run start from the frozen ``run_config.json``
    instead of the file on disk, so a resume does not need to repeat CLI
    dates/mode flags.  Explicit ``overrides`` are still validated against the
    stored state by the batch runner.
    """

    merged = deepcopy(base) if base is not None else deepcopy(DEFAULT_CONFIG)
    if path is not None:
        source = Path(path)
        with source.open(encoding="utf-8") as stream:
            merged = _merge(merged, json.load(stream))
    if overrides:
        merged = _merge(merged, overrides)
    return validate_config(merged)


def resolve_signal_dates(config, matrix_path=None):
    """Generate month-end signals for the configured range and validate them.

    Returns a dictionary with the signal dates, the requested range, the data
    range, the first/last execution date and the effective daily-output range.
    """

    dates, _ = load_returns(matrix_path)
    all_signals = month_end_signal_dates_from_dates(dates)
    index = {day: i for i, day in enumerate(dates)}
    start = config["backtest"]["start_date"]
    end = config["backtest"]["end_date"]
    first_signal = config["backtest"].get("first_signal_date")
    last_signal = config["backtest"].get("last_signal_date")
    expected_count = config["backtest"].get("expected_signal_count")
    min_history = config["backtest"]["min_signal_history_observations"]

    if start is None:
        effective_start = dates[0]
    else:
        effective_start = next((day for day in dates if day >= start), None)
        if effective_start is None:
            raise ValueError(f"backtest.start_date {start!r} is after the last data date")
    candidates_end = [day for day in dates if end is None or day <= end]
    if not candidates_end:
        raise ValueError(f"backtest.end_date {end!r} is before the first data date")
    effective_end = candidates_end[-1]

    # Signal bounds are independent of the NAV evaluation range: the formal run
    # evaluates NAV from 2015-09-01 but its first signal is 2015-08-31.
    signal_low = first_signal if first_signal is not None else start
    signal_high = last_signal if last_signal is not None else end
    signals = [
        day for day in all_signals
        if (signal_low is None or day >= signal_low)
        and (signal_high is None or day <= signal_high)
    ]
    if first_signal is None and start is None:
        # null means "available data range": silently start from the first
        # signal that has enough risk history instead of failing.
        signals = [day for day in signals if index[day] >= min_history]
    # A signal only enters the run if its T+1 execution also falls inside the
    # requested range; otherwise the ledger would need a trade after the end.
    signals = [
        day for day in signals
        if index[day] + 1 < len(dates) and dates[index[day] + 1] <= effective_end
    ]
    if not signals:
        raise ValueError(
            "backtest range contains no completed month-end signal with an "
            f"execution inside the range: start={start!r} end={end!r} "
            f"signals={signal_low!r}..{signal_high!r} "
            f"data={dates[0]}..{dates[-1]}"
        )

    too_short = [day for day in signals if index[day] < min_history]
    if too_short:
        earliest = next(
            (day for day in all_signals if index[day] >= min_history), None
        )
        raise ValueError(
            f"backtest.start_date is earlier than supported by the risk history: "
            f"{too_short[0]} needs {min_history} prior observations; "
            f"earliest supported month-end signal is {earliest}"
        )
    if expected_count is not None and len(signals) != expected_count:
        raise ValueError(
            f"backtest.expected_signal_count is {expected_count}, but the range "
            f"resolves to {len(signals)} signals "
            f"({signals[0]}..{signals[-1]}); check first/last signal dates and "
            "the frozen trading calendar"
        )
    first_trade = dates[index[signals[0]] + 1]
    last_trade = dates[index[signals[-1]] + 1]

    return {
        "signals": signals,
        "signal_count": len(signals),
        "requested_start_date": start,
        "requested_end_date": end,
        "requested_first_signal_date": first_signal,
        "requested_last_signal_date": last_signal,
        "expected_signal_count": expected_count,
        "effective_start_date": effective_start,
        "effective_end_date": effective_end,
        "first_signal_date": signals[0],
        "last_signal_date": signals[-1],
        "first_trade_date": first_trade,
        "last_trade_date": last_trade,
        "data_start_date": dates[0],
        "data_end_date": dates[-1],
        "trading_days": len(dates),
        "min_signal_history_observations": min_history,
    }


def canonical_config(config):
    """Config subset that determines numerical results (excludes output paths)."""

    return {
        "version": config["version"],
        "mode": config["mode"],
        "allow_live_api": config["allow_live_api"],
        "backtest": {
            "start_date": config["backtest"]["start_date"],
            "end_date": config["backtest"]["end_date"],
            "first_signal_date": config["backtest"].get("first_signal_date"),
            "last_signal_date": config["backtest"].get("last_signal_date"),
            "expected_signal_count": config["backtest"].get("expected_signal_count"),
            "min_signal_history_observations": config["backtest"][
                "min_signal_history_observations"
            ],
            "weight_bounds": config["backtest"]["weight_bounds"],
            "solver_max_iter": config["backtest"]["solver_max_iter"],
        },
        "initial_conditions": config["initial_conditions"],
        "execution": config["execution"],
    }


def config_hash(config):
    payload = json.dumps(
        canonical_config(config),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def build_run_id(config, resolved, matrix_sha256):
    explicit = config["output"].get("run_id")
    if explicit:
        return explicit
    start = resolved["first_trade_date"]
    end = resolved["effective_end_date"]
    return (
        f"stage4_{config['mode']}_{start}_{end}_"
        f"{matrix_sha256[:8]}_{config_hash(config)[:8]}"
    )
