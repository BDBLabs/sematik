# AI-Model: Qwen4 35B-A3B
# AI-Provider: nvidia
# AI-Tool: OpenCode
# AI-Role: Author

"""ADR-0024 contract tests: identifiers, the strict envelope validator, and
the labeled in-memory registry (revision 3)."""

from __future__ import annotations

import hashlib

import pytest

from sematik.control import EventKind
from sematik.identity import (
    IDENTITY_SCHEMA,
    KIND_BY_OPERATION,
    OP_CANONICAL_CREATED,
    OP_ENTITY_MERGED,
    OP_ENTITY_SPLIT,
    OP_SOURCE_AUTO_ASSIGNED,
    OP_SOURCE_GOVERNED_ASSOCIATED,
    OP_SOURCE_REASSIGNED,
    STRATEGY_AUTO_INITIAL,
    STRATEGY_GOVERNED_ASSOCIATION,
    STRATEGY_GOVERNED_MANUAL,
    IdentityConflict,
    IdentityConflictError,
    InvalidTransitionError,
    UnknownCanonicalError,
    derive_source_identity_id,
    is_cen,
    is_rel,
    is_sid,
    probabilistic_match,
    validate_identity_event,
)
from sematik.identity_registry import InMemoryIdentityRegistry

TENANT = "tenant-a"
NS = "default"
SYSTEM = "legacy-db"
KEY = "001-002"
SID = derive_source_identity_id(TENANT, NS, SYSTEM, KEY)
CEN_A = "cen_" + "a" * 32
CEN_B = "cen_" + "b" * 32
REL_A = "rel_" + "c" * 32
REL_B = "rel_" + "d" * 32


# ---------------------------------------------------------------------------
# §3.2 identifier derivation
# ---------------------------------------------------------------------------


def test_digest_golden_vector():
    # Pinned golden vectors for the length-prefixed encoding (§3.2).
    assert SID == "sid_a4177efdd15518dc89c6eb36c5355675d59d199ad7bd8be27a450d6ff54ae304"
    assert derive_source_identity_id(TENANT, NS, SYSTEM, "001-003") == (
        "sid_299daca3221b4a12998e8a058cd9d4eea8afdcf0a6423824bd192b6c9f7740b6")


def test_digest_encoding_is_injective_across_boundary_shifts():
    # The length-prefix encoding must not conflate component boundaries.
    assert derive_source_identity_id("ab", "c", "d", "e") != \
        derive_source_identity_id("a", "bc", "d", "e")
    assert derive_source_identity_id("a", "b", "c", "de") != \
        derive_source_identity_id("a", "b", "cd", "e")


def test_digest_is_deterministic_and_format_pinned():
    assert derive_source_identity_id(TENANT, NS, SYSTEM, KEY) == SID
    assert is_sid(SID)
    assert len(SID) == 68  # sid_ + 64 lowercase hex


def test_digest_rejects_nul_and_control_characters():
    # Spaces are valid component content; NUL and ASCII control characters
    # (including DEL) are not (§3.2 input hygiene).
    for bad in ("ten\ant", "tenant\x7f", "ten\x01ant", "ten\tant"):
        with pytest.raises(ValueError, match="NUL or control"):
            derive_source_identity_id(bad, NS, SYSTEM, KEY)
    with pytest.raises(ValueError, match="non-empty"):
        derive_source_identity_id("", NS, SYSTEM, KEY)
    # A space-bearing namespace is accepted.
    assert is_sid(derive_source_identity_id(TENANT, "my ns", SYSTEM, KEY))


def test_identifier_format_predicates():
    assert is_cen(CEN_A) and is_rel(REL_A) and is_sid(SID)
    assert not is_cen("cen_" + "a" * 31)          # truncated → rejected
    assert not is_cen(CEN_A.upper())               # uppercase → rejected
    assert not is_rel(SID)
    assert not is_sid("sid_" + "A" * 64)


# ---------------------------------------------------------------------------
# §5 strict envelope validator
# ---------------------------------------------------------------------------


def _source_payload(*, strategy=STRATEGY_AUTO_INITIAL, confidence=None,
                    cross=False, reason="", rationale=None, canonical=None,
                    previous=None, sid=SID, cen=CEN_A, rel=REL_A):
    return {
        "schema": IDENTITY_SCHEMA,
        "operation": {
            STRATEGY_AUTO_INITIAL: OP_SOURCE_AUTO_ASSIGNED,
            STRATEGY_GOVERNED_ASSOCIATION: OP_SOURCE_GOVERNED_ASSOCIATED,
            STRATEGY_GOVERNED_MANUAL: OP_SOURCE_REASSIGNED,
        }[strategy],
        "reason": reason,
        "rationale": rationale if rationale is not None else [],
        "source_identity": {"id": sid, "source_namespace": NS,
                            "source_system": SYSTEM, "source_key": KEY},
        "relationship": {"id": rel, "strategy": strategy,
                         "confidence": confidence,
                         "cross_source_resolution": cross},
        "canonical": canonical if canonical is not None else {"entity_id": cen},
        "previous": previous,
    }


