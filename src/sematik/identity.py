"""Identity resolution contract (ADR-0024 revision 3).

Three distinct layers: source identity, canonical entity identity, and the
governed identity relationship. The Control event ledger is the authoritative
record of identity decisions; registries (``identity_registry.py``) are
rebuildable operational projections — never a second source of truth.

This module is the pure contract layer: the error taxonomy, resolution
records, strategy constants, the length-prefixed source-identity digest
(§3.2), and the single strict event-envelope validator (§5.3) shared
identically by the append and replay paths. It imports nothing from the
store implementations.

AI-Model: Qwen4 35B-A3B
AI-Provider: nvidia
AI-Tool: OpenCode
AI-Role: Author
"""

from __future__ import annotations

import hashlib
import math
import re
from dataclasses import dataclass

# ---------------------------------------------------------------------------
# Error taxonomy (§4)
# ---------------------------------------------------------------------------


class IdentityRegistryError(Exception):
    """Base class for identity registry failures (fail closed, §7.2)."""


class IdentityConflictError(IdentityRegistryError):
    """Concurrent or competing governed decision; never silently resolved."""


class UnknownCanonicalError(IdentityRegistryError):
    """Target canonical is unknown to this tenant namespace or not active."""


class InvalidTransitionError(IdentityRegistryError):
    """Lifecycle, precondition, or namespace violation (§6); no event written."""


# Legacy pre-ADR-0024 name; the contract taxonomy supersedes it.
IdentityConflict = IdentityConflictError


# ---------------------------------------------------------------------------
# Strategies and confidence semantics (§4.1)
# ---------------------------------------------------------------------------

STRATEGY_AUTO_INITIAL = "auto-initial"
STRATEGY_GOVERNED_ASSOCIATION = "governed-association"
STRATEGY_GOVERNED_MANUAL = "governed-manual"

RESOLUTION_STRATEGIES = frozenset({
    STRATEGY_AUTO_INITIAL,
    STRATEGY_GOVERNED_ASSOCIATION,
    STRATEGY_GOVERNED_MANUAL,
})


# ---------------------------------------------------------------------------
# Schema constants and the operation/kind bijection (§5.1/§5.2)
# ---------------------------------------------------------------------------

IDENTITY_SCHEMA = "sematik-identity-decision-v1"

OP_SOURCE_AUTO_ASSIGNED = "source_auto_assigned"
OP_SOURCE_GOVERNED_ASSOCIATED = "source_governed_associated"
OP_SOURCE_REASSIGNED = "source_reassigned"
OP_CANONICAL_CREATED = "canonical_created"
# Reserved for the follow-up increment: contract is normative here, but no
# producers, registry methods, or lifecycle tests exist until then (§11).
OP_ENTITY_MERGED = "entity_merged"
OP_ENTITY_SPLIT = "entity_split"

IDENTITY_OPERATIONS = frozenset({
    OP_SOURCE_AUTO_ASSIGNED,
    OP_SOURCE_GOVERNED_ASSOCIATED,
    OP_SOURCE_REASSIGNED,
    OP_CANONICAL_CREATED,
    OP_ENTITY_MERGED,
    OP_ENTITY_SPLIT,
})

_SOURCE_OPERATIONS = frozenset({
    OP_SOURCE_AUTO_ASSIGNED,
    OP_SOURCE_GOVERNED_ASSOCIATED,
    OP_SOURCE_REASSIGNED,
})

# Operation -> ControlEvent kind *value*. Literal strings keep this module
# free of store imports; tests/test_identity.py pins the implemented rows
# against the EventKind enum so the table cannot drift.
KIND_BY_OPERATION = {
    OP_SOURCE_AUTO_ASSIGNED: "IdentityAssigned",
    OP_SOURCE_GOVERNED_ASSOCIATED: "IdentityAssigned",
    OP_SOURCE_REASSIGNED: "IdentityReassigned",
    OP_CANONICAL_CREATED: "IdentityCanonicalCreated",
    OP_ENTITY_MERGED: "IdentityEntityMerged",
    OP_ENTITY_SPLIT: "IdentityEntitySplit",
}

# ---------------------------------------------------------------------------
# Identifier formats (§3.2)
# ---------------------------------------------------------------------------

_SID_PATTERN = re.compile(r"^sid_[0-9a-f]{64}$")
_CEN_PATTERN = re.compile(r"^cen_[0-9a-f]{32}$")
_REL_PATTERN = re.compile(r"^rel_[0-9a-f]{32}$")


def _require_component(value: object, name: str) -> None:
    """§3.2 input hygiene: non-empty, NUL-free, control-character-free.

    The length-prefixed digest encoding is injective regardless of component
    content; this validation is defense in depth for ledger payloads and
    subjects, not a correctness precondition of the digest.
    """
    if not isinstance(value, str) or not value:
        raise ValueError(f"{name} must be a non-empty string")
    if any(ch <= "\x1f" or ch == "\x7f" for ch in value):
        raise ValueError(f"{name} must not contain NUL or control characters")


