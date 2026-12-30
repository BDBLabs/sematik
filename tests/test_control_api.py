# AI-Model: DeepSeek V4.1 Flash 1214 Free (deepseek-v4.1-flash-free)
# AI-Provider: opencode
# AI-Tool: OpenCode
# AI-Role: Author

"""API contract tests for the tenant-scoped Control approval lifecycle.

Synthetic data only. A test-only multi-tenant SQLite adapter is injected via
FastAPI dependency override; production resolution accepts PostgreSQL only.
"""

from __future__ import annotations

import hashlib
import logging
import pathlib
from datetime import UTC, datetime, timedelta
from typing import ClassVar

import pytest
from fastapi.testclient import TestClient
from test_identity_registry import _FakeScopedStore

from api.auth import get_identity_provider
from api.control import get_control_store
from api.main import app
from sematik.access import Principal

ARTIFACT = "LEGACYDB.PARCEL"
POLICY_ID = "synthetic-policy-v1"
SUPPORT_DIGEST = "a" * 64
CONTRADICTION_DIGEST = "b" * 64
COPY_STEPS = [{"op": "copy", "args": {"from": "APN", "to": "apn"}}]
GOLDEN = [
    {
        "name": "copy-apn",
        "input": {"_id": "golden-1", "APN": "001-002"},
        "expected": {"apn": "001-002"},
    }
]


def _mapping_payload() -> dict:
    return {
        "source_artifact": ARTIFACT,
        "canonical_concept": "Parcel.Assessment.apn",
        "target_artifact": "apn",
        "confidence": {
            "overall": 0.9,
            "drivers": ["synthetic-fixture"],
            "calibrated": True,
        },
        "rule_refs": ["RTC-110"],
        "domain_pack": "cpasf@0.1.0",
        "approved_by": "caller-supplied-not-authority",
        "approval_ref": "caller-reference-not-authority",
        "version": "0.1.0",
        "evidence_refs": ["fixture:parcel-handbook"],
        "blocking_question_ids": [],
        "golden_plan_digest": "caller-claim-not-authority",
        "levels": [
            {"level": 1, "kind": "physical", "statement": "source field to staging"},
            {"level": 2, "kind": "semantic", "statement": "source field meaning"},
            {"level": 3, "kind": "canonical", "statement": "canonical assessment total"},
            {"level": 4, "kind": "context", "statement": "synthetic parcel fixture"},
            {"level": 5, "kind": "temporal", "statement": "represented roll period"},
            {"level": 6, "kind": "authority", "statement": "synthetic rule reference"},
            {"level": 7, "kind": "target", "statement": "target total assessed"},
        ],
    }


def _python_plan() -> dict:
    return {"kind": "python", "mapping": _mapping_payload(), "steps": COPY_STEPS}


def _sql_plan() -> dict:
    return {
        "kind": "sql",
        "mapping": _mapping_payload(),
        "steps": COPY_STEPS,
        "source_table": "legacy_parcel",
        "dialect": "postgres",
    }


class _ScopedSQLite:
    """Tenant-bound fake store delegating to the ADR-0024 identity-capable
    fake (_FakeScopedStore), so the control lifecycle and identity wiring run
    against one consistent tenant log with the §7 store capabilities."""

    def __init__(self, path: pathlib.Path, *, tenant_id: str, issuer: str, actor_id: str):
        assert tenant_id and issuer and actor_id
        self.path = path
        self.tenant_id = tenant_id
        self.issuer = issuer
        self.actor_id = actor_id
        self._impl = _FakeScopedStore(
            path, tenant_id=tenant_id, issuer=issuer, actor_id=actor_id)

    def append(self, event) -> str:
        return self._impl.append(event)

    def get(self, event_id: str):
        return self._impl.get(event_id)

    def resolve_subject(self, subject: str):
        return self._impl.resolve_subject(subject)

    def latest_approval(self, mapping_digest: str):
        return self._impl.latest_approval(mapping_digest)

    def events_of_kind(self, kind):
        return self._impl.events_of_kind(kind)

    def decision_transaction(self, locked_canonicals):
        return self._impl.decision_transaction(locked_canonicals)


class _MultiTenantSQLiteStore:
    """Test-only tenant partition: one SQLite log per tenant."""

    def __init__(self, root: pathlib.Path):
        self.root = root
        self.root.mkdir(parents=True, exist_ok=True)
        self.closed = False

    def scoped(self, *, tenant_id: str, issuer: str, actor_id: str) -> _ScopedSQLite:
        if not all(isinstance(v, str) and v for v in (tenant_id, issuer, actor_id)):
            raise ValueError("tenant, issuer and actor are required")
        name = hashlib.sha256(tenant_id.encode("utf-8")).hexdigest()
        return _ScopedSQLite(
            self.root / f"{name}.db",
            tenant_id=tenant_id,
            issuer=issuer,
            actor_id=actor_id,
        )


