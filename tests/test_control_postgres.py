# AI-Model: Qwen4 35B-A3B
# AI-Provider: nvidia
# AI-Tool: OpenCode
# AI-Role: Author

"""Behavioral tests for the tenant-scoped PostgreSQL Control store.

Text assertions on the migration are kept as no-DSN smoke checks; the
behavioral tests below require disposable PostgreSQL connection strings:

    SEMATIK_TEST_POSTGRES_DSN      # migration owner (non-superuser, NOBYPASSRLS)
    SEMATIK_TEST_POSTGRES_APP_DSN  # restricted application role (SELECT+INSERT)
    SEMATIK_TEST_POSTGRES_CA       # optional private CA bundle path
"""

from __future__ import annotations

import concurrent.futures
import os
import pathlib
import uuid
from types import SimpleNamespace

import pytest

from sematik.control import (
    ControlEvent,
    EventKind,
    MappingApproved,
    PostgresControlStore,
    ScopedControlStore,
    verify_approval,
)

ROOT = pathlib.Path(__file__).resolve().parent.parent
MIGRATION = ROOT / "migrations" / "0001_rls_postgres.sql"


def test_control_migration_declares_control_table():
    migration = MIGRATION.read_text()
    assert "sematik_control_events_v1" in migration


def test_control_schema_requires_tenant_composite_primary_key():
    migration = MIGRATION.read_text().upper()
    assert "PRIMARY KEY (TENANT_ID, ID)" in migration


def test_control_schema_is_append_only():
    migration = MIGRATION.read_text().upper()
    assert "REVOKE UPDATE, DELETE" in migration


def test_control_schema_enforces_per_tenant_seq_uniqueness():
    migration = MIGRATION.read_text().upper()
    assert "UNIQUE (TENANT_ID, SEQ)" in migration


def test_postgres_control_row_reconstructs_mapping_approval():
    approval = MappingApproved.create(
        mapping_digest="map-a", plan_digest="plan-a", golden_run_id="golden-a",
        evidence_ids=("ev-a",), resolved_question_ids=("q-a",), actor="a",
    )
    payload = approval.payload
    import json
    row = {
        "id": approval.id(), "kind": EventKind.MAPPING_APPROVED.value,
        "subject": approval.subject, "actor": approval.actor,
        "payload": json.dumps(payload), "prev": None,
        "recorded_at": 0.0, "seq": 1,
    }
    event = PostgresControlStore._row_to_event(row)
    assert isinstance(event, MappingApproved)
    assert event.id() == approval.id()


def test_postgres_control_row_rejects_stored_id_mismatch():
    event = ControlEvent(EventKind.EVIDENCE_ATTACHED, "map-a", "a", {"stance": "SUPPORTS"})
    import json
    row = {
        "id": "wrong-id", "kind": event.kind.value, "subject": event.subject,
        "actor": event.actor, "payload": json.dumps(event.payload),
        "prev": None, "recorded_at": 0.0, "seq": 1,
    }
    try:
        PostgresControlStore._row_to_event(row)
    except ValueError as exc:
        assert "stored event ID mismatch" in str(exc)
    else:
        raise AssertionError("stored ID mismatch was accepted")


def test_postgres_control_append_rejects_actor_mismatch_before_connection():
    store = PostgresControlStore(postgres_dsn="postgresql://unused")
    event = ControlEvent(
        EventKind.EVIDENCE_ATTACHED, "mapping:map-a", "actor-b", {"stance": "SUPPORTS"}
    )
    with pytest.raises(ValueError, match="does not match authenticated actor"):
        store.append(event, tenant_id="tenant-a", issuer="issuer-a", actor_id="actor-a")


def test_postgres_control_append_requires_full_context():
    store = PostgresControlStore(postgres_dsn="postgresql://unused")
    event = ControlEvent(
        EventKind.EVIDENCE_ATTACHED, "mapping:map-a", "actor-a", {"stance": "SUPPORTS"}
    )
    with pytest.raises(ValueError, match="tenant_id, issuer, and actor_id"):
        store.append(event, tenant_id="", issuer="issuer-a", actor_id="actor-a")
    with pytest.raises(ValueError, match="tenant_id, issuer, and actor_id"):
        store.append(event, tenant_id="tenant-a", issuer="", actor_id="actor-a")


