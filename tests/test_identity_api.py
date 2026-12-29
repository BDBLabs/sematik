# AI-Model: Qwen4 35B-A3B
# AI-Provider: nvidia
# AI-Tool: OpenCode
# AI-Role: Author

"""API integration tests for ADR-0024 identity wiring.

The governed path runs against a tenant-scoped fake store carrying the
identity capabilities (_FakeScopedStore from test_identity_registry),
reusing the control lifecycle helpers from test_control_api. The demo path
uses the explicitly labeled in-memory registry and writes nothing durable.
"""

from __future__ import annotations

import hashlib
import pathlib

import pytest
from fastapi.testclient import TestClient
from test_control_api import (
    CONTRADICTION_DIGEST,
    COPY_STEPS,
    _create_approval,
    _create_evidence,
    _create_golden,
    _mapping_digest,
    _mapping_payload,
    _post,
    _Provider,
    _python_plan,
    _raise_question,
    _resolve_question,
)
from test_identity_registry import _FakeScopedStore

from api.auth import get_identity_provider
from api.control import get_control_store
from api.main import app
from sematik.control import EventKind
from sematik.identity import derive_source_identity_id

ISSUER = "pytest-control-provider"
ROWS = [{"_id": "row-1", "APN": "001-002"}]


class _IdentityAwareBackend:
    """get_control_store override exposing the ADR-0024 capabilities."""

    def __init__(self, root: pathlib.Path):
        self.root = root
        self.root.mkdir(parents=True, exist_ok=True)

    def scoped(self, *, tenant_id: str, issuer: str, actor_id: str) -> _FakeScopedStore:
        name = hashlib.sha256(tenant_id.encode("utf-8")).hexdigest()
        return _FakeScopedStore(
            self.root / f"{name}.db",
            tenant_id=tenant_id, issuer=issuer, actor_id=actor_id,
        )


@pytest.fixture
def identity_client(tmp_path, monkeypatch):
    monkeypatch.delenv("SEMATIK_PROJECT_DATABASE_URL", raising=False)
    monkeypatch.delenv("SEMATIK_IDENTITY_NAMESPACES", raising=False)
    old = dict(app.dependency_overrides)
    backend = _IdentityAwareBackend(tmp_path / "identity-control")
    app.dependency_overrides[get_identity_provider] = lambda: _Provider()
    app.dependency_overrides[get_control_store] = lambda: backend
    client = TestClient(app)
    try:
        yield client, backend
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(old)


def _build_approval(client) -> str:
    """Drive the full control lifecycle; return the approval_id."""
    digest = _mapping_digest(client)
    support = _create_evidence(client, digest)
    assert support.status_code == 201, support.text
    contradiction = _create_evidence(
        client, digest, stance="CONTRADICTS", content_digest=CONTRADICTION_DIGEST)
    assert contradiction.status_code == 201, contradiction.text
    question = _raise_question(client, digest)
    assert question.status_code == 201, question.text
    resolved = _resolve_question(
        client, question.json()["event_id"],
        cited_evidence_ids=[contradiction.json()["event_id"]])
    assert resolved.status_code == 201, resolved.text
    plan = _python_plan()
    golden = _create_golden(client, plan)
    assert golden.status_code == 201, golden.text
    approval = _create_approval(
        client, plan,
        golden_run_id=golden.json()["event_id"],
        evidence_ids=[support.json()["event_id"], contradiction.json()["event_id"]],
        resolved_question_ids=[resolved.json()["event_id"]],
    )
    assert approval.status_code == 201, approval.text
    return approval.json()["approval_id"]


def _scoped(backend: _IdentityAwareBackend, tenant: str = "tenant-a",
            actor: str = "operator-a") -> _FakeScopedStore:
    return backend.scoped(tenant_id=tenant, issuer=ISSUER, actor_id=actor)


def test_governed_execute_binds_identity_to_ledger(identity_client):
    client, backend = identity_client
    approval_id = _build_approval(client)
    r = _post(client, "/api/v1/execute", "operator-a", json={
        "mapping": _mapping_payload(),
        "steps": COPY_STEPS,
        "approval_id": approval_id,
        "rows": ROWS,
        "source_namespace": "prod",
    })
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["converted"] == 1
    assert body["identity_registered"] == 1
    assert body["identity_resolved"] == 0
    detail = body["identity_details"][0]
    assert detail["source_namespace"] == "prod"
    assert detail["source_system"] == "api"
    assert detail["strategy"] == "auto-initial"
    assert detail["created"] is True
    canonical = detail["canonical_entity_id"]
    assert all(a["canonical_identity"] == canonical for a in body["assertions"])

    # The ledger holds exactly one auto-assignment event for this source.
    scoped = _scoped(backend)
    sid = derive_source_identity_id("tenant-a", "prod", "api", "row-1")
    events = [scoped.get(event_id)
              for event_id in scoped.resolve_subject(f"identity:source:{sid}")]
    assert len(events) == 1
    event = events[0]
    assert event.kind == EventKind.IDENTITY_ASSIGNED
    assert event.actor == "operator-a"
    assert event.payload["relationship"]["strategy"] == "auto-initial"
    # §4.1: registration certainty is evidenced; confidence is not applicable.
    assert event.payload["relationship"]["confidence"] is None
    assert event.payload["relationship"]["cross_source_resolution"] is False
    assert event.payload["canonical"]["entity_id"] == canonical


