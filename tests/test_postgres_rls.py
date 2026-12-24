# AI-Model: DeepSeek V4.1 Flash 1214 Free (deepseek-v4.1-flash-free)
# AI-Provider: opencode
# AI-Tool: OpenCode
# AI-Role: Author
# Note: exact model version unavailable beyond "free" tier identifier.

"""Real PostgreSQL integration tests for tenant context and FORCE RLS.

Enabled only when disposable PostgreSQL connection strings are supplied:

    SEMATIK_TEST_POSTGRES_DSN      # migration owner (non-superuser, NOBYPASSRLS)
    SEMATIK_TEST_POSTGRES_APP_DSN  # restricted application role
    SEMATIK_TEST_POSTGRES_CA       # optional private CA bundle path

Both roles must be non-superuser without BYPASSRLS so FORCE ROW LEVEL SECURITY
is actually exercised. Tests use unique tenant/issuer IDs per run and do not
truncate existing rows.
"""

from __future__ import annotations

import os
import pathlib
import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from sematik.access import Principal
from sematik.auth_store import AuthStore
from sematik.db import postgres_sslrootcert
from sematik.document_store import (
    DocumentNotFound,
    DocumentStore,
    DuplicateDocument,
    LocalObjectStore,
    RevisionConflict,
)
from sematik.project_store import ProjectStore

ROOT = pathlib.Path(__file__).resolve().parent.parent
MIGRATION = ROOT / "migrations" / "0001_rls_postgres.sql"

TENANT_TABLES = (
    "sematik_project_snapshots_v1",
    "sematik_identity_membership_v1",
    "sematik_auth_sessions_v1",
    "sematik_auth_events_v1",
    "sematik_documents_v1",
    "sematik_passages_v1",
    "sematik_control_events_v1",
)
SPECIAL_TABLES = (
    "sematik_oidc_states_v1",
    "sematik_auth_attempts_v1",
)
RLS_TABLES = TENANT_TABLES + SPECIAL_TABLES


def _connect(dsn: str, *, autocommit: bool = False):
    import psycopg
    from psycopg.rows import dict_row

    return psycopg.connect(
        dsn,
        connect_timeout=5,
        sslmode="verify-full",
        sslrootcert=postgres_sslrootcert(),
        row_factory=dict_row,
        autocommit=autocommit,
    )


@pytest.fixture
def pg(monkeypatch, tmp_path):
    owner_dsn = os.getenv("SEMATIK_TEST_POSTGRES_DSN", "").strip()
    app_dsn = os.getenv("SEMATIK_TEST_POSTGRES_APP_DSN", "").strip()
    if not owner_dsn or not app_dsn:
        pytest.skip("SEMATIK_TEST_POSTGRES_DSN/APP_DSN not configured")
    ca = os.getenv("SEMATIK_TEST_POSTGRES_CA", "").strip()
    if ca:
        monkeypatch.setenv("SEMATIK_DATABASE_SSLROOTCERT", ca)

    objects_dir = tmp_path / "objects"
    ProjectStore(postgres_dsn=owner_dsn).initialize()
    AuthStore(postgres_dsn=owner_dsn).initialize()
    DocumentStore(
        postgres_dsn=owner_dsn, object_store=LocalObjectStore(tmp_path / "bootstrap")
    ).initialize()

    with _connect(app_dsn) as app_conn:
        app_user = app_conn.execute("SELECT current_user AS name").fetchone()["name"]
        flags = app_conn.execute(
            "SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user"
        ).fetchone()
        assert flags["rolsuper"] is False, "app role must not be superuser"
        assert flags["rolbypassrls"] is False, "app role must not have BYPASSRLS"

    with _connect(owner_dsn, autocommit=True) as owner_conn:
        owner_conn.execute(MIGRATION.read_text())
        from psycopg import sql

        ident = sql.Identifier(app_user)
        owner_conn.execute(sql.SQL("GRANT USAGE ON SCHEMA public TO {}").format(ident))
        for table in RLS_TABLES:
            owner_conn.execute(
                sql.SQL("GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE {} TO {}").format(
                    sql.Identifier(table), ident
                )
            )
        owner_conn.execute(
            sql.SQL("GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO {}").format(ident)
        )

    suffix = uuid.uuid4().hex
    issuer = f"https://idp-{suffix}.example"
    tenant_a = f"tenant-a-{suffix}"
    tenant_b = f"tenant-b-{suffix}"
    subject_a = f"subject-a-{suffix}"
    subject_b = f"subject-b-{suffix}"
    expires = datetime.now(UTC) + timedelta(hours=1)

    def principal(subject: str, tenant: str, roles: set[str]) -> Principal:
        return Principal(
            actor_id=subject,
            tenant_id=tenant,
            roles=frozenset(roles),
            issuer=issuer,
            authentication_method="oidc-authorization-code-pkce",
            expires_at=expires,
        )

    return SimpleNamespace(
        owner_dsn=owner_dsn,
        app_dsn=app_dsn,
        objects_dir=objects_dir,
        suffix=suffix,
        issuer=issuer,
        tenant_a=tenant_a,
        tenant_b=tenant_b,
        subject_a=subject_a,
        subject_b=subject_b,
        p_a=principal(subject_a, tenant_a, {"tenant_reader", "document_owner", "project_owner"}),
        p_a_b=principal(subject_a, tenant_b, {"project_owner"}),
        p_b=principal(subject_b, tenant_b, {"tenant_reader", "document_owner", "project_owner"}),
    )


