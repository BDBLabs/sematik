"""Control store — append-only, content-addressed approval events (ADR-0008).

The Control store is the only module that persists Semantic Control state.
State is a log of immutable events; current state is a projection of that log.

This implements Phase 1 of ADR-0008:
- SQLite store with event kinds
- verify_approval() function
- VerifiedApproval token
- compile/run enforcement via VerifiedApproval

AI-Assisted: yes
AI-Model: gpt-4 (exact variant unavailable)
AI-Provider: OpenAI
AI-Tool: Poolside Agent
AI-Role: Author
"""

from __future__ import annotations

import hashlib
import json
import secrets
import sqlite3
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Protocol

from .approval import VerifiedApproval

# ---------------------------------------------------------------------------
# Event kinds
# ---------------------------------------------------------------------------

class EventKind(str, Enum):
    """Kinds of events in the Control store (ADR-0008 §1)."""
    HYPOTHESIS_PROPOSED = "HypothesisProposed"
    EVIDENCE_ATTACHED = "EvidenceAttached"
    QUESTION_RAISED = "QuestionRaised"
    QUESTION_RESOLVED = "QuestionResolved"
    PLAN_COMPILED = "PlanCompiled"
    GOLDEN_RUN_RECORDED = "GoldenRunRecorded"
    MAPPING_APPROVED = "MappingApproved"
    APPROVAL_REVOKED = "ApprovalRevoked"
    IDENTITY_ASSIGNED = "IdentityAssigned"
    IDENTITY_REASSIGNED = "IdentityReassigned"
    IDENTITY_CANONICAL_CREATED = "IdentityCanonicalCreated"


# ---------------------------------------------------------------------------
# Event types
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class ControlEvent:
    """Base event in the Control store (ADR-0008 §1)."""
    kind: EventKind
    subject: str  # what it's about (mapping digest, question id, etc.)
    actor: str  # authenticated principal
    payload: dict[str, Any]  # event-specific data
    prev: str | None = None  # previous event id for hash chain
    recorded_at: float = field(default_factory=time.time)
    seq: int = 0  # store-assigned sequence number

    def id(self) -> str:
        """SHA-256 of canonical payload (ADR-0008 §1)."""
        payload_str = json.dumps({
            "kind": self.kind.value,
            "subject": self.subject,
            "actor": self.actor,
            "payload": self._canonical_payload(),
            "prev": self.prev,
        }, sort_keys=True, default=str)
        return hashlib.sha256(payload_str.encode()).hexdigest()

    def _canonical_payload(self) -> dict[str, Any]:
        """Canonical form of payload for hashing (no timestamps, sorted keys)."""
        return {k: self._canonical_value(v) for k, v in sorted(self.payload.items())}

    def _canonical_value(self, v: Any) -> Any:
        if isinstance(v, dict):
            return {k: self._canonical_value(val) for k, val in sorted(v.items())}
        if isinstance(v, (list, tuple)):
            return [self._canonical_value(item) for item in v]
        if isinstance(v, float):
            return round(v, 10)  # normalize float representation
        return v


# ---------------------------------------------------------------------------
# Specialized events
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class MappingApproved(ControlEvent):
    """Approval record that references other records (ADR-0008 §2)."""
    mapping_digest: str = ""
    plan_digest: str = ""
    golden_run_id: str = ""
    evidence_ids: tuple[str, ...] = ()
    resolved_question_ids: tuple[str, ...] = ()
    approver: str = ""
    policy_id: str = ""
    signature: str | None = None

    def __post_init__(self):
        # Store approval fields in payload for persistence
        payload = {
            "mapping_digest": self.mapping_digest,
            "plan_digest": self.plan_digest,
            "golden_run_id": self.golden_run_id,
            "evidence_ids": list(self.evidence_ids),
            "resolved_question_ids": list(self.resolved_question_ids),
            "approver": self.approver,
            "policy_id": self.policy_id,
            "signature": self.signature,
        }
        object.__setattr__(self, "subject", f"mapping:{self.mapping_digest}")
        object.__setattr__(self, "payload", payload)
        
        # Ensure this is the right event kind
        if self.kind != EventKind.MAPPING_APPROVED:
            object.__setattr__(self, "kind", EventKind.MAPPING_APPROVED)

    @classmethod
    def create(cls, *, mapping_digest: str, plan_digest: str, golden_run_id: str,
                 evidence_ids: tuple[str, ...] = (), resolved_question_ids: tuple[str, ...] = (),
                 approver: str = "", policy_id: str = "", actor: str = "", 
                 signature: str | None = None) -> MappingApproved:
        """Factory to create a MappingApproved event."""
        return cls(
            kind=EventKind.MAPPING_APPROVED,
            subject=f"mapping:{mapping_digest}",
            actor=actor,
            payload={},
            mapping_digest=mapping_digest,
            plan_digest=plan_digest,
            golden_run_id=golden_run_id,
            evidence_ids=evidence_ids,
            resolved_question_ids=resolved_question_ids,
            approver=approver,
            policy_id=policy_id,
            signature=signature,
        )


