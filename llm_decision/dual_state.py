"""Validation and audit helpers for third-stage dual-state awareness.

The strategic layer carries medium/long-term macro evidence for SAA reasoning;
the tactical layer carries shorter-term market evidence for TAA reasoning.  The
module validates evidence availability but does not manufacture state labels or
portfolio weights.
"""

from __future__ import annotations

from copy import deepcopy
from hashlib import sha256
import json
from math import isfinite
from typing import Any

from interfaces.data_schema import validate_date


LAYERS = ("strategic", "tactical")
STATUSES = ("ok", "partial", "missing")
UNITS = ("percent", "index", "ratio", "bp")
EVIDENCE_FIELDS = {
    "name",
    "value",
    "unit",
    "observation_date",
    "available_date",
    "source",
}


def _is_finite_number(value: Any) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and isfinite(value)
    )


def validate_state_context(
    context: Any,
    expected_date: str,
) -> list[str]:
    """Return validation problems; an empty list means the context is valid."""

    if not validate_date(expected_date):
        return ["expected_date must be YYYY-MM-DD"]

    if not isinstance(context, dict):
        return ["state_context must be a JSON object"]

    expected_fields = {"as_of_date", *LAYERS}
    if set(context) != expected_fields:
        return [
            "state_context fields must be "
            "as_of_date/strategic/tactical"
        ]

    problems: list[str] = []
    context_date = context["as_of_date"]
    if not validate_date(context_date):
        problems.append("state_context.as_of_date must be YYYY-MM-DD")
    elif context_date != expected_date:
        problems.append(
            "state_context.as_of_date must match the decision date"
        )

    for layer in LAYERS:
        block = context[layer]
        if not isinstance(block, dict) or set(block) != {
            "status",
            "evidence",
        }:
            problems.append(f"{layer} must contain status/evidence")
            continue

        status = block["status"]
        evidence = block["evidence"]
        if status not in STATUSES:
            problems.append(f"{layer}.status must be one of {STATUSES}")
            continue
        if not isinstance(evidence, list):
            problems.append(f"{layer}.evidence must be a list")
            continue
        if status in {"ok", "partial"} and not evidence:
            problems.append(f"{layer}.status={status} requires evidence")
        if status == "missing" and evidence:
            problems.append(f"{layer}.status=missing requires empty evidence")

        for index, item in enumerate(evidence):
            tag = f"{layer}.evidence[{index}]"
            if not isinstance(item, dict):
                problems.append(f"{tag} must be an object")
                continue
            if set(item) != EVIDENCE_FIELDS:
                problems.append(f"{tag} has invalid fields")
                continue
            if not isinstance(item["name"], str) or not item["name"].strip():
                problems.append(f"{tag}.name must be a non-empty string")
            if not _is_finite_number(item["value"]):
                problems.append(f"{tag}.value must be finite")
            if item["unit"] not in UNITS:
                problems.append(f"{tag}.unit must be one of {UNITS}")
            if (
                not isinstance(item["source"], str)
                or not item["source"].strip()
            ):
                problems.append(
                    f"{tag}.source must be a non-empty provenance string"
                )

            observation_date = item["observation_date"]
            available_date = item["available_date"]
            if not validate_date(observation_date) or not validate_date(
                available_date
            ):
                problems.append(f"{tag} dates must be YYYY-MM-DD")
                continue
            if observation_date > available_date:
                problems.append(
                    f"{tag}.observation_date cannot follow available_date"
                )
            if available_date > expected_date:
                problems.append(
                    f"{tag}.available_date contains look-ahead information"
                )

    return problems


def prepare_state_context(context: Any, expected_date: str) -> dict:
    """Validate and copy a context before it enters the model payload."""

    problems = validate_state_context(context, expected_date)
    if problems:
        raise ValueError("Invalid state_context: " + "; ".join(problems))
    return deepcopy(context)


def mask_state_context(context: Any, layers=LAYERS) -> dict:
    """Return a deep copy with omitted layers set to ``missing``.

    Ablation arms use this to withhold the strategic and/or tactical layer while
    keeping the rest of ``state_context`` byte-identical.  Missing layers carry
    an empty evidence list, which is exactly what the state validator and the
    shared prompt template already expect.  The source context is never mutated.
    """

    unknown = [layer for layer in layers if layer not in LAYERS]
    if unknown:
        raise ValueError(f"unknown state layers: {unknown}")
    out = deepcopy(context)
    for layer in LAYERS:
        if layer not in layers:
            out[layer] = {"status": "missing", "evidence": []}
    problems = validate_state_context(out, out.get("as_of_date"))
    if problems:
        raise ValueError("Invalid masked state_context: " + "; ".join(problems))
    return out


def context_hash(context: Any) -> str:
    """Return a stable SHA-256 hash for reproducible decision logs."""

    payload = json.dumps(
        context,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )
    return sha256(payload.encode("utf-8")).hexdigest()


def summarize_state_context(context: dict) -> dict:
    """Return an audit summary without duplicating raw evidence in the log."""

    return {
        "as_of_date": context.get("as_of_date"),
        "strategic_status": context.get("strategic", {}).get("status"),
        "tactical_status": context.get("tactical", {}).get("status"),
        "strategic_items": len(
            context.get("strategic", {}).get("evidence", [])
        ),
        "tactical_items": len(
            context.get("tactical", {}).get("evidence", [])
        ),
        "hash": context_hash(context),
    }
