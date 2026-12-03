"""DeepSeek CNY pricing, API audit log and shared pilot budget guard.

Stage-five live pilot only.  The module freezes the official RMB price list,
estimates the cost of every HTTP attempt, persists a ledger that is shared by
all three pilot intervals and writes one audit line per request.

The estimate is deliberately conservative and is never presented as an
invoice: unknown or failed requests are recorded as *uncertain* cost instead of
zero, and a missing cache-token split is priced as if every prompt token was a
cache miss (an upper bound).

Paths can be overridden for tests:

* ``STAGE5_BUDGET_LIMIT_CNY``  shared budget in CNY (default 20.0)
* ``STAGE5_BUDGET_LEDGER``     ledger JSON path
* ``STAGE5_API_AUDIT``         audit JSONL path
"""

from __future__ import annotations

import json
import os
import threading
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path


BEIJING = timezone(timedelta(hours=8))

PRICING_SOURCE = "https://api-docs.deepseek.com/zh-cn/quick_start/pricing/"
PRICING_EFFECTIVE_DATE = "2026-09-10"

# Official deepseek-flash list price in CNY per 1M tokens.
PRICING_TABLE_CNY_PER_MILLION = {
    "cache_hit": {"peak": 0.04, "off_peak": 0.02},
    "cache_miss": {"peak": 2.00, "off_peak": 1.00},
    "output": {"peak": 8.00, "off_peak": 4.00},
}

PRICING_NOTE = (
    "DeepSeek official CNY list price effective 2026-09-10. Peak hours are "
    "Beijing time Mon-Fri 09:00-12:00 and 14:00-18:00. Chinese statutory "
    "holidays are not modelled; weekdays are conservatively priced as peak."
)

DEFAULT_BUDGET_LIMIT_CNY = 20.0
DEFAULT_LEDGER_PATH = "results/stage5_pilot/budget_ledger.json"
DEFAULT_AUDIT_PATH = "results/stage5_pilot/api_audit.jsonl"

BUDGET_SCHEMA_VERSION = "stage5-budget-v1"


class BudgetExceededError(RuntimeError):
    """Raised before a request when the shared pilot budget is exhausted."""


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[1]


def _resolve_path(env_name: str, default: str) -> Path:
    raw = os.getenv(env_name)
    path = Path(raw) if raw else _repo_root() / default
    return path.resolve()


def beijing_now() -> datetime:
    return datetime.now(BEIJING)


def is_peak_time(moment: datetime | None = None) -> bool:
    """Return ``True`` when DeepSeek peak pricing applies.

    Weekends are off-peak.  Weekdays 09:00-12:00 and 14:00-18:00 Beijing time
    are peak.  Statutory holidays are not modelled, so weekdays are treated as
    peak to avoid understating the bill.
    """

    moment = moment or beijing_now()
    if moment.weekday() >= 5:
        return False
    minutes = moment.hour * 60 + moment.minute
    return 9 * 60 <= minutes < 12 * 60 or 14 * 60 <= minutes < 18 * 60


def pricing_period(moment: datetime | None = None) -> str:
    return "peak" if is_peak_time(moment) else "off_peak"


def price_table(peak: bool) -> dict:
    period = "peak" if peak else "off_peak"
    return {key: values[period] for key, values in PRICING_TABLE_CNY_PER_MILLION.items()}


def estimate_cost_cny(
    cache_hit_tokens: int = 0,
    cache_miss_tokens: int = 0,
    output_tokens: int = 0,
    peak: bool = True,
) -> float:
    """Estimate CNY cost from token counts using the frozen official table."""

    prices = price_table(peak)
    total = (
        float(cache_hit_tokens) * prices["cache_hit"]
        + float(cache_miss_tokens) * prices["cache_miss"]
        + float(output_tokens) * prices["output"]
    ) / 1_000_000.0
    return round(total, 8)


def estimate_prompt_token_upper_bound(system_prompt: str, user_content: str) -> int:
    """Conservative prompt-token upper bound: UTF-8 bytes >= BPE tokens."""

    return len((system_prompt + user_content).encode("utf-8"))


def estimate_reservation_cny(
    prompt_token_upper_bound: int,
    max_output_tokens: int,
    peak: bool = True,
) -> float:
    """Cost reserved before a call, assuming all prompt tokens are misses."""

    return estimate_cost_cny(
        cache_hit_tokens=0,
        cache_miss_tokens=prompt_token_upper_bound,
        output_tokens=max_output_tokens,
        peak=peak,
    )


def write_audit(record: dict, path: str | Path | None = None) -> Path:
    """Append one audit record to the shared JSONL log."""

    if not isinstance(record, dict):
        raise TypeError("audit record must be a dictionary")
    output = Path(path).resolve() if path is not None else _resolve_path(
        "STAGE5_API_AUDIT", DEFAULT_AUDIT_PATH
    )
    output.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(record, ensure_ascii=False, allow_nan=False)
    with output.open("a", encoding="utf-8") as stream:
        stream.write(line + "\n")
        stream.flush()
    return output


def _money(value) -> float:
    return round(float(value), 8)


