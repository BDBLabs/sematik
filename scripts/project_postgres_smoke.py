"""Opt-in live PostgreSQL smoke test, synthetic data only.

Requires SEMATIK_PROJECT_DATABASE_URL for a dedicated, authorized test database.
Creates, checks and removes a single synthetic project. Does not migrate schema.
"""
from __future__ import annotations

import os
import uuid
from datetime import UTC, datetime, timedelta

from sematik.access import Principal
from sematik.project_store import ProjectStore


def main():
    dsn = os.environ.get("SEMATIK_PROJECT_DATABASE_URL")
    if not dsn:
        raise SystemExit("Preview database connection is not configured.")
    store = ProjectStore(postgres_dsn=dsn)
    tag = "synthetic-smoke-" + uuid.uuid4().hex
    def actor(tenant, name):
        return Principal(name, tenant, frozenset({"project_owner"}), tag, "smoke-test",
                         datetime.now(UTC)+timedelta(minutes=5))
    owner, peer, other = actor(tag, "owner"), actor(tag, "peer"), actor(tag+"-other", "owner")
    data = {"schemaVersion": 1, "kind": "sematik-local-project", "name": "Synthetic smoke",
            "documents": [], "requirements": "Synthetic requirement.", "query": "", "active": "compare"}
    item = None
    revision = 1
    try:
        item = store.create(owner, data)
        key = item["project_id"]
        assert store.get(owner, key)["snapshot"] == data
        assert store.list(owner) == [item]
        for stranger in (peer, other):
            assert store.list(stranger) == []
            assert store.get(stranger, key) is None
            assert store.replace(stranger, key, 1, data) is None
            assert not store.delete(stranger, key, 1)
        changed = store.replace(owner, key, 1, {**data, "name": "Synthetic updated"})
        assert changed and changed["revision"] == 2
        revision = 2
        assert store.replace(owner, key, 1, data) is None
        assert store.delete(owner, key, revision)
        assert store.get(owner, key) is None
        item = None
        print("POSTGRES PASS: create/read/list/update, digest, owner/tenant isolation, revision conflict, delete")
    finally:
        if item is not None:
            if not store.delete(owner, item["project_id"], revision):
                raise RuntimeError("Synthetic cleanup did not complete")


if __name__ == "__main__":
    try:
        main()
    except Exception:
        raise SystemExit("PostgreSQL smoke failed; inspect configuration without exposing credentials.") from None