def test_rls_is_enabled_forced_and_fails_closed_without_context(pg):
    tables_sql = ",".join(f"'{table}'" for table in RLS_TABLES)
    with _connect(pg.owner_dsn) as conn:
        rows = conn.execute(
            f"""
            SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity
            FROM pg_class c
            JOIN pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname = current_schema()
              AND c.relkind = 'r'
              AND c.relname IN ({tables_sql})
            """
        ).fetchall()
        by_name = {row["relname"]: row for row in rows}
        assert set(by_name) == set(RLS_TABLES)
        for name, row in by_name.items():
            assert row["relrowsecurity"] is True, f"{name} missing ENABLE RLS"
            assert row["relforcerowsecurity"] is True, f"{name} missing FORCE RLS"

        policies = conn.execute(
            "SELECT tablename, policyname FROM pg_policies WHERE schemaname = current_schema()"
        ).fetchall()
        policy_map: dict[str, set[str]] = {}
        for row in policies:
            policy_map.setdefault(row["tablename"], set()).add(row["policyname"])
        for table in TENANT_TABLES:
            assert "tenant_isolation" in policy_map.get(table, set())
        assert "membership_self_lookup" in policy_map["sematik_identity_membership_v1"]
        assert "session_token_lookup" in policy_map["sematik_auth_sessions_v1"]
        assert "auth_event_global_insert" in policy_map["sematik_auth_events_v1"]
        assert "oidc_state_lookup" in policy_map["sematik_oidc_states_v1"]
        assert "rate_limit_bucket" in policy_map["sematik_auth_attempts_v1"]

    # Unset context sees no rows for either the restricted app role or the
    # non-superuser table owner (FORCE RLS applies to the owner too).
    for dsn in (pg.app_dsn, pg.owner_dsn):
        with _connect(dsn) as conn:
            for table in RLS_TABLES:
                count = conn.execute(f"SELECT COUNT(*) AS n FROM {table}").fetchone()["n"]
                assert count == 0, f"{table} leaked rows without tenant context"

    # Writes without the required transaction-local context fail closed.
    import psycopg

    with _connect(pg.app_dsn, autocommit=True) as conn:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute(
                """
                INSERT INTO sematik_auth_events_v1
                    (event_type, issuer, subject_hash, tenant_id, source_hash,
                     outcome, request_id, created_at, detail)
                VALUES ('login', 'issuer', NULL, NULL, NULL, 'deny', 'req', 'now', NULL)
                """
            )
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute(
                """
                INSERT INTO sematik_oidc_states_v1
                    (state_hash, nonce, code_verifier, requested_tenant, redirect_uri,
                     expires_at, created_at, used_at)
                VALUES ('h', 'n', 'v', NULL, 'https://app.example/cb', 'now', 'now', NULL)
                """
            )


