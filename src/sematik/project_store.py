"""Owner-scoped, untrusted project snapshots. Not a semantic authority store."""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

from .access import Principal
from .db import postgres_sslrootcert

SCHEMA = """
CREATE TABLE IF NOT EXISTS sematik_project_snapshots_v1 (
    issuer TEXT NOT NULL, tenant_id TEXT NOT NULL, actor_id TEXT NOT NULL,
    project_id TEXT NOT NULL, name TEXT NOT NULL, revision INTEGER NOT NULL,
    updated_at TEXT NOT NULL, digest TEXT NOT NULL, payload TEXT NOT NULL,
    PRIMARY KEY (issuer, tenant_id, actor_id, project_id)
);
CREATE INDEX IF NOT EXISTS idx_sematik_project_snapshots_tenant
    ON sematik_project_snapshots_v1 (tenant_id, actor_id, updated_at DESC)
"""
TABLE = "sematik_project_snapshots_v1"
SCOPE = "issuer = ? AND tenant_id = ? AND actor_id = ?"


class ProjectStore:
    def __init__(self, *, sqlite_path: Path | None = None, postgres_dsn: str | None = None):
        if (sqlite_path is None) == (postgres_dsn is None):
            raise ValueError("Configure exactly one database")
        self.sqlite_path, self.postgres_dsn = sqlite_path, postgres_dsn

    @contextmanager
    def connection(self, tenant_id: str | None = None):
        if tenant_id is not None and (not isinstance(tenant_id, str) or not tenant_id):
            raise ValueError("tenant_id must be a non-empty string")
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
            conn = sqlite3.connect(self.sqlite_path.resolve().as_uri()+"?mode=rw", uri=True, timeout=5)
            conn.row_factory = sqlite3.Row
        try:
            with conn:
                if self.postgres_dsn:
                    # Transaction-local context; an empty value denies all rows
                    # under the FORCE RLS policies.
                    self._execute(
                        conn,
                        "SELECT set_config('app.tenant_id', ?, true)",
                        (tenant_id or "",),
                    )
                yield conn
        finally:
            conn.close()

    def _execute(self, conn, sql, params=()):
        return conn.execute(sql.replace("?", "%s") if self.postgres_dsn else sql, params)

    def initialize(self):
        """Explicit operator migration; never performed on a request."""
        if self.sqlite_path is not None and not self.sqlite_path.exists():
            fd = os.open(self.sqlite_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            os.close(fd)
        with self.connection() as conn:
            for statement in [s.strip() for s in SCHEMA.split(";") if s.strip()]:
                self._execute(conn, statement)

    @staticmethod
    def _scope(principal: Principal):
        return (principal.issuer, principal.tenant_id, principal.actor_id)

    @staticmethod
    def _content(snapshot):
        payload = json.dumps(snapshot, ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False)
        return payload, hashlib.sha256(payload.encode("utf-8")).hexdigest(), datetime.now(UTC).isoformat()

    def create(self, principal, snapshot):
        payload, digest, now = self._content(snapshot)
        project_id = uuid.uuid4().hex
        with self.connection(principal.tenant_id) as conn:
            self._execute(conn, f"""INSERT INTO {TABLE}
                (issuer,tenant_id,actor_id,project_id,name,revision,updated_at,digest,payload)
                VALUES (?,?,?,?,?,1,?,?,?)""",
                (*self._scope(principal), project_id, snapshot["name"], now, digest, payload))
        return {"project_id": project_id, "name": snapshot["name"], "revision": 1,
                "updated_at": now, "digest": digest}

    def list(self, principal, offset=0):
        with self.connection(principal.tenant_id) as conn:
            rows = self._execute(conn, f"""SELECT project_id,name,revision,updated_at,digest
                FROM {TABLE} WHERE {SCOPE}
                ORDER BY updated_at DESC,project_id LIMIT 100 OFFSET ?""",
                (*self._scope(principal), offset)).fetchall()
        return [dict(row) for row in rows]

    def get(self, principal, project_id):
        with self.connection(principal.tenant_id) as conn:
            row = self._execute(conn, f"""SELECT project_id,name,revision,updated_at,digest,payload
                FROM {TABLE} WHERE {SCOPE} AND project_id = ?""",
                (*self._scope(principal), project_id)).fetchone()
        if row is None:
            return None
        record = dict(row)
        payload = record.pop("payload")
        if hashlib.sha256(payload.encode("utf-8")).hexdigest() != record["digest"]:
            raise ValueError("Snapshot digest mismatch")
        record["snapshot"] = json.loads(payload)
        return record

    def replace(self, principal, project_id, revision, snapshot):
        payload, digest, now = self._content(snapshot)
        with self.connection(principal.tenant_id) as conn:
            result = self._execute(conn, f"""UPDATE {TABLE} SET name=?,revision=revision+1,
                updated_at=?,digest=?,payload=? WHERE {SCOPE} AND project_id=? AND revision=?""",
                (snapshot["name"], now, digest, payload, *self._scope(principal), project_id, revision))
            if result.rowcount == 1:
                return {"project_id": project_id, "name": snapshot["name"], "revision": revision+1,
                        "updated_at": now, "digest": digest}
            return None

    def delete(self, principal, project_id, revision):
        with self.connection(principal.tenant_id) as conn:
            result = self._execute(conn, f"DELETE FROM {TABLE} WHERE {SCOPE} AND project_id=? AND revision=?",
                (*self._scope(principal), project_id, revision))
            return result.rowcount == 1