# ---------------------------------------------------------------------------
# Store protocol
# ---------------------------------------------------------------------------

class ControlStore(Protocol):
    """Protocol for Control store implementations (ADR-0008 §1)."""

    def append(self, event: ControlEvent) -> str:
        """Append an event, return its id."""
        ...

    def get(self, event_id: str) -> ControlEvent | None:
        """Retrieve an event by id."""
        ...

    def resolve_subject(self, subject: str) -> list[str]:
        """Get event ids in order for a subject (hash chain)."""
        ...

    def latest_approval(self, mapping_digest: str) -> MappingApproved | None:
        """Get the latest approval for a mapping."""
        ...


class DecisionTransaction(Protocol):
    """ADR-0024 §7.2 tier-2 decision transaction over one open store
    transaction with sorted canonical locks held."""

    def append(self, event: ControlEvent) -> str:
        """Insert one event inside this transaction (chain + actor bound)."""
        ...

    def canonical_states(self, canonical_ids: list[str]) -> dict[str, str]:
        """Fresh in-transaction lifecycle state per canonical id:
        "active" | "retired" | "unknown" (no events). Never projection-based."""
        ...

    def source_resolution(self, source_identity_id: str) -> dict[str, Any] | None:
        """Fresh in-transaction latest governing decision for one source
        identity (assignment/reassignment), or None when unregistered."""
        ...


# ---------------------------------------------------------------------------
# SQLite implementation
# ---------------------------------------------------------------------------

class SQLiteControlStore:
    """SQLite-based Control store (ADR-0008 §1).

    First implementation; PostgreSQL can follow without changing callers.
    """

    def __init__(self, path: str | Path):
        self._path = Path(path)
        self._conn = sqlite3.connect(str(self._path))
        self._init_schema()

    def _init_schema(self):
        """Initialize the database schema."""
        schema = """
        CREATE TABLE IF NOT EXISTS events (
            id TEXT PRIMARY KEY,
            kind TEXT NOT NULL,
            subject TEXT NOT NULL,
            actor TEXT NOT NULL,
            payload TEXT NOT NULL,
            prev TEXT,
            recorded_at REAL NOT NULL,
            seq INTEGER NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_subject ON events(subject);
        CREATE INDEX IF NOT EXISTS idx_actor ON events(actor);
        """
        self._conn.executescript(schema)
        self._conn.commit()

    def _next_seq(self) -> int:
        """Get the next sequence number."""
        result = self._conn.execute("SELECT MAX(seq) FROM events").fetchone()
        return (result[0] or 0) + 1

    def append(self, event: ControlEvent) -> str:
        """Append an event, return its id."""
        seq = self._next_seq()
        previous = self._conn.execute(
            "SELECT id FROM events WHERE subject = ? ORDER BY seq DESC LIMIT 1",
            (event.subject,),
        ).fetchone()
        expected_prev = previous[0] if previous else None
        if event.prev not in (None, "", expected_prev):
            raise ValueError("Control event prev does not match the subject chain")
        if event.prev in (None, ""):
            object.__setattr__(event, "prev", expected_prev)
        event_id = event.id()
        self._conn.execute(
            "INSERT INTO events (id, kind, subject, actor, payload, prev, recorded_at, seq) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (event_id, event.kind.value, event.subject, event.actor,
             json.dumps(event.payload), event.prev, event.recorded_at, seq)
        )
        self._conn.commit()
        return event_id

    def get(self, event_id: str) -> ControlEvent | None:
        """Retrieve an event by id."""
        row = self._conn.execute(
            "SELECT id, kind, subject, actor, payload, prev, recorded_at, seq "
            "FROM events WHERE id = ?", (event_id,)
        ).fetchone()
        if row is None:
            return None
        return self._row_to_event(row)

    @staticmethod
    def _row_to_event(row: tuple[Any, ...]) -> ControlEvent:
        """Reconstruct an event exactly, including metadata and specialized fields."""
        event_id, kind_text, subject, actor, payload_text, prev, recorded_at, seq = row
        kind = EventKind(kind_text)
        payload = json.loads(payload_text)

        if kind == EventKind.MAPPING_APPROVED:
            event = MappingApproved(
                kind=kind,
                subject=subject,
                actor=actor,
                payload=payload,
                prev=prev,
                recorded_at=recorded_at,
                seq=seq,
                mapping_digest=payload.get("mapping_digest", ""),
                plan_digest=payload.get("plan_digest", ""),
                golden_run_id=payload.get("golden_run_id", ""),
                evidence_ids=tuple(payload.get("evidence_ids", [])),
                resolved_question_ids=tuple(payload.get("resolved_question_ids", [])),
                approver=payload.get("approver", ""),
                policy_id=payload.get("policy_id", ""),
                signature=payload.get("signature"),
            )
        else:
            event = ControlEvent(
                kind=kind,
                subject=subject,
                actor=actor,
                payload=payload,
                prev=prev,
                recorded_at=recorded_at,
                seq=seq,
            )

        # Guard the reconstruction against any future drift in event ID inputs.
        if event.id() != event_id:
            raise ValueError(f"stored event ID mismatch for {event_id}")
        return event

    def resolve_subject(self, subject: str) -> list[str]:
        """Get event ids in order for a subject (hash chain)."""
        rows = self._conn.execute(
            "SELECT id FROM events WHERE subject = ? ORDER BY seq",
            (subject,)
        ).fetchall()
        return [row[0] for row in rows]

    def latest_approval(self, mapping_digest: str) -> MappingApproved | None:
        """Get the latest approval for a mapping."""
        row = self._conn.execute(
            "SELECT id, kind, subject, actor, payload, prev, recorded_at, seq FROM events "
            "WHERE kind = ? AND subject = ? ORDER BY seq DESC LIMIT 1",
            (EventKind.MAPPING_APPROVED.value, f"mapping:{mapping_digest}")
        ).fetchone()
        if row is None:
            return None
        event = self._row_to_event(row)
        if not isinstance(event, MappingApproved):
            return None
        return event

    def close(self):
        """Close the database connection."""
        self._conn.close()


