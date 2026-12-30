from datetime import UTC, date, datetime

import pytest

from sematik.model import Assertion, TemporalContext
from sematik.temporal import (
    temporal_context_from_row,
    temporal_coverage,
    temporal_uncertainty_flags,
    validate_temporal_field_map,
)


def test_coverage_counts_dimensions():
    a = Assertion(concept="x", value=1,
                  temporal=TemporalContext(effective_date=date(2026, 1, 1), period="2026"))
    assert temporal_coverage([a]) == {"effective_date": 1, "period": 1}


def test_uncertainty_flag_when_sparse():
    a = Assertion(concept="x", value=1, temporal=TemporalContext(effective_date=date(2026, 1, 1)))
    flags = temporal_uncertainty_flags([a])
    assert len(flags) == 1 and flags[0]["known_dimensions"] == ["effective_date"]


# ---------------------------------------------------------------------------
# P1.1 — strict row-field parsing for the structural temporal layer
# ---------------------------------------------------------------------------


def test_parse_accepts_iso_dates_and_datetimes():
    row = {
        "eff": "2026-01-15",
        "txn": "2026-01-15T10:30:00Z",
        "offset": "2026-01-15T10:30:00+00:00",
        "naive": "2026-01-15T10:30:00",
        "per": " 2026-Q1 ",
    }
    ctx = temporal_context_from_row(row, {
        "effective_date": "eff", "transaction_date": "txn",
        "system_recorded_date": "offset", "filing_date": "naive",
        "period": "per",
    })
    assert ctx.effective_date == date(2026, 1, 15)
    assert ctx.transaction_date == datetime(2026, 1, 15, 10, 30, tzinfo=UTC)
    assert ctx.system_recorded_date == datetime(2026, 1, 15, 10, 30, tzinfo=UTC)
    # Naive datetimes are interpreted as UTC, never left ambiguous.
    assert ctx.filing_date == datetime(2026, 1, 15, 10, 30, tzinfo=UTC)
    assert ctx.period == "2026-Q1"
    assert ctx.known_dimensions() == [
        "effective_date", "transaction_date", "system_recorded_date",
        "filing_date", "period",
    ]


def test_parse_accepts_native_objects():
    row = {"eff": date(2026, 1, 15),
           "txn": datetime(2026, 1, 15, 10, 30, tzinfo=UTC)}
    ctx = temporal_context_from_row(row, {"effective_date": "eff",
                                          "transaction_date": "txn"})
    assert ctx.effective_date == date(2026, 1, 15)
    assert ctx.transaction_date == datetime(2026, 1, 15, 10, 30, tzinfo=UTC)


def test_missing_none_and_blank_values_stay_unknown():
    row = {"eff": None, "per": "", "blank": "   ", "absent_key": "x"}
    ctx = temporal_context_from_row(row, {
        "effective_date": "eff", "period": "per", "observation_date": "blank",
        "filing_date": "no_such_key",
    })
    assert ctx.known_dimensions() == []


@pytest.mark.parametrize("value", [
    "not-a-date", "2026-13-45", 20260115, True,
])
def test_present_but_unparseable_date_is_rejected(value):
    with pytest.raises(ValueError, match="effective_date"):
        temporal_context_from_row({"eff": value}, {"effective_date": "eff"})


def test_datetime_for_date_dimension_is_rejected():
    with pytest.raises(ValueError, match="requires a date"):
        temporal_context_from_row(
            {"eff": datetime(2026, 1, 15, 10, 30)}, {"effective_date": "eff"})


def test_date_for_datetime_dimension_is_rejected():
    with pytest.raises(ValueError, match="unsupported type"):
        temporal_context_from_row(
            {"txn": date(2026, 1, 15)}, {"transaction_date": "txn"})


def test_period_must_be_nonempty_string():
    with pytest.raises(ValueError, match="requires a string"):
        temporal_context_from_row({"per": 2026}, {"period": "per"})


def test_unknown_dimension_is_rejected_up_front():
    validate_temporal_field_map({"effective_date": "eff"})
    with pytest.raises(ValueError, match="unknown temporal dimension 'birth_date'"):
        validate_temporal_field_map({"birth_date": "eff"})
    with pytest.raises(ValueError, match="unknown temporal dimension"):
        temporal_context_from_row({"eff": "2026-01-15"}, {"birth_date": "eff"})


def test_empty_field_map_yields_empty_context():
    assert temporal_context_from_row({"anything": 1}, {}).known_dimensions() == []