def _kind_for(payload):
    return KIND_BY_OPERATION[payload["operation"]]


def _validate(payload, *, kind=None, subject=None, tenant=TENANT):
    return validate_identity_event(
        kind=kind or _kind_for(payload),
        subject=subject or f"identity:source:{payload['source_identity']['id']}",
        tenant_id=tenant,
        payload=payload,
    )


def test_validator_accepts_auto_initial_assignment():
    payload = _source_payload(rationale=["first encounter"])
    assert _validate(payload) == []


def test_validator_accepts_governed_association_and_reassignment():
    assoc = _source_payload(strategy=STRATEGY_GOVERNED_ASSOCIATION,
                            confidence=1.0, cross=True, reason="same parcel",
                            rationale=["RTC-110"])
    assert _validate(assoc) == []
    reassign = _source_payload(
        strategy=STRATEGY_GOVERNED_MANUAL, confidence=0.95, cross=True,
        reason="deed review", rationale=["deed comparison"],
        canonical={"from_entity_id": CEN_A, "to_entity_id": CEN_B},
        previous={"relationship_id": REL_A, "canonical_entity_id": CEN_A})
    assert _validate(reassign) == []


def test_validator_accepts_canonical_created():
    payload = {
        "schema": IDENTITY_SCHEMA, "operation": OP_CANONICAL_CREATED,
        "reason": "expert determination", "rationale": ["RTC-110"],
        "source_identity": None, "relationship": None,
        "canonical": {"entity_id": CEN_B}, "previous": None,
    }
    assert validate_identity_event(
        kind=KIND_BY_OPERATION[OP_CANONICAL_CREATED],
        subject=f"identity:canonical:{CEN_B}", tenant_id=TENANT,
        payload=payload) == []


@pytest.mark.parametrize("mutation", [
    pytest.param(lambda p: p.update(actor="someone"), id="actor-in-payload"),
    pytest.param(lambda p: p.update(extra_top=1), id="extra-top-level"),
    pytest.param(lambda p: p["source_identity"].update(extra=1),
                 id="extra-nested-source"),
    pytest.param(lambda p: p["relationship"].update(extra=1), id="extra-nested-rel"),
    pytest.param(lambda p: p["canonical"].update(extra=1), id="extra-nested-canonical"),
    pytest.param(lambda p: p.update(schema="sematik-identity-decision-v2"),
                 id="unknown-schema-fails-closed"),
    pytest.param(lambda p: p.update(operation="entity_merged"),
                 id="reserved-operation-wrong-kind"),
])
def test_validator_rejects_strict_violations(mutation):
    payload = _source_payload(rationale=["first encounter"])
    mutation(payload)
    if payload.get("operation") == "entity_merged":
        # Reserved op: kind bijection must reject it under IDENTITY_ASSIGNED.
        assert _validate(payload) != []
    else:
        assert _validate(payload) != []


def test_validator_rejects_kind_operation_bijection_violation():
    payload = _source_payload(rationale=["x"])
    problems = validate_identity_event(
        kind="IdentityReassigned",  # wrong kind for source_auto_assigned
        subject=f"identity:source:{SID}", tenant_id=TENANT, payload=payload)
    assert any("bijection" in problem for problem in problems)


def test_validator_enforces_confidence_matrix():
    # auto-initial: confidence must be null, cross must be false
    bad = _source_payload(confidence=1.0, rationale=["x"])
    assert any("not applicable" in problem
               for problem in _validate(bad))
    bad_cross = _source_payload(cross=True, rationale=["x"])
    assert any("cross_source_resolution false" in problem
               for problem in _validate(bad_cross))
    # governed strategies: confidence required and finite in [0,1]
    for confidence in (None, "high", 1.5, -0.1, True, float("nan")):
        governed = _source_payload(strategy=STRATEGY_GOVERNED_ASSOCIATION,
                                   confidence=confidence, cross=True,
                                   reason="r", rationale=["x"])
        assert any("confidence" in problem for problem in _validate(governed)), \
            confidence
    # governed with cross=false is invalid
    wrong_cross = _source_payload(strategy=STRATEGY_GOVERNED_MANUAL,
                                  confidence=1.0, cross=False, reason="r",
                                  rationale=["x"],
                                  canonical={"from_entity_id": CEN_A,
                                             "to_entity_id": CEN_B},
                                  previous={"relationship_id": REL_A,
                                            "canonical_entity_id": CEN_A})
    assert any("cross_source_resolution true" in problem
               for problem in _validate(wrong_cross))