def test_two_tenant_authentication_sessions_audit_and_rate_limit(pg):
    auth = AuthStore(postgres_dsn=pg.app_dsn)
    auth.upsert_membership(
        issuer=pg.issuer, subject=pg.subject_a, tenant_id=pg.tenant_a,
        roles=["tenant_reader", "document_owner", "project_owner"],
        active=True, assigned_by="pg-test",
    )
    auth.upsert_membership(
        issuer=pg.issuer, subject=pg.subject_a, tenant_id=pg.tenant_b,
        roles=["project_owner"], active=True, assigned_by="pg-test",
    )
    auth.upsert_membership(
        issuer=pg.issuer, subject=pg.subject_b, tenant_id=pg.tenant_b,
        roles=["tenant_reader"], active=True, assigned_by="pg-test",
    )

    memberships_a = auth.get_active_memberships(issuer=pg.issuer, subject=pg.subject_a)
    assert {m["tenant_id"] for m in memberships_a} == {pg.tenant_a, pg.tenant_b}
    memberships_b = auth.get_active_memberships(issuer=pg.issuer, subject=pg.subject_b)
    assert {m["tenant_id"] for m in memberships_b} == {pg.tenant_b}
    assert auth.get_active_memberships(issuer=pg.issuer, subject=f"unknown-{pg.suffix}") == []

    now = datetime.now(UTC)
    state_a = f"state-a-{pg.suffix}"
    auth.save_oidc_state(
        state=state_a, nonce="nonce-a", code_verifier="verifier-a",
        requested_tenant=pg.tenant_a, redirect_uri="https://app.example/api/v1/auth/callback",
        expires_at=now + timedelta(minutes=5),
    )
    consumed = auth.consume_oidc_state(state=state_a)
    assert consumed is not None
    assert consumed.nonce == "nonce-a" and consumed.requested_tenant == pg.tenant_a
    assert auth.consume_oidc_state(state=state_a) is None
    assert auth.consume_oidc_state(state=f"missing-{pg.suffix}") is None

    state_b = f"state-b-{pg.suffix}"
    auth.save_oidc_state(
        state=state_b, nonce="nonce-b", code_verifier="verifier-b",
        requested_tenant=None, redirect_uri="https://app.example/api/v1/auth/callback",
        expires_at=now + timedelta(minutes=5),
    )
    consumed_b = auth.consume_oidc_state(state=state_b)
    assert consumed_b is not None and consumed_b.nonce == "nonce-b"
    assert consumed_b.requested_tenant is None

    rate_key = f"source-{pg.suffix}"
    for _ in range(3):
        assert auth.check_rate_limit(
            scope="source", key=rate_key, limit=3, window_seconds=300, now=now
        ) is True
    assert auth.check_rate_limit(
        scope="source", key=rate_key, limit=3, window_seconds=300, now=now
    ) is False
    assert auth.check_rate_limit(
        scope="source", key=f"{rate_key}-other", limit=3, window_seconds=300, now=now
    ) is True
    assert auth.check_rate_limit(
        scope="subject", key=rate_key, limit=3, window_seconds=300, now=now
    ) is True
    assert auth.check_rate_limit(
        scope="source", key=rate_key, limit=3, window_seconds=300,
        now=now + timedelta(seconds=301),
    ) is True

    token_a = f"token-a-{pg.suffix}"
    token_ab = f"token-ab-{pg.suffix}"
    token_b = f"token-b-{pg.suffix}"
    auth.create_session(
        session_token=token_a, csrf_token="csrf-a", principal=pg.p_a,
        expires_at=pg.p_a.expires_at,
    )
    auth.create_session(
        session_token=token_ab, csrf_token="csrf-ab", principal=pg.p_a_b,
        expires_at=pg.p_a_b.expires_at,
    )
    auth.create_session(
        session_token=token_b, csrf_token="csrf-b", principal=pg.p_b,
        expires_at=pg.p_b.expires_at,
    )
    assert auth.get_session(session_token=token_a).tenant_id == pg.tenant_a
    assert auth.get_session(session_token=token_ab).tenant_id == pg.tenant_b
    assert auth.get_session(session_token=token_b).tenant_id == pg.tenant_b
    assert auth.get_session(session_token=f"invalid-{pg.suffix}") is None

    # Wrong tenant cannot revoke another tenant's session.
    assert auth.revoke_session(session_token=token_b, tenant_id=pg.tenant_a) is False
    assert auth.get_session(session_token=token_b) is not None
    assert auth.revoke_session(session_token=token_a, tenant_id=pg.tenant_a) is True
    assert auth.get_session(session_token=token_a) is None

    # Role change in tenant A revokes tenant A sessions only; tenant B session
    # for the same subject remains valid.
    token_a2 = f"token-a2-{pg.suffix}"
    auth.create_session(
        session_token=token_a2, csrf_token="csrf-a2", principal=pg.p_a,
        expires_at=pg.p_a.expires_at,
    )
    auth.upsert_membership(
        issuer=pg.issuer, subject=pg.subject_a, tenant_id=pg.tenant_a,
        roles=["tenant_reader"], active=True, assigned_by="pg-test",
    )
    assert auth.get_session(session_token=token_a2) is None
    assert auth.get_session(session_token=token_ab).tenant_id == pg.tenant_b

    # Deactivation in tenant B revokes that tenant's session and leaves the
    # other subject's tenant B session intact.
    auth.upsert_membership(
        issuer=pg.issuer, subject=pg.subject_a, tenant_id=pg.tenant_b,
        roles=["project_owner"], active=False, assigned_by="pg-test",
    )
    assert auth.get_session(session_token=token_ab) is None
    assert auth.get_session(session_token=token_b).tenant_id == pg.tenant_b

    request_tenant = f"req-{pg.suffix}"
    auth.record_auth_event(
        event_type="login", issuer=pg.issuer, subject=pg.subject_a,
        tenant_id=pg.tenant_a, source="127.0.0.1", outcome="allow",
        request_id=request_tenant,
    )
    auth.record_auth_event(
        event_type="login", issuer=pg.issuer, subject=None, tenant_id=None,
        source="127.0.0.1", outcome="deny",
        request_id=f"req-global-{pg.suffix}", detail="global",
    )

    with _connect(pg.app_dsn) as conn:
        assert conn.execute(
            "SELECT COUNT(*) AS n FROM sematik_auth_events_v1"
        ).fetchone()["n"] == 0
        with conn:
            conn.execute("SELECT set_config('app.tenant_id', %s, true)", (pg.tenant_a,))
            rows = conn.execute(
                "SELECT request_id FROM sematik_auth_events_v1"
            ).fetchall()
            assert [row["request_id"] for row in rows] == [request_tenant]
    with _connect(pg.app_dsn) as conn, conn:
        conn.execute("SELECT set_config('app.tenant_id', %s, true)", (pg.tenant_b,))
        assert conn.execute(
            "SELECT COUNT(*) AS n FROM sematik_auth_events_v1"
        ).fetchone()["n"] == 0