# ---------------------------------------------------------------------------
# PostgreSQL tenant-scoped implementation
# ---------------------------------------------------------------------------

class PostgresControlStore:
    """Tenant-scoped PostgreSQL Control event store (ADR-0008, ADR-0019)."""

    def __init__(self, *, postgres_dsn: str):
        if not isinstance(postgres_dsn, str) or not postgres_dsn.strip():
            raise ValueError("postgres_dsn is required")
        self.postgres_dsn = postgres_dsn

    def connection(self, tenant_id: str):
        if not isinstance(tenant_id, str) or not tenant_id.strip():
            raise ValueError("tenant_id is required")
        import psycopg
        from psycopg.rows import dict_row

        from .db import postgres_sslrootcert

        conn = psycopg.connect(
            self.postgres_dsn,
            connect_timeout=5,
            sslmode="verify-full",
            sslrootcert=postgres_sslrootcert(),
            row_factory=dict_row,
        )
        conn.execute("SELECT set_config('app.tenant_id', %s, true)", (tenant_id,))
        return conn

    def initialize(self):
        """Schema creation is migration-owned; this method performs no DDL."""
        return

    def append(self, event: ControlEvent, *, tenant_id: str, issuer: str, actor_id: str) -> str:
        if not all(isinstance(value, str) and value for value in (tenant_id, issuer, actor_id)):
            raise ValueError("tenant_id, issuer, and actor_id are required")
        if event.actor != actor_id:
            raise ValueError("Control event actor does not match authenticated actor")
        conn = self.connection(tenant_id)
        try:
            with conn, conn.transaction():
                event_id = self._append_in_transaction(
                    conn, tenant_id=tenant_id, issuer=issuer, actor_id=actor_id, event=event)
            return event_id
        finally:
            conn.close()

    def _append_in_transaction(self, conn, *, tenant_id: str, issuer: str,
                               actor_id: str, event: ControlEvent) -> str:
        """Insert one event inside the caller's open transaction.

        Serialize per-tenant seq allocation and chain-head reads. Without
        this lock, concurrent appends can compute the same MAX(seq)+1
        (duplicate seq, even across subjects) or read a stale chain head and
        fork the per-subject prev chain. The advisory lock is re-entrant
        within the same transaction, so ``decision_transaction`` callers that
        already hold it take it again harmlessly (ADR-0024 §7.2)."""
        conn.execute(
            "SELECT pg_advisory_xact_lock(('x' || substr(md5(%s), 1, 16))::bit(64)::bigint)",
            (tenant_id,),
        )
        row = conn.execute(
            "SELECT COALESCE(MAX(seq), 0) + 1 AS next_seq FROM sematik_control_events_v1 "
            "WHERE tenant_id = %s",
            (tenant_id,),
        ).fetchone()
        seq = int(row["next_seq"])
        previous = conn.execute(
            "SELECT id FROM sematik_control_events_v1 "
            "WHERE tenant_id = %s AND subject = %s ORDER BY seq DESC LIMIT 1",
            (tenant_id, event.subject),
        ).fetchone()
        expected_prev = previous["id"] if previous else None
        if event.prev not in (None, "", expected_prev):
            raise ValueError("Control event prev does not match the subject chain")
        if event.prev in (None, ""):
            object.__setattr__(event, "prev", expected_prev)
        event_id = event.id()
        conn.execute(
            "INSERT INTO sematik_control_events_v1 "
            "(tenant_id, issuer, actor_id, id, kind, subject, actor, payload, prev, recorded_at, seq) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
            (tenant_id, issuer, actor_id, event_id, event.kind.value,
             event.subject, event.actor, json.dumps(event.payload), event.prev,
             event.recorded_at, seq),
        )
        return event_id

    def events_of_kind(self, kind: Any, *, tenant_id: str) -> list[ControlEvent]:
        """Tenant-scoped, seq-ordered events of one kind (ADR-0024 §7.1).

        The only ledger-scan path; used exclusively by identity registry
        rebuild(). Resolution never uses it."""
        kind_value = kind.value if isinstance(kind, EventKind) else kind
        conn = self.connection(tenant_id)
        try:
            rows = conn.execute(
                "SELECT id, kind, subject, actor, payload, prev, recorded_at, seq "
                "FROM sematik_control_events_v1 WHERE kind = %s ORDER BY seq",
                (kind_value,),
            ).fetchall()
            return [self._row_to_event(row) for row in rows]
        finally:
            conn.close()

    @contextmanager
    def decision_transaction(self, locked_canonicals: list[str], *, tenant_id: str,
                             issuer: str, actor_id: str) -> Iterator[DecisionTransaction]:
        """ADR-0024 §7.2 tier-2: serialize canonical lifecycle operations.

        Acquires the per-tenant seq advisory lock (re-entrant with append)
        and then tenant-scoped advisory locks on all affected canonical ids in
        sorted order (deadlock-free), exposing ``.append`` and fresh in-
        transaction ledger reads. Write-side validation reads the ledger
        here, never the registry's possibly-stale projection."""
        if not all(isinstance(value, str) and value for value in (tenant_id, issuer, actor_id)):
            raise ValueError("tenant_id, issuer, and actor_id are required")
        for cid in locked_canonicals:
            if not isinstance(cid, str) or not cid.strip():
                raise ValueError("locked canonical ids must be non-empty strings")
        conn = self.connection(tenant_id)
        try:
            with conn, conn.transaction():
                conn.execute(
                    "SELECT pg_advisory_xact_lock(('x' || substr(md5(%s), 1, 16))::bit(64)::bigint)",
                    (tenant_id,),
                )
                for cid in sorted(set(locked_canonicals)):
                    conn.execute(
                        "SELECT pg_advisory_xact_lock(('x' || substr(md5(%s), 1, 16))::bit(64)::bigint)",
                        (f"sematik-identity:{tenant_id}:{cid}",),
                    )
                yield _PostgresDecisionTransaction(
                    self, conn, tenant_id=tenant_id, issuer=issuer, actor_id=actor_id)
        finally:
            conn.close()

    def get(self, event_id: str, *, tenant_id: str) -> ControlEvent | None:
        conn = self.connection(tenant_id)
        try:
            row = conn.execute(
                "SELECT id, kind, subject, actor, payload, prev, recorded_at, seq "
                "FROM sematik_control_events_v1 WHERE id = %s",
                (event_id,),
            ).fetchone()
            if row is None:
                return None
            return self._row_to_event(row)
        finally:
            conn.close()

    def resolve_subject(self, subject: str, *, tenant_id: str) -> list[str]:
        conn = self.connection(tenant_id)
        try:
            rows = conn.execute(
                "SELECT id FROM sematik_control_events_v1 WHERE subject = %s ORDER BY seq",
                (subject,),
            ).fetchall()
            return [row["id"] for row in rows]
        finally:
            conn.close()

    def latest_approval(self, mapping_digest: str, *, tenant_id: str) -> MappingApproved | None:
        conn = self.connection(tenant_id)
        try:
            row = conn.execute(
                "SELECT id, kind, subject, actor, payload, prev, recorded_at, seq "
                "FROM sematik_control_events_v1 WHERE kind = %s AND subject = %s "
                "ORDER BY seq DESC LIMIT 1",
                (EventKind.MAPPING_APPROVED.value, f"mapping:{mapping_digest}"),
            ).fetchone()
            if row is None:
                return None
            event = self._row_to_event(row)
            return event if isinstance(event, MappingApproved) else None
        finally:
            conn.close()

    def scoped(self, *, tenant_id: str, issuer: str, actor_id: str) -> ScopedControlStore:
        if not all(isinstance(value, str) and value for value in (tenant_id, issuer, actor_id)):
            raise ValueError("tenant_id, issuer, and actor_id are required")
        return ScopedControlStore(
            self, tenant_id=tenant_id, issuer=issuer, actor_id=actor_id
        )

    @staticmethod
    def _row_to_event(row: dict[str, Any]) -> ControlEvent:
        kind = EventKind(row["kind"])
        payload = json.loads(row["payload"])
        if kind == EventKind.MAPPING_APPROVED:
            event = MappingApproved(
                kind=kind,
                subject=row["subject"], actor=row["actor"], payload=payload,
                prev=row["prev"], recorded_at=float(row["recorded_at"]), seq=int(row["seq"]),
                mapping_digest=payload.get("mapping_digest", ""),
                plan_digest=payload.get("plan_digest", ""),
                golden_run_id=payload.get("golden_run_id", ""),
                evidence_ids=tuple(payload.get("evidence_ids", [])),
                resolved_question_ids=tuple(payload.get("resolved_question_ids", [])),
                approver=payload.get("approver", ""),
                policy_id=payload.get("policy_id", ""),
                signature=payload.get("signature"),
            )
        else:
            event = ControlEvent(
                kind=kind, subject=row["subject"], actor=row["actor"], payload=payload,
                prev=row["prev"], recorded_at=float(row["recorded_at"]), seq=int(row["seq"]),
            )
        if event.id() != row["id"]:
            raise ValueError(f"stored event ID mismatch for {row['id']}")
        return event


