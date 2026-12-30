"""Temporal context — distinct dimensions are detectable, not flattened (§9).

This is a structural layer: it characterizes assertions by which temporal
dimensions are present and flags uncertainty. Full reconstruction (§10) is
future work.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable
from datetime import UTC, date, datetime

from .model import TemporalContext

DIMENSION_FIELDS = [
    "effective_date", "transaction_date", "system_recorded_date",
    "observation_date", "filing_date", "period",
]
DATE_DIMENSIONS = frozenset({"effective_date", "observation_date"})
DATETIME_DIMENSIONS = frozenset({
    "transaction_date", "system_recorded_date", "filing_date",
})


def validate_temporal_field_map(field_map: dict[str, str]) -> None:
    """Reject dimension names outside the structural layer up front."""
    for dim in field_map:
        if dim not in DIMENSION_FIELDS:
            raise ValueError(f"unknown temporal dimension {dim!r}")


def temporal_context_from_row(row: dict, field_map: dict[str, str]) -> TemporalContext:
    """Build a TemporalContext from explicit source-row fields.

    ``field_map`` maps structural temporal dimensions to source-row keys.
    Accepts ``date``/``datetime`` objects or ISO-8601 strings; naive
    datetimes are interpreted as UTC. A missing key, ``None`` or an
    empty/blank string leaves the dimension unset (an honest unknown that
    ``temporal_uncertainty_flags`` surfaces). A present-but-unparseable or
    wrong-typed value raises ``ValueError``: the caller explicitly declared
    that row field to carry the dimension, so a junk value is a record-level
    integrity failure (the runner rejects the record) rather than a silent
    default.
    """
    validate_temporal_field_map(field_map)
    values: dict[str, object] = {}
    for dim, key in field_map.items():
        if not isinstance(key, str) or not key:
            raise ValueError(f"temporal dimension {dim!r} needs a non-empty row key")
        if key not in row:
            continue
        value = row[key]
        if value is None or (isinstance(value, str) and not value.strip()):
            continue
        if dim in DATE_DIMENSIONS:
            values[dim] = _parse_date(dim, value)
        elif dim in DATETIME_DIMENSIONS:
            values[dim] = _parse_datetime(dim, value)
        else:  # period
            if not isinstance(value, str):
                raise ValueError(
                    f"temporal dimension {dim!r} requires a string, "
                    f"got {type(value).__name__}")
            values[dim] = value.strip()
    return TemporalContext(**values)


def _parse_date(dim: str, value) -> date:
    if isinstance(value, datetime):
        # Uniform ValueError (not TypeError): a datetime in a date
        # dimension is a record-level temporal integrity failure the
        # runner rejects, not a programming error.
        raise ValueError(  # noqa: TRY004
            f"temporal dimension {dim!r} requires a date, got datetime")
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        try:
            return date.fromisoformat(value.strip())
        except ValueError:
            raise ValueError(
                f"temporal dimension {dim!r} is not an ISO date: {value!r}") from None
    raise ValueError(
        f"temporal dimension {dim!r} has unsupported type {type(value).__name__}")


def _parse_datetime(dim: str, value) -> datetime:
    parsed: datetime | None = None
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value.strip())
        except ValueError:
            raise ValueError(
                f"temporal dimension {dim!r} is not an ISO datetime: {value!r}") from None
    if parsed is None:
        raise ValueError(
            f"temporal dimension {dim!r} has unsupported type {type(value).__name__}")
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=UTC)
    return parsed


def temporal_coverage(assertions: Iterable) -> dict[str, int]:
    counts: Counter = Counter()
    for a in assertions:
        for dim in DIMENSION_FIELDS:
            v = getattr(a.temporal, dim, None)
            if v not in (None, ""):
                counts[dim] += 1
    return dict(counts)


def temporal_uncertainty_flags(assertions: Iterable) -> list[dict]:
    """Flag assertions carrying <=1 known temporal dimension: their temporal
    semantics are effectively unknown and must surface in the run report."""
    flags = []
    for a in assertions:
        known = a.temporal.known_dimensions()
        if len(known) <= 1:
            flags.append({"assertion": a.id, "concept": a.concept,
                          "known_dimensions": known,
                          "reason": "<=1 temporal dimension recorded"})
    return flags