@pytest.fixture
def control_pg(monkeypatch):
    owner_dsn = os.getenv("SEMATIK_TEST_POSTGRES_DSN", "").strip()
    app_dsn = os.getenv("SEMATIK_TEST_POSTGRES_APP_DSN", "").strip()
    if not owner_dsn or not app_dsn:
        pytest.skip("SEMATIK_TEST_POSTGRES_DSN/APP_DSN not configured")
    ca = os.getenv("SEMATIK_TEST_POSTGRES_CA", "").strip()
    if ca:
        monkeypatch.setenv("SEMATIK_DATABASE_SSLROOTCERT", ca)

    import psycopg
    from psycopg import sql

    from sematik.db import postgres_sslrootcert

    connect_kwargs = {
        "connect_timeout": 5,
        "sslmode": "verify-full",
        "sslrootcert": postgres_sslrootcert(),
    }
    with psycopg.connect(app_dsn, **connect_kwargs) as app_conn:
        app_user = app_conn.execute("SELECT current_user").fetchone()[0]
        flags = app_conn.execute(
            "SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user"
        ).fetchone()
        assert flags[0] is False, "app role must not be superuser"
        assert flags[1] is False, "app role must not have BYPASSRLS"

    with psycopg.connect(owner_dsn, autocommit=True, **connect_kwargs) as owner_conn:
        owner_conn.execute(MIGRATION.read_text())
        ident = sql.Identifier(app_user)
        owner_conn.execute(sql.SQL("GRANT USAGE ON SCHEMA public TO {}").format(ident))
        # Append-only topology: the application role gets SELECT+INSERT only.
        owner_conn.execute(
            sql.SQL("GRANT SELECT, INSERT ON TABLE sematik_control_events_v1 TO {}").format(
                ident
            )
        )

    suffix = uuid.uuid4().hex
    return SimpleNamespace(
        owner_dsn=owner_dsn,
        app_dsn=app_dsn,
        suffix=suffix,
        tenant=f"tenant-ctrl-{suffix}",
        issuer=f"https://idp-{suffix}.example",
    )


def _append(store: PostgresControlStore, env, event: ControlEvent) -> str:
    return store.append(
        event, tenant_id=env.tenant, issuer=env.issuer, actor_id=event.actor
    )


def test_control_append_enforces_prev_chain(control_pg):
    store = PostgresControlStore(postgres_dsn=control_pg.app_dsn)
    subject = f"mapping:chain-{control_pg.suffix}"
    first = _append(
        store, control_pg,
        ControlEvent(EventKind.EVIDENCE_ATTACHED, subject, "actor-x", {"n": 1}),
    )
    second = _append(
        store, control_pg,
        ControlEvent(EventKind.EVIDENCE_ATTACHED, subject, "actor-x", {"n": 2}),
    )
    assert store.get(second, tenant_id=control_pg.tenant).prev == first

    forged = ControlEvent(EventKind.EVIDENCE_ATTACHED, subject, "actor-x", {"n": 3})
    object.__setattr__(forged, "prev", "f" * 64)
    with pytest.raises(ValueError, match="prev does not match the subject chain"):
        _append(store, control_pg, forged)


def test_control_seq_is_unique_per_tenant(control_pg):
    store = PostgresControlStore(postgres_dsn=control_pg.app_dsn)
    for index in range(5):
        _append(
            store, control_pg,
            ControlEvent(
                EventKind.EVIDENCE_ATTACHED, f"mapping:seq-{control_pg.suffix}",
                "actor-x", {"n": index},
            ),
        )
    conn = store.connection(control_pg.tenant)
    try:
        row = conn.execute(
            "SELECT count(*) AS total, count(DISTINCT seq) AS distinct_seq, "
            "min(seq) AS min_seq, max(seq) AS max_seq "
            "FROM sematik_control_events_v1 WHERE tenant_id = %s",
            (control_pg.tenant,),
        ).fetchone()
    finally:
        conn.close()
    assert row["total"] == row["distinct_seq"] == 5
    assert (row["min_seq"], row["max_seq"]) == (1, 5)


def test_control_concurrent_appends_serialize_and_preserve_chains(control_pg):
    store = PostgresControlStore(postgres_dsn=control_pg.app_dsn)
    subject_a = f"mapping:conc-a-{control_pg.suffix}"
    subject_b = f"mapping:conc-b-{control_pg.suffix}"
    errors: list[Exception] = []

    def worker(index: int) -> None:
        subject = subject_a if index % 2 == 0 else subject_b
        try:
            _append(
                store, control_pg,
                ControlEvent(
                    EventKind.EVIDENCE_ATTACHED, subject, "actor-x", {"n": index}
                ),
            )
        except Exception as exc:  # noqa: BLE001 - collected for assertion
            errors.append(exc)

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(worker, range(8)))
    assert not errors, errors

    ids_a = store.resolve_subject(subject_a, tenant_id=control_pg.tenant)
    ids_b = store.resolve_subject(subject_b, tenant_id=control_pg.tenant)
    assert len(ids_a) == 4
    assert len(ids_b) == 4
    for ids in (ids_a, ids_b):
        previous = None
        for event_id in ids:
            event = store.get(event_id, tenant_id=control_pg.tenant)
            assert event.prev == previous
            previous = event_id

    conn = store.connection(control_pg.tenant)
    try:
        row = conn.execute(
            "SELECT count(*) AS total, count(DISTINCT seq) AS distinct_seq "
            "FROM sematik_control_events_v1 WHERE tenant_id = %s",
            (control_pg.tenant,),
        ).fetchone()
    finally:
        conn.close()
    assert row["total"] == row["distinct_seq"] == 8


