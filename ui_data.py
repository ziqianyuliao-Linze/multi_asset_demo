"""Read-only adapters for the stage-seven Streamlit workbench.

The adapter deliberately discovers local evidence instead of inventing formal
experiment totals. Missing archives are returned as ``unknown`` and surfaced in
the UI.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

ASSETS = ("510300", "511010", "518880")
GROUPS = ("A", "B", "C", "D")
ROOT = Path(__file__).resolve().parent


def _read_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _load_cycle_records(directory: Path, assembled_formal: bool = False) -> list[dict[str, Any]]:
    records = []
    for path in sorted(directory.glob("cycle_*_*.json")):
        record = _read_json(path)
        if assembled_formal:
            group = record.get("group") or record.get("experiment_group")
            record["archive_batch"] = "ablation_S0-S2" if group in {"A", "B", "C"} else "formal_S3_reuse"
        records.append(record)
    return records


@dataclass(frozen=True)
class ArchiveSnapshot:
    mode: str
    summary: dict[str, Any]
    records: list[dict[str, Any]]
    source: str


def load_offline_snapshot() -> ArchiveSnapshot:
    formal_directory = ROOT / "stage3" / "examples" / "formal_2015_2026" / "cycles"
    if formal_directory.exists():
        records = _load_cycle_records(formal_directory, assembled_formal=True)
        if records:
            dates = sorted({r.get("signal_date") for r in records if r.get("signal_date")})
            groups = sorted({r.get("group") for r in records if r.get("group")})
            summary = {
                "status": "verified_assembled",
                "decisions": len(records),
                "cycles": len(dates),
                "groups": groups,
                "signal_start": dates[0] if dates else None,
                "signal_end": dates[-1] if dates else None,
                "api_called": any(r.get("api_called") or r.get("decision_metadata", {}).get("api_called") for r in records),
                "archive_batches": "A-C from stage5_ablation_2015-2026; D from stage5_live_2015-2026",
            }
            return ArchiveSnapshot("formal_assembled", summary, records, str(formal_directory))
    directory = ROOT / "stage3" / "examples" / "multiperiod_3m_2026"
    summary_path = directory / "summary.json"
    if not summary_path.exists():
        return ArchiveSnapshot("unknown", {"status": "missing"}, [], str(directory))
    return ArchiveSnapshot("offline", _read_json(summary_path), _load_cycle_records(directory), str(directory))


def load_single_date_snapshot() -> ArchiveSnapshot:
    directory = ROOT / "stage3" / "examples" / "single_date_2026-10-30"
    summary_path = directory / "summary.json"
    records = [_read_json(p) for p in sorted(directory.glob("group_*.json"))]
    return ArchiveSnapshot("offline_mock", _read_json(summary_path), records, str(directory)) if summary_path.exists() else ArchiveSnapshot("unknown", {"status": "missing"}, records, str(directory))


def load_formal_metadata() -> dict[str, Any]:
    path = ROOT / "audit" / "macro_coverage" / "coverage_audit.json"
    return _read_json(path) if path.exists() else {"status": "unknown", "reason": "audit file missing"}


def discover_baseline_metrics() -> list[dict[str, Any]]:
    """Load existing baseline metric artifacts, if the formal run produced them."""
    result = []
    for path in sorted((ROOT / "results").glob("**/metrics_*.json")):
        try:
            payload = _read_json(path)
        except (OSError, json.JSONDecodeError):
            continue
        payload["source"] = str(path.relative_to(ROOT)).replace("\\", "/")
        result.append(payload)
    return result


def load_formal_strategy_metrics() -> list[dict[str, Any]]:
    """Load the copied stage-five A-D metric artifacts for result display."""
    directory = ROOT / "stage3" / "examples" / "formal_2015_2026" / "results"
    result = []
    for path in sorted(directory.glob("metrics_[A-D].json")):
        payload = _read_json(path)
        payload["source"] = str(path.relative_to(ROOT)).replace("\\", "/")
        result.append(payload)
    return result


def load_formal_nav() -> Any:
    """Return a long DataFrame of A-D NAV curves when the artifacts exist."""
    import pandas as pd

    directory = ROOT / "stage3" / "examples" / "formal_2015_2026" / "results"
    frames = []
    for path in sorted(directory.glob("nav_[A-D].csv")):
        frame = pd.read_csv(path)
        frame["group"] = path.stem[-1]
        frames.append(frame)
    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()


def grouped_records(snapshot: ArchiveSnapshot) -> dict[str, list[dict[str, Any]]]:
    grouped = {group: [] for group in GROUPS}
    for record in snapshot.records:
        group = record.get("group") or record.get("experiment_group")
        if group in grouped:
            grouped[group].append(record)
    return grouped


def latest_record(snapshot: ArchiveSnapshot, group: str) -> dict[str, Any] | None:
    records = grouped_records(snapshot).get(group, [])
    return records[-1] if records else None


def archive_status() -> list[dict[str, Any]]:
    formal = load_formal_metadata()
    offline = load_offline_snapshot()
    baselines = discover_baseline_metrics()
    formal_label = "正式 A-D 决策归档" if offline.mode == "formal_assembled" else "离线 A-D 三周期样例"
    rows = [
        {"batch": "正式历史回测元数据", "status": "verified" if formal.get("backtest_window") else "unknown", "detail": formal.get("backtest_window", {})},
        {"batch": formal_label, "status": "verified" if offline.records else "missing", "detail": offline.summary},
        {"batch": "基准策略正式指标", "status": "verified" if baselines else "unknown", "detail": f"发现 {len(baselines)} 个指标文件"},
        {"batch": "修订批次", "status": "unknown", "detail": "当前仓库未发现可识别的修订归档"},
        {"batch": "消融批次", "status": "unknown", "detail": "当前仓库未发现可识别的消融归档"},
    ]
    # Keep mixed nested dictionaries/lists out of Streamlit's Arrow conversion.
    for row in rows:
        if not isinstance(row["detail"], str):
            row["detail"] = json.dumps(row["detail"], ensure_ascii=False, default=str)
    return rows
