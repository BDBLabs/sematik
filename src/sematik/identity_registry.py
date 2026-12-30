"""Identity registries (ADR-0024 revision 3).

The Control event ledger is the authoritative record of identity decisions;
the registries here are operational projections. ``DurableIdentityRegistry``
is the governed-execution implementation (ledger-backed, tenant-scoped,
decision-transaction concurrency per §7.2); ``InMemoryIdentityRegistry`` is
the explicitly labeled non-durable implementation for demo execution.

Resolution is an O(1) projection lookup — per-resolution ledger replay is
prohibited (§7.3). The ledger is replayed only at construction and on
explicit ``rebuild()``.

AI-Model: Qwen4 35B-A3B
AI-Provider: nvidia
AI-Tool: OpenCode
AI-Role: Author
"""

from __future__ import annotations

import math
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from .control import ControlEvent, EventKind
from .identity import (
    IDENTITY_SCHEMA,
    OP_CANONICAL_CREATED,
    OP_SOURCE_AUTO_ASSIGNED,
    OP_SOURCE_GOVERNED_ASSOCIATED,
    OP_SOURCE_REASSIGNED,
    STRATEGY_AUTO_INITIAL,
    STRATEGY_GOVERNED_ASSOCIATION,
    STRATEGY_GOVERNED_MANUAL,
    IdentityConflictError,
    IdentityRegistryError,
    IdentityResolution,
    InvalidTransitionError,
    UnknownCanonicalError,
    _require_component,
    derive_source_identity_id,
    is_cen,
    is_rel,
    validate_identity_event,
)

# Bounded retry for chain-conflict reloads (§7.2 tier 1/2).
_MAX_CHAIN_RETRIES = 3
_CHAIN_CONFLICT = "prev does not match the subject chain"


class _ChainConflictError(IdentityConflictError):
    """Retryable subject-chain race (§7.2): a concurrent writer moved the
    chain head. Bounded reload adopts the winner; exhaustion raises the
    public IdentityConflictError. Distinct from a *governed* conflict
    (a competing decision moved state under the caller's premise), which
    is never silently re-decided and never retried."""

_OPERATION_BY_STRATEGY = {
    STRATEGY_AUTO_INITIAL: OP_SOURCE_AUTO_ASSIGNED,
    STRATEGY_GOVERNED_ASSOCIATION: OP_SOURCE_GOVERNED_ASSOCIATED,
    STRATEGY_GOVERNED_MANUAL: OP_SOURCE_REASSIGNED,
}


def _normalize_permitted(permitted: Any) -> frozenset[str] | None:
    if permitted is None:
        return None
    normalized = frozenset(permitted)
    if not normalized:
        return None
    for ns in normalized:
        _require_component(ns, "permitted namespace")
    return normalized


def _validate_namespace(namespace: str, permitted: frozenset[str] | None) -> str:
    """§9.1 registry-layer enforcement: fail closed on missing/empty/blank/
    malformed/inconsistent namespaces, typed per the §6 taxonomy (F5)."""
    try:
        _require_component(namespace, "source_namespace")
    except ValueError as exc:
        raise InvalidTransitionError(str(exc)) from exc
    if not namespace.strip():
        raise InvalidTransitionError("source_namespace must not be blank")
    if permitted is not None and namespace not in permitted:
        raise InvalidTransitionError(
            f"namespace {namespace!r} is inconsistent with the configured installation"
        )
    return namespace


def _validate_reason(reason: str, operation: str) -> str:
    if not isinstance(reason, str) or not reason.strip():
        raise InvalidTransitionError(f"{operation} requires a non-empty reason")
    return reason.strip()


def _validate_confidence(confidence: Any, strategy: str) -> float:
    if isinstance(confidence, bool) or not isinstance(confidence, (int, float)) \
            or not math.isfinite(confidence) or not 0.0 <= float(confidence) <= 1.0:
        raise InvalidTransitionError(
            f"{strategy} requires a finite confidence in [0,1], got {confidence!r}")
    return float(confidence)


def _mint_canonical_id() -> str:
    return "cen_" + uuid.uuid4().hex


def _mint_relationship_id() -> str:
    return "rel_" + uuid.uuid4().hex


@dataclass
class _SourceRecord:
    sid: str
    namespace: str
    system: str
    key: str
    canonical_id: str
    relationship_id: str
    strategy: str
    confidence: float | None
    decision_event_id: str

    def resolution(self, *, created: bool) -> IdentityResolution:
        return IdentityResolution(
            source_identity_id=self.sid,
            source_namespace=self.namespace,
            source_system=self.system,
            source_key=self.key,
            canonical_entity_id=self.canonical_id,
            relationship_id=self.relationship_id,
            strategy=self.strategy,
            confidence=self.confidence,
            decision_event_id=self.decision_event_id,
            created=created,
        )


