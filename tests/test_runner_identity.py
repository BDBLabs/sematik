# AI-Model: Qwen4 35B-A3B
# AI-Provider: nvidia
# AI-Tool: OpenCode
# AI-Role: Author

"""Runner identity wiring (ADR-0024 §7.2/§8/§9) and fingerprint v2."""

from __future__ import annotations

from datetime import date

import pytest
from helpers import approved_mapping, prov

from sematik.compiler import CompilationError, PlanStep, compile_mapping
from sematik.identity import (
    IdentityConflictError,
    IdentityRegistryError,
    IdentityResolution,
)
from sematik.model import Assertion, TemporalContext
from sematik.runner import run_conversion

CEN_X = "cen_" + "x" * 32
REL_X = "rel_" + "y" * 32
ROWS = [
    {"_id": "r1", "APN": "001-002"},
    {"_id": "r2", "APN": "001-003"},
]


def _plan(mapping):
    return compile_mapping(
        mapping, [PlanStep("copy", {"from": "APN", "to": mapping.target_artifact})],
        demo=True,
    )


def _resolution(sid: str, *, created: bool) -> IdentityResolution:
    return IdentityResolution(
        source_identity_id=sid,
        source_namespace="default",
        source_system="legacy",
        source_key="?",
        canonical_entity_id=CEN_X,
        relationship_id=REL_X,
        strategy="auto-initial",
        confidence=None,
        decision_event_id="evt_" + sid[-8:],
        created=created,
    )


class _StubRegistry:
    """Registry stub exercising runner-level contract semantics."""

    def __init__(self, *, conflict_keys=(), fail_keys=(), fail_with=IdentityRegistryError):
        self.conflict_keys = set(conflict_keys)
        self.fail_keys = set(fail_keys)
        self.fail_with = fail_with
        self.calls = []

    def register_source(self, *, source_namespace, source_system, source_key):
        self.calls.append((source_namespace, source_system, source_key))
        if source_key in self.conflict_keys:
            raise IdentityConflictError("competing decision")
        if source_key in self.fail_keys:
            raise self.fail_with("store down")
        return _resolution(f"sid_{source_key}", created=source_key not in
                           {c[2] for c in self.calls[:-1]})


def test_identity_details_and_assertion_binding():
    mapping = approved_mapping()
    registry = _StubRegistry()
    run = run_conversion(
        ROWS, _plan(mapping), mapping,
        source_snapshot="s", domain_pack_version="d", engine_version="e",
        provenance_of=prov,
        identity_registry=registry,
        source_namespace="default",
        demo=True,
    )
    assert (run.converted, run.rejected) == (2, 0)
    assert run.identity_registered == 2
    assert run.identity_resolved == 0
    assert len(run.identity_details) == 2
    detail = run.identity_details[0]
    assert detail["record_id"] == "r1"
    assert detail["source_namespace"] == "default"
    assert detail["canonical_entity_id"] == CEN_X
    assert detail["created"] is True
    # Every converted assertion carries the governed canonical identity.
    assert all(a.canonical_identity == CEN_X for a in run.assertions)
    # The registry was consulted per record with the run namespace.
    assert registry.calls[0][:2] == ("default", "legacy")


def test_identity_resolved_counts_repeats():
    mapping = approved_mapping()

    class _RepeatRegistry(_StubRegistry):
        def register_source(self, *, source_namespace, source_system, source_key):
            self.calls.append((source_namespace, source_system, source_key))
            seen = any(c[2] == source_key for c in self.calls[:-1])
            return _resolution(f"sid_{source_key}", created=not seen)

    registry = _RepeatRegistry()
    # The third row repeats r1's source identity (_id is the source key),
    # so it resolves instead of registering.
    rows = [dict(ROWS[0]), dict(ROWS[1]), {"_id": "r1", "APN": "001-009"}]
    run = run_conversion(
        rows, _plan(mapping), mapping,
        source_snapshot="s", domain_pack_version="d", engine_version="e",
        provenance_of=prov, identity_registry=registry,
        source_namespace="default", demo=True,
    )
    assert run.converted == 3
    assert run.identity_registered == 2
    assert run.identity_resolved == 1