class BudgetLedger:
    """Persistent, atomic ledger shared by the three pilot intervals.

    The ledger is loaded once per process.  Any reservation left open by a
    previous interrupted process is converted to *uncertain* cost on load, so a
    restart can never reset the accumulated spend to zero.
    """

    def __init__(self, path=None, limit_cny=None):
        self.path = Path(path).resolve() if path is not None else _resolve_path(
            "STAGE5_BUDGET_LEDGER", DEFAULT_LEDGER_PATH
        )
        explicit_limit = limit_cny
        if explicit_limit is None:
            raw = os.getenv("STAGE5_BUDGET_LIMIT_CNY")
            if raw:
                explicit_limit = float(raw)
        if explicit_limit is not None and explicit_limit <= 0:
            raise ValueError("budget limit must be a positive number")

        self._lock = threading.RLock()
        data, existed = self._load()
        stored_limit = float(data["limit_cny"])
        if existed and explicit_limit is not None and abs(stored_limit - float(explicit_limit)) > 1e-9:
            raise RuntimeError(
                "shared pilot budget ledger already exists with limit "
                f"{stored_limit!r} CNY, refusing to change it to {explicit_limit!r} CNY"
            )
        self.limit_cny = float(explicit_limit) if explicit_limit is not None else stored_limit
        data["limit_cny"] = self.limit_cny
        self._data = data
        self._save()

    @staticmethod
    def _empty() -> dict:
        return {
            "schema_version": BUDGET_SCHEMA_VERSION,
            "limit_cny": DEFAULT_BUDGET_LIMIT_CNY,
            "spent_cny": 0.0,
            "uncertain_cny": 0.0,
            "attempts": 0,
            "recovered_interruptions": 0,
            "open_reservations": [],
            "pricing_source": PRICING_SOURCE,
            "pricing_effective_date": PRICING_EFFECTIVE_DATE,
            "pricing_note": PRICING_NOTE,
            "updated_at": beijing_now().isoformat(),
        }

    def _load(self) -> tuple[dict, bool]:
        if not self.path.exists():
            return self._empty(), False
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            raise RuntimeError(
                f"shared pilot budget ledger is unreadable ({self.path}): {error}; "
                "refusing to reset the budget to zero"
            ) from None
        if not isinstance(data, dict) or data.get("schema_version") != BUDGET_SCHEMA_VERSION:
            raise RuntimeError(
                f"unsupported budget ledger schema in {self.path}; refusing to reset the budget"
            )
        # A previous process may have died between reserve() and settle().
        open_items = list(data.get("open_reservations") or [])
        if open_items:
            recovered = sum(_money(item.get("amount_cny", 0.0)) for item in open_items)
            data["uncertain_cny"] = _money(data.get("uncertain_cny", 0.0) + recovered)
            data["recovered_interruptions"] = int(data.get("recovered_interruptions", 0)) + len(
                open_items
            )
            data["open_reservations"] = []
            data["updated_at"] = beijing_now().isoformat()
        return data, True

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._data["updated_at"] = beijing_now().isoformat()
        temp = self.path.with_name(self.path.name + ".tmp")
        temp.write_text(
            json.dumps(self._data, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
            encoding="utf-8",
        )
        os.replace(temp, self.path)

    def _reserved(self) -> float:
        return sum(_money(item.get("amount_cny", 0.0)) for item in self._data["open_reservations"])

    def snapshot(self) -> dict:
        with self._lock:
            reserved = self._reserved()
            spent = _money(self._data["spent_cny"])
            uncertain = _money(self._data["uncertain_cny"])
            committed = _money(spent + uncertain + reserved)
            return {
                "path": str(self.path),
                "schema_version": self._data["schema_version"],
                "limit_cny": _money(self.limit_cny),
                "spent_cny": spent,
                "uncertain_cny": uncertain,
                "reserved_cny": _money(reserved),
                "committed_cny": committed,
                "remaining_cny": _money(max(0.0, self.limit_cny - committed)),
                "attempts": int(self._data.get("attempts", 0)),
                "recovered_interruptions": int(self._data.get("recovered_interruptions", 0)),
                "pricing_source": PRICING_SOURCE,
                "pricing_effective_date": PRICING_EFFECTIVE_DATE,
            }

    def reserve(self, amount_cny: float, label: str = "") -> str:
        """Reserve budget before an HTTP attempt and return its reservation id."""

        amount = _money(amount_cny)
        if amount < 0:
            raise ValueError("reservation amount must not be negative")
        with self._lock:
            committed = _money(
                self._data["spent_cny"] + self._data["uncertain_cny"] + self._reserved()
            )
            if committed + amount > self.limit_cny + 1e-12:
                raise BudgetExceededError(
                    "stage-five pilot shared budget exhausted before request: "
                    f"committed={committed:.8f} CNY, next reservation={amount:.8f} CNY, "
                    f"limit={self.limit_cny:.2f} CNY; the run has been stopped"
                )
            reservation_id = uuid.uuid4().hex
            self._data["open_reservations"].append({
                "id": reservation_id,
                "amount_cny": amount,
                "label": label,
                "created_at": beijing_now().isoformat(),
            })
            self._data["attempts"] = int(self._data.get("attempts", 0)) + 1
            self._save()
            return reservation_id

    def settle(
        self,
        reservation_id: str,
        actual_cost_cny=None,
        uncertain: bool = False,
        status: str = "ok",
    ) -> dict:
        """Settle a reservation; unknown cost is recorded as uncertain, never zero."""

        with self._lock:
            matched = None
            remaining = []
            for item in self._data["open_reservations"]:
                if matched is None and item.get("id") == reservation_id:
                    matched = item
                else:
                    remaining.append(item)
            self._data["open_reservations"] = remaining

            if actual_cost_cny is None:
                amount = _money(matched.get("amount_cny", 0.0)) if matched else 0.0
                uncertain = True
            else:
                amount = _money(actual_cost_cny)

            if uncertain:
                self._data["uncertain_cny"] = _money(self._data["uncertain_cny"] + amount)
            else:
                self._data["spent_cny"] = _money(self._data["spent_cny"] + amount)
            self._save()
            snapshot = self.snapshot()
            snapshot["settled_cny"] = amount
            snapshot["settled_uncertain"] = bool(uncertain)
            snapshot["status"] = status
            return snapshot