@dataclass
class _CanonicalRecord:
    canonical_id: str
    status: str = "active"
    created_by: str = ""
    relationships: list[dict[str, Any]] = field(default_factory=list)


def _record_from_payload(payload: dict[str, Any], event_id: str) -> _SourceRecord:
    """Project one assignment/reassignment event onto a source record."""
    si = payload["source_identity"]
    rel = payload["relationship"]
    canonical = payload["canonical"]
    canonical_id = canonical.get("to_entity_id") or canonical["entity_id"]
    return _SourceRecord(
        sid=si["id"],
        namespace=si["source_namespace"],
        system=si["source_system"],
        key=si["source_key"],
        canonical_id=canonical_id,
        relationship_id=rel["id"],
        strategy=rel["strategy"],
        confidence=rel["confidence"],
        decision_event_id=event_id,
    )


# ---------------------------------------------------------------------------
# In-memory (demo) implementation
# ---------------------------------------------------------------------------


class InMemoryIdentityRegistry:
    """Explicitly labeled non-durable registry (ADR-0024 §4).

    Same interface and semantics as ``DurableIdentityRegistry`` minus the
    ledger: no durability, synthetic decision references. The label is
    mandatory; callers must surface it (demo run responses mark identity
    storage as non-durable). Demo identity assignment is never represented
    as governed identity.
    """

    def __init__(self, *, label: str, permitted_namespaces: Any = None):
        if not isinstance(label, str) or not label.strip():
            raise ValueError("InMemoryIdentityRegistry requires a non-empty label")
        self.label = label.strip()
        self._permitted = _normalize_permitted(permitted_namespaces)
        self._sources: dict[tuple[str, str, str], _SourceRecord] = {}
        self._canonicals: dict[str, _CanonicalRecord] = {}
        self._synthetic_seq = 0

    # -- projection lifecycle ------------------------------------------------

    def rebuild(self) -> None:
        """No ledger exists; the in-memory projection is its own source.
        Documented no-op (§7.3 applies to the durable implementation)."""

    def close(self) -> None:
        return None

    # -- operational resolution ----------------------------------------------

    def resolve(self, *, source_namespace: str, source_system: str,
                source_key: str) -> IdentityResolution | None:
        _validate_namespace(source_namespace, self._permitted)
        _require_component(source_system, "source_system")
        _require_component(source_key, "source_key")
        record = self._sources.get((source_namespace, source_system, source_key))
        return record.resolution(created=False) if record else None

    def relationships_of(self, *, canonical_entity_id: str) -> list[dict[str, Any]]:
        if not is_cen(canonical_entity_id):
            raise InvalidTransitionError(
                "canonical_entity_id must be cen_ + 32 lowercase hex")
        record = self._canonicals.get(canonical_entity_id)
        if record is None:
            # §3.1: a canonical unknown to this tenant/projection is
            # unknown, not merely forbidden. Reads are projection-based
            # (§7.3); rebuild refreshes (review F6).
            raise UnknownCanonicalError(
                f"canonical {canonical_entity_id} is unknown to this projection")
        return list(record.relationships)

    # -- governed writes ------------------------------------------------------

    def _synthetic_event_id(self) -> str:
        self._synthetic_seq += 1
        return f"inmemory:{self.label}:{self._synthetic_seq:06d}"

    def register_source(self, *, source_namespace: str, source_system: str,
                        source_key: str) -> IdentityResolution:
        _validate_namespace(source_namespace, self._permitted)
        _require_component(source_system, "source_system")
        _require_component(source_key, "source_key")
        key = (source_namespace, source_system, source_key)
        existing = self._sources.get(key)
        if existing is not None:
            return existing.resolution(created=False)
        return self._assign(key, strategy=STRATEGY_AUTO_INITIAL, confidence=None,
                            reason="", rationale=[])

    def associate_source_with_canonical(self, *, source_namespace: str,
                                        source_system: str, source_key: str,
                                        target_canonical_id: str, reason: str,
                                        confidence: float) -> IdentityResolution:
        _validate_namespace(source_namespace, self._permitted)
        _require_component(source_system, "source_system")
        _require_component(source_key, "source_key")
        reason = _validate_reason(reason, OP_SOURCE_GOVERNED_ASSOCIATED)
        confidence = _validate_confidence(
            confidence, STRATEGY_GOVERNED_ASSOCIATION)
        if not is_cen(target_canonical_id):
            raise InvalidTransitionError(
                "target_canonical_id must be cen_ + 32 lowercase hex")
        key = (source_namespace, source_system, source_key)
        if key in self._sources:
            raise InvalidTransitionError(
                "source is already registered; use reassign (governed association "
                "is for unregistered sources)")
        canonical = self._canonicals.get(target_canonical_id)
        if canonical is None or canonical.status != "active":
            raise UnknownCanonicalError(
                f"canonical {target_canonical_id} is unknown or not active")
        return self._assign(key, strategy=STRATEGY_GOVERNED_ASSOCIATION,
                            confidence=confidence, reason=reason,
                            rationale=[reason],
                            forced_canonical_id=target_canonical_id)

    def reassign(self, *, source_namespace: str, source_system: str,
                 source_key: str, target_canonical_id: str, reason: str,
                 confidence: float) -> IdentityResolution:
        _validate_namespace(source_namespace, self._permitted)
        _require_component(source_system, "source_system")
        _require_component(source_key, "source_key")
        reason = _validate_reason(reason, OP_SOURCE_REASSIGNED)
        confidence = _validate_confidence(confidence, STRATEGY_GOVERNED_MANUAL)
        if not is_cen(target_canonical_id):
            raise InvalidTransitionError(
                "target_canonical_id must be cen_ + 32 lowercase hex")
        key = (source_namespace, source_system, source_key)
        current = self._sources.get(key)
        if current is None:
            raise InvalidTransitionError(
                "source is not registered; associate or register first")
        canonical = self._canonicals.get(target_canonical_id)
        if canonical is None or canonical.status != "active":
            raise UnknownCanonicalError(
                f"canonical {target_canonical_id} is unknown or not active")
        if current.canonical_id == target_canonical_id:
            # D3: same-target reassignment is a documented no-op.
            return current.resolution(created=False)
        old = self._canonicals.get(current.canonical_id)
        if old is not None:
            for rel in old.relationships:
                if rel["relationship_id"] == current.relationship_id:
                    rel["status"] = "superseded"
        return self._assign(key, strategy=STRATEGY_GOVERNED_MANUAL,
                            confidence=confidence, reason=reason,
                            rationale=[reason],
                            forced_canonical_id=target_canonical_id)

    def create_canonical(self, *, reason: str,
                         rationale: list[str] | None = None) -> str:
        reason = _validate_reason(reason, OP_CANONICAL_CREATED)
        if rationale is None:
            rationale = []
        if not isinstance(rationale, list) or not all(
                isinstance(item, str) for item in rationale):
            raise InvalidTransitionError("rationale must be a list of strings")
        if len(rationale) < 1:
            raise InvalidTransitionError(
                f"{OP_CANONICAL_CREATED} requires at least one rationale item")
        canonical_id = _mint_canonical_id()
        self._canonicals[canonical_id] = _CanonicalRecord(
            canonical_id=canonical_id, status="active",
            created_by=self._synthetic_event_id())
        return canonical_id

    # -- internals -------------------------------------------------------------

    def _assign(self, key: tuple[str, str, str], *, strategy: str,
                confidence: float | None, reason: str, rationale: list[str],
                forced_canonical_id: str | None = None,
                ) -> IdentityResolution:
        namespace, system, source_key = key
        canonical_id = forced_canonical_id or _mint_canonical_id()
        if canonical_id not in self._canonicals:
            self._canonicals[canonical_id] = _CanonicalRecord(
                canonical_id=canonical_id, status="active",
                created_by=self._synthetic_event_id())
        relationship_id = _mint_relationship_id()
        event_id = self._synthetic_event_id()
        record = _SourceRecord(
            sid=derive_source_identity_id("inmemory", namespace, system, source_key),
            namespace=namespace, system=system, key=source_key,
            canonical_id=canonical_id, relationship_id=relationship_id,
            strategy=strategy, confidence=confidence, decision_event_id=event_id)
        self._sources[key] = record
        self._canonicals[canonical_id].relationships.append({
            "relationship_id": relationship_id,
            "source_namespace": namespace,
            "source_system": system,
            "source_key": source_key,
            "status": "active",
            "strategy": strategy,
            "confidence": confidence,
            "decision_event_id": event_id,
        })
        return record.resolution(created=True)