def test_control_table_is_append_only(control_pg):
    store = PostgresControlStore(postgres_dsn=control_pg.app_dsn)
    subject = f"mapping:append-only-{control_pg.suffix}"
    _append(
        store, control_pg,
        ControlEvent(EventKind.EVIDENCE_ATTACHED, subject, "actor-x", {"n": 1}),
    )

    # Each refused statement gets a fresh connection: an error aborts the
    # transaction, which would mask the enforcement layer being tested.
    def refused(connection_factory, statement: str, match: str | None = None) -> None:
        conn = connection_factory()
        try:
            with pytest.raises(Exception, match=match):
                conn.execute(statement, (control_pg.tenant,))
        finally:
            conn.close()

    # The application role cannot UPDATE or DELETE (privilege layer; the
    # trigger is the enforcement layer tested with the owner role below).
    for statement in (
        "UPDATE sematik_control_events_v1 SET payload = payload WHERE tenant_id = %s",
        "DELETE FROM sematik_control_events_v1 WHERE tenant_id = %s",
    ):
        refused(lambda: store.connection(control_pg.tenant), statement, None)

    # The owner role holds table privileges, so only the append-only trigger
    # can stop it. FORCE RLS still applies to the owner; the store connection
    # sets the tenant context so the rows are visible to the trigger.
    owner_store = PostgresControlStore(postgres_dsn=control_pg.owner_dsn)
    for statement in (
        "UPDATE sematik_control_events_v1 SET payload = payload WHERE tenant_id = %s",
        "DELETE FROM sematik_control_events_v1 WHERE tenant_id = %s",
    ):
        refused(lambda: owner_store.connection(control_pg.tenant), statement, "append-only")


def test_control_revocation_blocks_verification(control_pg):
    store = PostgresControlStore(postgres_dsn=control_pg.app_dsn)
    scoped = ScopedControlStore(store, tenant_id=control_pg.tenant)
    mapping_digest = "map-digest-x"
    plan_digest = "plan-digest-x"
    artifact = "ART-X"

    evidence_id = _append(
        store, control_pg,
        ControlEvent(
            EventKind.EVIDENCE_ATTACHED, f"mapping:{mapping_digest}", "actor-x",
            {"mapping_digest": mapping_digest, "artifact": artifact, "stance": "SUPPORTS"},
        ),
    )
    golden_id = _append(
        store, control_pg,
        ControlEvent(
            EventKind.GOLDEN_RUN_RECORDED, f"plan:{plan_digest}", "actor-x",
            {"mapping_digest": mapping_digest, "plan_digest": plan_digest,
             "golden_set_digest": "golden-set-x", "checked": 1, "result": "PASS"},
        ),
    )
    question_id = _append(
        store, control_pg,
        ControlEvent(
            EventKind.QUESTION_RESOLVED, f"artifact:{artifact}", "actor-x",
            {"mapping_digest": mapping_digest, "artifact": artifact,
             "resolution": "resolved for test"},
        ),
    )
    approval = MappingApproved.create(
        mapping_digest=mapping_digest, plan_digest=plan_digest, golden_run_id=golden_id,
        evidence_ids=(evidence_id,), resolved_question_ids=(question_id,),
        approver="actor-x", policy_id="policy-x", actor="actor-x",
    )
    approval_id = _append(store, control_pg, approval)

    token, problems = verify_approval(
        scoped, approval_id, mapping_digest, plan_digest, artifact=artifact
    )
    assert problems == []
    assert token is not None

    _append(
        store, control_pg,
        ControlEvent(
            EventKind.APPROVAL_REVOKED, f"approval:{approval_id}", "actor-x",
            {"approval_id": approval_id, "reason": "test revocation"},
        ),
    )
    revoked_token, revoked_problems = verify_approval(
        scoped, approval_id, mapping_digest, plan_digest, artifact=artifact
    )
    assert revoked_token is None
    assert any("revoked" in problem for problem in revoked_problems)


def test_scoped_control_store_requires_full_context_and_binds_actor():
    store = PostgresControlStore(postgres_dsn="postgresql://unused")
    with pytest.raises(ValueError, match="tenant_id, issuer, and actor_id"):
        store.scoped(tenant_id="tenant-a", issuer="", actor_id="actor-a")
    with pytest.raises(ValueError, match="tenant_id, issuer, and actor_id"):
        store.scoped(tenant_id="", issuer="issuer-a", actor_id="actor-a")

    scoped = store.scoped(
        tenant_id="tenant-a", issuer="issuer-a", actor_id="actor-a"
    )
    event = ControlEvent(
        EventKind.EVIDENCE_ATTACHED, "mapping:map-a", "actor-b", {"stance": "SUPPORTS"}
    )
    with pytest.raises(ValueError, match="does not match authenticated actor"):
        scoped.append(event)