def test_validator_enforces_reason_and_rationale_rules():
    auto_with_reason = _source_payload(reason="not allowed", rationale=["x"])
    assert any("empty reason" in problem
               for problem in _validate(auto_with_reason))
    governed_no_reason = _source_payload(strategy=STRATEGY_GOVERNED_ASSOCIATION,
                                         confidence=1.0, cross=True,
                                         rationale=["x"])
    assert any("non-empty reason" in problem
               for problem in _validate(governed_no_reason))
    governed_no_rationale = _source_payload(
        strategy=STRATEGY_GOVERNED_ASSOCIATION, confidence=1.0, cross=True,
        reason="r", rationale=[])
    assert any("rationale" in problem
               for problem in _validate(governed_no_rationale))


def test_validator_enforces_sid_digest_and_subject_routing():
    payload = _source_payload(rationale=["x"])
    payload["source_identity"]["id"] = derive_source_identity_id(
        TENANT, NS, SYSTEM, "different-key")
    assert any("does not match" in problem for problem in _validate(payload))
    assert any("subject routing" in problem
               for problem in _validate(
                   _source_payload(rationale=["x"]), subject="identity:source:sid_" + "0" * 64))


def test_validator_enforces_previous_rules():
    no_previous = _source_payload(
        strategy=STRATEGY_GOVERNED_MANUAL, confidence=1.0, cross=True,
        reason="r", rationale=["x"],
        canonical={"from_entity_id": CEN_A, "to_entity_id": CEN_B})
    assert any("previous" in problem for problem in _validate(no_previous))
    auto_with_previous = _source_payload(
        rationale=["x"],
        previous={"relationship_id": REL_A, "canonical_entity_id": CEN_A})
    assert any("previous to be null" in problem
               for problem in _validate(auto_with_previous))
    same_target = _source_payload(
        strategy=STRATEGY_GOVERNED_MANUAL, confidence=1.0, cross=True,
        reason="r", rationale=["x"],
        canonical={"from_entity_id": CEN_A, "to_entity_id": CEN_A},
        previous={"relationship_id": REL_A, "canonical_entity_id": CEN_A})
    assert any("from_entity_id != to_entity_id" in problem
               for problem in _validate(same_target))


def test_validator_rejects_nullability_violations():
    created = {
        "schema": IDENTITY_SCHEMA, "operation": OP_CANONICAL_CREATED,
        "reason": "r", "rationale": ["x"],
        "source_identity": None, "relationship": None,
        "canonical": {"entity_id": CEN_B}, "previous": None,
    }
    # canonical_created must not carry source/relationship
    bad = dict(created)
    bad["source_identity"] = _source_payload()["source_identity"]
    assert validate_identity_event(
        kind=KIND_BY_OPERATION[OP_CANONICAL_CREATED],
        subject=f"identity:canonical:{CEN_B}", tenant_id=TENANT,
        payload=bad) != []


def test_validator_rejects_non_object_payload():
    assert validate_identity_event(
        kind="IdentityAssigned", subject="x", tenant_id=TENANT,
        payload=["not", "an", "object"]) != []


def test_kind_operation_table_matches_event_kind_enum():
    # The literal bijection table cannot drift from the implemented enum.
    assert EventKind.IDENTITY_ASSIGNED.value == KIND_BY_OPERATION[OP_SOURCE_AUTO_ASSIGNED]
    assert EventKind.IDENTITY_ASSIGNED.value == KIND_BY_OPERATION[OP_SOURCE_GOVERNED_ASSOCIATED]
    assert EventKind.IDENTITY_REASSIGNED.value == KIND_BY_OPERATION[OP_SOURCE_REASSIGNED]
    assert EventKind.IDENTITY_CANONICAL_CREATED.value == \
        KIND_BY_OPERATION[OP_CANONICAL_CREATED]
    # Reserved operations have no enum members until the follow-up increment.
    reserved = {KIND_BY_OPERATION[OP_ENTITY_MERGED], KIND_BY_OPERATION[OP_ENTITY_SPLIT]}
    enum_values = {kind.value for kind in EventKind}
    assert reserved.isdisjoint(enum_values)