class _PostgresDecisionTransaction:
    """One open PostgreSQL transaction holding the tenant seq lock and sorted
    tenant-scoped canonical advisory locks (ADR-0024 §7.2 tier 2)."""

    _SOURCE_OPS = ("source_auto_assigned", "source_governed_associated",
                   "source_reassigned")

    def __init__(self, store: PostgresControlStore, conn, *, tenant_id: str,
                 issuer: str, actor_id: str):
        self._store = store
        self._conn = conn
        self._tenant_id = tenant_id
        self._issuer = issuer
        self._actor_id = actor_id

    def append(self, event: ControlEvent) -> str:
        if event.actor != self._actor_id:
            raise ValueError("Control event actor does not match authenticated actor")
        return self._store._append_in_transaction(
            self._conn, tenant_id=self._tenant_id, issuer=self._issuer,
            actor_id=self._actor_id, event=event)

    def canonical_states(self, canonical_ids: list[str]) -> dict[str, str]:
        out: dict[str, str] = {}
        for cid in canonical_ids:
            row = self._conn.execute(
                "SELECT payload FROM sematik_control_events_v1 "
                "WHERE tenant_id = %s AND subject = %s ORDER BY seq DESC LIMIT 1",
                (self._tenant_id, f"identity:canonical:{cid}"),
            ).fetchone()
            if row is None:
                out[cid] = "unknown"
                continue
            operation = json.loads(row["payload"]).get("operation")
            # Retirement producers land with merge/split (follow-up
            # increment); until then a recorded canonical is active.
            out[cid] = ("retired" if operation in ("entity_merged", "entity_split")
                        else "active")
        return out

    def source_resolution(self, source_identity_id: str) -> dict[str, Any] | None:
        row = self._conn.execute(
            "SELECT id, payload FROM sematik_control_events_v1 "
            "WHERE tenant_id = %s AND subject = %s ORDER BY seq DESC LIMIT 1",
            (self._tenant_id, f"identity:source:{source_identity_id}"),
        ).fetchone()
        if row is None:
            return None
        payload = json.loads(row["payload"])
        operation = payload.get("operation")
        if operation not in self._SOURCE_OPS:
            return None
        canonical = payload.get("canonical") or {}
        relationship = payload.get("relationship") or {}
        return {
            "event_id": row["id"],
            "operation": operation,
            "canonical_entity_id": (canonical.get("to_entity_id")
                                    or canonical.get("entity_id")),
            "relationship_id": relationship.get("id"),
            "strategy": relationship.get("strategy"),
            "confidence": relationship.get("confidence"),
            # The superseded relationship reference (reassignments only),
            # so adoption paths keep the projection consistent (NEW-1).
            "previous": payload.get("previous"),
        }