class _BrokenStore:
    def __init__(self, *, scope_fails: bool = False):
        self.scope_fails = scope_fails

    def scoped(self, **_kwargs):
        if self.scope_fails:
            raise RuntimeError("simulated control store connection failure")
        return _BrokenScoped()


class _BrokenScoped:
    def append(self, _event):
        raise RuntimeError("simulated control store write failure")

    def get(self, _event_id):
        raise RuntimeError("simulated control store read failure")

    def resolve_subject(self, _subject):
        raise RuntimeError("simulated control store read failure")

    def latest_approval(self, _mapping_digest):
        raise RuntimeError("simulated control store read failure")


class _Provider:
    _IDENTITIES: ClassVar[dict[str, tuple[str, str, tuple[str, ...]]]] = {
        "analyst-a": ("analyst-a", "tenant-a", ("analyst",)),
        "reviewer-a": ("reviewer-a", "tenant-a", ("reviewer",)),
        "operator-a": ("operator-a", "tenant-a", ("conversion_operator",)),
        "reader-a": ("reader-a", "tenant-a", ("tenant_reader",)),
        "analyst-b": ("analyst-b", "tenant-b", ("analyst",)),
        "reviewer-b": ("reviewer-b", "tenant-b", ("reviewer",)),
        "operator-b": ("operator-b", "tenant-b", ("conversion_operator",)),
        "reader-b": ("reader-b", "tenant-b", ("tenant_reader",)),
    }

    def verify(self, credential: str) -> Principal | None:
        identity = self._IDENTITIES.get(credential)
        if identity is None:
            return None
        actor_id, tenant_id, roles = identity
        return Principal(
            actor_id=actor_id,
            tenant_id=tenant_id,
            roles=frozenset(roles),
            issuer="pytest-control-provider",
            authentication_method="opaque-test-token",
            expires_at=datetime.now(UTC) + timedelta(minutes=5),
        )


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def control_client(tmp_path, monkeypatch):
    monkeypatch.delenv("SEMATIK_PROJECT_DATABASE_URL", raising=False)
    old = dict(app.dependency_overrides)
    backend = _MultiTenantSQLiteStore(tmp_path / "control")
    app.dependency_overrides[get_identity_provider] = lambda: _Provider()
    app.dependency_overrides[get_control_store] = lambda: backend
    client = TestClient(app)
    try:
        yield client
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(old)


def _post(client, path, token=None, **kwargs):
    headers = _auth(token) if token else {}
    return client.post(path, headers=headers, **kwargs)


def _get(client, path, token=None):
    headers = _auth(token) if token else {}
    return client.get(path, headers=headers)


def _mapping_digest(client, token: str = "analyst-a") -> str:
    response = _post(
        client,
        "/api/v1/mapping/digest",
        token,
        json=_mapping_payload(),
    )
    assert response.status_code == 200, response.text
    return response.json()["digest"]


def _create_evidence(
    client,
    mapping_digest: str,
    *,
    token: str = "analyst-a",
    stance: str = "SUPPORTS",
    content_digest: str = SUPPORT_DIGEST,
    artifact: str = ARTIFACT,
    extra: dict | None = None,
):
    payload = {
        "mapping_digest": mapping_digest,
        "artifact": artifact,
        "stance": stance,
        "source_ref": "fixture:handbook",
        "locator": "section-4",
        "content_digest": content_digest,
        "rationale": "synthetic evidence fixture",
    }
    if extra:
        payload.update(extra)
    return _post(client, "/api/v1/control/evidence", token, json=payload)


def _raise_question(client, mapping_digest: str, *, token: str = "analyst-a", artifact: str = ARTIFACT):
    return _post(
        client,
        "/api/v1/control/questions",
        token,
        json={
            "mapping_digest": mapping_digest,
            "artifact": artifact,
            "prompt": "Does the synthetic source field retain meaning without defaults?",
        },
    )


def _resolve_question(
    client,
    question_event_id: str,
    *,
    token: str = "reviewer-a",
    resolution: str = "Synthetic reviewer decision",
    cited_evidence_ids: list[str] | None = None,
):
    return _post(
        client,
        f"/api/v1/control/questions/{question_event_id}/resolve",
        token,
        json={
            "resolution": resolution,
            "rationale": "Synthetic decision rationale",
            "cited_evidence_ids": cited_evidence_ids or [],
        },
    )


def _create_golden(
    client,
    plan: dict,
    *,
    token: str = "analyst-a",
    golden: list[dict] | None = None,
):
    return _post(
        client,
        "/api/v1/control/golden-runs",
        token,
        json={"plan": plan, "golden": golden or GOLDEN},
    )


def _create_approval(
    client,
    plan: dict,
    *,
    token: str = "reviewer-a",
    golden_run_id: str,
    evidence_ids: list[str],
    resolved_question_ids: list[str],
    policy_id: str = POLICY_ID,
    extra: dict | None = None,
):
    payload = {
        "plan": plan,
        "golden_run_id": golden_run_id,
        "evidence_ids": evidence_ids,
        "resolved_question_ids": resolved_question_ids,
        "policy_id": policy_id,
    }
    if extra:
        payload.update(extra)
    return _post(client, "/api/v1/control/approvals", token, json=payload)


