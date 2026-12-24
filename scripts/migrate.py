"""Operator-run schema migrations. Never imported by the web application.

Usage:
    python3 scripts/migrate.py            # apply migrations
    python3 scripts/migrate.py --check    # list recorded versions

Backends are selected from SEMATIK_PROJECT_DATABASE_URL (PostgreSQL) or
SEMATIK_PROJECT_SQLITE_PATH (SQLite), exactly like the application stores.
SEMATIK_MIGRATION_DATABASE_URL may supply a separate migration role; it is
never printed. No schema operation occurs per request.
"""
from __future__ import annotations

import argparse
import hashlib
import os
import pathlib
import sys
from datetime import UTC, datetime

ROOT = pathlib.Path(__file__).resolve().parent.parent
MIGRATIONS = ROOT / "migrations"
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))

from sematik.db import postgres_sslrootcert

LEDGER = """
CREATE TABLE IF NOT EXISTS sematik_schema_migrations (
    version TEXT PRIMARY KEY, checksum TEXT NOT NULL, applied_at TEXT NOT NULL
)
"""


def _connect():
    dsn = os.getenv("SEMATIK_MIGRATION_DATABASE_URL") or os.getenv("SEMATIK_PROJECT_DATABASE_URL")
    path = os.getenv("SEMATIK_PROJECT_SQLITE_PATH")
    if dsn:
        import psycopg
        conn = psycopg.connect(dsn, connect_timeout=5, sslmode="verify-full",
                               sslrootcert=postgres_sslrootcert())
        return conn, "postgres"
    if path:
        conn = __import__("sqlite3").connect(path, timeout=5)
        return conn, "sqlite"
    raise SystemExit("Configure exactly one database for migration")


def _initialize_stores(backend: str) -> None:
    """Use each store's explicit initializer; DDL uses the migration role."""
    from sematik.auth_store import AuthStore
    from sematik.document_store import DocumentStore, configured_object_store
    from sematik.project_store import ProjectStore

    dsn = os.getenv("SEMATIK_MIGRATION_DATABASE_URL") or os.getenv("SEMATIK_PROJECT_DATABASE_URL")
    path = os.getenv("SEMATIK_PROJECT_SQLITE_PATH")
    kwargs = {"postgres_dsn": dsn} if dsn else {"sqlite_path": pathlib.Path(path)}
    stores = (
        ProjectStore(**kwargs),
        AuthStore(**kwargs),
        DocumentStore(**kwargs, object_store=configured_object_store()),
    )
    for store in stores:
        if store is not None:
            store.initialize()
    if backend != "postgres":
        return
    conn, _ = _connect()
    try:
        with conn:
            conn.execute(LEDGER)
    finally:
        conn.close()


def _recorded() -> dict[str, str]:
    conn, _ = _connect()
    try:
        with conn:
            conn.execute(LEDGER)
            rows = conn.execute("SELECT version, checksum FROM sematik_schema_migrations").fetchall()
        return {row[0]: row[1] for row in rows}
    finally:
        conn.close()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="only list applied migration versions")
    args = parser.parse_args()

    _, backend = _connect()
    recorded = _recorded()
    if args.check:
        for version in sorted(recorded):
            print(f"applied {version}")
        return

    _initialize_stores(backend)
    for migration in sorted(MIGRATIONS.glob("*.sql")):
        version = migration.name.split("_", 1)[0]
        digest = hashlib.sha256(migration.read_bytes()).hexdigest()
        if version in recorded:
            if recorded[version] != digest:
                raise SystemExit(f"migration {version} changed after application")
            continue
        if backend == "sqlite":
            continue  # portable schema is created by store initialize()
        conn, _ = _connect()
        try:
            with conn:
                conn.execute(migration.read_text())
                conn.execute(
                    "INSERT INTO sematik_schema_migrations (version, checksum, applied_at) VALUES (%s,%s,%s)",
                    (version, digest, datetime.now(UTC).isoformat()),
                )
        finally:
            conn.close()
        recorded[version] = digest
        print(f"applied {version}")
    print(f"migration check complete ({backend})")


if __name__ == "__main__":
    main()