def test_two_tenant_control_events_and_cross_tenant_denial(pg):
    from sematik.control import ControlEvent, EventKind, PostgresControlStore

    control = PostgresControlStore(postgres_dsn=pg.app_dsn)
    event_a = ControlEvent(
        EventKind.EVIDENCE_ATTACHED,
        subject=f"mapping:control-a-{pg.suffix}",
        actor=pg.subject_a,
        payload={"mapping_digest": f"map-a-{pg.suffix}", "stance": "SUPPORTS"},
    )
    event_b = ControlEvent(
        EventKind.EVIDENCE_ATTACHED,
        subject=f"mapping:control-b-{pg.suffix}",
        actor=pg.subject_b,
        payload={"mapping_digest": f"map-b-{pg.suffix}", "stance": "SUPPORTS"},
    )
    id_a = control.append(event_a, tenant_id=pg.tenant_a, issuer=pg.issuer, actor_id=pg.subject_a)
    id_b = control.append(event_b, tenant_id=pg.tenant_b, issuer=pg.issuer, actor_id=pg.subject_b)

    assert control.get(id_a, tenant_id=pg.tenant_a) is not None
    assert control.get(id_a, tenant_id=pg.tenant_b) is None
    assert control.get(id_b, tenant_id=pg.tenant_b) is not None
    assert control.get(id_b, tenant_id=pg.tenant_a) is None