class ScopedControlStore:
    """Tenant-bound view of a PostgreSQL store for verification and API writes."""

    def __init__(
        self,
        store: PostgresControlStore,
        *,
        tenant_id: str,
        issuer: str | None = None,
        actor_id: str | None = None,
    ):
        if not isinstance(tenant_id, str) or not tenant_id:
            raise ValueError("tenant_id is required")
        self.store = store
        self.tenant_id = tenant_id
        self.issuer = issuer
        self.actor_id = actor_id

    def get(self, event_id: str) -> ControlEvent | None:
        return self.store.get(event_id, tenant_id=self.tenant_id)

    def resolve_subject(self, subject: str) -> list[str]:
        return self.store.resolve_subject(subject, tenant_id=self.tenant_id)

    def append(self, event: ControlEvent) -> str:
        if not self.issuer or not self.actor_id:
            raise RuntimeError(
                "append requires tenant-bound issuer and actor context"
            )
        if event.actor != self.actor_id:
            raise ValueError("Control event actor does not match authenticated actor")
        return self.store.append(
            event,
            tenant_id=self.tenant_id,
            issuer=self.issuer,
            actor_id=self.actor_id,
        )

    def latest_approval(self, mapping_digest: str) -> MappingApproved | None:
        return self.store.latest_approval(mapping_digest, tenant_id=self.tenant_id)

    def events_of_kind(self, kind: Any) -> list[ControlEvent]:
        return self.store.events_of_kind(kind, tenant_id=self.tenant_id)

    @contextmanager
    def decision_transaction(self, locked_canonicals: list[str]) -> Iterator[DecisionTransaction]:
        if not self.issuer or not self.actor_id:
            raise RuntimeError(
                "decision transactions require tenant-bound issuer and actor context"
            )
        with self.store.decision_transaction(
            locked_canonicals,
            tenant_id=self.tenant_id,
            issuer=self.issuer,
            actor_id=self.actor_id,
        ) as txn:
            yield txn