def test_missing_control_store_fails_closed(control_client):
    client = control_client
    app.dependency_overrides.pop(get_control_store, None)
    digest = _mapping_digest(client)

    r = _create_evidence(client, digest)
    assert r.status_code == 503
    assert r.headers.get("cache-control") == "no-store"

    r = _get(client, "/api/v1/control/events/does-not-exist", "reader-a")
    assert r.status_code == 503

    r = _post(
        client,
        "/api/v1/compile",
        "analyst-a",
        json={
            "mapping": _mapping_payload(),
            "steps": COPY_STEPS,
            "approval_id": "not-verified",
        },
    )
    assert r.status_code == 503

    r = _post(
        client,
        "/api/v1/compile-sql",
        "analyst-a",
        json={
            "mapping": _mapping_payload(),
            "steps": COPY_STEPS,
            "source_table": "legacy_parcel",
            "dialect": "postgres",
            "approval_id": "not-verified",
        },
    )
    assert r.status_code == 503

    r = _post(
        client,
        "/api/v1/execute",
        "operator-a",
        json={
            "mapping": _mapping_payload(),
            "steps": COPY_STEPS,
            "approval_id": "not-verified",
            "rows": [{"_id": "row-1", "APN": "001-002"}],
            "source_namespace": "default",
        },
    )
    assert r.status_code == 503

    # Existing request-shape validation remains 400 before store resolution.
    r = _post(
        client,
        "/api/v1/compile",
        "analyst-a",
        json={"mapping": _mapping_payload(), "steps": COPY_STEPS},
    )
    assert r.status_code == 400
    assert "approval_id" in r.json()["detail"]


