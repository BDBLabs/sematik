"""Explicit migration for a dedicated Sematik project database.

Run only against an authorized database; never print its connection string.
"""
from __future__ import annotations

import os
from pathlib import Path

from sematik.project_store import ProjectStore


def main():
    path = os.getenv("SEMATIK_PROJECT_SQLITE_PATH")
    dsn = os.getenv("SEMATIK_PROJECT_DATABASE_URL")
    if bool(path) == bool(dsn):
        raise SystemExit("Configure exactly one project database.")
    if path and os.getenv("VERCEL"):
        raise SystemExit("SQLite is not supported in Vercel.")
    try:
        ProjectStore(sqlite_path=Path(path) if path else None, postgres_dsn=dsn).initialize()
    except Exception:
        raise SystemExit("Project database migration failed; inspect configuration securely.") from None
    print("Project schema initialized.")


if __name__ == "__main__":
    main()