def test_identity_conflict_rejects_record_and_preserves_accounting():
    mapping = approved_mapping()
    registry = _StubRegistry(conflict_keys={"r2"})
    run = run_conversion(
        ROWS, _plan(mapping), mapping,
        source_snapshot="s", domain_pack_version="d", engine_version="e",
        provenance_of=prov, identity_registry=registry,
        source_namespace="default", demo=True,
    )
    assert (run.converted, run.rejected) == (1, 1)
    assert run.converted + run.rejected == run.total_records
    exception = run.exceptions[0]
    assert exception.record_id == "r2"
    assert exception.phase == "identity"
    assert "competing" in exception.reason
    assert run.identity_details[0]["record_id"] == "r1"


def test_identity_infrastructure_failure_aborts_the_run():
    mapping = approved_mapping()
    registry = _StubRegistry(fail_keys={"r1"})
    with pytest.raises(IdentityRegistryError, match="store down"):
        run_conversion(
            ROWS, _plan(mapping), mapping,
            source_snapshot="s", domain_pack_version="d", engine_version="e",
            provenance_of=prov, identity_registry=registry,
            source_namespace="default", demo=True,
        )


def test_namespace_required_when_registry_configured():
    mapping = approved_mapping()
    registry = _StubRegistry()
    with pytest.raises(CompilationError, match="source_namespace is required"):
        run_conversion(
            ROWS, _plan(mapping), mapping,
            source_snapshot="s", domain_pack_version="d", engine_version="e",
            provenance_of=prov, identity_registry=registry,
            source_namespace=None, demo=True,
        )
    with pytest.raises(CompilationError, match="control characters"):
        run_conversion(
            ROWS, _plan(mapping), mapping,
            source_snapshot="s", domain_pack_version="d", engine_version="e",
            provenance_of=prov, identity_registry=registry,
            source_namespace="bad\nnamespace", demo=True,
        )
    assert registry.calls == []  # refused before any record processing


def test_without_registry_assertions_carry_empty_identity():
    mapping = approved_mapping()
    run = run_conversion(
        ROWS, _plan(mapping), mapping,
        source_snapshot="s", domain_pack_version="d", engine_version="e",
        provenance_of=prov, demo=True,
    )
    assert run.converted == 2
    assert run.identity_registered == 0 and run.identity_resolved == 0
    assert run.identity_details == []
    assert all(a.canonical_identity == "" for a in run.assertions)


# ---------------------------------------------------------------------------
# assertion-fingerprint-v2 (ADR-0024 §8, D1)
# ---------------------------------------------------------------------------


def _assertion(**kwargs):
    return Assertion(concept="c", value=1, **kwargs)


def test_fingerprint_v2_binds_canonical_identity():
    with_identity = _assertion(canonical_identity=CEN_X)
    without = _assertion()
    assert with_identity.fingerprint() != without.fingerprint()
    # Determinism: identical content (different random ids) → identical hash.
    twin = _assertion(canonical_identity=CEN_X)
    assert with_identity.fingerprint() == twin.fingerprint()
    assert with_identity.id != twin.id


def test_fingerprint_v2_binds_temporal_and_authority():
    base = _assertion(canonical_identity=CEN_X)
    temporal = _assertion(canonical_identity=CEN_X,
                          temporal=TemporalContext(effective_date=date(2026, 1, 15)))
    authority = _assertion(canonical_identity=CEN_X, authority="RTC-110")
    assert base.fingerprint() != temporal.fingerprint()
    assert base.fingerprint() != authority.fingerprint()
    assert temporal.fingerprint() != authority.fingerprint()