def test_full_governed_control_lifecycle_binding_and_revocation(control_client):
    client = control_client
    digest = _mapping_digest(client)
    assert len(digest) == 64

    support = _create_evidence(client, digest)
    assert support.status_code == 201, support.text
    support_id = support.json()["event_id"]
    contradiction = _create_evidence(
        client,
        digest,
        stance="CONTRADICTS",
        content_digest=CONTRADICTION_DIGEST,
    )
    assert contradiction.status_code == 201, contradiction.text
    contradiction_id = contradiction.json()["event_id"]

    question = _raise_question(client, digest)
    assert question.status_code == 201, question.text
    question_event_id = question.json()["event_id"]
    question_id = question.json()["question_id"]
    assert question_id

    python_plan = _python_plan()
    golden = _create_golden(client, python_plan)
    assert golden.status_code == 201, golden.text
    golden_body = golden.json()
    assert golden_body["result"] == "PASS"
    assert golden_body["checked"] == 1
    golden_run_id = golden_body["event_id"]

    # An unresolved question touching the artifact blocks approval.
    premature = _create_approval(
        client,
        python_plan,
        golden_run_id=golden_run_id,
        evidence_ids=[support_id, contradiction_id],
        resolved_question_ids=[],
    )
    assert premature.status_code == 409
    assert "unresolved question" in premature.json()["detail"]

    # A resolution that does not cite the contradicting evidence is insufficient.
    uncited = _resolve_question(client, question_event_id)
    assert uncited.status_code == 201, uncited.text
    uncited_id = uncited.json()["event_id"]
    uncited_approval = _create_approval(
        client,
        python_plan,
        golden_run_id=golden_run_id,
        evidence_ids=[support_id, contradiction_id],
        resolved_question_ids=[uncited_id],
    )
    assert uncited_approval.status_code == 409
    assert "contradict" in uncited_approval.json()["detail"].lower()

    # A corrected, explicit decision citing the contradiction can support approval.
    resolved = _resolve_question(
        client,
        question_event_id,
        resolution="Use explicit source disposition; do not default unknown values.",
        cited_evidence_ids=[contradiction_id],
    )
    assert resolved.status_code == 201, resolved.text
    resolved_id = resolved.json()["event_id"]

    approval = _create_approval(
        client,
        python_plan,
        golden_run_id=golden_run_id,
        evidence_ids=[support_id, contradiction_id],
        resolved_question_ids=[resolved_id],
    )
    assert approval.status_code == 201, approval.text
    approval_body = approval.json()
    approval_id = approval_body["approval_id"]
    assert approval_body["approver"] == "reviewer-a"
    assert approval_body["mapping_digest"] == digest
    assert approval_body["plan_digest"] == golden_body["plan_digest"]
    assert approval_body["policy_id"] == POLICY_ID

    event = _get(client, f"/api/v1/control/events/{approval_id}", "reader-a")
    assert event.status_code == 200
    assert event.headers.get("cache-control") == "no-store"
    event_body = event.json()
    assert event_body["actor"] == "reviewer-a"
    assert event_body["payload"]["approver"] == "reviewer-a"
    assert event_body["payload"]["policy_id"] == POLICY_ID

    # Simulate a store/process restart: reconstruct the adapter over the same
    # on-disk tenant log before compiling and executing.
    root = app.dependency_overrides[get_control_store]().root
    app.dependency_overrides[get_control_store] = lambda: _MultiTenantSQLiteStore(root)

    compiled = _post(
        client,
        "/api/v1/compile",
        "analyst-a",
        json={
            "mapping": _mapping_payload(),
            "steps": COPY_STEPS,
            "approval_id": approval_id,
        },
    )
    assert compiled.status_code == 200, compiled.text
    assert compiled.json()["plan_digest"] == golden_body["plan_digest"]

    # Reusing the approval for changed steps or a changed mapping version fails.
    changed_steps = _post(
        client,
        "/api/v1/compile",
        "analyst-a",
        json={
            "mapping": _mapping_payload(),
            "steps": [{"op": "copy", "args": {"from": "APN", "to": "other"}}],
            "approval_id": approval_id,
        },
    )
    assert changed_steps.status_code == 403
    changed_mapping = _mapping_payload()
    changed_mapping["version"] = "0.2.0"
    changed_version = _post(
        client,
        "/api/v1/compile",
        "analyst-a",
        json={
            "mapping": changed_mapping,
            "steps": COPY_STEPS,
            "approval_id": approval_id,
        },
    )
    assert changed_version.status_code == 403

    # Cross-tenant governed compile/execute cannot resolve tenant A's approval.
    other_tenant_compile = _post(
        client,
        "/api/v1/compile",
        "analyst-b",
        json={
            "mapping": _mapping_payload(),
            "steps": COPY_STEPS,
            "approval_id": approval_id,
        },
    )
    assert other_tenant_compile.status_code == 403

    executed = _post(
        client,
        "/api/v1/execute",
        "operator-a",
        json={
            "mapping": _mapping_payload(),
            "steps": COPY_STEPS,
            "approval_id": approval_id,
            "rows": [{"_id": "row-1", "APN": "001-002"}],
            "source_namespace": "default",
            "source_snapshot": "synthetic-snapshot",
        },
    )
    assert executed.status_code == 200, executed.text
    assert executed.json()["total"] == 1
    assert executed.json()["converted"] == 1

    other_tenant_execute = _post(
        client,
        "/api/v1/execute",
        "operator-b",
        json={
            "mapping": _mapping_payload(),
            "steps": COPY_STEPS,
            "approval_id": approval_id,
            "rows": [{"_id": "row-1", "APN": "001-002"}],
            "source_namespace": "default",
        },
    )
    assert other_tenant_execute.status_code == 403

    # A Python-plan approval cannot authorize SQL lowering for the same steps.
    cross_kind = _post(
        client,
        "/api/v1/compile-sql",
        "analyst-a",
        json={
            "mapping": _mapping_payload(),
            "steps": COPY_STEPS,
            "source_table": "legacy_parcel",
            "dialect": "postgres",
            "approval_id": approval_id,
        },
    )
    assert cross_kind.status_code == 403

    sql_plan = _sql_plan()
    sql_with_python_golden = _create_approval(
        client,
        sql_plan,
        golden_run_id=golden_run_id,
        evidence_ids=[support_id, contradiction_id],
        resolved_question_ids=[resolved_id],
    )
    assert sql_with_python_golden.status_code == 409
    assert "different plan digest" in sql_with_python_golden.json()["detail"]

    sql_golden = _create_golden(client, sql_plan)
    assert sql_golden.status_code == 201, sql_golden.text
    sql_golden_body = sql_golden.json()
    assert sql_golden_body["result"] == "PASS"
    assert sql_golden_body["plan_digest"] != golden_body["plan_digest"]
    sql_approval = _create_approval(
        client,
        sql_plan,
        golden_run_id=sql_golden_body["event_id"],
        evidence_ids=[support_id, contradiction_id],
        resolved_question_ids=[resolved_id],
    )
    assert sql_approval.status_code == 201, sql_approval.text
    sql_approval_id = sql_approval.json()["approval_id"]

    lowered = _post(
        client,
        "/api/v1/compile-sql",
        "analyst-a",
        json={
            "mapping": _mapping_payload(),
            "steps": COPY_STEPS,
            "source_table": "legacy_parcel",
            "dialect": "postgres",
            "approval_id": sql_approval_id,
        },
    )
    assert lowered.status_code == 200, lowered.text
    assert "SELECT" in lowered.json()["sql"]

    wrong_kind = _post(
        client,
        "/api/v1/compile",
        "analyst-a",
        json={
            "mapping": _mapping_payload(),
            "steps": COPY_STEPS,
            "approval_id": sql_approval_id,
        },
    )
    assert wrong_kind.status_code == 403

    # Cross-tenant reads, approvals and revocations cannot see tenant A events.
    assert _get(client, f"/api/v1/control/events/{approval_id}", "analyst-b").status_code == 404
    cross_approval = _create_approval(
        client,
        python_plan,
        token="reviewer-b",
        golden_run_id=golden_run_id,
        evidence_ids=[support_id, contradiction_id],
        resolved_question_ids=[resolved_id],
    )
    assert cross_approval.status_code == 409
    cross_revoke = _post(
        client,
        f"/api/v1/control/approvals/{approval_id}/revoke",
        "reviewer-b",
        json={"reason": "cross-tenant attempt"},
    )
    assert cross_revoke.status_code == 404

    # Explicit revocation invalidates both compile and execute fail-closed.
    revoked = _post(
        client,
        f"/api/v1/control/approvals/{approval_id}/revoke",
        "reviewer-a",
        json={"reason": "Synthetic revocation for contract test"},
    )
    assert revoked.status_code == 200, revoked.text
    assert revoked.json()["revoked"] is True
    assert revoked.json()["revocation_event_id"]

    after_revoke = _post(
        client,
        "/api/v1/compile",
        "analyst-a",
        json={
            "mapping": _mapping_payload(),
            "steps": COPY_STEPS,
            "approval_id": approval_id,
        },
    )
    assert after_revoke.status_code == 403
    assert "revoked" in after_revoke.json()["detail"].lower()

    execute_after_revoke = _post(
        client,
        "/api/v1/execute",
        "operator-a",
        json={
            "mapping": _mapping_payload(),
            "steps": COPY_STEPS,
            "approval_id": approval_id,
            "rows": [{"_id": "row-1", "APN": "001-002"}],
            "source_namespace": "default",
        },
    )
    assert execute_after_revoke.status_code == 403
    assert "revoked" in execute_after_revoke.json()["detail"].lower()

    duplicate_revoke = _post(
        client,
        f"/api/v1/control/approvals/{approval_id}/revoke",
        "reviewer-a",
        json={"reason": "Duplicate revocation"},
    )
    assert duplicate_revoke.status_code == 409


