# AI-Model: Qwen4 35B-A3B
# AI-Provider: nvidia
# AI-Tool: OpenCode
# AI-Role: Author

"""Durable identity registry tests (ADR-0024).

Fake-store tests run everywhere; the DSN-gated PostgreSQL tests (fixture
imported from test_control_postgres) exercise the real advisory locks,
decision transactions, and ledger replay against a disposable database.
"""

from __future__ import annotations

import dataclasses
import json
import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest
from test_control_postgres import control_pg  # noqa: F401 - DSN-gated fixture

from sematik.control import (
    ControlEvent,
    EventKind,
    PostgresControlStore,
    SQLiteControlStore,
)
from sematik.identity import (
    IdentityConflictError,
    IdentityRegistryError,
    InvalidTransitionError,
    UnknownCanonicalError,
    derive_source_identity_id,
    is_cen,
)
from sematik.identity_registry import DurableIdentityRegistry

TENANT = "tenant-a"
ISSUER = "https://idp.example"
ACTOR = "actor-x"
NS = "default"
SYSTEM = "legacy-db"
KEY = "001-002"
SID = derive_source_identity_id(TENANT, NS, SYSTEM, KEY)
SUBJECT = f"identity:source:{SID}"


# ---------------------------------------------------------------------------
# Test-only tenant-scoped store (SQLite + process locks emulating advisory
# locks). Reads are tenant-filtered even when two stores share one file,
# emulating RLS partitioning.
# ---------------------------------------------------------------------------

_TENANT_LOCKS: dict[str, threading.Lock] = {}
_DECISION_LOCKS: dict[str, threading.Lock] = {}
_LOCKS_GUARD = threading.Lock()


def _tenant_lock(tenant_id: str) -> threading.Lock:
    with _LOCKS_GUARD:
        return _TENANT_LOCKS.setdefault(f"tenant:{tenant_id}", threading.Lock())


def _decision_lock(key: str) -> threading.Lock:
    with _LOCKS_GUARD:
        return _DECISION_LOCKS.setdefault(f"decision:{key}", threading.Lock())


class _FakeDecisionTransaction:
    def __init__(self, store: _FakeScopedStore, conn: sqlite3.Connection):
        self._store = store
        self._conn = conn

    def append(self, event: ControlEvent) -> str:
        if event.actor != self._store.actor_id:
            raise ValueError("Control event actor does not match authenticated actor")
        conn = self._conn
        row = conn.execute(
            "SELECT COALESCE(MAX(seq), 0) + 1 FROM events WHERE tenant = ?",
            (self._store.tenant_id,)).fetchone()
        seq = int(row[0])
        previous = conn.execute(
            "SELECT id FROM events WHERE tenant = ? AND subject = ? "
            "ORDER BY seq DESC LIMIT 1",
            (self._store.tenant_id, event.subject)).fetchone()
        expected_prev = previous[0] if previous else None
        if event.prev not in (None, "", expected_prev):
            raise ValueError("Control event prev does not match the subject chain")
        if event.prev in (None, ""):
            object.__setattr__(event, "prev", expected_prev)
        event_id = event.id()
        conn.execute(
            "INSERT INTO events (tenant, id, kind, subject, actor, payload, prev, "
            "recorded_at, seq) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (self._store.tenant_id, event_id, event.kind.value, event.subject,
             event.actor, json.dumps(event.payload), event.prev,
             event.recorded_at, seq))
        return event_id

    def canonical_states(self, canonical_ids: list[str]) -> dict[str, str]:
        out: dict[str, str] = {}
        for cid in canonical_ids:
            row = self._conn.execute(
                "SELECT payload FROM events WHERE tenant = ? AND subject = ? "
                "ORDER BY seq DESC LIMIT 1",
                (self._store.tenant_id, f"identity:canonical:{cid}")).fetchone()
            if row is None:
                out[cid] = "unknown"
                continue
            operation = json.loads(row[0]).get("operation")
            out[cid] = ("retired"
                        if operation in ("entity_merged", "entity_split")
                        else "active")
        return out

    def source_resolution(self, sid: str) -> dict[str, Any] | None:
        row = self._conn.execute(
            "SELECT id, payload FROM events WHERE tenant = ? AND subject = ? "
            "ORDER BY seq DESC LIMIT 1",
            (self._store.tenant_id, f"identity:source:{sid}")).fetchone()
        if row is None:
            return None
        payload = json.loads(row[1])
        operation = payload.get("operation")
        if operation not in ("source_auto_assigned", "source_governed_associated",
                             "source_reassigned"):
            return None
        canonical = payload.get("canonical") or {}
        relationship = payload.get("relationship") or {}
        return {
            "event_id": row[0],
            "operation": operation,
            "canonical_entity_id": (canonical.get("to_entity_id")
                                    or canonical.get("entity_id")),
            "relationship_id": relationship.get("id"),
            "strategy": relationship.get("strategy"),
            "confidence": relationship.get("confidence"),
            "previous": payload.get("previous"),
        }


