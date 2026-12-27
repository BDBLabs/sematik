# AI-Model: Big Pickle (big-pickle)
# AI-Provider: opencode
# AI-Tool: OpenCode subagent
# AI-Role: Author
# Note: exact model version unavailable.

"""Durable OIDC session/membership/audit store.

This is an authentication-state store, not a semantic authority store.
Request-path connections set the Postgres transaction-local tenant context
before executing tenant-scoped SQL. Schema creation is explicit via initialize().
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from .access import Principal
from .db import postgres_sslrootcert

SESSION_TABLE = "sematik_auth_sessions_v1"
MEMBERSHIP_TABLE = "sematik_identity_membership_v1"
STATE_TABLE = "sematik_oidc_states_v1"
ATTEMPT_TABLE = "sematik_auth_attempts_v1"
EVENT_TABLE = "sematik_auth_events_v1"

SCHEMA = f"""
CREATE TABLE IF NOT EXISTS {MEMBERSHIP_TABLE} (
    issuer TEXT NOT NULL,
    subject TEXT NOT NULL,
    tenant_id TEXT NOT NULL,
    roles_json TEXT NOT NULL,
    active INTEGER NOT NULL,
    assigned_by TEXT NOT NULL,
    assigned_at TEXT NOT NULL,
    PRIMARY KEY (issuer, subject, tenant_id)
);
CREATE TABLE IF NOT EXISTS {SESSION_TABLE} (
    session_digest TEXT PRIMARY KEY,
    issuer TEXT NOT NULL,
    subject TEXT NOT NULL,
    tenant_id TEXT NOT NULL,
    roles_json TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    created_at TEXT NOT NULL,
    revoked_at TEXT,
    csrf_token_hash TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_sematik_auth_sessions_tenant
    ON {SESSION_TABLE} (tenant_id, expires_at);
CREATE TABLE IF NOT EXISTS {STATE_TABLE} (
    state_hash TEXT PRIMARY KEY,
    nonce TEXT NOT NULL,
    code_verifier TEXT NOT NULL,
    requested_tenant TEXT,
    redirect_uri TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    created_at TEXT NOT NULL,
    used_at TEXT
);
CREATE TABLE IF NOT EXISTS {ATTEMPT_TABLE} (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    scope TEXT NOT NULL,
    key_hash TEXT NOT NULL,
    occurred_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_sematik_auth_attempts_lookup
    ON {ATTEMPT_TABLE} (scope, key_hash, occurred_at);
CREATE TABLE IF NOT EXISTS {EVENT_TABLE} (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    event_type TEXT NOT NULL,
    issuer TEXT,
    subject_hash TEXT,
    tenant_id TEXT,
    source_hash TEXT,
    outcome TEXT NOT NULL,
    request_id TEXT NOT NULL,
    created_at TEXT NOT NULL,
    detail TEXT
);
"""
# SQLite does not support AUTOINCREMENT the same way in portable SQL; schema is
# adjusted per backend in initialize().

SQLITE_SCHEMA = f"""
CREATE TABLE IF NOT EXISTS {MEMBERSHIP_TABLE} (
    issuer TEXT NOT NULL,
    subject TEXT NOT NULL,
    tenant_id TEXT NOT NULL,
    roles_json TEXT NOT NULL,
    active INTEGER NOT NULL,
    assigned_by TEXT NOT NULL,
    assigned_at TEXT NOT NULL,
    PRIMARY KEY (issuer, subject, tenant_id)
);
CREATE TABLE IF NOT EXISTS {SESSION_TABLE} (
    session_digest TEXT PRIMARY KEY,
    issuer TEXT NOT NULL,
    subject TEXT NOT NULL,
    tenant_id TEXT NOT NULL,
    roles_json TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    created_at TEXT NOT NULL,
    revoked_at TEXT,
    csrf_token_hash TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_sematik_auth_sessions_tenant
    ON {SESSION_TABLE} (tenant_id, expires_at);
CREATE TABLE IF NOT EXISTS {STATE_TABLE} (
    state_hash TEXT PRIMARY KEY,
    nonce TEXT NOT NULL,
    code_verifier TEXT NOT NULL,
    requested_tenant TEXT,
    redirect_uri TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    created_at TEXT NOT NULL,
    used_at TEXT
);
CREATE TABLE IF NOT EXISTS {ATTEMPT_TABLE} (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    scope TEXT NOT NULL,
    key_hash TEXT NOT NULL,
    occurred_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_sematik_auth_attempts_lookup
    ON {ATTEMPT_TABLE} (scope, key_hash, occurred_at);
CREATE TABLE IF NOT EXISTS {EVENT_TABLE} (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    event_type TEXT NOT NULL,
    issuer TEXT,
    subject_hash TEXT,
    tenant_id TEXT,
    source_hash TEXT,
    outcome TEXT NOT NULL,
    request_id TEXT NOT NULL,
    created_at TEXT NOT NULL,
    detail TEXT
);
"""

POSTGRES_SCHEMA = f"""
CREATE TABLE IF NOT EXISTS {MEMBERSHIP_TABLE} (
    issuer TEXT NOT NULL,
    subject TEXT NOT NULL,
    tenant_id TEXT NOT NULL,
    roles_json TEXT NOT NULL,
    active BOOLEAN NOT NULL,
    assigned_by TEXT NOT NULL,
    assigned_at TEXT NOT NULL,
    PRIMARY KEY (issuer, subject, tenant_id)
);
CREATE TABLE IF NOT EXISTS {SESSION_TABLE} (
    session_digest TEXT PRIMARY KEY,
    issuer TEXT NOT NULL,
    subject TEXT NOT NULL,
    tenant_id TEXT NOT NULL,
    roles_json TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    created_at TEXT NOT NULL,
    revoked_at TEXT,
    csrf_token_hash TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_sematik_auth_sessions_tenant
    ON {SESSION_TABLE} (tenant_id, expires_at);
CREATE TABLE IF NOT EXISTS {STATE_TABLE} (
    state_hash TEXT PRIMARY KEY,
    nonce TEXT NOT NULL,
    code_verifier TEXT NOT NULL,
    requested_tenant TEXT,
    redirect_uri TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    created_at TEXT NOT NULL,
    used_at TEXT
);
CREATE TABLE IF NOT EXISTS {ATTEMPT_TABLE} (
    id BIGSERIAL PRIMARY KEY,
    scope TEXT NOT NULL,
    key_hash TEXT NOT NULL,
    occurred_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_sematik_auth_attempts_lookup
    ON {ATTEMPT_TABLE} (scope, key_hash, occurred_at);
CREATE TABLE IF NOT EXISTS {EVENT_TABLE} (
    id BIGSERIAL PRIMARY KEY,
    event_type TEXT NOT NULL,
    issuer TEXT,
    subject_hash TEXT,
    tenant_id TEXT,
    source_hash TEXT,
    outcome TEXT NOT NULL,
    request_id TEXT NOT NULL,
    created_at TEXT NOT NULL,
    detail TEXT
);
"""


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _iso(value: datetime) -> str:
    if value.tzinfo is None:
        raise ValueError("datetime must be timezone-aware")
    return value.astimezone(UTC).isoformat()


def _parse_iso(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        raise ValueError("stored datetime must be timezone-aware")
    return parsed.astimezone(UTC)


def hash_token(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def hash_identifier(value: str) -> str:
    # Stable one-way hash for audit fields; not a credential.
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def random_token(num_bytes: int = 32) -> str:
    return secrets.token_urlsafe(num_bytes)


def constant_time_equals(left: str, right: str) -> bool:
    return hmac.compare_digest(left.encode("utf-8"), right.encode("utf-8"))


@dataclass(frozen=True)
class SessionRecord:
    issuer: str
    subject: str
    tenant_id: str
    roles: tuple[str, ...]
    expires_at: datetime
    csrf_token_hash: str


@dataclass(frozen=True)
class OIDCStateRecord:
    nonce: str
    code_verifier: str
    requested_tenant: str | None
    redirect_uri: str
    expires_at: datetime
    used_at: datetime | None


class AuthStore:
    def __init__(self, *, sqlite_path: Path | None = None, postgres_dsn: str | None = None):
        if (sqlite_path is None) == (postgres_dsn is None):
            raise ValueError("Configure exactly one database")
        self.sqlite_path = sqlite_path
        self.postgres_dsn = postgres_dsn

    @contextmanager
    def connection(
        self,
        tenant_id: str | None = None,
        *,
        auth_issuer: str | None = None,
        auth_subject: str | None = None,
        session_digest: str | None = None,
        oidc_state_hash: str | None = None,
        rate_limit_scope: str | None = None,
        rate_limit_key: str | None = None,
        event_scope: str | None = None,
    ):
        contexts = (
            ("tenant_id", tenant_id),
            ("auth_issuer", auth_issuer),
            ("auth_subject", auth_subject),
            ("session_digest", session_digest),
            ("oidc_state_hash", oidc_state_hash),
            ("rate_limit_scope", rate_limit_scope),
            ("rate_limit_key", rate_limit_key),
            ("event_scope", event_scope),
        )
        for name, value in contexts:
            if value is not None and (not isinstance(value, str) or not value):
                raise ValueError(f"{name} must be a non-empty string")
        if self.postgres_dsn:
            import psycopg
            from psycopg.rows import dict_row

            conn = psycopg.connect(
                self.postgres_dsn,
                connect_timeout=5,
                sslmode="verify-full",
                sslrootcert=postgres_sslrootcert(),
                row_factory=dict_row,
            )
        else:
            conn = sqlite3.connect(
                self.sqlite_path.resolve().as_uri() + "?mode=rw",
                uri=True,
                timeout=5,
            )
            conn.row_factory = sqlite3.Row
        try:
            with conn:
                if self.postgres_dsn:
                    # Transaction-local context. Every PostgreSQL request path
                    # sets all values explicitly so stale/unset GUCs fail closed
                    # under the RLS policies in migrations/0001_rls_postgres.sql.
                    self._execute(
                        conn,
                        """SELECT
                            set_config('app.tenant_id', ?, true),
                            set_config('app.auth_issuer', ?, true),
                            set_config('app.auth_subject', ?, true),
                            set_config('app.session_digest', ?, true),
                            set_config('app.oidc_state_hash', ?, true),
                            set_config('app.rate_limit_scope', ?, true),
                            set_config('app.rate_limit_key', ?, true),
                            set_config('app.auth_event_scope', ?, true)""",
                        (
                            tenant_id or "",
                            auth_issuer or "",
                            auth_subject or "",
                            session_digest or "",
                            oidc_state_hash or "",
                            rate_limit_scope or "",
                            rate_limit_key or "",
                            event_scope or "",
                        ),
                    )
                yield conn
        finally:
            conn.close()

    def _execute(self, conn: Any, sql: str, params: tuple[Any, ...] = ()):
        return conn.execute(sql.replace("?", "%s") if self.postgres_dsn else sql, params)

    def initialize(self) -> None:
        """Explicit operator migration; never performed on a request."""
        if self.sqlite_path is not None and not self.sqlite_path.exists():
            fd = os.open(self.sqlite_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            os.close(fd)
        schema = POSTGRES_SCHEMA if self.postgres_dsn else SQLITE_SCHEMA
        with self.connection() as conn:
            for statement in [s.strip() for s in schema.split(";") if s.strip()]:
                self._execute(conn, statement)

    def upsert_membership(
        self,
        *,
        issuer: str,
        subject: str,
        tenant_id: str,
        roles: list[str] | tuple[str, ...],
        active: bool,
        assigned_by: str,
    ) -> None:
        now = _iso(_utcnow())
        roles_json = json.dumps(list(roles), ensure_ascii=True)
        with self.connection(tenant_id=tenant_id) as conn:
            existing = self._execute(
                conn,
                f"""SELECT roles_json, active FROM {MEMBERSHIP_TABLE}
                    WHERE issuer = ? AND subject = ? AND tenant_id = ?""",
                (issuer, subject, tenant_id),
            ).fetchone()
            if self.postgres_dsn:
                self._execute(
                    conn,
                    f"""INSERT INTO {MEMBERSHIP_TABLE}
                        (issuer, subject, tenant_id, roles_json, active, assigned_by, assigned_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT (issuer, subject, tenant_id) DO UPDATE SET
                            roles_json = EXCLUDED.roles_json,
                            active = EXCLUDED.active,
                            assigned_by = EXCLUDED.assigned_by,
                            assigned_at = EXCLUDED.assigned_at""",
                    (issuer, subject, tenant_id, roles_json, active, assigned_by, now),
                )
            else:
                self._execute(
                    conn,
                    f"""INSERT INTO {MEMBERSHIP_TABLE}
                        (issuer, subject, tenant_id, roles_json, active, assigned_by, assigned_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(issuer, subject, tenant_id) DO UPDATE SET
                            roles_json=excluded.roles_json,
                            active=excluded.active,
                            assigned_by=excluded.assigned_by,
                            assigned_at=excluded.assigned_at""",
                    (issuer, subject, tenant_id, roles_json, 1 if active else 0, assigned_by, now),
                )
            # Deactivation or role changes invalidate existing sessions for the
            # member in this tenant instead of waiting for natural expiry.
            changed = existing is not None and (
                not active
                or not bool(existing["active"])
                or existing["roles_json"] != roles_json
            )
            if changed:
                self._execute(
                    conn,
                    f"""UPDATE {SESSION_TABLE} SET revoked_at = ?
                        WHERE issuer = ? AND subject = ? AND tenant_id = ?
                          AND revoked_at IS NULL""",
                    (now, issuer, subject, tenant_id),
                )

    def get_active_memberships(self, *, issuer: str, subject: str) -> list[dict[str, Any]]:
        # Pre-tenant lookup is bounded by the RLS membership_self_lookup policy
        # to rows matching this verified issuer/subject pair.
        with self.connection(auth_issuer=issuer, auth_subject=subject) as conn:
            rows = self._execute(
                conn,
                f"""SELECT issuer, subject, tenant_id, roles_json, active
                    FROM {MEMBERSHIP_TABLE}
                    WHERE issuer = ? AND subject = ? AND active = ?
                    ORDER BY tenant_id""",
                (issuer, subject, True),
            ).fetchall()
        out: list[dict[str, Any]] = []
        for row in rows:
            item = dict(row)
            item["roles"] = json.loads(item["roles_json"])
            out.append(item)
        return out

    def save_oidc_state(
        self,
        *,
        state: str,
        nonce: str,
        code_verifier: str,
        requested_tenant: str | None,
        redirect_uri: str,
        expires_at: datetime,
    ) -> None:
        state_hash = hash_token(state)
        with self.connection(oidc_state_hash=state_hash) as conn:
            self._execute(
                conn,
                f"""INSERT INTO {STATE_TABLE}
                    (state_hash, nonce, code_verifier, requested_tenant, redirect_uri, expires_at, created_at, used_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, NULL)""",
                (
                    state_hash,
                    nonce,
                    code_verifier,
                    requested_tenant,
                    redirect_uri,
                    _iso(expires_at),
                    _iso(_utcnow()),
                ),
            )

    def consume_oidc_state(self, *, state: str, now: datetime | None = None) -> OIDCStateRecord | None:
        now = now or _utcnow()
        state_hash = hash_token(state)
        with self.connection(oidc_state_hash=state_hash) as conn:
            row = self._execute(
                conn,
                f"""SELECT nonce, code_verifier, requested_tenant, redirect_uri, expires_at, used_at
                    FROM {STATE_TABLE} WHERE state_hash = ?""",
                (state_hash,),
            ).fetchone()
            if row is None:
                return None
            record = OIDCStateRecord(
                nonce=row["nonce"],
                code_verifier=row["code_verifier"],
                requested_tenant=row["requested_tenant"],
                redirect_uri=row["redirect_uri"],
                expires_at=_parse_iso(row["expires_at"]),
                used_at=_parse_iso(row["used_at"]) if row["used_at"] else None,
            )
            if record.used_at is not None or record.expires_at <= now:
                return None
            # The conditional UPDATE is the single-use barrier. The expiry
            # predicate runs against the database clock inside the same
            # statement, so a state cannot pass the Python-side check above
            # and then expire before consumption. Second-granularity
            # truncation on SQLite expires states early (fail-closed), never
            # late; PENDING_TTL makes the loss immaterial.
            if self.postgres_dsn:
                expiry_predicate = "expires_at::timestamptz > now()"
            else:
                expiry_predicate = (
                    "CAST(strftime('%s', expires_at) AS INTEGER) "
                    "> CAST(strftime('%s', 'now') AS INTEGER)"
                )
            result = self._execute(
                conn,
                f"""UPDATE {STATE_TABLE} SET used_at = ?
                    WHERE state_hash = ? AND used_at IS NULL
                    AND {expiry_predicate}""",
                (_iso(now), state_hash),
            )
            if result.rowcount != 1:
                return None
            return record

    def create_session(
        self,
        *,
        session_token: str,
        csrf_token: str,
        principal: Principal,
        expires_at: datetime,
    ) -> None:
        with self.connection(tenant_id=principal.tenant_id) as conn:
            self._execute(
                conn,
                f"""INSERT INTO {SESSION_TABLE}
                    (session_digest, issuer, subject, tenant_id, roles_json, expires_at, created_at, revoked_at, csrf_token_hash)
                    VALUES (?, ?, ?, ?, ?, ?, ?, NULL, ?)""",
                (
                    hash_token(session_token),
                    principal.issuer,
                    principal.actor_id,
                    principal.tenant_id,
                    json.dumps(sorted(principal.roles), ensure_ascii=True),
                    _iso(expires_at),
                    _iso(_utcnow()),
                    hash_token(csrf_token),
                ),
            )

    def get_session(self, *, session_token: str, now: datetime | None = None) -> SessionRecord | None:
        now = now or _utcnow()
        digest = hash_token(session_token)
        with self.connection(session_digest=digest) as conn:
            row = self._execute(
                conn,
                f"""SELECT issuer, subject, tenant_id, roles_json, expires_at, revoked_at, csrf_token_hash
                    FROM {SESSION_TABLE} WHERE session_digest = ?""",
                (digest,),
            ).fetchone()
        if row is None:
            return None
        if row["revoked_at"] is not None:
            return None
        expires_at = _parse_iso(row["expires_at"])
        if expires_at <= now:
            return None
        return SessionRecord(
            issuer=row["issuer"],
            subject=row["subject"],
            tenant_id=row["tenant_id"],
            roles=tuple(json.loads(row["roles_json"])),
            expires_at=expires_at,
            csrf_token_hash=row["csrf_token_hash"],
        )

    def revoke_session(self, *, session_token: str, tenant_id: str | None = None) -> bool:
        now = _iso(_utcnow())
        with self.connection(tenant_id=tenant_id) as conn:
            result = self._execute(
                conn,
                f"""UPDATE {SESSION_TABLE} SET revoked_at = ?
                    WHERE session_digest = ? AND revoked_at IS NULL""",
                (now, hash_token(session_token)),
            )
            return result.rowcount == 1

    def record_auth_event(
        self,
        *,
        event_type: str,
        issuer: str | None,
        subject: str | None,
        tenant_id: str | None,
        source: str | None,
        outcome: str,
        request_id: str,
        detail: str | None = None,
    ) -> None:
        context = (
            {"tenant_id": tenant_id} if tenant_id is not None
            else {"event_scope": "global"}
        )
        with self.connection(**context) as conn:
            self._execute(
                conn,
                f"""INSERT INTO {EVENT_TABLE}
                    (event_type, issuer, subject_hash, tenant_id, source_hash, outcome, request_id, created_at, detail)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    event_type,
                    issuer,
                    hash_identifier(subject) if subject else None,
                    tenant_id,
                    hash_identifier(source) if source else None,
                    outcome,
                    request_id,
                    _iso(_utcnow()),
                    detail,
                ),
            )

    def check_rate_limit(
        self,
        *,
        scope: str,
        key: str,
        limit: int,
        window_seconds: int,
        now: datetime | None = None,
    ) -> bool:
        """Record an attempt and return True when allowed, False when rate-limited."""
        now = now or _utcnow()
        cutoff = now - timedelta(seconds=window_seconds)
        key_hash = hash_identifier(key)
        with self.connection(rate_limit_scope=scope, rate_limit_key=key_hash) as conn:
            self._execute(
                conn,
                f"DELETE FROM {ATTEMPT_TABLE} WHERE scope = ? AND key_hash = ? AND occurred_at < ?",
                (scope, key_hash, _iso(cutoff)),
            )
            row = self._execute(
                conn,
                f"""SELECT COUNT(*) AS count FROM {ATTEMPT_TABLE}
                    WHERE scope = ? AND key_hash = ? AND occurred_at >= ?""",
                (scope, key_hash, _iso(cutoff)),
            ).fetchone()
            count = int(row["count"])
            if count >= limit:
                return False
            self._execute(
                conn,
                f"INSERT INTO {ATTEMPT_TABLE} (scope, key_hash, occurred_at) VALUES (?, ?, ?)",
                (scope, key_hash, _iso(now)),
            )
            return True


def configured_auth_store() -> AuthStore | None:
    sqlite_path = os.getenv("SEMATIK_PROJECT_SQLITE_PATH")
    postgres_dsn = os.getenv("SEMATIK_PROJECT_DATABASE_URL")
    if bool(sqlite_path) == bool(postgres_dsn):
        return None
    if postgres_dsn:
        if "sslmode=verify-full" not in postgres_dsn:
            return None
        return AuthStore(postgres_dsn=postgres_dsn)
    return AuthStore(sqlite_path=Path(sqlite_path))


# Authentication boundary uses the same single-backend rule as the routes.
configurable_session_auth = configured_auth_store