def test_control_role_separation_and_body_authority_refusal(control_client):
    client = control_client
    digest = _mapping_digest(client)
    question = _raise_question(client, digest)
    assert question.status_code == 201
    question_event_id = question.json()["event_id"]

    assert _get(client, "/api/v1/control/events/anything").status_code == 401
    assert _create_evidence(client, digest, token="reviewer-a").status_code == 403
    assert _create_evidence(client, digest, token="reader-a").status_code == 403
    assert _create_evidence(client, digest, token="operator-a").status_code == 403
    assert _raise_question(client, digest, token="reviewer-a").status_code == 403
    assert _create_golden(client, _python_plan(), token="reviewer-a").status_code == 403
    assert _resolve_question(client, question_event_id, token="analyst-a").status_code == 403
    assert _post(
        client,
        f"/api/v1/control/approvals/{'a' * 64}/revoke",
        "analyst-a",
        json={"reason": "not authorized"},
    ).status_code == 403

    reviewer_approval = _create_approval(
        client,
        _python_plan(),
        token="reviewer-a",
        golden_run_id="a" * 64,
        evidence_ids=["b" * 64],
        resolved_question_ids=["c" * 64],
    )
    assert reviewer_approval.status_code == 409  # role allowed; references absent

    for token in ("analyst-a", "reader-a", "operator-a"):
        denied = _create_approval(
            client,
            _python_plan(),
            token=token,
            golden_run_id="a" * 64,
            evidence_ids=["b" * 64],
            resolved_question_ids=["c" * 64],
        )
        assert denied.status_code == 403

    spoofed_evidence = _create_evidence(
        client,
        digest,
        token="analyst-a",
        extra={"actor": "reviewer-a"},
    )
    assert spoofed_evidence.status_code == 422

    spoofed_approval = _create_approval(
        client,
        _python_plan(),
        token="reviewer-a",
        golden_run_id="a" * 64,
        evidence_ids=["b" * 64],
        resolved_question_ids=["c" * 64],
        extra={"approver": "analyst-a"},
    )
    assert spoofed_approval.status_code == 422

    spoofed_golden = _post(
        client,
        "/api/v1/control/golden-runs",
        "analyst-a",
        json={"plan": _python_plan(), "golden": GOLDEN, "result": "PASS"},
    )
    assert spoofed_golden.status_code == 422

    nested_plan = _python_plan()
    nested_plan["mapping"]["actor"] = "reviewer-a"
    nested_spoof = _post(
        client,
        "/api/v1/control/golden-runs",
        "analyst-a",
        json={"plan": nested_plan, "golden": GOLDEN},
    )
    assert nested_spoof.status_code == 422

    blank_policy = _create_approval(
        client,
        _python_plan(),
        token="reviewer-a",
        golden_run_id="a" * 64,
        evidence_ids=["b" * 64],
        resolved_question_ids=["c" * 64],
        policy_id="   ",
    )
    assert blank_policy.status_code == 422


