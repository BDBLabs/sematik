# AI-Model: Qwen4 35B-A3B
# AI-Provider: nvidia
# AI-Tool: OpenCode
# AI-Role: Author

"""P1.1 — runner wiring for structural temporal scope and authority (I-16).

Before this increment the runner never populated TemporalContext (every
converted assertion had zero temporal dimensions), Assertion.authority was
never set, and temporal_coverage/temporal_uncertainty_flags were orphaned.
"""

from datetime import date

import pytest
from helpers import approved_mapping, prov

from sematik.compiler import PlanStep, compile_mapping
from sematik.runner import run_conversion
from sematik.temporal import temporal_context_from_row

FIELD_MAP = {"effective_date": "eff", "period": "per"}
ROWS = [
    {"_id": "r1", "APN": "001-002", "eff": "2026-01-15", "per": "2026-Q1"},
    {"_id": "r2", "APN": "001-003", "eff": "", "per": "2026-Q1"},
    {"_id": "r3", "APN": "001-004"},
]


def _plan(mapping):
    # The copy must land on the mapping's target artifact: the lineage
    # assertion reads exactly that key from the conversion output (#27).
    return compile_mapping(
        mapping,
        [PlanStep("copy", {"from": "APN", "to": mapping.target_artifact})],
        demo=True,
    )


def _hook(row):
    return temporal_context_from_row(row, FIELD_MAP)


def _run(rows, mapping, **kwargs):
    return run_conversion(
        rows, _plan(mapping), mapping,
        source_snapshot="synthetic-snapshot",
        domain_pack_version="cpasf@0.1.0",
        engine_version="0.0.1",
        provenance_of=prov,
        **kwargs,
    )


def test_runner_populates_temporal_authority_and_report():
    mapping = approved_mapping()
    run = _run(ROWS, mapping, temporal_of=_hook, demo=True)
    assert (run.converted, run.rejected) == (3, 0)

    first = run.assertions[0]
    assert first.temporal.effective_date == date(2026, 1, 15)
    assert first.temporal.period == "2026-Q1"
    # The mapping's level-6 statement is cited, never invented.
    assert first.authority == "authority statement"

    # r1: eff+per; r2: per only (blank eff stays unknown); r3: neither.
    assert run.temporal_coverage == {"effective_date": 1, "period": 2}
    flagged_ids = {flag["assertion"] for flag in run.temporal_uncertainty}
    # r1 has two dimensions (not flagged); r2 has one (period only) and r3
    # has none — both surface as temporal uncertainty in the run report.
    assert flagged_ids == {run.assertions[1].id, run.assertions[2].id}


def test_no_temporal_hook_is_backward_compatible():
    mapping = approved_mapping()
    run = _run(ROWS, mapping, demo=True)
    assert (run.converted, run.rejected) == (3, 0)
    assert run.temporal_coverage == {}
    # Every assertion carries zero dimensions and is honestly flagged.
    assert len(run.temporal_uncertainty) == 3
    assert all(a.authority == "authority statement" for a in run.assertions)


def test_authority_empty_when_level_six_statement_blank():
    mapping = approved_mapping()
    # Level 6 stays present (structural rule) but records no statement.
    mapping.levels = [lvl for lvl in mapping.levels if lvl.level != 6]
    mapping.add_level(6, "authority", "   ")
    run = _run(ROWS, mapping, demo=True)
    assert run.converted == 3
    assert all(a.authority == "" for a in run.assertions)


def test_unparseable_temporal_rejects_record_not_batch():
    rows = ROWS + [{"_id": "r4", "APN": "001-005", "eff": "not-a-date",
                    "per": "2026-Q1"}]
    run = _run(rows, approved_mapping(), temporal_of=_hook, demo=True)
    assert (run.converted, run.rejected) == (3, 1)
    assert run.converted + run.rejected == run.total_records
    exception = run.exceptions[0]
    assert exception.record_id == "r4"
    assert exception.phase == "temporal"
    assert "ISO date" in exception.reason


def test_unexpected_hook_error_rejects_record_and_keeps_batch():
    def hook(row):
        if row["_id"] == "r2":
            raise RuntimeError("hook bug")
        return _hook(row)

    run = _run(ROWS, approved_mapping(), temporal_of=hook, demo=True)
    assert (run.converted, run.rejected) == (2, 1)
    exception = run.exceptions[0]
    assert exception.record_id == "r2"
    assert exception.phase == "temporal"
    assert "unexpected RuntimeError" in exception.reason


def test_temporal_of_must_be_callable():
    mapping = approved_mapping()
    with pytest.raises(Exception, match="temporal_of must be callable"):
        _run(ROWS, mapping, temporal_of="not-callable", demo=True)


def test_temporal_wiring_preserves_manifest_determinism():
    mapping = approved_mapping()
    run1 = _run(ROWS, mapping, temporal_of=_hook, demo=True)
    run2 = _run(ROWS, mapping, temporal_of=_hook, demo=True)
    assert run1.manifest_hash() == run2.manifest_hash()
    # Determinism also holds across distinct Provenance-free reruns of the
    # same synthetic rows: the manifest binds the same content.
    assert run1.source_digest == run2.source_digest


def test_provenance_still_required_with_temporal_hook():
    mapping = approved_mapping()
    with pytest.raises(Exception, match="provenance_of is required"):
        run_conversion(
            ROWS, _plan(mapping), mapping,
            source_snapshot="s", domain_pack_version="d", engine_version="e",
            provenance_of=None,
            temporal_of=_hook,
            demo=True,
        )