# ---------------------------------------------------------------------------
# Durable (ledger-backed) implementation
# ---------------------------------------------------------------------------


class DurableIdentityRegistry:
    """Ledger-backed identity registry (ADR-0024 §4/§7).

    ``store`` is a tenant-scoped Control store exposing the read/append
    protocol plus ``events_of_kind`` and ``decision_transaction`` and
    carrying the bound ``tenant_id`` and ``actor_id``. The projection is
    rebuilt from the ledger at construction (§7.3); resolution is O(1) and
    never replays.
    """

    _IDENTITY_KINDS = (
        EventKind.IDENTITY_ASSIGNED,
        EventKind.IDENTITY_REASSIGNED,
        EventKind.IDENTITY_CANONICAL_CREATED,
    )

    def __init__(self, store: Any, *, permitted_namespaces: Any = None):
        tenant_id = getattr(store, "tenant_id", None)
        if not isinstance(tenant_id, str) or not tenant_id:
            raise ValueError("store must be tenant-scoped (tenant_id required)")
        actor_id = getattr(store, "actor_id", None)
        if not isinstance(actor_id, str) or not actor_id:
            raise ValueError("store must carry a bound actor_id for identity appends")
        self._store = store
        self._tenant_id = tenant_id
        self._actor_id = actor_id
        self._permitted = _normalize_permitted(permitted_namespaces)
        self._sources: dict[tuple[str, str, str], _SourceRecord] = {}
        self._canonicals: dict[str, _CanonicalRecord] = {}
        # Construction replays the tenant's identity events once (§7.3).
        self.rebuild()

    # -- projection lifecycle --------------------------------------------------

    def rebuild(self) -> None:
        """Replay the ledger (the only scan path, §7.1/§7.3). Fail closed on
        any event the strict validator rejects — a projection is never
        silently mis-built from uninterpretable events."""
        events: list[ControlEvent] = []
        for kind in self._IDENTITY_KINDS:
            events.extend(self._read(self._store.events_of_kind, kind))
        events.sort(key=lambda event: event.seq)
        sources: dict[tuple[str, str, str], _SourceRecord] = {}
        canonicals: dict[str, _CanonicalRecord] = {}
        for event in events:
            problems = validate_identity_event(
                kind=event.kind.value, subject=event.subject,
                tenant_id=self._tenant_id, payload=event.payload)
            if problems:
                raise IdentityRegistryError(
                    f"ledger replay rejected event {event.id()}: {'; '.join(problems)}"
                )
            self._apply_event(event, sources, canonicals)
        self._sources = sources
        self._canonicals = canonicals

    def close(self) -> None:
        return None

    def _apply_event(self, event: ControlEvent,
                     sources: dict[tuple[str, str, str], _SourceRecord],
                     canonicals: dict[str, _CanonicalRecord]) -> None:
        payload = event.payload
        operation = payload["operation"]
        if operation == OP_CANONICAL_CREATED:
            canonical_id = payload["canonical"]["entity_id"]
            canonicals.setdefault(canonical_id, _CanonicalRecord(
                canonical_id=canonical_id, status="active",
                created_by=event.id()))
            return
        record = _record_from_payload(payload, event.id())
        canonicals.setdefault(record.canonical_id, _CanonicalRecord(
            canonical_id=record.canonical_id, created_by=event.id()))
        if operation == OP_SOURCE_REASSIGNED:
            previous = payload["previous"]
            old = canonicals.get(previous["canonical_entity_id"])
            if old is not None:
                for rel in old.relationships:
                    if rel["relationship_id"] == previous["relationship_id"]:
                        rel["status"] = "superseded"
        sources[(record.namespace, record.system, record.key)] = record
        canonicals[record.canonical_id].relationships.append({
            "relationship_id": record.relationship_id,
            "source_namespace": record.namespace,
            "source_system": record.system,
            "source_key": record.key,
            "status": "active",
            "strategy": record.strategy,
            "confidence": record.confidence,
            "decision_event_id": event.id(),
        })

    # -- operational resolution -------------------------------------------------

    def resolve(self, *, source_namespace: str, source_system: str,
                source_key: str) -> IdentityResolution | None:
        _validate_namespace(source_namespace, self._permitted)
        _require_component(source_system, "source_system")
        _require_component(source_key, "source_key")
        record = self._sources.get((source_namespace, source_system, source_key))
        return record.resolution(created=False) if record else None

    def relationships_of(self, *, canonical_entity_id: str) -> list[dict[str, Any]]:
        if not is_cen(canonical_entity_id):
            raise InvalidTransitionError(
                "canonical_entity_id must be cen_ + 32 lowercase hex")
        record = self._canonicals.get(canonical_entity_id)
        if record is None:
            # §3.1: a canonical unknown to this tenant/projection is
            # unknown, not merely forbidden. Reads are projection-based
            # (§7.3); rebuild refreshes (review F6).
            raise UnknownCanonicalError(
                f"canonical {canonical_entity_id} is unknown to this projection")
        return list(record.relationships)

    # -- governed writes ---------------------------------------------------------

    def register_source(self, *, source_namespace: str, source_system: str,
                        source_key: str) -> IdentityResolution:
        """Resolve-or-assign with exactly-once first assignment (§7.2).

        The projection is never trusted for write decisions (review F1): a
        stale projection must not return a superseded resolution. A
        committed decision on the source chain is append-only-stable and is
        adopted through a bounded, validated ledger read. A genuinely
        unregistered source is assigned inside a decision transaction keyed
        on the source identity with an in-transaction fresh re-read, so
        concurrent first assignments cannot fork the source's identity
        history (the store auto-fills ``prev=None``, so the chain barrier
        alone would not serialize them)."""
        _validate_namespace(source_namespace, self._permitted)
        _require_component(source_system, "source_system")
        _require_component(source_key, "source_key")
        key = (source_namespace, source_system, source_key)
        sid = derive_source_identity_id(
            self._tenant_id, source_namespace, source_system, source_key)
        event_ids = self._read(
            self._store.resolve_subject, f"identity:source:{sid}")
        if event_ids:
            # A committed decision already exists; the append-only ledger
            # makes its latest event stable. Validate and adopt it.
            winner = self._read(self._store.get, event_ids[-1])
            if winner is None:
                raise IdentityRegistryError(
                    f"concurrent identity assignment for {sid} is unreadable")
            record = self._adopt(winner, key, sid)
            # Adoption keeps the projection consistent with the ledger
            # decision it adopts: a reassignment's superseded relationship
            # must not linger as active in the live projection (NEW-1).
            self._supersede_from_decision(winner.payload)
            self._commit_source(record, winner.id())
            return record.resolution(created=False)

        def work(txn: Any) -> tuple[_SourceRecord, bool]:
            fresh = txn.source_resolution(sid)
            if fresh is not None:
                # A concurrent registration committed between our chain read
                # and this transaction; adopt the winner. The ledger is
                # append-only and every row was validated at append
                # (self-check) and again at rebuild (§2: it is authoritative).
                return self._adopt_from_fresh(fresh, key, sid), False
            record = _SourceRecord(
                sid=sid, namespace=source_namespace, system=source_system,
                key=source_key, canonical_id=_mint_canonical_id(),
                relationship_id=_mint_relationship_id(),
                strategy=STRATEGY_AUTO_INITIAL, confidence=None,
                decision_event_id="")
            event = self._build_event(
                EventKind.IDENTITY_ASSIGNED, f"identity:source:{sid}", record,
                canonical={"entity_id": record.canonical_id})
            record.decision_event_id = txn.append(event)
            return record, True

        return self._with_retries(key, sid, [sid], work)

    def associate_source_with_canonical(self, *, source_namespace: str,
                                        source_system: str, source_key: str,
                                        target_canonical_id: str, reason: str,
                                        confidence: float) -> IdentityResolution:
        """Tier 2 (§7.2): target canonical locked; preconditions re-validated
        from the ledger inside the decision transaction."""
        _validate_namespace(source_namespace, self._permitted)
        _require_component(source_system, "source_system")
        _require_component(source_key, "source_key")
        reason = _validate_reason(reason, OP_SOURCE_GOVERNED_ASSOCIATED)
        confidence = _validate_confidence(
            confidence, STRATEGY_GOVERNED_ASSOCIATION)
        if not is_cen(target_canonical_id):
            raise InvalidTransitionError(
                "target_canonical_id must be cen_ + 32 lowercase hex")
        sid = derive_source_identity_id(
            self._tenant_id, source_namespace, source_system, source_key)
        key = (source_namespace, source_system, source_key)

        def work(txn: Any) -> tuple[_SourceRecord, bool]:
            self._require_active_target(txn, target_canonical_id)
            if txn.source_resolution(sid) is not None:
                raise InvalidTransitionError(
                    "source is already registered; use reassign (governed "
                    "association is for unregistered sources)")
            record = _SourceRecord(
                sid=sid, namespace=source_namespace, system=source_system,
                key=source_key, canonical_id=target_canonical_id,
                relationship_id=_mint_relationship_id(),
                strategy=STRATEGY_GOVERNED_ASSOCIATION, confidence=confidence,
                decision_event_id="")
            event = self._build_event(
                EventKind.IDENTITY_ASSIGNED, f"identity:source:{sid}", record,
                reason=reason, rationale=[reason],
                canonical={"entity_id": target_canonical_id})
            record.decision_event_id = txn.append(event)
            return record, True

        return self._with_retries(key, sid, [target_canonical_id], work)

    def reassign(self, *, source_namespace: str, source_system: str,
                 source_key: str, target_canonical_id: str, reason: str,
                 confidence: float) -> IdentityResolution:
        """Tier 2 (§7.2): target locked; the current resolution and target
        liveness are re-read from the ledger inside the transaction — the
        projection never authorizes or blocks a write (review F1); it
        supplies only the caller's premise (`expected_from`) for conflict
        detection. D3: same-target reassignment is a documented no-op
        without an event, verified against the ledger."""
        _validate_namespace(source_namespace, self._permitted)
        _require_component(source_system, "source_system")
        _require_component(source_key, "source_key")
        reason = _validate_reason(reason, OP_SOURCE_REASSIGNED)
        confidence = _validate_confidence(confidence, STRATEGY_GOVERNED_MANUAL)
        if not is_cen(target_canonical_id):
            raise InvalidTransitionError(
                "target_canonical_id must be cen_ + 32 lowercase hex")
        sid = derive_source_identity_id(
            self._tenant_id, source_namespace, source_system, source_key)
        key = (source_namespace, source_system, source_key)
        current = self._sources.get(key)
        expected_from = current.canonical_id if current is not None else None
        # Lock the target and, when the premise is known, its canonical
        # (review F7: locking the from-canonical matters for concurrency
        # with merge/split, whose producers land in the follow-up).
        locked = [target_canonical_id]
        if expected_from is not None and expected_from != target_canonical_id:
            locked.append(expected_from)

        def work(txn: Any) -> tuple[_SourceRecord, bool]:
            fresh = txn.source_resolution(sid)
            if fresh is None:
                raise InvalidTransitionError(
                    "source is not registered in the ledger")
            fresh_canonical = fresh["canonical_entity_id"]
            if fresh_canonical == target_canonical_id:
                # The ledger already reflects the requested target
                # (D3 no-op, or a concurrent decision achieved it):
                # adopt idempotently, no second event, and no re-validation
                # — the committed decision is itself the authority (§7.2).
                return self._adopt_from_fresh(fresh, key, sid), False
            self._require_active_target(txn, target_canonical_id)
            if expected_from is not None and fresh_canonical != expected_from:
                # A competing governed decision moved the source elsewhere
                # under the caller's premise. Never silently re-decide on
                # top of it (§7.2): the caller reloads and re-decides. An
                # unknown premise (stale/empty projection) cannot conflict —
                # the fresh ledger read is the authority (review F1).
                raise IdentityConflictError(
                    "competing identity decision moved the source; "
                    "reload and re-decide")
            record = _SourceRecord(
                sid=sid, namespace=source_namespace, system=source_system,
                key=source_key, canonical_id=target_canonical_id,
                relationship_id=_mint_relationship_id(),
                strategy=STRATEGY_GOVERNED_MANUAL, confidence=confidence,
                decision_event_id="")
            event = self._build_event(
                EventKind.IDENTITY_REASSIGNED, f"identity:source:{sid}", record,
                reason=reason, rationale=[reason],
                canonical={"from_entity_id": fresh_canonical,
                           "to_entity_id": target_canonical_id},
                previous={"relationship_id": fresh["relationship_id"],
                          "canonical_entity_id": fresh_canonical})
            # Append first: a chain conflict must not mutate the projection.
            record.decision_event_id = txn.append(event)
            # Keep the live projection consistent with the ledger decision:
            # the superseded relationship is retained, never deleted. The
            # decision's own `previous` reference is synced too, so a stale
            # projection never leaves an older relationship active (NEW-1).
            self._supersede_relationship(fresh_canonical,
                                         fresh["relationship_id"])
            self._supersede_from_decision(fresh)
            return record, True

        return self._with_retries(key, sid, locked, work)

    def create_canonical(self, *, reason: str,
                         rationale: list[str] | None = None) -> str:
        """Tenant-level governed creation of a source-independent canonical
        (§6 path 2). No canonical locks are needed: the mint touches no
        existing lifecycle state."""
        reason = _validate_reason(reason, OP_CANONICAL_CREATED)
        if rationale is None:
            rationale = []
        if not isinstance(rationale, list) or not all(
                isinstance(item, str) for item in rationale):
            raise InvalidTransitionError("rationale must be a list of strings")
        if len(rationale) < 1:
            raise InvalidTransitionError(
                f"{OP_CANONICAL_CREATED} requires at least one rationale item")
        canonical_id = _mint_canonical_id()
        subject = f"identity:canonical:{canonical_id}"
        payload: dict[str, Any] = {
            "schema": IDENTITY_SCHEMA,
            "operation": OP_CANONICAL_CREATED,
            "reason": reason,
            "rationale": list(rationale),
            "source_identity": None,
            "relationship": None,
            "canonical": {"entity_id": canonical_id},
            "previous": None,
        }
        event = ControlEvent(
            kind=EventKind.IDENTITY_CANONICAL_CREATED, subject=subject,
            actor=self._actor_id, payload=payload)
        self._self_check(event, subject)
        for attempt in range(_MAX_CHAIN_RETRIES):
            try:
                event_id = self._append(event)
                break
            except IdentityConflictError:
                if attempt + 1 < _MAX_CHAIN_RETRIES:
                    continue
                raise
        else:  # pragma: no cover - loop always breaks or raises
            raise IdentityConflictError(
                f"canonical creation conflict persisted for {canonical_id}")
        self._canonicals[canonical_id] = _CanonicalRecord(
            canonical_id=canonical_id, status="active", created_by=event_id)
        return canonical_id

    # -- internals ----------------------------------------------------------------

    def _with_retries(self, key: tuple[str, str, str], sid: str,
                      locked: list[str],
                      work: Callable[[Any], tuple[_SourceRecord, bool]],
                      ) -> IdentityResolution:
        """Run a tier-2 decision transaction with §7.2 failure mapping.

        Only *chain* races (subject-chain serialization) are retried with a
        bounded reload; a governed conflict (a competing decision moved state
        under the caller's premise) propagates immediately — it is never
        silently re-decided."""
        for attempt in range(_MAX_CHAIN_RETRIES):
            try:
                record, created = self._in_decision_transaction(locked, work)
            except _ChainConflictError:
                if attempt + 1 < _MAX_CHAIN_RETRIES:
                    continue
                raise IdentityConflictError(
                    f"identity decision chain conflict persisted after "
                    f"bounded retry for {sid}") from None
            self._commit_source(record, record.decision_event_id)
            return record.resolution(created=created)
        raise IdentityConflictError(  # pragma: no cover - loop returns or raises
            f"identity decision conflict persisted for {sid}")

    def _in_decision_transaction(self, locked: list[str],
                                 work: Callable[[Any], tuple[_SourceRecord, bool]],
                                 ) -> tuple[_SourceRecord, bool]:
        try:
            with self._store.decision_transaction(locked) as txn:
                return work(txn)
        except IdentityRegistryError:
            raise
        except ValueError as exc:
            if _CHAIN_CONFLICT in str(exc):
                raise _ChainConflictError(str(exc)) from exc
            raise IdentityRegistryError(f"identity decision rejected: {exc}") from exc
        except Exception as exc:
            raise IdentityRegistryError("identity store unavailable") from exc

    def _require_active_target(self, txn: Any, target_canonical_id: str) -> None:
        """Validate a reassignment/association target (review F1 semantics).

        Three distinct trust classes (ADR-0024 clarification C10):
        - lifecycle/retirement: ledger-fresh via the transaction
          (``canonical_states``); a recorded retirement always rejects.
        - existence: a ledger creation record (``active``) OR projection
          knowledge. Projection knowledge is sound for existence because
          the projection's canonicals are a subset of ledger truth (built
          from every event at rebuild plus own commits); staleness can
          only cause a safe false rejection (retry after rebuild), never
          a false acceptance.
        - source resolution: always ledger-fresh (never projection).

        Fail closed on protocol violations: any lifecycle state outside the
        documented ``active|retired|unknown`` set rejects (review NEW-2).
        """
        states = txn.canonical_states([target_canonical_id])
        state = states.get(target_canonical_id, "unknown")
        if state == "retired":
            raise UnknownCanonicalError(
                f"canonical {target_canonical_id} is retired")
        if state == "active":
            return
        if state == "unknown":
            if target_canonical_id not in self._canonicals:
                raise UnknownCanonicalError(
                    f"canonical {target_canonical_id} is unknown or not active")
            return
        raise IdentityRegistryError(
            f"unrecognized canonical lifecycle state {state!r} for "
            f"{target_canonical_id}")

    def _supersede_relationship(self, canonical_id: str,
                                relationship_id: str) -> None:
        """Mark one relationship superseded in the live projection (idempotent).

        Adoption paths must keep the projection consistent with the ledger
        decision they adopt: the superseded relationship is retained, never
        deleted, and never left looking active (review NEW-1)."""
        if not canonical_id or not relationship_id:
            return
        old_canonical = self._canonicals.get(canonical_id)
        if old_canonical is None:
            return
        for rel in old_canonical.relationships:
            if rel["relationship_id"] == relationship_id:
                rel["status"] = "superseded"

    def _supersede_from_decision(self, decision: dict[str, Any]) -> None:
        """Sync a decision's `previous` supersession into the projection.

        Accepts either a raw event payload or a fresh-resolution dict; both
        carry `operation` and (for reassignments) `previous`."""
        if decision.get("operation") != OP_SOURCE_REASSIGNED:
            return
        previous = decision.get("previous")
        if not isinstance(previous, dict):
            return
        canonical_id = previous.get("canonical_entity_id")
        relationship_id = previous.get("relationship_id")
        if isinstance(canonical_id, str) and isinstance(relationship_id, str):
            self._supersede_relationship(canonical_id, relationship_id)

    def _read(self, fn: Callable[..., Any], *args: Any) -> Any:
        """Store reads fail closed as registry infrastructure errors (§7.2)."""
        try:
            return fn(*args)
        except IdentityRegistryError:
            raise
        except Exception as exc:
            raise IdentityRegistryError("identity store unavailable") from exc

    def _append(self, event: ControlEvent) -> str:
        """Append with chain-conflict detection; non-chain rejections are
        infrastructure failures (abort), chain conflicts retry (§7.2)."""
        try:
            return self._store.append(event)
        except ValueError as exc:
            if _CHAIN_CONFLICT in str(exc):
                raise _ChainConflictError(str(exc)) from exc
            raise IdentityRegistryError(f"identity append rejected: {exc}") from exc
        except IdentityRegistryError:
            raise
        except Exception as exc:
            raise IdentityRegistryError("identity store unavailable") from exc

    def _self_check(self, event: ControlEvent, subject: str) -> None:
        problems = validate_identity_event(
            kind=event.kind.value, subject=subject,
            tenant_id=self._tenant_id, payload=event.payload)
        if problems:
            raise IdentityRegistryError(
                f"internal identity event construction invalid: {'; '.join(problems)}")

    def _build_event(self, kind: EventKind, subject: str,
                     record: _SourceRecord, *, reason: str = "",
                     rationale: list[str] | None = None,
                     canonical: dict[str, str] | None = None,
                     previous: dict[str, str] | None = None) -> ControlEvent:
        strategy = record.strategy
        operation = _OPERATION_BY_STRATEGY[strategy]
        if canonical is None:
            canonical = ({"from_entity_id": "", "to_entity_id": record.canonical_id}
                         if operation == OP_SOURCE_REASSIGNED
                         else {"entity_id": record.canonical_id})
        payload: dict[str, Any] = {
            "schema": IDENTITY_SCHEMA,
            "operation": operation,
            "reason": reason,
            "rationale": list(rationale or []),
            "source_identity": {
                "id": record.sid,
                "source_namespace": record.namespace,
                "source_system": record.system,
                "source_key": record.key,
            },
            "relationship": {
                "id": record.relationship_id,
                "strategy": strategy,
                "confidence": record.confidence,
                "cross_source_resolution": strategy != STRATEGY_AUTO_INITIAL,
            },
            "canonical": canonical,
            "previous": previous,
        }
        if operation == OP_SOURCE_AUTO_ASSIGNED:
            payload["rationale"] = rationale or [
                "first encounter; no cross-source resolution performed"]
        event = ControlEvent(kind=kind, subject=subject, actor=self._actor_id,
                             payload=payload)
        self._self_check(event, subject)
        return event

    def _adopt(self, winner: ControlEvent, key: tuple[str, str, str],
               sid: str) -> _SourceRecord:
        """Adopt a committed ledger decision (validated here: the adoption
        path must not trust the ledger blindly)."""
        problems = validate_identity_event(
            kind=winner.kind.value, subject=winner.subject,
            tenant_id=self._tenant_id, payload=winner.payload)
        if problems:
            raise IdentityRegistryError(
                f"concurrent event for {sid} failed validation: {'; '.join(problems)}")
        if winner.payload.get("operation") not in (
                OP_SOURCE_AUTO_ASSIGNED, OP_SOURCE_GOVERNED_ASSOCIATED,
                OP_SOURCE_REASSIGNED):
            raise IdentityRegistryError(
                f"concurrent event for {sid} has operation "
                f"{winner.payload.get('operation')!r}")
        try:
            record = _record_from_payload(winner.payload, winner.id())
        except (KeyError, TypeError) as exc:
            raise IdentityRegistryError(
                f"concurrent assignment event for {sid} is malformed") from exc
        if record.sid != sid:
            raise IdentityRegistryError(
                f"concurrent event subject/identity mismatch for {sid}")
        return record

    def _adopt_from_fresh(self, fresh: dict[str, Any],
                          key: tuple[str, str, str], sid: str) -> _SourceRecord:
        """Adopt a committed ledger decision into the projection.

        The ledger is append-only and every row was validated at append
        (self-check) and again at rebuild; the fresh read validates the
        identifier formats here as defense in depth (§2)."""
        namespace, system, source_key = key
        canonical_id = fresh["canonical_entity_id"]
        relationship_id = fresh["relationship_id"]
        if not is_cen(canonical_id) or not is_rel(relationship_id):
            raise IdentityRegistryError(
                f"concurrent decision for {sid} has malformed identifiers")
        record = _SourceRecord(
            sid=sid, namespace=namespace, system=system, key=source_key,
            canonical_id=canonical_id,
            relationship_id=fresh["relationship_id"],
            strategy=fresh["strategy"], confidence=fresh["confidence"],
            decision_event_id=fresh["event_id"])
        # Adoption keeps the projection consistent with the decision it
        # adopts: a reassignment's superseded relationship must not linger
        # as active in the live projection (NEW-1).
        self._supersede_from_decision(fresh)
        self._sources[key] = record
        return record

    def _commit_source(self, record: _SourceRecord, event_id: str) -> None:
        record.decision_event_id = event_id
        self._sources[(record.namespace, record.system, record.key)] = record
        canonical = self._canonicals.get(record.canonical_id)
        if canonical is None:
            canonical = _CanonicalRecord(canonical_id=record.canonical_id,
                                         created_by=event_id)
            self._canonicals[record.canonical_id] = canonical
        canonical.status = "active"
        if not any(rel["relationship_id"] == record.relationship_id
                   for rel in canonical.relationships):
            canonical.relationships.append({
                "relationship_id": record.relationship_id,
                "source_namespace": record.namespace,
                "source_system": record.system,
                "source_key": record.key,
                "status": "active",
                "strategy": record.strategy,
                "confidence": record.confidence,
                "decision_event_id": event_id,
            })