def derive_source_identity_id(
    tenant_id: str, source_namespace: str, source_system: str, source_key: str,
) -> str:
    """§3.2: ``sid_`` + full SHA-256 hex of the length-prefixed tuple.

    The encoding is ``len(utf8(component)) + ":" + component`` per component
    in the fixed order (tenant_id, source_namespace, source_system,
    source_key). Length-prefixing makes the mapping injective regardless of
    component content, eliminating the delimiter ambiguity the NUL-delimited
    revision had.
    """
    for name, value in (
        ("tenant_id", tenant_id),
        ("source_namespace", source_namespace),
        ("source_system", source_system),
        ("source_key", source_key),
    ):
        _require_component(value, name)
    payload = b""
    for component in (tenant_id, source_namespace, source_system, source_key):
        encoded = component.encode("utf-8")
        payload += f"{len(encoded)}:".encode("ascii") + encoded
    return "sid_" + hashlib.sha256(payload).hexdigest()


def is_sid(value: object) -> bool:
    return isinstance(value, str) and _SID_PATTERN.match(value) is not None


def is_cen(value: object) -> bool:
    return isinstance(value, str) and _CEN_PATTERN.match(value) is not None


def is_rel(value: object) -> bool:
    return isinstance(value, str) and _REL_PATTERN.match(value) is not None


# ---------------------------------------------------------------------------
# Resolution record (§4)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class IdentityResolution:
    """The governing determination for one source record (§1 layer 3)."""

    source_identity_id: str          # sid_…
    source_namespace: str
    source_system: str
    source_key: str
    canonical_entity_id: str         # cen_…
    relationship_id: str             # rel_…
    strategy: str
    confidence: float | None         # §4.1; None = not applicable
    decision_event_id: str           # ledger event recording the decision
    created: bool                    # True only when a new assignment was appended


# ---------------------------------------------------------------------------
# Discovery-plane candidate evidence (never identity authority, §1)
# ---------------------------------------------------------------------------


def _norm(s: str) -> str:
    return "".join(ch.lower() for ch in s if ch.isalnum())


def probabilistic_match(a: dict[str, str], b: dict[str, str],
                        keys: list[str], *, threshold: float = 0.8) -> tuple[bool, float, list[str]]:
    """Similarity over normalized key fields (spec §11: probabilistic matching
    must be explicit, logged, and confidence-tagged — never silent).

    This is candidate evidence for Discovery/investigation. The identity
    registry never calls it and no result independently establishes or changes
    identity; a governed decision informed by it records its strategy, a
    declared confidence, and cites the evidence in the envelope rationale.
    """
    if not keys:
        return False, 0.0, ["no keys supplied"]
    hits, misses = 0, 0
    misses_list = []
    for k in keys:
        if _norm(a.get(k, "")) == _norm(b.get(k, "")) and a.get(k):
            hits += 1
        else:
            misses += 1
            misses_list.append(k)
    confidence = hits / len(keys)
    return confidence >= threshold, round(confidence, 3), misses_list


# ---------------------------------------------------------------------------
# The single strict envelope validator (§5.3)
# ---------------------------------------------------------------------------

_REQUIRED_TOP_LEVEL = frozenset({
    "schema", "operation", "reason", "rationale",
    "source_identity", "relationship", "canonical", "previous",
})
_REQUIRED_SOURCE_IDENTITY = frozenset({
    "id", "source_namespace", "source_system", "source_key",
})
_REQUIRED_RELATIONSHIP = frozenset({
    "id", "strategy", "confidence", "cross_source_resolution",
})
_REQUIRED_PREVIOUS = frozenset({"relationship_id", "canonical_entity_id"})
_MOVE_KEYS = frozenset({
    "relationship_id", "from_canonical_id", "to_canonical_id",
})
_CANONICAL_SHAPES = {
    OP_SOURCE_AUTO_ASSIGNED: ("entity_id",),
    OP_SOURCE_GOVERNED_ASSOCIATED: ("entity_id",),
    OP_SOURCE_REASSIGNED: ("from_entity_id", "to_entity_id"),
    OP_CANONICAL_CREATED: ("entity_id",),
    OP_ENTITY_MERGED: ("retired_entity_id", "surviving_entity_id",
                       "relationship_moves"),
    OP_ENTITY_SPLIT: ("split_entity_id", "relationship_moves",
                      "minted_entity_ids"),
}


def _check_object_keys(value: dict, required: frozenset, label: str,
                       problems: list[str]) -> bool:
    extra = sorted(set(value) - required)
    missing = sorted(required - set(value))
    ok = True
    if extra:
        problems.append(f"unexpected {label} properties: {extra}")
        ok = False
    if missing:
        problems.append(f"missing {label} properties: {missing}")
        ok = False
    return ok