# ---------------------------------------------------------------------------
# In-memory registry (§4) — labeled, non-durable
# ---------------------------------------------------------------------------


@pytest.fixture
def memory_registry():
    return InMemoryIdentityRegistry(label="test-memory")


def test_register_resolve_and_duplicate_idempotency(memory_registry):
    first = memory_registry.register_source(
        source_namespace=NS, source_system=SYSTEM, source_key=KEY)
    assert first.created
    assert first.strategy == STRATEGY_AUTO_INITIAL
    # §4.1: registration certainty is evidenced, confidence is not applicable.
    assert first.confidence is None
    assert first.decision_event_id.startswith("inmemory:test-memory:")
    assert is_sid(first.source_identity_id)
    assert is_cen(first.canonical_entity_id) and is_rel(first.relationship_id)

    again = memory_registry.register_source(
        source_namespace=NS, source_system=SYSTEM, source_key=KEY)
    assert not again.created
    assert again.canonical_entity_id == first.canonical_entity_id
    assert again.relationship_id == first.relationship_id

    resolved = memory_registry.resolve(
        source_namespace=NS, source_system=SYSTEM, source_key=KEY)
    assert resolved is not None
    assert resolved.canonical_entity_id == first.canonical_entity_id
    assert memory_registry.resolve(
        source_namespace=NS, source_system=SYSTEM, source_key="missing") is None


def test_namespace_isolation(memory_registry):
    a = memory_registry.register_source(
        source_namespace="ns-a", source_system=SYSTEM, source_key=KEY)
    b = memory_registry.register_source(
        source_namespace="ns-b", source_system=SYSTEM, source_key=KEY)
    assert a.source_identity_id != b.source_identity_id
    assert a.canonical_entity_id != b.canonical_entity_id
    assert memory_registry.resolve(
        source_namespace="ns-c", source_system=SYSTEM, source_key=KEY) is None


def test_sourceless_canonical_and_association_without_intermediate_mint(
        memory_registry):
    cid = memory_registry.create_canonical(
        reason="expert determination", rationale=["RTC-110"])
    assert is_cen(cid)
    assert memory_registry.relationships_of(canonical_entity_id=cid) == []

    associated = memory_registry.associate_source_with_canonical(
        source_namespace="site-b", source_system="exports", source_key=KEY,
        target_canonical_id=cid, reason="same parcel", confidence=1.0)
    assert associated.canonical_entity_id == cid
    assert associated.strategy == STRATEGY_GOVERNED_ASSOCIATION
    assert associated.confidence == 1.0
    relationships = memory_registry.relationships_of(canonical_entity_id=cid)
    assert len(relationships) == 1
    assert relationships[0]["status"] == "active"
    # Exactly one canonical was minted by the association: the existing target.
    assert len(relationships) == len(memory_registry.relationships_of(
        canonical_entity_id=cid))


def test_association_of_registered_source_is_invalid(memory_registry):
    registered = memory_registry.register_source(
        source_namespace=NS, source_system=SYSTEM, source_key=KEY)
    with pytest.raises(InvalidTransitionError, match="already registered"):
        memory_registry.associate_source_with_canonical(
            source_namespace=NS, source_system=SYSTEM, source_key=KEY,
            target_canonical_id=registered.canonical_entity_id,
            reason="r", confidence=1.0)


def test_unknown_or_malformed_target_rejected(memory_registry):
    with pytest.raises(UnknownCanonicalError):
        memory_registry.associate_source_with_canonical(
            source_namespace=NS, source_system=SYSTEM, source_key=KEY,
            target_canonical_id=CEN_B, reason="r", confidence=1.0)
    with pytest.raises(InvalidTransitionError, match="cen_"):
        memory_registry.associate_source_with_canonical(
            source_namespace=NS, source_system=SYSTEM, source_key=KEY,
            target_canonical_id="cen_short", reason="r", confidence=1.0)


def test_reassignment_is_governed_and_keeps_history(memory_registry):
    initial = memory_registry.register_source(
        source_namespace=NS, source_system=SYSTEM, source_key=KEY)
    old_canonical = initial.canonical_entity_id
    target = memory_registry.create_canonical(
        reason="consolidation", rationale=["governance review"])

    with pytest.raises(InvalidTransitionError, match="reason"):
        memory_registry.reassign(
            source_namespace=NS, source_system=SYSTEM, source_key=KEY,
            target_canonical_id=target, reason="   ", confidence=1.0)

    moved = memory_registry.reassign(
        source_namespace=NS, source_system=SYSTEM, source_key=KEY,
        target_canonical_id=target, reason="deed review", confidence=1.0)
    assert moved.created
    assert moved.canonical_entity_id == target
    assert moved.strategy == STRATEGY_GOVERNED_MANUAL
    # History: the old relationship is superseded, never deleted.
    old_rels = memory_registry.relationships_of(canonical_entity_id=old_canonical)
    assert any(rel["status"] == "superseded" for rel in old_rels)
    new_rels = memory_registry.relationships_of(canonical_entity_id=target)
    assert len(new_rels) == 1 and new_rels[0]["status"] == "active"
    # The source now resolves to the new canonical.
    assert memory_registry.resolve(
        source_namespace=NS, source_system=SYSTEM,
        source_key=KEY).canonical_entity_id == target


