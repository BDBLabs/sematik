from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from api.auth import get_identity_provider
from api.main import app
from api.projects import get_project_store, MAX_BYTES
from sematik.access import Principal
from sematik.project_store import ProjectStore


def actor(credential):
    identities = {
        "owner": ("issuer-a", "tenant-a", "actor-a", {"project_owner"}),
        "peer": ("issuer-a", "tenant-a", "actor-b", {"project_owner"}),
        "other": ("issuer-a", "tenant-b", "actor-a", {"project_owner"}),
        "issuer": ("issuer-b", "tenant-a", "actor-a", {"project_owner"}),
        "reader": ("issuer-a", "tenant-a", "actor-a", {"tenant_reader"}),
    }
    if credential not in identities:
        return None
    issuer, tenant, actor_id, roles = identities[credential]
    return Principal(actor_id, tenant, frozenset(roles), issuer, "test",
                     datetime.now(UTC) + timedelta(minutes=5))


class Provider:
    verify = staticmethod(actor)


def headers(credential="owner"):
    return {"Authorization": "Bearer " + credential}


def snapshot(name="Synthetic test"):
    return {"schemaVersion": 1, "kind": "sematik-local-project", "name": name,
            "documents": [{"name": "policy.txt", "sha256": "a"*64, "size": 15,
                           "passages": [{"locator": "Line 1", "text": "Synthetic policy."}],
                           "emptyPages": []}],
            "requirements": "Synthetic requirement.", "query": "", "active": "compare"}


@pytest.fixture
def setup(tmp_path):
    path = tmp_path / "project.db"
    store = ProjectStore(sqlite_path=path)
    store.initialize()
    old = dict(app.dependency_overrides)
    app.dependency_overrides[get_identity_provider] = Provider
    app.dependency_overrides[get_project_store] = lambda: ProjectStore(sqlite_path=path)
    try:
        with TestClient(app) as client:
            yield client, path
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(old)


def create(client):
    response = client.post("/api/v1/projects", headers=headers(), json=snapshot())
    assert response.status_code == 201, response.text
    assert response.headers["cache-control"] == "no-store"
    return response.json()


def test_durable_lifecycle_and_revision_conflict(setup):
    client, path = setup
    item = create(client)
    route = "/api/v1/projects/" + item["project_id"]
    assert ProjectStore(sqlite_path=path).get(actor("owner"), item["project_id"])["snapshot"] == snapshot()
    assert client.get(route, headers=headers()).json()["snapshot"] == snapshot()
    listing = client.get("/api/v1/projects", headers=headers()).json()["projects"]
    assert listing == [item] and "snapshot" not in listing[0]
    result = client.put(route+"?revision=1", headers=headers(), json=snapshot("Updated"))
    assert result.status_code == 200 and result.json()["revision"] == 2
    assert result.json()["digest"] != item["digest"]
    assert client.put(route+"?revision=1", headers=headers(), json=snapshot()).status_code == 409
    assert client.delete(route+"?revision=1", headers=headers()).status_code == 409
    assert client.delete(route+"?revision=2", headers=headers()).status_code == 200
    assert client.get(route, headers=headers()).status_code == 404


@pytest.mark.parametrize("credential", ["peer", "other", "issuer"])
def test_owner_tenant_and_issuer_isolation(setup, credential):
    client, _ = setup
    item = create(client)
    route = "/api/v1/projects/" + item["project_id"]
    assert client.get("/api/v1/projects", headers=headers(credential)).json() == {"projects": []}
    assert client.get(route, headers=headers(credential)).status_code == 404
    assert client.put(route+"?revision=1", headers=headers(credential), json=snapshot()).status_code == 409
    assert client.delete(route+"?revision=1", headers=headers(credential)).status_code == 409
    assert client.get(route, headers=headers()).json()["snapshot"] == snapshot()


@pytest.mark.parametrize("method,path", [
    ("GET", "/api/v1/projects"), ("POST", "/api/v1/projects"),
    ("GET", "/api/v1/projects/missing"), ("PUT", "/api/v1/projects/missing?revision=1"),
    ("DELETE", "/api/v1/projects/missing?revision=1")])
def test_all_routes_require_credentials_and_role(setup, method, path):
    client, _ = setup
    for auth, status in [({}, 401), (headers("reader"), 403)]:
        r = client.request(method, path, headers=auth, json=snapshot())
        assert r.status_code == status
        assert r.headers["cache-control"] == "no-store"


def test_invalid_payload_does_not_echo_text(setup):
    client, _ = setup
    payload = snapshot()
    payload["approved"] = "PRIVATE_TEXT"
    r = client.post("/api/v1/projects", headers=headers(), json=payload)
    assert r.status_code == 422 and "PRIVATE_TEXT" not in r.text
    payload = snapshot()
    payload["documents"][0]["passages"][0]["locator"] = "Line 20001"
    assert client.post("/api/v1/projects", headers=headers(), json=payload).status_code == 422
    assert client.get("/api/v1/projects", headers=headers()).json() == {"projects": []}
    assert client.post("/api/v1/projects", headers={**headers(), "Content-Type": "application/json"},
                       content=b" "* (MAX_BYTES+1)).status_code == 413


def test_unconfigured_server_and_missing_db_fail_closed(monkeypatch, tmp_path):
    monkeypatch.delenv("SEMATIK_PROJECT_SQLITE_PATH", raising=False)
    monkeypatch.delenv("SEMATIK_PROJECT_DATABASE_URL", raising=False)
    with TestClient(app) as c:
        assert c.get("/api/v1/projects", headers=headers()).status_code == 503
    missing = tmp_path/"missing.db"
    with pytest.raises(Exception):
        ProjectStore(sqlite_path=missing).list(actor("owner"))
    assert not missing.exists()


def test_digest_corruption_detected(setup):
    client, path = setup
    item = create(client)
    import sqlite3
    with sqlite3.connect(path) as db:
        db.execute("UPDATE sematik_project_snapshots_v1 SET payload = '{}' ")
    result = client.get("/api/v1/projects/"+item["project_id"], headers=headers())
    assert result.status_code == 503
    assert result.json() == {"detail": "project storage unavailable"}


def test_configured_identity_without_storage_is_denied(monkeypatch):
    monkeypatch.delenv("SEMATIK_PROJECT_SQLITE_PATH", raising=False)
    monkeypatch.delenv("SEMATIK_PROJECT_DATABASE_URL", raising=False)
    old = dict(app.dependency_overrides)
    app.dependency_overrides[get_identity_provider] = Provider
    try:
        with TestClient(app) as c:
            response = c.get("/api/v1/projects", headers=headers())
            assert response.status_code == 503
            assert response.json() == {"detail": "project storage unavailable"}
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(old)


def test_sqlite_is_not_a_serverless_fallback(monkeypatch, tmp_path):
    monkeypatch.setenv("VERCEL", "1")
    monkeypatch.setenv("SEMATIK_PROJECT_SQLITE_PATH", str(tmp_path / "not-created.db"))
    monkeypatch.delenv("SEMATIK_PROJECT_DATABASE_URL", raising=False)
    from fastapi import HTTPException
    with pytest.raises(HTTPException) as e:
        get_project_store()
    assert e.value.status_code == 503
    assert not (tmp_path / "not-created.db").exists()