def test_fingerprint_v2_is_versioned_in_payload():
    import hashlib
    import json

    a = _assertion(canonical_identity=CEN_X)
    payload = json.dumps(
        {"version": "assertion-fingerprint-v2", "concept": a.concept,
         "value": a.value, "units": a.units, "datatype": a.datatype,
         "provenance": a.provenance.ref(), "derivation": a.derivation.value,
         "canonical_identity": a.canonical_identity,
         "temporal": {}, "authority": a.authority},
        sort_keys=True, default=str)
    assert a.fingerprint() == hashlib.sha256(payload.encode()).hexdigest()[:16]


def test_manifest_binds_identity_through_fingerprints():
    mapping = approved_mapping()
    registry = _StubRegistry()
    run_a = run_conversion(
        ROWS, _plan(mapping), mapping,
        source_snapshot="s", domain_pack_version="d", engine_version="e",
        provenance_of=prov, identity_registry=registry,
        source_namespace="default", demo=True,
    )
    run_b = run_conversion(
        ROWS, _plan(mapping), mapping,
        source_snapshot="s", domain_pack_version="d", engine_version="e",
        provenance_of=prov, demo=True,
    )
    # Same rows/plan, but only run_a binds canonical identity: the manifests
    # must differ (identity is inside fingerprint integrity, not outside it).
    assert run_a.manifest_hash() != run_b.manifest_hash()
    # Determinism: identical governed inputs → identical manifest.
    registry2 = _StubRegistry()
    run_c = run_conversion(
        ROWS, _plan(mapping), mapping,
        source_snapshot="s", domain_pack_version="d", engine_version="e",
        provenance_of=prov, identity_registry=registry2,
        source_namespace="default", demo=True,
    )
    assert run_a.manifest_hash() == run_c.manifest_hash()


# ---------------------------------------------------------------------------
# Review-remediation regressions (Flint v1.1 findings F2/F4, 2026-12-28)
# ---------------------------------------------------------------------------


def test_fingerprint_v2_rejects_malformed_temporal_values():
    """F2: a type-mismatched temporal dimension fails closed; it can never
    silently hash as its canonical ISO form."""
    with pytest.raises(ValueError, match="requires a date"):
        _assertion(
            temporal=TemporalContext(effective_date="2026-01-15")
        ).fingerprint()
    with pytest.raises(ValueError, match="requires a datetime"):
        _assertion(
            temporal=TemporalContext(transaction_date=date(2026, 1, 15))
        ).fingerprint()
    with pytest.raises(ValueError, match="requires a string"):
        _assertion(temporal=TemporalContext(period=2026)).fingerprint()
    # Typed values still hash deterministically.
    a = _assertion(temporal=TemporalContext(effective_date=date(2026, 1, 15)))
    b = _assertion(temporal=TemporalContext(effective_date=date(2026, 1, 15)))
    assert a.fingerprint() == b.fingerprint()


def test_execution_rejected_record_has_no_identity_detail():
    """F4: identity reporting is per converted record (§9); a record rejected
    after the identity step keeps its ledger decision but does not inflate
    the run report."""
    mapping = approved_mapping()
    plan = compile_mapping(
        mapping,
        [PlanStep("derive_sum", {"parts": ["LNDVAL"],
                                 "to": mapping.target_artifact})],
        demo=True,
    )
    registry = _StubRegistry()
    run = run_conversion(
        [{"_id": "r1"}], plan, mapping,  # no LNDVAL: execution rejects
        source_snapshot="s", domain_pack_version="d", engine_version="e",
        provenance_of=prov, identity_registry=registry,
        source_namespace="default", demo=True,
    )
    assert run.rejected == 1 and run.converted == 0
    assert run.exceptions[0].phase == "execution"
    # The registry was consulted, but the run report stays empty.
    assert registry.calls
    assert run.identity_details == []
    assert run.identity_registered == 0
    assert run.identity_resolved == 0