def test_governed_execute_rerun_resolves_identity(identity_client):
    client, _ = identity_client
    approval_id = _build_approval(client)
    payload = {
        "mapping": _mapping_payload(), "steps": COPY_STEPS,
        "approval_id": approval_id, "rows": ROWS,
        "source_namespace": "default",
    }
    first = _post(client, "/api/v1/execute", "operator-a", json=payload)
    assert first.status_code == 200, first.text
    assert first.json()["identity_registered"] == 1
    second = _post(client, "/api/v1/execute", "operator-a", json=payload)
    assert second.status_code == 200, second.text
    assert second.json()["identity_registered"] == 0
    assert second.json()["identity_resolved"] == 1
    # Same canonical across runs (restart recovery through the ledger).
    assert (first.json()["identity_details"][0]["canonical_entity_id"]
            == second.json()["identity_details"][0]["canonical_entity_id"])


def test_governed_execute_namespace_rules(identity_client, monkeypatch):
    client, _ = identity_client
    approval_id = _build_approval(client)
    base = {
        "mapping": _mapping_payload(), "steps": COPY_STEPS,
        "approval_id": approval_id, "rows": ROWS,
    }

    # Unconfigured deployment + omitted namespace: fail closed.
    r = _post(client, "/api/v1/execute", "operator-a", json=dict(base))
    assert r.status_code == 400
    assert "source_namespace is required" in r.json()["detail"]

    # Explicitly configured single namespace + omitted: the configured
    # entry is the effective namespace.
    monkeypatch.setenv("SEMATIK_IDENTITY_NAMESPACES", "default")
    r = _post(client, "/api/v1/execute", "operator-a", json=dict(base))
    assert r.status_code == 200, r.text
    assert r.json()["identity_details"][0]["source_namespace"] == "default"

    # Configured multi-namespace + omitted: fail closed (no silent fallback).
    monkeypatch.setenv("SEMATIK_IDENTITY_NAMESPACES", "a,b")
    r = _post(client, "/api/v1/execute", "operator-a", json=dict(base))
    assert r.status_code == 400

    # Supplied but inconsistent with the configured installation: fail closed.
    r = _post(client, "/api/v1/execute", "operator-a",
              json=dict(base, source_namespace="c"))
    assert r.status_code == 400
    assert "inconsistent" in r.json()["detail"]

    # Empty and control-character namespaces: fail closed.
    for bad in ("  ", "bad\nns"):
        r = _post(client, "/api/v1/execute", "operator-a",
                  json=dict(base, source_namespace=bad))
        assert r.status_code == 400, bad


def test_governed_execute_identity_store_failure_returns_503(identity_client):
    client, backend = identity_client
    approval_id = _build_approval(client)

    class _IdentityBrokenScoped:
        def __init__(self, inner: _FakeScopedStore):
            self._inner = inner
            self.tenant_id = inner.tenant_id
            self.actor_id = inner.actor_id

        def get(self, event_id):
            return self._inner.get(event_id)

        def resolve_subject(self, subject):
            return self._inner.resolve_subject(subject)

        def append(self, event):
            return self._inner.append(event)

        def events_of_kind(self, kind):
            raise RuntimeError("identity store down")

        def decision_transaction(self, locked):
            raise RuntimeError("identity store down")
            yield  # pragma: no cover - generator form only

    class _IdentityBrokenBackend:
        def scoped(self, *, tenant_id, issuer, actor_id):
            return _IdentityBrokenScoped(
                backend.scoped(tenant_id=tenant_id, issuer=issuer,
                               actor_id=actor_id))

    app.dependency_overrides[get_control_store] = lambda: _IdentityBrokenBackend()
    r = _post(client, "/api/v1/execute", "operator-a", json={
        "mapping": _mapping_payload(), "steps": COPY_STEPS,
        "approval_id": approval_id, "rows": ROWS,
        "source_namespace": "default",
    })
    assert r.status_code == 503
    assert r.json()["detail"] == "identity store unavailable"


def test_demo_execute_labels_identity_non_durable(identity_client, monkeypatch):
    client, backend = identity_client
    monkeypatch.setenv("SEMATIK_IDENTITY_NAMESPACES", "default")
    r = _post(client, "/api/v1/demo/execute", "operator-a", json={
        "mapping": _mapping_payload(), "steps": COPY_STEPS,
        "synthetic": True, "rows": ROWS,
    })
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["approval"] == "demo-unverified"
    assert body["identity_storage"] == "in-memory-non-durable"
    assert body["identity_registered"] == 1
    assert body["identity_details"][0]["source_namespace"] == "default"
    # Demo identity is explicitly non-durable: the ledger stays untouched.
    scoped = _scoped(backend)
    sid = derive_source_identity_id("tenant-a", "default", "api", "row-1")
    assert scoped.resolve_subject(f"identity:source:{sid}") == []


def test_demo_execute_namespace_required_when_unconfigured(identity_client):
    client, _ = identity_client
    r = _post(client, "/api/v1/demo/execute", "operator-a", json={
        "mapping": _mapping_payload(), "steps": COPY_STEPS,
        "synthetic": True, "rows": ROWS,
    })
    assert r.status_code == 400
    assert "source_namespace is required" in r.json()["detail"]