def test_golden_failure_and_invalid_citations_block_approval(control_client):
    client = control_client
    digest = _mapping_digest(client)
    evidence = _create_evidence(client, digest)
    assert evidence.status_code == 201
    evidence_id = evidence.json()["event_id"]

    failing = _create_golden(
        client,
        _python_plan(),
        golden=[
            {
                "name": "intentionally-failing",
                "input": {"_id": "g1", "APN": "001-002"},
                "expected": {"apn": "wrong"},
            }
        ],
    )
    assert failing.status_code == 201, failing.text
    failing_body = failing.json()
    assert failing_body["result"] == "FAIL"
    assert failing_body["failed"] == 1
    assert failing_body["failures"]

    empty_golden = _post(
        client,
        "/api/v1/control/golden-runs",
        "analyst-a",
        json={"plan": _python_plan(), "golden": []},
    )
    assert empty_golden.status_code == 422

    rejected = _create_approval(
        client,
        _python_plan(),
        golden_run_id=failing_body["event_id"],
        evidence_ids=[evidence_id],
        resolved_question_ids=[],
    )
    assert rejected.status_code == 409
    assert "golden run did not pass" in rejected.json()["detail"]

    # SQL plans that cannot lower fail before any golden event is recorded.
    unsupported_sql = {
        "kind": "sql",
        "mapping": _mapping_payload(),
        "steps": [{"op": "derive_sum", "args": {
            "parts": ["LNDVAL", "AV_IMP"], "to": "total_assessed",
        }}],
        "source_table": "legacy_parcel",
        "dialect": "postgres",
    }
    refused_sql = _create_golden(client, unsupported_sql)
    assert refused_sql.status_code == 400

    question = _raise_question(client, digest)
    assert question.status_code == 201
    question_event_id = question.json()["event_id"]

    missing_citation = _resolve_question(
        client,
        question_event_id,
        cited_evidence_ids=["f" * 64],
    )
    assert missing_citation.status_code == 400

    other_digest = "c" * 64
    unrelated = _create_evidence(client, other_digest, artifact="OTHER.ARTIFACT")
    assert unrelated.status_code == 201
    unrelated_id = unrelated.json()["event_id"]
    wrong_mapping_citation = _resolve_question(
        client,
        question_event_id,
        cited_evidence_ids=[unrelated_id],
    )
    assert wrong_mapping_citation.status_code == 400

    assert _resolve_question(client, "f" * 64).status_code == 404
    assert _resolve_question(client, evidence_id).status_code == 409


