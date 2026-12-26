from pathlib import Path

import pytest

from sematik.control import (
    ControlEvent,
    EventKind,
    MappingApproved,
    PostgresControlStore,
)


def test_control_migration_declares_control_table():
    migration = Path("migrations/0001_rls_postgres.sql").read_text()
    assert "sematik_control_events_v1" in migration


def test_control_schema_requires_tenant_composite_primary_key():
    migration = Path("migrations/0001_rls_postgres.sql").read_text().upper()
    assert "PRIMARY KEY (TENANT_ID, ID)" in migration


def test_control_schema_is_append_only():
    migration = Path("migrations/0001_rls_postgres.sql").read_text().upper()
    assert "REVOKE UPDATE, DELETE" in migration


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
        EventKind.EVIDENCE_ATTACHED, "mapping:map-a", "actor-a", {"stance": "SUPPORTS"}
    )
    with pytest.raises(ValueError, match="does not match authenticated actor"):
        store.append(event, tenant_id="tenant-a", issuer="issuer-a", actor_id="actor-b")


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