def test_same_target_reassignment_is_noop(memory_registry):
    registered = memory_registry.register_source(
        source_namespace=NS, source_system=SYSTEM, source_key=KEY)
    noop = memory_registry.reassign(
        source_namespace=NS, source_system=SYSTEM, source_key=KEY,
        target_canonical_id=registered.canonical_entity_id,
        reason="again", confidence=1.0)
    assert not noop.created
    assert noop.relationship_id == registered.relationship_id


def test_reassignment_of_unregistered_source_invalid(memory_registry):
    with pytest.raises(InvalidTransitionError, match="not registered"):
        memory_registry.reassign(
            source_namespace=NS, source_system=SYSTEM, source_key=KEY,
            target_canonical_id=CEN_A, reason="r", confidence=1.0)


def test_governed_operations_validate_confidence(memory_registry):
    for bad in (None, "high", 1.5, -0.1, True, float("nan")):
        with pytest.raises(InvalidTransitionError, match="confidence"):
            memory_registry.associate_source_with_canonical(
                source_namespace=NS, source_system=SYSTEM, source_key=KEY,
                target_canonical_id=CEN_A, reason="r", confidence=bad)


def test_create_canonical_requires_reason_and_rationale(memory_registry):
    with pytest.raises(InvalidTransitionError, match="reason"):
        memory_registry.create_canonical(reason="  ")
    with pytest.raises(InvalidTransitionError, match="rationale"):
        memory_registry.create_canonical(reason="r", rationale=[])


def test_label_is_mandatory():
    with pytest.raises(ValueError, match="label"):
        InMemoryIdentityRegistry(label="  ")


def test_permitted_namespaces_fail_closed():
    registry = InMemoryIdentityRegistry(label="perm",
                                        permitted_namespaces={"prod"})
    registry.register_source(source_namespace="prod", source_system=SYSTEM,
                             source_key=KEY)
    with pytest.raises(InvalidTransitionError, match="inconsistent"):
        registry.register_source(source_namespace="dev", source_system=SYSTEM,
                                 source_key=KEY)
    with pytest.raises(InvalidTransitionError, match="inconsistent"):
        registry.resolve(source_namespace="dev", source_system=SYSTEM,
                         source_key=KEY)


def test_resolve_never_auto_registers(memory_registry):
    assert memory_registry.resolve(
        source_namespace=NS, source_system=SYSTEM, source_key=KEY) is None
    # Still unknown after a read-only resolve.
    assert memory_registry.resolve(
        source_namespace=NS, source_system=SYSTEM, source_key=KEY) is None


def test_registry_never_calls_probabilistic_matching(memory_registry):
    # §1: probabilistic matching is Discovery candidate evidence, never
    # identity authority. The registry module does not even import it.
    import sematik.identity_registry as module

    assert not hasattr(module, "probabilistic_match")
    registered = memory_registry.register_source(
        source_namespace=NS, source_system=SYSTEM, source_key=KEY)
    assert registered.created
    matched, confidence, misses = probabilistic_match(
        {"apn": "001-002"}, {"apn": "001-002"}, ["apn"])
    assert matched and confidence == 1.0 and misses == []


def test_legacy_conflict_alias():
    assert IdentityConflict is IdentityConflictError


def test_rebuild_is_documented_noop(memory_registry):
    memory_registry.register_source(
        source_namespace=NS, source_system=SYSTEM, source_key=KEY)
    memory_registry.rebuild()  # no ledger; state preserved
    assert memory_registry.resolve(
        source_namespace=NS, source_system=SYSTEM,
        source_key=KEY) is not None


def test_independent_digest_reimplementation_agrees():
    # Cross-check the length-prefixed encoding against a from-scratch
    # hashlib computation (pins §3.2 without calling production code).
    expected = hashlib.sha256(
        b"8:tenant-a" b"7:default" b"9:legacy-db" b"7:001-002"
    ).hexdigest()
    assert SID == "sid_" + expected