# ---------------------------------------------------------------------------
# Verification function
# ---------------------------------------------------------------------------


def approval_event_problems(
    store: ControlStore,
    event: MappingApproved,
    mapping_digest: str,
    plan_digest: str,
    *,
    artifact: str,
) -> list[str]:
    """Validate an approval event's references without issuing a token.

    Used both before API approval append and by ``verify_approval`` so a
    malformed approval can never be written through the API.
    """
    if not isinstance(artifact, str) or not artifact.strip():
        return ["artifact is required for approval verification"]

    problems: list[str] = []

    approver = event.approver if isinstance(event.approver, str) else ""
    policy_id = event.policy_id if isinstance(event.policy_id, str) else ""
    actor = event.actor if isinstance(event.actor, str) else ""
    if not approver.strip():
        problems.append("approval has no recorded approver")
    if not policy_id.strip():
        problems.append("approval has no policy id")
    if not actor.strip() or actor != approver:
        problems.append("approval approver does not match authenticated actor")

    if not mapping_digest:
        problems.append("mapping digest is empty")
    if not plan_digest:
        problems.append("plan digest is empty")

    if event.mapping_digest != mapping_digest:
        problems.append(
            f"mapping digest mismatch: approval has {event.mapping_digest}, provided {mapping_digest}"
        )
    if event.plan_digest != plan_digest:
        problems.append(
            f"plan digest mismatch: approval has {event.plan_digest}, provided {plan_digest}"
        )

    # A MappingApproved must cite a recorded passing golden run for the same
    # mapping and plan, with a content digest and at least one checked record.
    if not event.golden_run_id:
        problems.append("missing golden run event reference")
    else:
        golden_event = store.get(event.golden_run_id)
        if golden_event is None:
            problems.append(f"golden run event {event.golden_run_id} not found")
        elif golden_event.kind != EventKind.GOLDEN_RUN_RECORDED:
            problems.append(f"golden run event {event.golden_run_id} has wrong event kind")
        else:
            golden_payload = golden_event.payload
            if golden_payload.get("plan_digest") != plan_digest:
                problems.append("golden run is for a different plan digest")
            if golden_payload.get("mapping_digest") != event.mapping_digest:
                problems.append("golden run is for a different mapping digest")
            golden_set_digest = golden_payload.get("golden_set_digest")
            if not isinstance(golden_set_digest, str) or not golden_set_digest.strip():
                problems.append("golden run has no golden set digest")
            try:
                checked = int(golden_payload.get("checked") or 0)
            except (TypeError, ValueError):
                checked = 0
            if checked <= 0:
                problems.append("golden run checked no records")
            if str(golden_payload.get("result", "")).upper() != "PASS":
                problems.append("golden run did not pass")

    # Evidence references must exist, be EvidenceAttached, match the mapping
    # and artifact, and carry an explicit supporting or contradicting stance.
    if not event.evidence_ids:
        problems.append("missing evidence event reference")
    for eid in event.evidence_ids:
        evidence = store.get(eid) if eid else None
        if evidence is None:
            problems.append(f"evidence event {eid} not found")
        elif evidence.kind != EventKind.EVIDENCE_ATTACHED:
            problems.append(f"evidence event {eid} has wrong event kind")
        else:
            if evidence.payload.get("mapping_digest") != event.mapping_digest:
                problems.append(f"evidence event {eid} is unrelated to mapping")
            if evidence.payload.get("artifact") != artifact:
                problems.append(f"evidence event {eid} is unrelated to artifact")
            stance = str(evidence.payload.get("stance", "")).upper()
            if stance not in {"SUPPORTS", "CONTRADICTS"}:
                problems.append(f"evidence event {eid} has invalid stance")

    # Resolved-question references must exist and themselves be resolved.
    if not event.resolved_question_ids:
        problems.append("missing resolved question event reference")
    for qid in event.resolved_question_ids:
        question = store.get(qid) if qid else None
        if question is None:
            problems.append(f"question event {qid} not found")
        elif question.kind != EventKind.QUESTION_RESOLVED:
            problems.append(f"question event {qid} is not resolved")
        else:
            question_mapping = question.payload.get("mapping_digest")
            question_artifact = question.payload.get("artifact")
            resolution = question.payload.get("resolution")
            if question_mapping != event.mapping_digest:
                problems.append(f"question event {qid} is unrelated to mapping")
            if question_artifact is not None and question_artifact != artifact:
                problems.append(f"question event {qid} is unrelated to artifact")
            if not isinstance(resolution, str) or not resolution.strip():
                problems.append(f"question event {qid} has no resolution")

    # A CONTRADICTS evidence item must be cited by a resolved question.
    cited_evidence_ids: set[str] = set()
    for qid in event.resolved_question_ids:
        question = store.get(qid)
        if question is not None:
            for cited in question.payload.get("cited_evidence_ids", []):
                if isinstance(cited, str) and cited:
                    cited_evidence_ids.add(cited)
    for eid in event.evidence_ids:
        evidence = store.get(eid) if eid else None
        if (
            evidence is not None
            and evidence.kind == EventKind.EVIDENCE_ATTACHED
            and str(evidence.payload.get("stance", "")).upper() == "CONTRADICTS"
            and eid not in cited_evidence_ids
        ):
            problems.append(
                f"contradicting evidence {eid} is not cited by a resolved question"
            )

    # Discovery is scoped to evidence whose payload artifact matches the
    # approval's artifact (post-merge N1): evidence about a different
    # artifact — or malformed evidence without one — can neither be listed
    # (the listing check rejects a mismatched artifact) nor cited (question
    # resolution validates the cited evidence's artifact binding), so
    # requiring it here would permanently deadlock this approval with no
    # remediation path. Such incoherent (mapping_digest, artifact) pairs
    # satisfy no approval's binding at once and are ignored rather than
    # blocking; coherent evidence for another artifact carries that
    # artifact's mapping digest (a mapping digest binds its source
    # artifact) and is discovered under that artifact's own approval.
    # Well-formed evidence for this artifact remains fully enforced.
    #
    # Discover all contradicting evidence for this mapping, including evidence
    # omitted from the approval's evidence_ids list.
    for subject_id in (f"mapping:{event.mapping_digest}", event.mapping_digest, artifact, f"artifact:{artifact}"):
        for eid in store.resolve_subject(subject_id):
            evidence = store.get(eid)
            if (
                evidence is not None
                and evidence.kind == EventKind.EVIDENCE_ATTACHED
                and str(evidence.payload.get("stance", "")).upper() == "CONTRADICTS"
                and evidence.payload.get("artifact") == artifact
                and eid not in cited_evidence_ids
            ):
                problems.append(
                    f"contradicting evidence {eid} is not cited by a resolved question"
                )

    # Discover all supporting evidence for this mapping and ensure it is
    # listed in the approval's evidence_ids. Artifact-scoped per the N1
    # rationale above: a mis-artifact (or artifact-less) SUPPORTS event is
    # ignored rather than deadlocking this approval.
    listed_evidence_ids = set(event.evidence_ids)
    for subject_id in (f"mapping:{event.mapping_digest}", event.mapping_digest, artifact, f"artifact:{artifact}"):
        for eid in store.resolve_subject(subject_id):
            evidence = store.get(eid)
            if (
                evidence is not None
                and evidence.kind == EventKind.EVIDENCE_ATTACHED
                and str(evidence.payload.get("stance", "")).upper() == "SUPPORTS"
                and evidence.payload.get("artifact") == artifact
                and eid not in listed_evidence_ids
            ):
                problems.append(
                    f"supporting evidence {eid} is not listed in the approval"
                )

    # Every raised question touching the artifact must have a resolution for
    # the same question identity and artifact.
    raised_question_ids: set[str] = set()
    resolved_question_ids: set[str] = set()
    for subject_id in (f"artifact:{artifact}", artifact):
        for eid in store.resolve_subject(subject_id):
            subject_event = store.get(eid)
            if subject_event is None:
                continue
            question_id = subject_event.payload.get("question_id")
            if not question_id:
                question_id = eid
            if subject_event.kind == EventKind.QUESTION_RAISED:
                raised_question_ids.add(str(question_id))
            elif subject_event.kind == EventKind.QUESTION_RESOLVED:
                resolution = subject_event.payload.get("resolution")
                question_mapping = subject_event.payload.get("mapping_digest")
                question_artifact = subject_event.payload.get("artifact")
                if not isinstance(resolution, str) or not resolution.strip():
                    problems.append(f"question event {eid} has no resolution")
                elif question_mapping != event.mapping_digest:
                    problems.append(f"question event {eid} is unrelated to mapping")
                elif question_artifact is not None and question_artifact != artifact:
                    problems.append(f"question event {eid} is unrelated to artifact")
                else:
                    resolved_question_ids.add(str(question_id))
    unresolved = raised_question_ids - resolved_question_ids
    if unresolved:
        problems.append("unresolved question(s) touching artifact: " + ", ".join(sorted(unresolved)))

    return problems