def test_golden_run_serializes_exact_numeric_failures(control_client):
    client = control_client
    mapping = _mapping_payload()
    mapping["canonical_concept"] = "Parcel.Assessment.total"
    mapping["target_artifact"] = "total_assessed"
    plan = {
        "kind": "python",
        "mapping": mapping,
        "steps": [{
            "op": "derive_sum",
            "args": {"parts": ["LNDVAL", "AV_IMP"], "to": "total_assessed"},
        }],
    }
    response = _create_golden(
        client,
        plan,
        golden=[{
            "name": "exact-decimal-mismatch",
            "input": {"_id": "g-decimal", "LNDVAL": "0.1", "AV_IMP": "0.2"},
            "expected": {"total_assessed": 0.4},
        }],
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["result"] == "FAIL"
    assert body["failed"] == 1
    assert body["failures"][0]["name"] == "exact-decimal-mismatch"


def test_control_store_failures_return_503(control_client):
    client = control_client
    digest = _mapping_digest(client)

    app.dependency_overrides[get_control_store] = lambda: _BrokenStore(scope_fails=True)
    assert _create_evidence(client, digest).status_code == 503
    assert _get(client, "/api/v1/control/events/anything", "reader-a").status_code == 503

    app.dependency_overrides[get_control_store] = lambda: _BrokenStore()
    assert _create_evidence(client, digest).status_code == 503
    assert _get(client, "/api/v1/control/events/anything", "reader-a").status_code == 503

    approval_attempt = _create_approval(
        client,
        _python_plan(),
        golden_run_id="a" * 64,
        evidence_ids=["b" * 64],
        resolved_question_ids=["c" * 64],
    )
    assert approval_attempt.status_code == 503

    governed = _post(
        client,
        "/api/v1/compile",
        "analyst-a",
        json={
            "mapping": _mapping_payload(),
            "steps": COPY_STEPS,
            "approval_id": "a" * 64,
        },
    )
    assert governed.status_code == 503


def test_supports_evidence_must_be_listed_in_approval(control_client):
    """F2: Unlisted SUPPORTS evidence is rejected at approval time."""
    client = control_client
    digest = _mapping_digest(client)

    # Create two SUPPORTS evidence events.
    support1 = _create_evidence(client, digest, content_digest="d" * 64)
    assert support1.status_code == 201
    support1_id = support1.json()["event_id"]

    support2 = _create_evidence(client, digest, content_digest="e" * 64)
    assert support2.status_code == 201
    support2_id = support2.json()["event_id"]

    # Create a CONTRADICTS evidence and resolve it.
    contradiction = _create_evidence(
        client, digest, stance="CONTRADICTS", content_digest=CONTRADICTION_DIGEST
    )
    assert contradiction.status_code == 201
    contradiction_id = contradiction.json()["event_id"]

    question = _raise_question(client, digest)
    assert question.status_code == 201
    question_event_id = question.json()["event_id"]

    resolved = _resolve_question(
        client, question_event_id, cited_evidence_ids=[contradiction_id]
    )
    assert resolved.status_code == 201
    resolved_id = resolved.json()["event_id"]

    # Create golden run.
    python_plan = _python_plan()
    golden = _create_golden(client, python_plan)
    assert golden.status_code == 201
    golden_run_id = golden.json()["event_id"]

    # Approval that lists only one of the two SUPPORTS evidence is rejected.
    partial_approval = _create_approval(
        client,
        python_plan,
        golden_run_id=golden_run_id,
        evidence_ids=[support1_id, contradiction_id],  # Missing support2_id
        resolved_question_ids=[resolved_id],
    )
    assert partial_approval.status_code == 409
    assert "supporting evidence" in partial_approval.json()["detail"].lower()
    assert support2_id in partial_approval.json()["detail"]

    # Approval that lists both SUPPORTS and the CONTRADICTS succeeds.
    full_approval = _create_approval(
        client,
        python_plan,
        golden_run_id=golden_run_id,
        evidence_ids=[support1_id, support2_id, contradiction_id],
        resolved_question_ids=[resolved_id],
    )
    assert full_approval.status_code == 201, full_approval.text


def test_governed_routes_return_no_store(control_client):
    """F4: Governed /compile, /compile-sql, /execute return Cache-Control: no-store."""
    client = control_client
    digest = _mapping_digest(client)

    # Set up a complete approval lifecycle.
    support = _create_evidence(client, digest)
    assert support.status_code == 201
    support_id = support.json()["event_id"]

    contradiction = _create_evidence(
        client, digest, stance="CONTRADICTS", content_digest=CONTRADICTION_DIGEST
    )
    assert contradiction.status_code == 201
    contradiction_id = contradiction.json()["event_id"]

    question = _raise_question(client, digest)
    assert question.status_code == 201
    question_event_id = question.json()["event_id"]

    resolved = _resolve_question(
        client, question_event_id, cited_evidence_ids=[contradiction_id]
    )
    assert resolved.status_code == 201
    resolved_id = resolved.json()["event_id"]

    python_plan = _python_plan()
    golden = _create_golden(client, python_plan)
    assert golden.status_code == 201
    golden_run_id = golden.json()["event_id"]

    approval = _create_approval(
        client,
        python_plan,
        golden_run_id=golden_run_id,
        evidence_ids=[support_id, contradiction_id],
        resolved_question_ids=[resolved_id],
    )
    assert approval.status_code == 201, approval.text
    approval_id = approval.json()["approval_id"]

    # Test /api/v1/compile
    compiled = _post(
        client,
        "/api/v1/compile",
        "analyst-a",
        json={
            "mapping": _mapping_payload(),
            "steps": COPY_STEPS,
            "approval_id": approval_id,
        },
    )
    assert compiled.status_code == 200, compiled.text
    assert compiled.headers.get("cache-control") == "no-store"

    # Test /api/v1/compile-sql
    sql_plan = {
        "kind": "sql",
        "mapping": _mapping_payload(),
        "steps": COPY_STEPS,
        "source_table": "legacy_parcel",
        "dialect": "postgres",
    }
    sql_golden = _create_golden(client, sql_plan)
    assert sql_golden.status_code == 201
    sql_approval = _create_approval(
        client,
        sql_plan,
        golden_run_id=sql_golden.json()["event_id"],
        evidence_ids=[support_id, contradiction_id],
        resolved_question_ids=[resolved_id],
    )
    assert sql_approval.status_code == 201, sql_approval.text

    compiled_sql = _post(
        client,
        "/api/v1/compile-sql",
        "analyst-a",
        json={
            "mapping": _mapping_payload(),
            "steps": COPY_STEPS,
            "source_table": "legacy_parcel",
            "dialect": "postgres",
            "approval_id": sql_approval.json()["approval_id"],
        },
    )
    assert compiled_sql.status_code == 200, compiled_sql.text
    assert compiled_sql.headers.get("cache-control") == "no-store"

    # Test /api/v1/execute
    executed = _post(
        client,
        "/api/v1/execute",
        "operator-a",
        json={
            "mapping": _mapping_payload(),
            "steps": COPY_STEPS,
            "approval_id": approval_id,
            "rows": [{"_id": "row-1", "APN": "001-002"}],
            "source_namespace": "default",
        },
    )
    assert executed.status_code == 200, executed.text
    assert executed.headers.get("cache-control") == "no-store"


# ---------------------------------------------------------------------------
# Post-merge LOW/NOTE follow-ups (2026-12-30): recorded review findings
# ---------------------------------------------------------------------------


def test_governed_error_responses_carry_no_store(control_client):
    """F4 (post-merge): governed-route ERROR responses carry Cache-Control:
    no-store, not just success paths (ADR-0023 §3)."""
    client = control_client
    body = {"mapping": _mapping_payload(), "steps": COPY_STEPS}

    r = _post(client, "/api/v1/compile", "analyst-a", json=body)
    assert r.status_code == 400, r.text
    assert r.headers.get("cache-control") == "no-store"

    r = _post(client, "/api/v1/compile", "analyst-a",
              json={**body, "approval_id": "a" * 64})
    assert r.status_code == 403, r.text
    assert r.headers.get("cache-control") == "no-store"

    r = _post(client, "/api/v1/compile-sql", "analyst-a",
              json={**body, "source_table": "legacy_parcel"})
    assert r.status_code == 400, r.text
    assert r.headers.get("cache-control") == "no-store"


def test_mis_artifact_supports_evidence_does_not_deadlock_approval(control_client):
    """N1 (post-merge): a SUPPORTS evidence event about a DIFFERENT artifact
    (same mapping digest) can neither be listed (the listing check rejects a
    mismatched artifact) nor omitted (discovery demanded it) — permanently
    deadlocking approval. Discovery is artifact-scoped; the event remains
    enforced in its own artifact's context, and listing it is still rejected."""
    client = control_client
    digest = _mapping_digest(client)
    support = _create_evidence(client, digest)
    support_id = support.json()["event_id"]
    contradiction = _create_evidence(
        client, digest, stance="CONTRADICTS", content_digest=CONTRADICTION_DIGEST)
    contradiction_id = contradiction.json()["event_id"]
    mis = _create_evidence(client, digest, content_digest="c" * 64,
                           artifact="WRONG.ARTIFACT")
    mis_id = mis.json()["event_id"]

    question = _raise_question(client, digest)
    resolved = _resolve_question(
        client, question.json()["event_id"], cited_evidence_ids=[contradiction_id])
    resolved_id = resolved.json()["event_id"]
    plan = _python_plan()
    golden = _create_golden(client, plan)
    golden_id = golden.json()["event_id"]

    ok = _create_approval(
        client, plan, golden_run_id=golden_id,
        evidence_ids=[support_id, contradiction_id],
        resolved_question_ids=[resolved_id])
    assert ok.status_code == 201, ok.text

    bad = _create_approval(
        client, plan, golden_run_id=golden_id,
        evidence_ids=[support_id, contradiction_id, mis_id],
        resolved_question_ids=[resolved_id])
    assert bad.status_code == 409, bad.text
    assert "unrelated to artifact" in bad.text


def test_mis_artifact_contradicts_evidence_does_not_deadlock_approval(control_client):
    """N1 twin (post-merge): a CONTRADICTS event about a DIFFERENT artifact
    can neither be cited (question resolution validates the cited artifact,
    api/control.py) nor omitted (discovery demanded citation). Artifact-
    scoped discovery resolves the deadlock without weakening well-formed
    enforcement (the correct-artifact CONTRADICTS is still cited here)."""
    client = control_client
    digest = _mapping_digest(client)
    support = _create_evidence(client, digest)
    support_id = support.json()["event_id"]
    contradiction = _create_evidence(
        client, digest, stance="CONTRADICTS", content_digest=CONTRADICTION_DIGEST)
    contradiction_id = contradiction.json()["event_id"]
    _create_evidence(client, digest, stance="CONTRADICTS",
                     content_digest="d" * 64, artifact="WRONG.ARTIFACT")

    question = _raise_question(client, digest)
    resolved = _resolve_question(
        client, question.json()["event_id"], cited_evidence_ids=[contradiction_id])
    resolved_id = resolved.json()["event_id"]
    plan = _python_plan()
    golden = _create_golden(client, plan)
    golden_id = golden.json()["event_id"]

    ok = _create_approval(
        client, plan, golden_run_id=golden_id,
        evidence_ids=[support_id, contradiction_id],
        resolved_question_ids=[resolved_id])
    assert ok.status_code == 201, ok.text


def test_compile_sql_structurally_incomplete_mapping_is_400(control_client):
    """N2 (post-merge): /api/v1/compile-sql returns 400 for a structurally
    incomplete mapping (DTO-valid: no version, no levels, no evidence refs),
    never an unhandled 500."""
    client = control_client
    m = _mapping_payload()
    m["levels"] = []
    m["version"] = ""
    m["evidence_refs"] = []
    r = _post(client, "/api/v1/compile-sql", "analyst-a", json={
        "mapping": m, "steps": COPY_STEPS, "source_table": "legacy_parcel",
        "approval_id": "a" * 64,
    })
    assert r.status_code == 400, r.text


def test_governed_request_audits_allow_once(control_client, caplog):
    """#76 N1 (post-merge): a governed request evaluates authorization once —
    exactly one result=allow audit record. The decorator's require_action and
    the principal parameter previously both evaluated, double-auditing."""
    client = control_client
    caplog.set_level(logging.INFO, logger="sematik.authorization")
    r = _post(client, "/api/v1/compile", "analyst-a",
              json={"mapping": _mapping_payload(), "steps": COPY_STEPS})
    assert r.status_code == 400, r.text  # missing approval_id; authz passed
    assert caplog.text.count("result=allow") == 1, caplog.text