def test_two_tenant_projects_documents_and_cross_tenant_denial(pg):
    projects = ProjectStore(postgres_dsn=pg.app_dsn)
    snapshot = {
        "name": "PG synthetic project",
        "schemaVersion": 1,
        "kind": "sematik-local-project",
        "documents": [],
        "requirements": "",
        "query": "",
        "active": "compare",
    }
    created = projects.create(pg.p_a, snapshot)
    project_id = created["project_id"]
    assert [item["project_id"] for item in projects.list(pg.p_a)] == [project_id]
    assert projects.list(pg.p_b) == []
    assert projects.list(pg.p_a_b) == []
    assert projects.get(pg.p_b, project_id) is None
    assert projects.get(pg.p_a_b, project_id) is None
    assert projects.get(pg.p_a, project_id)["snapshot"] == snapshot
    assert projects.replace(pg.p_b, project_id, 1, {**snapshot, "name": "hijack"}) is None
    assert projects.delete(pg.p_b, project_id, 1) is False
    replaced = projects.replace(pg.p_a, project_id, 1, {**snapshot, "name": "rev2"})
    assert replaced is not None and replaced["revision"] == 2
    assert projects.delete(pg.p_a, project_id, 2) is True
    assert projects.get(pg.p_a, project_id) is None

    objects = LocalObjectStore(pg.objects_dir)
    docs = DocumentStore(postgres_dsn=pg.app_dsn, object_store=objects)
    content = b"hello 100% world\nfoo_bar\nplain line\n"
    doc = docs.create_document(pg.p_a, name="note.txt", data=content)
    assert doc["status"] == "ready" and doc["passage_count"] == 3
    doc_id = doc["document_id"]

    assert docs.get_document(pg.p_a, doc_id)["name"] == "note.txt"
    with pytest.raises(DocumentNotFound):
        docs.get_document(pg.p_b, doc_id)
    with pytest.raises(DocumentNotFound):
        docs.get_document(pg.p_a_b, doc_id)
    with pytest.raises(DocumentNotFound):
        docs.get_passages(pg.p_b, doc_id)
    assert docs.list_documents(pg.p_b) == []
    assert docs.list_documents(pg.p_a_b) == []
    assert docs.search_passages(pg.p_b, q="hello")["total"] == 0
    assert docs.search_passages(pg.p_a_b, q="hello")["total"] == 0
    assert docs.search_passages(pg.p_a, q="hello")["total"] == 1
    assert docs.search_passages(pg.p_a, q="100%")["total"] == 1
    assert docs.search_passages(pg.p_a, q="1_0%")["total"] == 0
    assert docs.search_passages(pg.p_a, q="foo_bar")["total"] == 1
    assert docs.search_passages(pg.p_a, q="fooXbar")["total"] == 0
    assert docs.search_passages(pg.p_a, q="%")["total"] == 1

    meta, data = docs.read_original(pg.p_a, doc_id)
    assert data == content
    assert "storage_key" not in meta and "storage_backend" not in meta
    with pytest.raises(DocumentNotFound):
        docs.read_original(pg.p_b, doc_id)
    with pytest.raises(DocumentNotFound):
        docs.retry_extraction(pg.p_b, doc_id, revision=1)
    with pytest.raises(DocumentNotFound):
        docs.delete_document(pg.p_b, doc_id, revision=1)
    with pytest.raises(RevisionConflict):
        docs.delete_document(pg.p_a, doc_id, revision=99)
    assert docs.get_document(pg.p_a, doc_id)["revision"] == 1

    retried = docs.retry_extraction(pg.p_a, doc_id, revision=1)
    assert retried["revision"] == 2 and retried["status"] == "ready"
    with pytest.raises(DuplicateDocument):
        docs.create_document(pg.p_a, name="dup.txt", data=content)

    # Same bytes in a different tenant is a separate document, still isolated.
    doc_b = docs.create_document(pg.p_b, name="note.txt", data=content)
    assert doc_b["document_id"] != doc_id
    assert docs.get_document(pg.p_b, doc_b["document_id"])["name"] == "note.txt"
    with pytest.raises(DocumentNotFound):
        docs.get_document(pg.p_a, doc_b["document_id"])

    # Direct database check: under tenant A context only tenant A rows are
    # visible even though tenant B rows exist in the same tables.
    with _connect(pg.app_dsn) as conn, conn:
        conn.execute("SELECT set_config('app.tenant_id', %s, true)", (pg.tenant_a,))
        tenants = {
            row["tenant_id"]
            for row in conn.execute("SELECT tenant_id FROM sematik_documents_v1").fetchall()
        }
        assert tenants == {pg.tenant_a}
        actors = {
            row["actor_id"]
            for row in conn.execute("SELECT actor_id FROM sematik_documents_v1").fetchall()
        }
        assert actors == {pg.subject_a}
        passage_tenants = {
            row["tenant_id"]
            for row in conn.execute("SELECT tenant_id FROM sematik_passages_v1").fetchall()
        }
        assert passage_tenants == {pg.tenant_a}
        project_tenants = {
            row["tenant_id"]
            for row in conn.execute(
                "SELECT tenant_id FROM sematik_project_snapshots_v1"
            ).fetchall()
        }
        assert pg.tenant_b not in project_tenants

    docs.delete_document(pg.p_a, doc_id, revision=2)
    with pytest.raises(DocumentNotFound):
        docs.get_document(pg.p_a, doc_id)
    assert docs.get_document(pg.p_b, doc_b["document_id"])["name"] == "note.txt"
    assert len(list(pg.objects_dir.rglob("original"))) == 1