class _FakeScopedStore:
    """Tenant-scoped control-store fake with the ADR-0024 §7 capabilities."""

    def __init__(self, db_path: Path, *, tenant_id: str = TENANT,
                 issuer: str = ISSUER, actor_id: str = ACTOR):
        self.db_path = Path(db_path)
        self.tenant_id = tenant_id
        self.issuer = issuer
        self.actor_id = actor_id
        self.read_count = 0
        with self._connect() as conn:
            conn.execute(
                """CREATE TABLE IF NOT EXISTS events (
                    tenant TEXT NOT NULL,
                    id TEXT PRIMARY KEY,
                    kind TEXT NOT NULL,
                    subject TEXT NOT NULL,
                    actor TEXT NOT NULL,
                    payload TEXT NOT NULL,
                    prev TEXT,
                    recorded_at REAL NOT NULL,
                    seq INTEGER NOT NULL,
                    UNIQUE (tenant, seq)
                )""")

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=30)
        conn.row_factory = sqlite3.Row
        return conn

    def append(self, event: ControlEvent) -> str:
        if event.actor != self.actor_id:
            raise ValueError("Control event actor does not match authenticated actor")
        with _tenant_lock(self.tenant_id):
            conn = self._connect()
            try:
                with conn:
                    row = conn.execute(
                        "SELECT COALESCE(MAX(seq), 0) + 1 FROM events "
                        "WHERE tenant = ?", (self.tenant_id,)).fetchone()
                    seq = int(row[0])
                    previous = conn.execute(
                        "SELECT id FROM events WHERE tenant = ? AND subject = ? "
                        "ORDER BY seq DESC LIMIT 1",
                        (self.tenant_id, event.subject)).fetchone()
                    expected_prev = previous[0] if previous else None
                    if event.prev not in (None, "", expected_prev):
                        raise ValueError(
                            "Control event prev does not match the subject chain")
                    if event.prev in (None, ""):
                        object.__setattr__(event, "prev", expected_prev)
                    event_id = event.id()
                    conn.execute(
                        "INSERT INTO events (tenant, id, kind, subject, actor, "
                        "payload, prev, recorded_at, seq) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (self.tenant_id, event_id, event.kind.value, event.subject,
                         event.actor, json.dumps(event.payload), event.prev,
                         event.recorded_at, seq))
                return event_id
            finally:
                conn.close()

    def get(self, event_id: str) -> ControlEvent | None:
        self.read_count += 1
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT id, kind, subject, actor, payload, prev, recorded_at, seq "
                "FROM events WHERE tenant = ? AND id = ?",
                (self.tenant_id, event_id)).fetchone()
            return self._reconstruct(row) if row is not None else None
        finally:
            conn.close()

    def resolve_subject(self, subject: str) -> list[str]:
        self.read_count += 1
        conn = self._connect()
        try:
            rows = conn.execute(
                "SELECT id FROM events WHERE tenant = ? AND subject = ? ORDER BY seq",
                (self.tenant_id, subject)).fetchall()
            return [row[0] for row in rows]
        finally:
            conn.close()

    def events_of_kind(self, kind: Any) -> list[ControlEvent]:
        self.read_count += 1
        kind_value = kind.value if isinstance(kind, EventKind) else kind
        conn = self._connect()
        try:
            rows = conn.execute(
                "SELECT id, kind, subject, actor, payload, prev, recorded_at, seq "
                "FROM events WHERE tenant = ? AND kind = ? ORDER BY seq",
                (self.tenant_id, kind_value)).fetchall()
            return [self._reconstruct(row) for row in rows]
        finally:
            conn.close()

    def latest_approval(self, mapping_digest: str):
        # Delegate to the engine store's reconstruction (MappingApproved cast
        # + stored-id integrity check); the per-tenant file needs no tenant
        # filter.
        store = SQLiteControlStore(self.db_path)
        try:
            return store.latest_approval(mapping_digest)
        finally:
            store.close()

    @contextmanager
    def decision_transaction(self, locked_canonicals: list[str]):
        # Lock order mirrors PostgreSQL: tenant seq lock first, then sorted
        # tenant-scoped canonical locks (deadlock-free).
        tenant_lk = _tenant_lock(self.tenant_id)
        tenant_lk.acquire()
        canonical_lks = []
        try:
            for cid in sorted(set(locked_canonicals)):
                lk = _decision_lock(f"{self.tenant_id}:{cid}")
                lk.acquire()
                canonical_lks.append(lk)
            conn = self._connect()
            try:
                with conn:
                    yield _FakeDecisionTransaction(self, conn)
            finally:
                conn.close()
        finally:
            for lk in reversed(canonical_lks):
                lk.release()
            tenant_lk.release()

    @staticmethod
    def _reconstruct(row: sqlite3.Row) -> ControlEvent:
        # Reuse the engine store's reconstruction: it carries the
        # MappingApproved cast and the stored-id integrity check.
        return SQLiteControlStore._row_to_event(tuple(row))


class _BrokenStore:
    """Infrastructure failure emulation (§7.2: abort, never degrade)."""

    tenant_id = TENANT
    actor_id = ACTOR

    def events_of_kind(self, kind):
        raise RuntimeError("store down")

    def resolve_subject(self, subject):
        raise RuntimeError("store down")

    def get(self, event_id):
        raise RuntimeError("store down")

    def append(self, event):
        raise RuntimeError("store down")

    def decision_transaction(self, locked_canonicals):
        raise RuntimeError("store down")
        yield  # pragma: no cover - makes this a context manager


@pytest.fixture
def store(tmp_path: Path) -> _FakeScopedStore:
    return _FakeScopedStore(tmp_path / "identity.sqlite3")


@pytest.fixture
def registry(store: _FakeScopedStore) -> DurableIdentityRegistry:
    return DurableIdentityRegistry(store)


def _event_count(store: _FakeScopedStore, kind: EventKind) -> int:
    return len(store.events_of_kind(kind))


# ---------------------------------------------------------------------------
# Registration, idempotency, and the exactly-once barrier (§7.2 tier 1)
# ---------------------------------------------------------------------------


def test_registration_appends_one_auto_assignment(registry, store):
    resolution = registry.register_source(
        source_namespace=NS, source_system=SYSTEM, source_key=KEY)
    assert resolution.created
    assert resolution.strategy == "auto-initial"
    assert resolution.confidence is None
    assert resolution.source_identity_id == SID
    assert is_cen(resolution.canonical_entity_id)
    assert _event_count(store, EventKind.IDENTITY_ASSIGNED) == 1
    events = store.events_of_kind(EventKind.IDENTITY_ASSIGNED)
    assert events[0].subject == SUBJECT
    assert events[0].actor == ACTOR
    assert events[0].payload["relationship"]["cross_source_resolution"] is False


