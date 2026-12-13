"""Temporal Knowledge Graph helpers (WP-30.5).

Pure functions. No database access. Unknown times stay None (never replaced by now).
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

# Interval is half-open [valid_from, valid_to) by default.


@dataclass
class TimeInterval:
    valid_from: datetime | None
    valid_to: datetime | None  # None = open-ended

    def is_valid_at(self, as_of: datetime) -> bool:
        if self.valid_from is not None and as_of < self.valid_from:
            return False
        if self.valid_to is not None and as_of >= self.valid_to:
            return False
        return True


def _to_aware(dt: Any) -> datetime | None:
    if dt is None:
        return None
    if isinstance(dt, datetime):
        if dt.tzinfo is None:
            # assume UTC but mark as naive-unknown? Keep as-is UTC.
            return dt.replace(tzinfo=UTC)
        return dt
    # string: try ISO
    if isinstance(dt, str):
        s = dt.strip()
        if not s:
            return None
        try:
            # handle trailing Z
            if s.endswith("Z"):
                s = s[:-1] + "+00:00"
            parsed = datetime.fromisoformat(s)
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=UTC)
            return parsed
        except ValueError:
            return None
    return None


def make_interval(valid_from: Any, valid_to: Any) -> TimeInterval:
    return TimeInterval(_to_aware(valid_from), _to_aware(valid_to))


def interval_valid(valid_from: Any, valid_to: Any) -> bool:
    """Return False if interval is invalid (end before start)."""
    vf = _to_aware(valid_from)
    vt = _to_aware(valid_to)
    if vf is not None and vt is not None and vt < vf:
        return False
    return True


def overlaps(a: TimeInterval, b: TimeInterval) -> bool:
    # half-open overlap
    a_from = a.valid_from or datetime.min.replace(tzinfo=UTC)
    a_to = a.valid_to or datetime.max.replace(tzinfo=UTC)
    b_from = b.valid_from or datetime.min.replace(tzinfo=UTC)
    b_to = b.valid_to or datetime.max.replace(tzinfo=UTC)
    return a_from < b_to and b_from < a_to


def _get_attr(obj: Any, *names: str) -> Any:
    for n in names:
        if isinstance(obj, dict):
            if n in obj:
                return obj[n]
        else:
            v = getattr(obj, n, None)
            if v is not None:
                return v
    return None


def point_in_time_select(
    items: Iterable[Any],
    *,
    valid_as_of: Any = None,
    known_as_of: Any = None,
) -> list[Any]:
    """Select items valid at valid_as_of and known by known_as_of.

    - valid_as_of: filter by item valid interval.
    - known_as_of: filter by transaction/system time (created_at or system_from/recorded_at).
      Items with unknown transaction time are INCLUDED only if known_as_of is None
      (conservative: unknown knowledge time cannot be placed in the past).
    """
    v_as = _to_aware(valid_as_of) if valid_as_of is not None else None
    k_as = _to_aware(known_as_of) if known_as_of is not None else None

    out = []
    for item in items:
        vf = _get_attr(item, "valid_from", "valid_from")
        vt = _get_attr(item, "valid_to", "valid_to")
        if v_as is not None:
            iv = TimeInterval(_to_aware(vf), _to_aware(vt))
            if not iv.is_valid_at(v_as):
                continue
        # transaction/knowledge time
        txn = _get_attr(item, "system_from", "recorded_at", "created_at", "ingested_at")
        if k_as is not None:
            txn_dt = _to_aware(txn)
            if txn_dt is None:
                # unknown knowledge time: exclude when filtering by known_as_of
                continue
            if txn_dt > k_as:
                continue
        out.append(item)
    return out