def _check_source_identity(si: object, tenant_id: str,
                           problems: list[str]) -> None:
    if not isinstance(si, dict):
        problems.append("source_identity must be an object for source operations")
        return
    if not _check_object_keys(si, _REQUIRED_SOURCE_IDENTITY,
                              "source_identity", problems):
        return
    sid = si["id"]
    if not is_sid(sid):
        problems.append("source_identity.id must be sid_ + 64 lowercase hex")
    for name in ("source_namespace", "source_system", "source_key"):
        if not isinstance(si[name], str) or not si[name]:
            problems.append(f"source_identity.{name} must be a non-empty string")
            return
    try:
        derived = derive_source_identity_id(
            tenant_id, si["source_namespace"], si["source_system"], si["source_key"],
        )
    except ValueError as exc:
        problems.append(f"source_identity components invalid: {exc}")
        return
    if derived != sid:
        problems.append(
            f"source_identity.id {sid} does not match the §3.2 digest {derived} "
            "for (tenant, namespace, system, key)"
        )


def _check_relationship(operation: str, rel: object,
                        problems: list[str]) -> None:
    if not isinstance(rel, dict):
        problems.append("relationship must be an object for source operations")
        return
    if not _check_object_keys(rel, _REQUIRED_RELATIONSHIP, "relationship",
                              problems):
        return
    if not is_rel(rel["id"]):
        problems.append("relationship.id must be rel_ + 32 lowercase hex")
    strategy = rel["strategy"]
    if strategy not in RESOLUTION_STRATEGIES:
        problems.append(f"unknown relationship strategy {strategy!r}")
        return
    confidence = rel["confidence"]
    cross = rel["cross_source_resolution"]
    if not isinstance(cross, bool):
        problems.append("relationship.cross_source_resolution must be a boolean")
    if strategy == STRATEGY_AUTO_INITIAL:
        if confidence is not None:
            problems.append(
                "auto-initial requires confidence null (not applicable; §4.1)"
            )
        if cross is not False:
            problems.append("auto-initial requires cross_source_resolution false")
        return
    if isinstance(confidence, bool) or not isinstance(confidence, (int, float)) \
            or not math.isfinite(confidence) or not 0.0 <= confidence <= 1.0:
        problems.append(
            f"{strategy} requires a finite confidence in [0,1], got {confidence!r}"
        )
    if cross is not True:
        problems.append(f"{strategy} requires cross_source_resolution true")


def _check_move(move: object, index: int, problems: list[str]) -> None:
    label = f"relationship_moves[{index}]"
    if not isinstance(move, dict):
        problems.append(f"{label} must be an object")
        return
    if not _check_object_keys(move, _MOVE_KEYS, label, problems):
        return
    if not is_rel(move["relationship_id"]):
        problems.append(f"{label}.relationship_id must be rel_ + 32 lowercase hex")
    for key in ("from_canonical_id", "to_canonical_id"):
        if not is_cen(move[key]):
            problems.append(f"{label}.{key} must be cen_ + 32 lowercase hex")


def _check_canonical(operation: str, canonical: object,
                     problems: list[str]) -> None:
    if not isinstance(canonical, dict):
        problems.append("canonical must be an object")
        return
    required = frozenset(_CANONICAL_SHAPES[operation])
    if not _check_object_keys(canonical, required, f"canonical ({operation})",
                              problems):
        return
    if operation == OP_SOURCE_REASSIGNED:
        frm, to = canonical["from_entity_id"], canonical["to_entity_id"]
        if not is_cen(frm):
            problems.append("canonical.from_entity_id must be cen_ + 32 lowercase hex")
        if not is_cen(to):
            problems.append("canonical.to_entity_id must be cen_ + 32 lowercase hex")
        if frm == to:
            problems.append(
                "source_reassigned requires from_entity_id != to_entity_id "
                "(same-target is a pre-event no-op, D3)"
            )
        return
    if operation == OP_ENTITY_MERGED:
        if not is_cen(canonical["retired_entity_id"]):
            problems.append("retired_entity_id must be cen_ + 32 lowercase hex")
        if not is_cen(canonical["surviving_entity_id"]):
            problems.append("surviving_entity_id must be cen_ + 32 lowercase hex")
        if canonical["retired_entity_id"] == canonical["surviving_entity_id"]:
            problems.append("entity_merged requires retired != surviving")
        moves = canonical["relationship_moves"]
        if not isinstance(moves, list) or not moves:
            problems.append("entity_merged relationship_moves must be a non-empty list")
        else:
            for index, move in enumerate(moves):
                _check_move(move, index, problems)
        return
    if operation == OP_ENTITY_SPLIT:
        if not is_cen(canonical["split_entity_id"]):
            problems.append("split_entity_id must be cen_ + 32 lowercase hex")
        moves = canonical["relationship_moves"]
        if not isinstance(moves, list) or not moves:
            problems.append("entity_split relationship_moves must be a non-empty list")
        else:
            for index, move in enumerate(moves):
                _check_move(move, index, problems)
        minted = canonical["minted_entity_ids"]
        if not isinstance(minted, list) or not all(is_cen(m) for m in minted):
            problems.append("entity_split minted_entity_ids must be a list of cen_ ids")
        return
    if not is_cen(canonical["entity_id"]):
        problems.append("canonical.entity_id must be cen_ + 32 lowercase hex")