def test_http_session_projects_and_documents_under_rls(pg):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from api import auth as auth_module
    from api.auth_routes import (
        CSRF_COOKIE,
        SESSION_COOKIE,
        get_auth_store,
    )
    from api.auth_routes import (
        router as auth_router,
    )
    from api.documents import get_document_store
    from api.documents import router as document_router
    from api.projects import get_project_store
    from api.projects import router as project_router

    auth = AuthStore(postgres_dsn=pg.app_dsn)
    token_a = f"http-a-{pg.suffix}"
    token_b = f"http-b-{pg.suffix}"
    csrf_a = f"csrf-a-{pg.suffix}"
    csrf_b = f"csrf-b-{pg.suffix}"
    auth.create_session(
        session_token=token_a, csrf_token=csrf_a, principal=pg.p_a,
        expires_at=pg.p_a.expires_at,
    )
    auth.create_session(
        session_token=token_b, csrf_token=csrf_b, principal=pg.p_b,
        expires_at=pg.p_b.expires_at,
    )

    app = FastAPI()
    app.include_router(auth_router)
    app.include_router(project_router)
    app.include_router(document_router)
    project_store = ProjectStore(postgres_dsn=pg.app_dsn)
    document_store = DocumentStore(
        postgres_dsn=pg.app_dsn, object_store=LocalObjectStore(pg.objects_dir)
    )
    app.dependency_overrides[get_auth_store] = lambda: auth
    app.dependency_overrides[auth_module.get_session_auth_store] = lambda: auth
    app.dependency_overrides[get_project_store] = lambda: project_store
    app.dependency_overrides[get_document_store] = lambda: document_store

    headers_a = {"X-CSRF-Token": csrf_a}
    snapshot = {
        "schemaVersion": 1,
        "kind": "sematik-local-project",
        "name": "HTTP PG project",
        "documents": [],
        "requirements": "Synthetic requirement",
        "query": "",
        "active": "compare",
    }
    content = b"hello from http\nsecond line\n"

    with TestClient(app) as client_a, TestClient(app) as client_b:
        client_a.cookies.set(SESSION_COOKIE, token_a)
        client_a.cookies.set(CSRF_COOKIE, csrf_a)
        client_b.cookies.set(SESSION_COOKIE, token_b)
        client_b.cookies.set(CSRF_COOKIE, csrf_b)

        session_a = client_a.get("/api/v1/auth/session")
        session_b = client_b.get("/api/v1/auth/session")
        assert session_a.status_code == 200
        assert session_a.json()["tenant_id"] == pg.tenant_a
        assert session_b.status_code == 200
        assert session_b.json()["tenant_id"] == pg.tenant_b

        created = client_a.post("/api/v1/projects", headers=headers_a, json=snapshot)
        assert created.status_code == 201, created.text
        project_id = created.json()["project_id"]
        assert client_a.get(f"/api/v1/projects/{project_id}").status_code == 200
        assert client_b.get(f"/api/v1/projects/{project_id}").status_code == 404
        assert client_b.get("/api/v1/projects").json() == {"projects": []}

        no_csrf = client_a.post(
            "/api/v1/documents",
            files={"file": ("note.txt", content, "text/plain")},
        )
        assert no_csrf.status_code == 403

        uploaded = client_a.post(
            "/api/v1/documents",
            headers=headers_a,
            files={"file": ("note.txt", content, "text/plain")},
        )
        assert uploaded.status_code == 201, uploaded.text
        document_id = uploaded.json()["document_id"]
        assert client_a.get(f"/api/v1/documents/{document_id}").status_code == 200
        assert client_b.get(f"/api/v1/documents/{document_id}").status_code == 404
        assert client_b.get("/api/v1/documents").json() == {"documents": []}
        assert client_b.get(
            "/api/v1/documents/search", params={"q": "hello"}
        ).json()["total"] == 0
        assert client_a.get(
            "/api/v1/documents/search", params={"q": "hello"}
        ).json()["total"] == 1
        downloaded = client_a.get(f"/api/v1/documents/{document_id}/download")
        assert downloaded.status_code == 200
        assert downloaded.content == content
        assert downloaded.headers["cache-control"] == "no-store"