def verify_approval(store: ControlStore, approval_id: str,
                    mapping_digest: str, plan_digest: str, *,
                    artifact: str = "") -> tuple[VerifiedApproval | None, list[str]]:
    """Verify an approval and return a VerifiedApproval token (ADR-0008 §3).

    Returns (token, problems) - token is None if verification fails.
    """
    if not isinstance(artifact, str) or not artifact.strip():
        return None, ["artifact is required for approval verification"]
    event = store.get(approval_id)
    if event is None:
        return None, ["approval event not found"]

    if event.kind != EventKind.MAPPING_APPROVED:
        return None, ["not a MappingApproved event"]

    if not isinstance(event, MappingApproved):
        return None, ["failed to reconstruct MappingApproved event"]

    problems = approval_event_problems(
        store, event, mapping_digest, plan_digest, artifact=artifact
    )

    # Any revocation event for this approval blocks verification.
    for subject_id in (f"approval:{approval_id}", approval_id):
        for revoked_id in store.resolve_subject(subject_id):
            revoked = store.get(revoked_id)
            if revoked is not None and revoked.kind == EventKind.APPROVAL_REVOKED:
                problems.append(f"approval has been revoked: {revoked_id}")

    if problems:
        return None, problems

    token = object.__new__(VerifiedApproval)
    object.__setattr__(token, "approval_id", approval_id)
    object.__setattr__(token, "mapping_digest", event.mapping_digest)
    object.__setattr__(token, "plan_digest", event.plan_digest)
    object.__setattr__(token, "approver", event.approver)
    object.__setattr__(token, "policy_id", event.policy_id)
    object.__setattr__(token, "approval_digest", event.id())
    nonce = secrets.token_hex(32)
    object.__setattr__(token, "_nonce", nonce)
    from .approval import _ISSUED_TOKENS
    _ISSUED_TOKENS[id(token)] = token
    return token, []