def test_duplicate_registration_is_idempotent_single_event(registry, store):
    first = registry.register_source(
        source_namespace=NS, source_system=SYSTEM, source_key=KEY)
    second = registry.register_source(
        source_namespace=NS, source_system=SYSTEM, source_key=KEY)
    assert not second.created
    assert second.canonical_entity_id == first.canonical_entity_id
    assert second.relationship_id == first.relationship_id
    assert _event_count(store, EventKind.IDENTITY_ASSIGNED) == 1


def test_concurrent_registration_yields_exactly_one_event(tmp_path: Path):
    db = tmp_path / "concurrent.sqlite3"
    shared = _FakeScopedStore(db)
    results: list[Any] = []
    errors: list[BaseException] = []
    barrier = threading.Barrier(8)

    def worker():
        try:
            # Fresh registry per thread: the race is at the store level.
            reg = DurableIdentityRegistry(_FakeScopedStore(db))
            barrier.wait()
            results.append(reg.register_source(
                source_namespace=NS, source_system=SYSTEM, source_key=KEY))
        except BaseException as exc:  # noqa: BLE001 - collected for assertion
            errors.append(exc)

    threads = [threading.Thread(target=worker) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert not errors, errors
    assert len(results) == 8
    canonicals = {result.canonical_entity_id for result in results}
    assert len(canonicals) == 1, "all threads must observe the same canonical"
    assert sum(1 for result in results if result.created) == 1
    assert len(shared.events_of_kind(EventKind.IDENTITY_ASSIGNED)) == 1


# ---------------------------------------------------------------------------
# Restart recovery and rebuild determinism (§7.3, §10.2)
# ---------------------------------------------------------------------------


def test_restart_recovery_rebuilds_identical_projection(registry, store):
    registry.register_source(
        source_namespace=NS, source_system=SYSTEM, source_key=KEY)
    target = registry.create_canonical(
        reason="consolidation", rationale=["governance review"])
    registry.associate_source_with_canonical(
        source_namespace="site-b", source_system="exports", source_key="k9",
        target_canonical_id=target, reason="same parcel", confidence=1.0)
    registry.reassign(
        source_namespace=NS, source_system=SYSTEM, source_key=KEY,
        target_canonical_id=target, reason="deed review", confidence=1.0)
    before_main = registry.resolve(
        source_namespace=NS, source_system=SYSTEM, source_key=KEY)
    before_site = registry.resolve(
        source_namespace="site-b", source_system="exports", source_key="k9")

    # "Restart": a fresh registry over the same ledger replays at construction.
    fresh = DurableIdentityRegistry(_FakeScopedStore(store.db_path))
    after_main = fresh.resolve(
        source_namespace=NS, source_system=SYSTEM, source_key=KEY)
    after_site = fresh.resolve(
        source_namespace="site-b", source_system="exports", source_key="k9")
    assert after_main == before_main
    assert after_site == before_site
    assert after_main.canonical_entity_id == target
    assert after_main.strategy == "governed-manual"
    # Rebuild is deterministic across repeated replays.
    fresh.rebuild()
    assert fresh.resolve(
        source_namespace=NS, source_system=SYSTEM,
        source_key=KEY) == after_main


def test_rebuild_rejects_tampered_payload_fail_closed(store):
    registry = DurableIdentityRegistry(store)
    registry.register_source(
        source_namespace=NS, source_system=SYSTEM, source_key=KEY)
    # Tamper with a stored payload (simulated ledger corruption): the
    # stored-id integrity check rejects reconstruction, fail closed.
    conn = sqlite3.connect(str(store.db_path))
    try:
        conn.execute(
            "UPDATE events SET payload = ? WHERE kind = ?",
            (json.dumps({"schema": "sematik-identity-decision-v999"}),
             "IdentityAssigned"))
        conn.commit()
    finally:
        conn.close()
    with pytest.raises(IdentityRegistryError):
        DurableIdentityRegistry(store)


def test_rebuild_rejects_schema_invalid_event_fail_closed(store):
    # An internally consistent (id-valid) but schema-invalid event — e.g.
    # written directly to the store, bypassing registry self-checks — must
    # fail closed at replay validation.
    store.append(ControlEvent(
        kind=EventKind.IDENTITY_ASSIGNED,
        subject=f"identity:source:{SID}",
        actor=ACTOR,
        payload={"schema": "sematik-identity-decision-v999", "operation": "x"},
    ))
    with pytest.raises(IdentityRegistryError, match="replay rejected"):
        DurableIdentityRegistry(store)


# ---------------------------------------------------------------------------
# Governed operations (§4/§5): association, reassignment, creation
# ---------------------------------------------------------------------------


def test_association_without_intermediate_mint(registry, store):
    cid = registry.create_canonical(
        reason="expert determination", rationale=["RTC-110"])
    associated = registry.associate_source_with_canonical(
        source_namespace="site-b", source_system="exports", source_key=KEY,
        target_canonical_id=cid, reason="same parcel", confidence=1.0)
    assert associated.canonical_entity_id == cid
    assert associated.strategy == "governed-association"
    assert associated.created
    # Exactly one canonical_created event exists (the sourceless creation);
    # the association minted no intermediate canonical.
    assert _event_count(store, EventKind.IDENTITY_CANONICAL_CREATED) == 1
    assignments = store.events_of_kind(EventKind.IDENTITY_ASSIGNED)
    assert len(assignments) == 1
    assert assignments[0].payload["relationship"]["cross_source_resolution"] is True
    assert assignments[0].payload["reason"] == "same parcel"


def test_association_of_registered_source_is_invalid(registry):
    registry.register_source(
        source_namespace=NS, source_system=SYSTEM, source_key=KEY)
    target = registry.create_canonical(
        reason="r", rationale=["x"])
    with pytest.raises(InvalidTransitionError, match="already registered"):
        registry.associate_source_with_canonical(
            source_namespace=NS, source_system=SYSTEM, source_key=KEY,
            target_canonical_id=target, reason="r", confidence=1.0)


def test_association_to_unknown_canonical_rejected(registry):
    missing = "cen_" + "e" * 32
    with pytest.raises(UnknownCanonicalError):
        registry.associate_source_with_canonical(
            source_namespace=NS, source_system=SYSTEM, source_key=KEY,
            target_canonical_id=missing, reason="r", confidence=1.0)


def test_reassignment_records_history_and_supersedes(registry, store):
    initial = registry.register_source(
        source_namespace=NS, source_system=SYSTEM, source_key=KEY)
    target = registry.create_canonical(
        reason="consolidation", rationale=["governance review"])
    moved = registry.reassign(
        source_namespace=NS, source_system=SYSTEM, source_key=KEY,
        target_canonical_id=target, reason="deed review", confidence=0.95)
    assert moved.created
    assert moved.canonical_entity_id == target
    assert moved.strategy == "governed-manual"
    assert moved.confidence == 0.95

    reassigned_events = store.events_of_kind(EventKind.IDENTITY_REASSIGNED)
    assert len(reassigned_events) == 1
    payload = reassigned_events[0].payload
    assert payload["canonical"] == {"from_entity_id": initial.canonical_entity_id,
                                    "to_entity_id": target}
    assert payload["previous"]["canonical_entity_id"] == \
        initial.canonical_entity_id
    assert payload["reason"] == "deed review"

    # History retained: old relationship superseded, new one active.
    old_rels = registry.relationships_of(
        canonical_entity_id=initial.canonical_entity_id)
    assert any(rel["status"] == "superseded" for rel in old_rels)
    new_rels = registry.relationships_of(canonical_entity_id=target)
    assert len(new_rels) == 1 and new_rels[0]["status"] == "active"
    # The projection resolves to the new canonical after rebuild too.
    fresh = DurableIdentityRegistry(_FakeScopedStore(store.db_path))
    assert fresh.resolve(
        source_namespace=NS, source_system=SYSTEM,
        source_key=KEY).canonical_entity_id == target


def test_reassignment_of_unregistered_source_invalid(registry):
    target = registry.create_canonical(reason="r", rationale=["x"])
    with pytest.raises(InvalidTransitionError, match="not registered"):
        registry.reassign(
            source_namespace=NS, source_system=SYSTEM, source_key=KEY,
            target_canonical_id=target, reason="r", confidence=1.0)


def test_same_target_reassignment_is_noop(registry, store):
    registered = registry.register_source(
        source_namespace=NS, source_system=SYSTEM, source_key=KEY)
    before = _event_count(store, EventKind.IDENTITY_REASSIGNED)
    noop = registry.reassign(
        source_namespace=NS, source_system=SYSTEM, source_key=KEY,
        target_canonical_id=registered.canonical_entity_id,
        reason="again", confidence=1.0)
    assert not noop.created
    assert noop.relationship_id == registered.relationship_id
    assert _event_count(store, EventKind.IDENTITY_REASSIGNED) == before


def test_competing_reassignment_raises_conflict_never_silent(registry, store):
    """§7.2: a competing governed decision moving the source elsewhere under
    the caller's premise raises IdentityConflictError — the caller's
    reassignment is never silently applied on top of it."""
    registry.register_source(
        source_namespace=NS, source_system=SYSTEM, source_key=KEY)
    target_b = registry.create_canonical(reason="r-b", rationale=["x"])
    target_c = registry.create_canonical(reason="r-c", rationale=["x"])

    # A second "process" (fresh projection over the same ledger) reassigns
    # the source to B. The first registry's projection is now stale (still A).
    other = DurableIdentityRegistry(store)
    other.reassign(
        source_namespace=NS, source_system=SYSTEM, source_key=KEY,
        target_canonical_id=target_b, reason="first decision", confidence=1.0)

    with pytest.raises(IdentityConflictError, match="competing"):
        registry.reassign(
            source_namespace=NS, source_system=SYSTEM, source_key=KEY,
            target_canonical_id=target_c, reason="second decision",
            confidence=1.0)
    # The source remains at the winner's canonical; no second event landed.
    assert len(store.events_of_kind(EventKind.IDENTITY_REASSIGNED)) == 1


def test_reassignment_idempotent_when_target_already_achieved(registry):
    """§7.2: if the winner's decision already moved the source to the
    requested target, the competing call adopts idempotently (no event)."""
    registry.register_source(
        source_namespace=NS, source_system=SYSTEM, source_key=KEY)
    target = registry.create_canonical(reason="r", rationale=["x"])
    other = DurableIdentityRegistry(registry._store)
    other.reassign(
        source_namespace=NS, source_system=SYSTEM, source_key=KEY,
        target_canonical_id=target, reason="first decision", confidence=1.0)
    adopted = registry.reassign(
        source_namespace=NS, source_system=SYSTEM, source_key=KEY,
        target_canonical_id=target, reason="same target", confidence=1.0)
    assert not adopted.created
    assert adopted.canonical_entity_id == target
    assert len(other.relationships_of(canonical_entity_id=target)) == 1


def test_governed_validations_fail_closed(registry):
    registry.register_source(
        source_namespace=NS, source_system=SYSTEM, source_key=KEY)
    target = registry.create_canonical(reason="r", rationale=["x"])
    with pytest.raises(InvalidTransitionError, match="reason"):
        registry.reassign(
            source_namespace=NS, source_system=SYSTEM, source_key=KEY,
            target_canonical_id=target, reason="  ", confidence=1.0)
    with pytest.raises(InvalidTransitionError, match="confidence"):
        registry.reassign(
            source_namespace=NS, source_system=SYSTEM, source_key=KEY,
            target_canonical_id=target, reason="r", confidence=None)
    with pytest.raises(InvalidTransitionError, match="cen_"):
        registry.associate_source_with_canonical(
            source_namespace="ns2", source_system=SYSTEM, source_key=KEY,
            target_canonical_id="cen_short", reason="r", confidence=1.0)
    with pytest.raises(InvalidTransitionError, match="rationale"):
        registry.create_canonical(reason="r", rationale=[])


def test_create_canonical_is_sourceless_and_active(registry, store):
    cid = registry.create_canonical(
        reason="expert determination", rationale=["RTC-110", "site survey"])
    assert is_cen(cid)
    assert registry.relationships_of(canonical_entity_id=cid) == []
    created = store.events_of_kind(EventKind.IDENTITY_CANONICAL_CREATED)
    assert len(created) == 1
    assert created[0].payload["source_identity"] is None
    assert created[0].payload["relationship"] is None
    assert created[0].subject == f"identity:canonical:{cid}"
    # A sourceless canonical participates in no resolution.
    assert registry.resolve(
        source_namespace=NS, source_system=SYSTEM, source_key=KEY) is None


# ---------------------------------------------------------------------------
# Isolation: tenants and namespaces (§3.1)
# ---------------------------------------------------------------------------


def test_cross_tenant_isolation(tmp_path: Path):
    db = tmp_path / "shared.sqlite3"
    store_a = _FakeScopedStore(db, tenant_id="tenant-a")
    store_b = _FakeScopedStore(db, tenant_id="tenant-b")
    reg_a = DurableIdentityRegistry(store_a)
    reg_b = DurableIdentityRegistry(store_b)

    resolution = reg_a.register_source(
        source_namespace=NS, source_system=SYSTEM, source_key=KEY)
    # Tenant B cannot see tenant A's identities, events, or canonicals.
    assert reg_b.resolve(
        source_namespace=NS, source_system=SYSTEM, source_key=KEY) is None
    assert store_b.events_of_kind(EventKind.IDENTITY_ASSIGNED) == []
    # §3.1: a cross-tenant canonical is unknown, not merely forbidden.
    with pytest.raises(UnknownCanonicalError):
        reg_b.relationships_of(
            canonical_entity_id=resolution.canonical_entity_id)
    # Tenant B's own registration is independent.
    resolution_b = reg_b.register_source(
        source_namespace=NS, source_system=SYSTEM, source_key=KEY)
    assert resolution_b.source_identity_id != resolution.source_identity_id
    assert resolution_b.canonical_entity_id != resolution.canonical_entity_id


def test_namespace_isolation(registry):
    a = registry.register_source(
        source_namespace="ns-a", source_system=SYSTEM, source_key=KEY)
    b = registry.register_source(
        source_namespace="ns-b", source_system=SYSTEM, source_key=KEY)
    assert a.source_identity_id != b.source_identity_id
    assert a.canonical_entity_id != b.canonical_entity_id


def test_permitted_namespaces_fail_closed(store):
    registry = DurableIdentityRegistry(store, permitted_namespaces={"prod"})
    with pytest.raises(InvalidTransitionError, match="inconsistent"):
        registry.register_source(
            source_namespace="dev", source_system=SYSTEM, source_key=KEY)
    registry.register_source(
        source_namespace="prod", source_system=SYSTEM, source_key=KEY)
    assert registry.resolve(
        source_namespace="prod", source_system=SYSTEM,
        source_key=KEY) is not None


# ---------------------------------------------------------------------------
# Projection discipline (§7.3) and infrastructure failure (§7.2)
# ---------------------------------------------------------------------------


def test_resolve_never_replays_the_ledger(store):
    registry = DurableIdentityRegistry(store)
    registered = registry.register_source(
        source_namespace=NS, source_system=SYSTEM, source_key=KEY)
    store.read_count = 0
    kind_scan_calls = {"n": 0}
    original_events_of_kind = store.events_of_kind

    def counting_events_of_kind(kind):
        kind_scan_calls["n"] += 1
        return original_events_of_kind(kind)

    store.events_of_kind = counting_events_of_kind
    # resolve() is the projection read interface: zero store reads (§7.3).
    assert registry.resolve(
        source_namespace=NS, source_system=SYSTEM, source_key=KEY) is not None
    assert store.read_count == 0
    # register_source on a known source is ledger-verified (F1: the
    # projection is never trusted) but only through bounded chain reads —
    # never a full replay: events_of_kind stays rebuild-only (§7.1).
    existing = registry.register_source(
        source_namespace=NS, source_system=SYSTEM, source_key=KEY)
    assert not existing.created
    assert existing.canonical_entity_id == registered.canonical_entity_id
    assert kind_scan_calls["n"] == 0, (
        "register_source replayed the ledger via events_of_kind")


def test_infrastructure_failure_aborts_construction(store):
    with pytest.raises(IdentityRegistryError, match="store unavailable"):
        DurableIdentityRegistry(_BrokenStore())


def test_infrastructure_failure_aborts_operations(registry, monkeypatch):
    registry.register_source(
        source_namespace=NS, source_system=SYSTEM, source_key=KEY)

    def broken_decision_transaction(locked):
        raise RuntimeError("store down")
        yield  # pragma: no cover

    monkeypatch.setattr(registry._store, "decision_transaction",
                        broken_decision_transaction)
    target = registry.create_canonical(reason="r", rationale=["x"])
    with pytest.raises(IdentityRegistryError, match="store unavailable"):
        registry.associate_source_with_canonical(
            source_namespace="ns2", source_system=SYSTEM, source_key="k2",
            target_canonical_id=target, reason="r", confidence=1.0)


# ---------------------------------------------------------------------------
# DSN-gated PostgreSQL integration (real advisory locks + decision txns)
# ---------------------------------------------------------------------------


def _pg_scoped(control_pg) -> PostgresControlStore:  # noqa: F811 - fixture value param
    store = PostgresControlStore(postgres_dsn=control_pg.app_dsn)
    return store.scoped(
        tenant_id=control_pg.tenant, issuer=control_pg.issuer,
        actor_id="identity-actor")


def test_pg_registration_recovery_and_history(control_pg):  # noqa: F811 - pytest fixture injection
    scoped = _pg_scoped(control_pg)
    registry = DurableIdentityRegistry(scoped)
    tenant = control_pg.tenant
    sid = derive_source_identity_id(tenant, NS, SYSTEM, "pg-key")

    resolution = registry.register_source(
        source_namespace=NS, source_system=SYSTEM, source_key="pg-key")
    assert resolution.created
    assert resolution.source_identity_id == sid

    # Exactly one assignment event on the real ledger.
    events = scoped.resolve_subject(f"identity:source:{sid}")
    assert len(events) == 1

    # Restart recovery on the real store.
    fresh = DurableIdentityRegistry(_pg_scoped(control_pg))
    resolved = fresh.resolve(
        source_namespace=NS, source_system=SYSTEM, source_key="pg-key")
    assert resolved == dataclasses.replace(resolution, created=False)

    # Governed reassignment with real decision transactions.
    target = registry.create_canonical(
        reason="pg consolidation", rationale=["governance review"])
    moved = registry.reassign(
        source_namespace=NS, source_system=SYSTEM, source_key="pg-key",
        target_canonical_id=target, reason="pg deed review", confidence=1.0)
    assert moved.created
    after = DurableIdentityRegistry(_pg_scoped(control_pg)).resolve(
        source_namespace=NS, source_system=SYSTEM, source_key="pg-key")
    assert after.canonical_entity_id == target
    assert after.strategy == "governed-manual"


def test_pg_concurrent_registration_exactly_one_event(control_pg):  # noqa: F811 - pytest fixture injection
    scoped = _pg_scoped(control_pg)
    tenant = control_pg.tenant
    sid = derive_source_identity_id(tenant, "pg-conc", SYSTEM, "conc-key")
    results: list[Any] = []
    errors: list[BaseException] = []
    barrier = threading.Barrier(8)

    def worker():
        try:
            reg = DurableIdentityRegistry(_pg_scoped(control_pg))
            barrier.wait()
            results.append(reg.register_source(
                source_namespace="pg-conc", source_system=SYSTEM,
                source_key="conc-key"))
        except BaseException as exc:  # noqa: BLE001 - collected for assertion
            errors.append(exc)

    threads = [threading.Thread(target=worker) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert not errors, errors
    assert len(results) == 8
    assert len({r.canonical_entity_id for r in results}) == 1
    assert sum(1 for r in results if r.created) == 1
    chain = scoped.resolve_subject(f"identity:source:{sid}")
    assert len(chain) == 1, "the prev-chain barrier must yield exactly one event"


def test_pg_events_of_kind_is_seq_ordered(control_pg):  # noqa: F811 - pytest fixture injection
    scoped = _pg_scoped(control_pg)
    registry = DurableIdentityRegistry(scoped)
    registry.register_source(
        source_namespace="pg-order", source_system=SYSTEM, source_key="k1")
    registry.register_source(
        source_namespace="pg-order", source_system=SYSTEM, source_key="k2")
    events = scoped.events_of_kind(EventKind.IDENTITY_ASSIGNED)
    order = [e.seq for e in events]
    assert order == sorted(order)
    assert all(e.seq > 0 for e in events)


# ---------------------------------------------------------------------------
# Review-remediation regressions (Flint v1.1 findings F1/F3/F5/F6, 2026-12-28)
# ---------------------------------------------------------------------------


def test_stale_projection_register_duplicate_returns_ledger_resolution(store):
    """F1: the projection is never trusted for write decisions — a stale
    duplicate registration returns the ledger's current resolution, not the
    superseded projection record."""
    reg_a = DurableIdentityRegistry(store)
    reg_a.register_source(
        source_namespace=NS, source_system=SYSTEM, source_key=KEY)
    reg_b = DurableIdentityRegistry(store)  # projection: X -> C_auto
    target = reg_a.create_canonical(
        reason="consolidation", rationale=["governance review"])
    reg_a.reassign(
        source_namespace=NS, source_system=SYSTEM, source_key=KEY,
        target_canonical_id=target, reason="deed review", confidence=1.0)

    stale = reg_b.register_source(
        source_namespace=NS, source_system=SYSTEM, source_key=KEY)
    assert not stale.created
    assert stale.canonical_entity_id == target
    assert stale.strategy == "governed-manual"


def test_stale_projection_reassign_to_stale_canonical_conflicts(store):
    """F1: reassigning to the stale canonical is a governed conflict — never
    a silent no-op — and the ledger stays untouched."""
    reg_a = DurableIdentityRegistry(store)
    initial = reg_a.register_source(
        source_namespace=NS, source_system=SYSTEM, source_key=KEY)
    reg_b = DurableIdentityRegistry(store)  # premise: X -> initial canonical
    target = reg_a.create_canonical(
        reason="consolidation", rationale=["governance review"])
    reg_a.reassign(
        source_namespace=NS, source_system=SYSTEM, source_key=KEY,
        target_canonical_id=target, reason="deed review", confidence=1.0)

    with pytest.raises(IdentityConflictError, match="competing"):
        reg_b.reassign(
            source_namespace=NS, source_system=SYSTEM, source_key=KEY,
            target_canonical_id=initial.canonical_entity_id,
            reason="stale premise", confidence=1.0)
    assert len(store.events_of_kind(EventKind.IDENTITY_REASSIGNED)) == 1
    final = DurableIdentityRegistry(store).resolve(
        source_namespace=NS, source_system=SYSTEM, source_key=KEY)
    assert final.canonical_entity_id == target


def test_stale_projection_reassign_of_unknown_source_proceeds(store):
    """F1: an empty/stale projection cannot falsely reject a source the
    ledger has registered; the fresh in-transaction read is the authority."""
    reg_b = DurableIdentityRegistry(store)  # empty projection
    reg_a = DurableIdentityRegistry(store)
    reg_a.register_source(
        source_namespace=NS, source_system=SYSTEM, source_key=KEY)
    target = reg_a.create_canonical(reason="r", rationale=["x"])

    moved = reg_b.reassign(
        source_namespace=NS, source_system=SYSTEM, source_key=KEY,
        target_canonical_id=target, reason="governed", confidence=1.0)
    assert moved.created
    assert moved.canonical_entity_id == target


def test_competing_reassignments_threaded_fail_loud(tmp_path):
    """§10.5 (F3): competing governed reassignments under true concurrency —
    exactly one wins; the loser gets IdentityConflictError, never a silent
    re-decision."""
    store = _FakeScopedStore(tmp_path / "compete.sqlite3")
    reg_a = DurableIdentityRegistry(store)
    reg_a.register_source(
        source_namespace=NS, source_system=SYSTEM, source_key=KEY)
    c1 = reg_a.create_canonical(reason="r1", rationale=["x"])
    c2 = reg_a.create_canonical(reason="r2", rationale=["x"])
    reg_b = DurableIdentityRegistry(store)  # fresh projection, same premise
    results: list[Any] = []
    errors: list[BaseException] = []
    barrier = threading.Barrier(2)

    def worker(reg, target):
        try:
            barrier.wait()
            results.append(reg.reassign(
                source_namespace=NS, source_system=SYSTEM, source_key=KEY,
                target_canonical_id=target, reason="race", confidence=1.0))
        except BaseException as exc:  # noqa: BLE001 - collected for assertion
            errors.append(exc)

    threads = [
        threading.Thread(target=worker, args=(reg_a, c1)),
        threading.Thread(target=worker, args=(reg_b, c2)),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    others = [e for e in errors if not isinstance(e, IdentityConflictError)]
    assert not others, others
    assert len(results) == 1 and results[0].created
    assert len(errors) == 1 and isinstance(errors[0], IdentityConflictError)
    assert len(store.events_of_kind(EventKind.IDENTITY_REASSIGNED)) == 1
    final = DurableIdentityRegistry(store).resolve(
        source_namespace=NS, source_system=SYSTEM, source_key=KEY)
    assert final.canonical_entity_id == results[0].canonical_entity_id
    assert final.canonical_entity_id in (c1, c2)


def test_same_target_concurrent_reassignment_adopts_idempotently(tmp_path):
    """§7.2 (F3): concurrent same-target reassignments — one creates, the
    other adopts idempotently; exactly one ledger event."""
    store = _FakeScopedStore(tmp_path / "same-target.sqlite3")
    reg_a = DurableIdentityRegistry(store)
    reg_a.register_source(
        source_namespace=NS, source_system=SYSTEM, source_key=KEY)
    target = reg_a.create_canonical(reason="r", rationale=["x"])
    reg_b = DurableIdentityRegistry(store)
    results: list[Any] = []
    errors: list[BaseException] = []
    barrier = threading.Barrier(2)

    def worker(reg):
        try:
            barrier.wait()
            results.append(reg.reassign(
                source_namespace=NS, source_system=SYSTEM, source_key=KEY,
                target_canonical_id=target, reason="race", confidence=1.0))
        except BaseException as exc:  # noqa: BLE001 - collected for assertion
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(reg_a,)),
               threading.Thread(target=worker, args=(reg_b,))]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert not errors, errors
    assert sum(1 for r in results if r.created) == 1
    assert sum(1 for r in results if not r.created) == 1
    assert len(store.events_of_kind(EventKind.IDENTITY_REASSIGNED)) == 1


def test_namespace_validation_uses_typed_errors(store):
    """F5: missing/empty/blank/malformed namespaces raise the typed §6
    taxonomy error, not a raw ValueError."""
    registry = DurableIdentityRegistry(store)
    for bad in ("", "   ", "bad\nns", "ten\ant"):
        with pytest.raises(InvalidTransitionError):
            registry.register_source(
                source_namespace=bad, source_system=SYSTEM, source_key=KEY)
        with pytest.raises(InvalidTransitionError):
            registry.resolve(
                source_namespace=bad, source_system=SYSTEM, source_key=KEY)


def test_relationships_of_unknown_canonical_raises(store):
    """F6: an unknown canonical is unknown, not an empty relationship list
    (§3.1); a known canonical with zero relationships returns []."""
    registry = DurableIdentityRegistry(store)
    with pytest.raises(UnknownCanonicalError):
        registry.relationships_of(canonical_entity_id="cen_" + "e" * 32)
    cid = registry.create_canonical(reason="r", rationale=["x"])
    assert registry.relationships_of(canonical_entity_id=cid) == []


def test_pg_competing_reassignments_conflict_loudly(control_pg):  # noqa: F811 - pytest fixture injection
    """§10.5 (F3) on the real store: sorted tenant-scoped advisory locks +
    in-transaction fresh reads make competing reassignments deterministic —
    one wins, the other conflicts, one ledger event."""
    scoped = _pg_scoped(control_pg)
    reg_a = DurableIdentityRegistry(scoped)
    reg_a.register_source(
        source_namespace="pg-race", source_system=SYSTEM, source_key="race-key")
    c1 = reg_a.create_canonical(reason="r1", rationale=["x"])
    c2 = reg_a.create_canonical(reason="r2", rationale=["x"])
    reg_b = DurableIdentityRegistry(_pg_scoped(control_pg))
    results: list[Any] = []
    errors: list[BaseException] = []
    barrier = threading.Barrier(2)

    def worker(reg, target):
        try:
            barrier.wait()
            results.append(reg.reassign(
                source_namespace="pg-race", source_system=SYSTEM,
                source_key="race-key", target_canonical_id=target,
                reason="race", confidence=1.0))
        except BaseException as exc:  # noqa: BLE001 - collected for assertion
            errors.append(exc)

    threads = [
        threading.Thread(target=worker, args=(reg_a, c1)),
        threading.Thread(target=worker, args=(reg_b, c2)),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    others = [e for e in errors if not isinstance(e, IdentityConflictError)]
    assert not others, others
    assert len(results) == 1 and results[0].created
    assert len(errors) == 1 and isinstance(errors[0], IdentityConflictError)
    sid = derive_source_identity_id(
        control_pg.tenant, "pg-race", SYSTEM, "race-key")
    assert len(scoped.resolve_subject(f"identity:source:{sid}")) == 2


# ---------------------------------------------------------------------------
# Re-review-remediation regressions (Flint v1.1 NEW-1/NEW-2, F3 gap)
# ---------------------------------------------------------------------------


def test_chain_read_adoption_supersedes_previous_relationship(store):
    """NEW-1: the chain-read adoption path must not leave the source's
    previous relationship active in the live projection."""
    reg_a = DurableIdentityRegistry(store)
    initial = reg_a.register_source(
        source_namespace=NS, source_system=SYSTEM, source_key=KEY)
    target = reg_a.create_canonical(
        reason="consolidation", rationale=["governance review"])
    reg_b = DurableIdentityRegistry(store)  # stale projection: X -> initial
    reg_a.reassign(
        source_namespace=NS, source_system=SYSTEM, source_key=KEY,
        target_canonical_id=target, reason="deed review", confidence=1.0)

    adopted = reg_b.register_source(
        source_namespace=NS, source_system=SYSTEM, source_key=KEY)
    assert adopted.canonical_entity_id == target
    old_rels = reg_b.relationships_of(
        canonical_entity_id=initial.canonical_entity_id)
    assert old_rels, "the stale projection should know the old canonical"
    assert all(rel["status"] == "superseded" for rel in old_rels)
    # A fresh rebuild agrees (no projection drift).
    rebuilt = DurableIdentityRegistry(store).relationships_of(
        canonical_entity_id=initial.canonical_entity_id)
    assert all(rel["status"] == "superseded" for rel in rebuilt)


def test_noop_adoption_supersedes_previous_relationship(store):
    """NEW-1: the D3 no-op adoption path syncs the decision's supersession
    into the live projection too."""
    reg_a = DurableIdentityRegistry(store)
    initial = reg_a.register_source(
        source_namespace=NS, source_system=SYSTEM, source_key=KEY)
    target = reg_a.create_canonical(reason="r", rationale=["x"])
    reg_b = DurableIdentityRegistry(store)  # stale projection: X -> initial
    reg_a.reassign(
        source_namespace=NS, source_system=SYSTEM, source_key=KEY,
        target_canonical_id=target, reason="deed review", confidence=1.0)

    noop = reg_b.reassign(
        source_namespace=NS, source_system=SYSTEM, source_key=KEY,
        target_canonical_id=target, reason="same target", confidence=1.0)
    assert not noop.created
    old_rels = reg_b.relationships_of(
        canonical_entity_id=initial.canonical_entity_id)
    assert all(rel["status"] == "superseded" for rel in old_rels)


def test_unrecognized_lifecycle_state_fails_closed(store, monkeypatch):
    """NEW-2: a lifecycle state outside active|retired|unknown is a
    protocol violation and fails closed — it never fail-opens."""
    registry = DurableIdentityRegistry(store)
    registry.register_source(
        source_namespace=NS, source_system=SYSTEM, source_key=KEY)
    target = registry.create_canonical(reason="r", rationale=["x"])

    real_decision_transaction = store.decision_transaction

    class _BogusTxn:
        def __init__(self, inner):
            self._inner = inner

        def append(self, event):
            return self._inner.append(event)

        def canonical_states(self, ids):
            return {cid: "archived" for cid in ids}

        def source_resolution(self, sid):
            return self._inner.source_resolution(sid)

    @contextmanager
    def bogus_transaction(locked):
        with real_decision_transaction(locked) as txn:
            yield _BogusTxn(txn)

    monkeypatch.setattr(store, "decision_transaction", bogus_transaction)
    with pytest.raises(IdentityRegistryError,
                       match="unrecognized canonical lifecycle state"):
        registry.reassign(
            source_namespace=NS, source_system=SYSTEM, source_key=KEY,
            target_canonical_id=target, reason="r", confidence=1.0)


def test_pg_same_target_concurrent_reassignment_adopts(control_pg):  # noqa: F811 - pytest fixture injection
    """§10.5 (F3 gap): concurrent same-target reassignment on the real
    store — one creates, one adopts idempotently, exactly one event."""
    scoped = _pg_scoped(control_pg)
    reg_a = DurableIdentityRegistry(scoped)
    reg_a.register_source(
        source_namespace="pg-same", source_system=SYSTEM, source_key="same-key")
    target = reg_a.create_canonical(reason="r", rationale=["x"])
    reg_b = DurableIdentityRegistry(_pg_scoped(control_pg))
    results: list[Any] = []
    errors: list[BaseException] = []
    barrier = threading.Barrier(2)

    def worker(reg):
        try:
            barrier.wait()
            results.append(reg.reassign(
                source_namespace="pg-same", source_system=SYSTEM,
                source_key="same-key", target_canonical_id=target,
                reason="race", confidence=1.0))
        except BaseException as exc:  # noqa: BLE001 - collected for assertion
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(reg_a,)),
               threading.Thread(target=worker, args=(reg_b,))]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert not errors, errors
    assert sum(1 for r in results if r.created) == 1
    assert sum(1 for r in results if not r.created) == 1
    sid = derive_source_identity_id(
        control_pg.tenant, "pg-same", SYSTEM, "same-key")
    # assignment + exactly one reassignment
    assert len(scoped.resolve_subject(f"identity:source:{sid}")) == 2