def _check_subject(operation: str, payload: dict, subject: str,
                   problems: list[str]) -> None:
    if operation in _SOURCE_OPERATIONS:
        si = payload["source_identity"]
        if isinstance(si, dict) and isinstance(si.get("id"), str):
            expected = f"identity:source:{si['id']}"
            if subject != expected:
                problems.append(
                    f"subject routing violated: expected {expected!r}, got {subject!r}"
                )
        return
    canonical = payload["canonical"]
    cid = None
    if isinstance(canonical, dict):
        for key in ("entity_id", "surviving_entity_id", "split_entity_id"):
            value = canonical.get(key)
            if isinstance(value, str) and value:
                cid = value
                break
    if cid:
        expected = f"identity:canonical:{cid}"
        if subject != expected:
            problems.append(
                f"subject routing violated: expected {expected!r}, got {subject!r}"
            )


def validate_identity_event(*, kind: str, subject: str, tenant_id: str,
                            payload: object) -> list[str]:
    """Validate one identity decision event against the §5 strict schema.

    Single validator, used identically at append time (durable registry,
    defense in depth — the store additionally enforces actor binding, subject
    chains, and seq uniqueness) and at replay time (registry ``rebuild()``).
    Returns a list of problems; empty means valid. Unexpected additional
    properties are rejected at every level; unknown schema versions fail
    closed. ``actor`` must never appear in a payload (it lives on the event
    and is bound at append).
    """
    if not isinstance(payload, dict):
        return ["payload must be an object"]
    problems: list[str] = []
    if not _check_object_keys(payload, _REQUIRED_TOP_LEVEL, "top-level", problems):
        return problems
    if payload["schema"] != IDENTITY_SCHEMA:
        problems.append(
            f"unsupported schema {payload['schema']!r}; expected "
            f"{IDENTITY_SCHEMA!r} (fail closed)"
        )
        return problems
    operation = payload["operation"]
    if not isinstance(operation, str) or operation not in IDENTITY_OPERATIONS:
        problems.append(f"unknown operation {operation!r}")
        return problems
    expected_kind = KIND_BY_OPERATION[operation]
    if kind != expected_kind:
        problems.append(
            f"kind/operation bijection violated: operation {operation!r} "
            f"requires kind {expected_kind!r}, got {kind!r}"
        )

    reason = payload["reason"]
    if not isinstance(reason, str):
        problems.append("reason must be a string")
    elif operation == OP_SOURCE_AUTO_ASSIGNED:
        if reason != "":
            problems.append("source_auto_assigned requires an empty reason")
    elif not reason.strip():
        problems.append(f"{operation} requires a non-empty reason")

    rationale = payload["rationale"]
    if not isinstance(rationale, list) or not all(
            isinstance(item, str) for item in rationale):
        problems.append("rationale must be a list of strings")
    elif operation != OP_SOURCE_AUTO_ASSIGNED and len(rationale) < 1:
        problems.append(f"{operation} requires at least one rationale item")

    is_source_op = operation in _SOURCE_OPERATIONS
    if is_source_op:
        _check_source_identity(payload["source_identity"], tenant_id, problems)
        _check_relationship(operation, payload["relationship"], problems)
    else:
        if payload["source_identity"] is not None:
            problems.append(f"{operation} requires source_identity to be null")
        if payload["relationship"] is not None:
            problems.append(f"{operation} requires relationship to be null")
    _check_canonical(operation, payload["canonical"], problems)

    previous = payload["previous"]
    if operation == OP_SOURCE_REASSIGNED:
        if not isinstance(previous, dict):
            problems.append("source_reassigned requires a previous object")
        elif _check_object_keys(previous, _REQUIRED_PREVIOUS, "previous", problems):
            if not is_rel(previous["relationship_id"]):
                problems.append(
                    "previous.relationship_id must be rel_ + 32 lowercase hex")
            if not is_cen(previous["canonical_entity_id"]):
                problems.append(
                    "previous.canonical_entity_id must be cen_ + 32 lowercase hex")
    elif previous is not None:
        problems.append(f"{operation} requires previous to be null")

    _check_subject(operation, payload, subject, problems)
    return problems
