"""Operational probes and request correlation evidence."""
from __future__ import annotations

import json
import logging
import os
import pathlib
import re
import sqlite3
import subprocess
import sys
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from api import main
from api.auth import get_identity_provider
from sematik.access import Origin, Principal

# AI-Model: Big Pickle (big-pickle)
# AI-Provider: opencode
# AI-Tool: OpenCode
# AI-Role: Author
# Exact model version unavailable in this runtime.


class ReaderProvider:
    def verify(self, credential: str):
        if credential != "reader":
            return None
        return Principal("reader-a", "tenant-a", frozenset({"tenant_reader"}),
                         "test-verifier", "opaque-test-token",
                         datetime.now(UTC) + timedelta(minutes=5), frozenset(), Origin.EXTERNAL)


@pytest.fixture
def client():
    app = main.app
    old = app.dependency_overrides.get(get_identity_provider)
    app.dependency_overrides[get_identity_provider] = lambda: ReaderProvider()
    with TestClient(app) as test_client:
        yield test_client
    if old is None:
        app.dependency_overrides.pop(get_identity_provider, None)
    else:
        app.dependency_overrides[get_identity_provider] = old


def test_health_is_public_and_correlated(client: TestClient):
    response = client.get("/api/v1/health")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"
    assert re.fullmatch(r"[a-f0-9]{32}", response.headers["X-Request-ID"])


def test_readiness_requires_authorization_and_reports_dependencies(client: TestClient, monkeypatch):
    assert client.get("/api/v1/ready").status_code == 401
    monkeypatch.setattr(main, "_database_ready", lambda: True)
    monkeypatch.setattr(main, "_object_storage_ready", lambda: True)
    response = client.get("/api/v1/ready", headers={"Authorization": "Bearer reader"})
    assert response.status_code == 200
    assert response.json() == {"status": "ready", "dependencies": {"database": True, "object_storage": True}}
    assert response.headers["Cache-Control"] == "no-store"
    monkeypatch.setattr(main, "_database_ready", lambda: False)
    unavailable = client.get("/api/v1/ready", headers={"Authorization": "Bearer reader"})
    assert unavailable.status_code == 503
    assert unavailable.json()["status"] == "unavailable"


def test_object_storage_readiness_uses_document_store_env(monkeypatch, tmp_path):
    monkeypatch.setenv("SEMATIK_OBJECT_STORE", "local")
    monkeypatch.setenv("SEMATIK_OBJECT_DIR", str(tmp_path / "private"))
    assert main._object_storage_ready() is True
    monkeypatch.setenv("SEMATIK_OBJECT_STORE", "s3")
    monkeypatch.delenv("SEMATIK_S3_BUCKET", raising=False)
    assert main._object_storage_ready() is False
    monkeypatch.setenv("SEMATIK_OBJECT_STORE", "unknown")
    assert main._object_storage_ready() is False


def test_migration_runner_initializes_all_stores_without_request_paths(tmp_path):
    root = pathlib.Path(__file__).resolve().parent.parent
    db_path = tmp_path / "migrated.db"
    env = dict(os.environ)
    env.update({
        "SEMATIK_PROJECT_SQLITE_PATH": str(db_path),
        "SEMATIK_OBJECT_DIR": str(tmp_path / "objects"),
    })
    env.pop("SEMATIK_PROJECT_DATABASE_URL", None)
    env.pop("SEMATIK_MIGRATION_DATABASE_URL", None)
    result = subprocess.run(
        [sys.executable, str(root / "scripts" / "migrate.py")],
        env=env, capture_output=True, text=True, timeout=30, check=False,
    )
    assert result.returncode == 0, result.stderr
    with sqlite3.connect(db_path) as conn:
        tables = {row[0] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}
    for expected in (
        "sematik_project_snapshots_v1", "sematik_auth_sessions_v1",
        "sematik_documents_v1", "sematik_schema_migrations",
    ):
        assert expected in tables


def test_document_store_uses_shared_project_database_when_unset(monkeypatch, tmp_path):
    from api.documents import get_document_store

    monkeypatch.setenv("SEMATIK_PROJECT_SQLITE_PATH", str(tmp_path / "shared.db"))
    monkeypatch.delenv("SEMATIK_DOCUMENT_SQLITE_PATH", raising=False)
    monkeypatch.delenv("SEMATIK_DOCUMENT_DATABASE_URL", raising=False)
    monkeypatch.delenv("SEMATIK_PROJECT_DATABASE_URL", raising=False)
    monkeypatch.setenv("SEMATIK_OBJECT_DIR", str(tmp_path / "objects"))
    store = get_document_store()
    assert store.sqlite_path == tmp_path / "shared.db"
    assert store.postgres_dsn is None


def test_access_log_is_json_without_url_or_body(client: TestClient, caplog):
    with caplog.at_level(logging.INFO, logger="sematik.operational"):
        client.get("/api/v1/health")
    records = [r.message for r in caplog.records if r.name == "sematik.operational"]
    assert records
    entry = json.loads(records[-1])
    assert entry["event"] == "request"
    assert re.fullmatch(r"[a-f0-9]{32}", entry["request_id"])
    assert entry["status"] == 200
    assert "url" not in entry and "body" not in entry and "authorization" not in entry


def test_unhandled_exception_returns_correlated_generic_error():
    async def boom():
        raise RuntimeError("SECRET_INTERNAL_DETAIL")

    path = "/api/v1/_test_boom"
    from starlette.routing import Mount

    main.app.add_api_route(path, boom, methods=["GET"])
    added = main.app.router.routes.pop()
    mount_index = next(
        index for index, route in enumerate(main.app.router.routes) if isinstance(route, Mount)
    )
    main.app.router.routes.insert(mount_index, added)
    try:
        with TestClient(main.app, raise_server_exceptions=False) as test_client:
            response = test_client.get(path)
    finally:
        main.app.router.routes[:] = [
            route for route in main.app.router.routes if getattr(route, "path", None) != path
        ]
    assert response.status_code == 500
    assert response.json()["detail"] == "internal error"
    assert response.headers["Cache-Control"] == "no-store"
    assert re.fullmatch(r"[a-f0-9]{32}", response.headers["X-Request-ID"])
    assert response.headers["X-Request-ID"] == response.json()["request_id"]
    assert "SECRET_INTERNAL_DETAIL" not in response.text
