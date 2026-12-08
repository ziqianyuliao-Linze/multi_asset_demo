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


def _load_cycle_records(directory: Path) -> list[dict[str, Any]]:
    records = []
    for path in sorted(directory.glob("cycle_*_*.json")):
        records.append(_read_json(path))
    return records


@dataclass(frozen=True)
class ArchiveSnapshot:
    mode: str
    summary: dict[str, Any]
    records: list[dict[str, Any]]
    source: str


def load_offline_snapshot() -> ArchiveSnapshot:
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
    rows = [
        {"batch": "正式历史回测元数据", "status": "verified" if formal.get("backtest_window") else "unknown", "detail": formal.get("backtest_window", {})},
        {"batch": "离线 A-D 三周期样例", "status": "verified" if offline.records else "missing", "detail": offline.summary},
        {"batch": "基准策略正式指标", "status": "verified" if baselines else "unknown", "detail": f"发现 {len(baselines)} 个指标文件"},
        {"batch": "修订批次", "status": "unknown", "detail": "当前仓库未发现可识别的修订归档"},
        {"batch": "消融批次", "status": "unknown", "detail": "当前仓库未发现可识别的消融归档"},
    ]
    # Keep mixed nested dictionaries/lists out of Streamlit's Arrow conversion.
    for row in rows:
        if not isinstance(row["detail"], str):
            row["detail"] = json.dumps(row["detail"], ensure_ascii=False, default=str)
    return rows
