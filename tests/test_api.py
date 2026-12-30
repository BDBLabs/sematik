"""Tests for the FastAPI backend wrapping the sematik engine.

Uses fastapi.testclient.TestClient (in-process, no network).
Covers the demo lifecycle end-to-end: fixture load -> profile -> hypotheses ->
compile (Python + SQL) -> execute -> reconcile -> entropy -> manifest."""

import json
import pathlib
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from api.auth import get_identity_provider
from api.main import app
from sematik.access import Principal

client = TestClient(app)


class _FixtureIdentityProvider:
    """Test-only credential adapter; production has no provider fallback."""

    def verify(self, credential: str) -> Principal | None:
        if credential != "synthetic-test-credential":
            return None
        return Principal(
            actor_id="fixture-operator", tenant_id="synthetic-tenant",
            roles=frozenset({"analyst", "conversion_operator", "tenant_reader"}),
            issuer="pytest-fixture", authentication_method="opaque-test-token",
            expires_at=datetime.now(UTC) + timedelta(minutes=5),
        )


@pytest.fixture(autouse=True)
def _authenticated_demo_client():
    old = app.dependency_overrides.get(get_identity_provider)
    app.dependency_overrides[get_identity_provider] = lambda: _FixtureIdentityProvider()
    client.headers["Authorization"] = "Bearer synthetic-test-credential"
    yield
    client.headers.pop("Authorization", None)
    if old is None:
        app.dependency_overrides.pop(get_identity_provider, None)
    else:
        app.dependency_overrides[get_identity_provider] = old

FIXTURE_DIR = pathlib.Path(__file__).resolve().parent.parent / "tests" / "fixtures"


@pytest.fixture(scope="module")
def rows():
    return json.loads((FIXTURE_DIR / "legacy_parcels.json").read_text())["rows"]


# ---------------------------------------------------------------------------
# Health + fixtures
# ---------------------------------------------------------------------------

def test_health():
    r = client.get("/api/v1/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"


def test_fixture_legacy_parcels(rows):
    r = client.get("/api/v1/fixture/legacy_parcels")
    assert r.status_code == 200
    assert len(r.json()) == len(rows)


def test_fixture_demo_mapping():
    r = client.get("/api/v1/fixture/demo-mapping")
    assert r.status_code == 200
    m = r.json()
    assert m["canonical_concept"].startswith("Assessment")
    assert len(m["levels"]) == 7
    assert m["confidence"]["overall"] == 0.9
    assert m["confidence"]["calibrated"] is True


def test_fixture_demo_steps():
    r = client.get("/api/v1/fixture/demo-steps")
    assert r.status_code == 200
    assert len(r.json()) == 3
    assert r.json()[0]["op"] == "derive_sum"


# ---------------------------------------------------------------------------
# Discovery plane
# ---------------------------------------------------------------------------

def test_profile_column(rows):
    apn_values = [r["APN"] for r in rows]
    r = client.post("/api/v1/profile", json={"name": "APN", "values": apn_values})
    assert r.status_code == 200
    p = r.json()
    assert p["count"] == 4
    assert p["distinct"] == 4
    assert p["distinct_ratio"] == 1.0  # all unique


def test_hypotheses_show_uncalibrated(rows):
    apn_values = [r["APN"] for r in rows]
    r = client.post("/api/v1/hypotheses",
                    json={"name": "APN", "values": apn_values})
    assert r.status_code == 200
    hyps = r.json()
    assert len(hyps) >= 1
    # Discovery hypotheses are uncalibrated (ordinal evidence strength)
    assert all(not h["confidence"]["calibrated"] for h in hyps)
    # Every hypothesis must carry a stated basis (#36)
    assert all(h["evidence_basis"] for h in hyps)


def test_candidates_suppress_low_cardinality():
    """Boolean columns with trivial overlap must not produce candidates (#37)."""
    tables = {
        "t1": [{"flag": True}, {"flag": False}],
        "t2": [{"active": True}, {"active": False}],
    }
    r = client.post("/api/v1/candidates", json={"tables": tables})
    assert r.status_code == 200
    assert r.json() == []


def test_candidates_detect_real_fk():
    tables = {
        "parent": [{"id": f"p{i}"} for i in range(10)],
        "child": [{"parent_id": f"p{i}"} for i in range(10)],
    }
    r = client.post("/api/v1/candidates", json={"tables": tables})
    assert r.status_code == 200
    rels = r.json()
    assert len(rels) == 1
    c = rels[0]["confidence"]
    assert isinstance(c, dict)
    assert c["calibrated"] is False  # uncalibrated heuristic


# ---------------------------------------------------------------------------
# Compilation plane
# ---------------------------------------------------------------------------

def test_mapping_digest():
    r = client.get("/api/v1/fixture/demo-mapping")
    m = r.json()
    # Verify this is a structurally complete mapping; it is not governance approval.
    r2 = client.post("/api/v1/mapping/digest", json=m)
    assert r2.status_code == 200
    info = r2.json()
    assert info["complete"] is True
    assert info["structural_complete"] is True
    assert info["structural_problems"] == []
    assert "approved" not in info


def test_demo_routes_are_explicitly_unverified(rows):
    m = client.get("/api/v1/fixture/demo-mapping").json()
    steps = client.get("/api/v1/fixture/demo-steps").json()
    safe_steps = [s for s in steps if s["op"] in ("copy", "derive_sum")]
    copy_steps = [s for s in steps if s["op"] == "copy"]

    compiled = client.post("/api/v1/demo/compile", json={"mapping": m, "steps": safe_steps})
    assert compiled.status_code == 200
    assert compiled.json()["approval"] == "demo-unverified"

    compiled_sql = client.post(
        "/api/v1/demo/compile-sql",
        json={"mapping": m, "steps": copy_steps, "source_table": "legacy_parcel"},
    )
    assert compiled_sql.status_code == 200
    assert compiled_sql.json()["approval"] == "demo-unverified"

    executed = client.post(
        "/api/v1/demo/execute",
        json={"mapping": m, "steps": steps, "synthetic": True, "rows": rows,
              "source_namespace": "default"},
    )
    assert executed.status_code == 200
    assert executed.json()["approval"] == "demo-unverified"


def test_governed_compile_requires_approval_id():
    m = client.get("/api/v1/fixture/demo-mapping").json()
    steps = client.get("/api/v1/fixture/demo-steps").json()
    r = client.post("/api/v1/compile", json={"mapping": m, "steps": steps[:1]})
    assert r.status_code == 400
    assert "approval_id" in r.json()["detail"]


def test_governed_sql_requires_approval_id():
    m = client.get("/api/v1/fixture/demo-mapping").json()
    steps = client.get("/api/v1/fixture/demo-steps").json()
    copy_steps = [step for step in steps if step["op"] == "copy"]
    r = client.post("/api/v1/compile-sql", json={
        "mapping": m,
        "steps": copy_steps,
        "source_table": "legacy_parcel",
        "dialect": "postgres",
    })
    assert r.status_code == 400
    assert "approval_id" in r.json()["detail"]


def test_governed_execute_requires_approval_id(rows):
    m = client.get("/api/v1/fixture/demo-mapping").json()
    steps = client.get("/api/v1/fixture/demo-steps").json()
    r = client.post("/api/v1/execute", json={"mapping": m, "steps": steps[:1], "rows": rows[:1]})
    assert r.status_code == 400
    assert "approval_id" in r.json()["detail"]


def test_governed_routes_fail_closed_when_store_unreachable(monkeypatch):
    # A configured but unusable store must fail closed with 503, not 500.
    monkeypatch.setenv(
        "SEMATIK_PROJECT_DATABASE_URL",
        "postgresql://nobody:nobody@127.0.0.1:1/unreachable",
    )
    m = client.get("/api/v1/fixture/demo-mapping").json()
    steps = client.get("/api/v1/fixture/demo-steps").json()
    copy_steps = [step for step in steps if step["op"] == "copy"]
    approval_id = "a" * 64

    # approval_id is supplied in both query and body: the base branch binds
    # it from the query, the stacked Control API branch binds it from the body.
    r = client.post(f"/api/v1/compile?approval_id={approval_id}", json={
        "mapping": m, "steps": copy_steps, "approval_id": approval_id,
    })
    assert r.status_code == 503
    assert r.json()["detail"] == "control store unavailable"

    r = client.post(f"/api/v1/compile-sql?approval_id={approval_id}", json={
        "mapping": m, "steps": copy_steps, "source_table": "legacy_parcel",
        "dialect": "postgres", "approval_id": approval_id,
    })
    assert r.status_code == 503
    assert r.json()["detail"] == "control store unavailable"

    r = client.post("/api/v1/execute", json={
        "mapping": m, "steps": copy_steps,
        "rows": [{"_id": "r1", "APN": "001-002"}], "approval_id": approval_id,
        "source_namespace": "default",
    })
    assert r.status_code == 503
    assert r.json()["detail"] == "control store unavailable"


def test_compile_python_plan():
    m = client.get("/api/v1/fixture/demo-mapping").json()
    steps = client.get("/api/v1/fixture/demo-steps").json()
    # Remove code_translate (refused at runtime for UNK9); test copy + derive_sum
    safe_steps = [s for s in steps if s["op"] in ("copy", "derive_sum")]
    r = client.post("/api/v1/demo/compile", json={"mapping": m, "steps": safe_steps})
    assert r.status_code == 200
    info = r.json()
    assert info["target_artifact"] == "total_assessed"
    assert len(info["steps"]) == 2


def test_compile_sql():
    """verify SQL lowering works for copy-only plans (#30).
    Note: derive_sum is refused in SQL lowering due to NULL/failure semantics divergence."""
    m = client.get("/api/v1/fixture/demo-mapping").json()
    steps = client.get("/api/v1/fixture/demo-steps").json()
    # Only copy steps allowed for SQL (derive_sum fails-closed per #30)
    copy_steps = [s for s in steps if s["op"] == "copy"]
    r = client.post("/api/v1/demo/compile-sql",
                    json={"mapping": m, "steps": copy_steps,
                          "source_table": "legacy_parcel"})
    assert r.status_code == 200
    sql = r.json()["sql"]
    assert '"APN" AS "apn"' in sql
    assert 'FROM "legacy_parcel"' in sql


def test_compile_sql_refuses_derive_sum():
    """derive_sum cannot lower to SQL because Python rejects NULL components
    while SQL (a+b) silently returns NULL (#30, fail-closed, spec §68)."""
    m = client.get("/api/v1/fixture/demo-mapping").json()
    steps = client.get("/api/v1/fixture/demo-steps").json()
    derive_steps = [s for s in steps if s["op"] == "derive_sum"]
    r = client.post("/api/v1/demo/compile-sql",
                    json={"mapping": m, "steps": derive_steps,
                          "source_table": "legacy_parcel"})
    assert r.status_code == 400
    assert "derive_sum" in r.json()["detail"]


def test_compile_sql_refuses_code_translate():
    """SQL lowering must refuse code_translate (fail-closed, §68)."""
    m = client.get("/api/v1/fixture/demo-mapping").json()
    ct_step = {"op": "code_translate",
               "args": {"from": "XFER", "to": "transfer_kind",
                        "table": {"REG": "regular", "PT": "partial"}}}
    r = client.post("/api/v1/demo/compile-sql",
                    json={"mapping": m, "steps": [ct_step], "source_table": "src"})
    assert r.status_code == 400


def test_compile_unapproved_mapping_rejected():
    """Unapproved mappings refuse to compile (#24)."""
    m = client.get("/api/v1/fixture/demo-mapping").json()
    m["approved_by"] = ""  # strip approval
    r = client.post("/api/v1/compile",
                    json={"mapping": m, "steps": [{"op": "copy", "args": {"from": "a", "to": "b"}}]})
    assert r.status_code == 400
    assert "approval_id" in r.json()["detail"].lower()


def test_compile_sql_rejects_unknown_dialect():
    m = client.get("/api/v1/fixture/demo-mapping").json()
    r = client.post("/api/v1/demo/compile-sql",
                    json={"mapping": m, "steps": [{"op": "copy", "args": {"from": "a", "to": "b"}}],
                          "source_table": "t", "dialect": "oracle"})
    assert r.status_code == 400


def test_sql_comment_strips_newlines():
    """SQL injection via newline in mapping.id must be blocked (#30)."""
    m = client.get("/api/v1/fixture/demo-mapping").json()
    m["id"] = "evil\nDROP TABLE users;"  # override the default UUID id
    r = client.post("/api/v1/demo/compile-sql",
                    json={"mapping": m, "steps": [{"op": "copy", "args": {"from": "a", "to": "b"}}],
                          "source_table": "t"})
    assert r.status_code == 200
    sql = r.json()["sql"]
    for line in sql.split("\n"):
        assert not line.strip().startswith("DROP"), f"SQL injection! line: {line!r}"


# ---------------------------------------------------------------------------
# Execution plane
# ---------------------------------------------------------------------------

def test_demo_execute_requires_synthetic_marker(rows):
    m = client.get("/api/v1/fixture/demo-mapping").json()
    steps = client.get("/api/v1/fixture/demo-steps").json()
    r = client.post("/api/v1/demo/execute", json={
        "mapping": m,
        "steps": steps,
        "rows": rows,
    })
    assert r.status_code == 400
    assert "synthetic" in r.json()["detail"].lower()


def test_execute_full_lifecycle(rows):
    """End-to-end: the demo mapping + steps should produce 3 converted,
    1 rejected (XFER=UNK9) — matching demo.py output."""
    m = client.get("/api/v1/fixture/demo-mapping").json()
    steps = client.get("/api/v1/fixture/demo-steps").json()
    r = client.post("/api/v1/demo/execute", json={
        "mapping": m,
        "steps": steps,
        "synthetic": True,
        "rows": rows,
        "source_namespace": "default",
    })
    assert r.status_code == 200
    result = r.json()
    assert result["converted"] == 3
    assert result["rejected"] == 1
    assert result["total"] == 4
    assert len(result["exceptions"]) == 1
    assert result["exceptions"][0]["phase"] == "execution"
    # Manifest hash must be present and stable
    assert len(result["manifest_hash"]) == 64


def test_execute_preserves_int_totals(rows):
    """derive_sum must preserve int types (issue #31), not coerce to float."""
    m = client.get("/api/v1/fixture/demo-mapping").json()
    steps = client.get("/api/v1/fixture/demo-steps").json()
    r = client.post("/api/v1/demo/execute", json={"mapping": m, "steps": steps, "synthetic": True, "rows": rows, "source_namespace": "default"})
    assert r.status_code == 200
    # total_assessed in first output should be 200000 (int), not 200000.0
    for out in r.json()["outputs"]:
        if "total_assessed" in out:
            assert isinstance(out["total_assessed"], int), \
                f"expected int, got {type(out['total_assessed'])}"
            assert out["total_assessed"] == 200000
            break


def test_execute_golden_gate_blocks_failing_plan(rows):
    """A failing golden record must block execution before any conversion (§61)."""
    m = client.get("/api/v1/fixture/demo-mapping").json()
    bad_golden = [{"name": "g2", "input": {"a": 1, "_id": "1"},
                   "expected": {"t": 2}}]
    r = client.post("/api/v1/demo/execute", json={
        "mapping": m,
        "steps": [{"op": "copy", "args": {"from": "APN", "to": "apn"}}],
        "synthetic": True,
        "rows": rows[:1],
        "golden": bad_golden,
        "require_golden": True,
        "source_namespace": "default",
    })
    assert r.status_code == 400
    assert "golden" in r.json()["detail"].lower()


# ---------------------------------------------------------------------------
# Reconciliation plane
# ---------------------------------------------------------------------------

def test_population_reconciliation(rows):
    m = client.get("/api/v1/fixture/demo-mapping").json()
    steps = client.get("/api/v1/fixture/demo-steps").json()
    exec_r = client.post("/api/v1/demo/execute", json={"mapping": m, "steps": steps, "synthetic": True, "rows": rows, "source_namespace": "default"})
    outputs = exec_r.json()["outputs"]
    r = client.post("/api/v1/reconcile/population",
                    json={"rows": rows, "outputs": outputs,
                          "source_key": "APN", "target_key": "apn"})
    assert r.status_code == 200
    assert r.json()["balanced"] is False  # APN ≠ apn values


# ---------------------------------------------------------------------------
# Entropy plane — §76
# ---------------------------------------------------------------------------

def test_concept_entropy_calibrated():
    """Calibrated hypotheses can compute entropy."""
    hyps = [
        {"candidate_meaning": "meaning A", "concept": "c",
         "confidence": {"overall": 0.99, "calibrated": True}},
        {"candidate_meaning": "meaning B", "concept": "c",
         "confidence": {"overall": 0.5, "calibrated": True}},
        {"candidate_meaning": "meaning C", "concept": "c",
         "confidence": {"overall": 0.5, "calibrated": True}},
    ]
    r = client.post("/api/v1/entropy/concept", json=hyps)
    assert r.status_code == 200
    assert 0 < r.json()["entropy"] < 2


def test_concept_entropy_refuses_uncalibrated():
    """Uncalibrated hypotheses must be refused (§76/#36)."""
    hyps = [
        {"candidate_meaning": "meaning A", "concept": "c",
         "confidence": {"overall": 0.5, "calibrated": False}},
    ]
    r = client.post("/api/v1/entropy/concept", json=hyps)
    assert r.status_code == 422
    assert "uncalibrated" in r.json()["detail"].lower()


def test_semantic_entropy_flagged_never_raises():
    """The flagged variant returns a score + warning, never 422 (#36)."""
    hyps = [
        {"candidate_meaning": "a", "concept": "a",
         "confidence": {"overall": 0.99, "calibrated": True}},
        {"candidate_meaning": "b", "concept": "b",
         "confidence": {"overall": 0.5, "calibrated": False},
         "evidence_basis": "heuristic: test"},
    ]
    r = client.post("/api/v1/entropy/semantic-flagged", json=hyps)
    assert r.status_code == 200
    result = r.json()
    assert "entropy" in result
    assert len(result["warnings"]) == 1
    assert "uncalibrated" in result["warnings"][0]


# ---------------------------------------------------------------------------
# P1.1 — structural temporal scope on the demo execution path
# ---------------------------------------------------------------------------

def _demo_execution(rows, **extra):
    m = client.get("/api/v1/fixture/demo-mapping").json()
    steps = client.get("/api/v1/fixture/demo-steps").json()
    # ADR-0024 §9.1: an unconfigured deployment requires an explicit
    # namespace on every execution (merge integration with PR #81).
    payload = {"mapping": m, "steps": steps, "synthetic": True, "rows": rows,
               "source_namespace": "default"}
    payload.update(extra)
    return client.post("/api/v1/demo/execute", json=payload)


def test_demo_execute_temporal_fields_report(rows):
    dated = [dict(row, eff="2026-01-15", per="2026-Q1") for row in rows]
    r = _demo_execution(dated, temporal_fields={
        "effective_date": "eff", "period": "per",
    })
    assert r.status_code == 200, r.text
    body = r.json()
    # r3 (XFER=UNK9) is still rejected at execution; the three converted
    # assertions each carry two temporal dimensions.
    assert body["converted"] == 3 and body["rejected"] == 1
    assert body["temporal_coverage"] == {"effective_date": 3, "period": 3}
    assert body["temporal_uncertainty"] == []


def test_demo_execute_without_temporal_fields_flags_uncertainty(rows):
    r = _demo_execution(rows)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["converted"] == 3
    assert body["temporal_coverage"] == {}
    # Zero temporal dimensions is an honest unknown: every converted
    # assertion is flagged in the run report.
    assert len(body["temporal_uncertainty"]) == 3


def test_demo_execute_unparseable_temporal_rejects_record(rows):
    dated = [dict(row, eff="2026-01-15", per="2026-Q1") for row in rows]
    dated[2]["eff"] = "not-a-date"  # the XFER=UNK9 row also fails execution
    r = _demo_execution(dated, temporal_fields={
        "effective_date": "eff", "period": "per",
    })
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["converted"] == 3
    assert body["rejected"] == 1
    assert body["converted"] + body["rejected"] == body["total"]
    exception = body["exceptions"][0]
    # Temporal integrity is checked before execution: the junk date rejects
    # the record with an explicit phase instead of a silent default.
    assert exception["phase"] == "temporal"
    assert "ISO date" in exception["reason"]
    assert exception["record_id"] == "r3"


def test_demo_execute_invalid_temporal_dimension_rejected(rows):
    r = _demo_execution(rows, temporal_fields={"birth_date": "eff"})
    assert r.status_code == 400
    assert "unknown temporal dimension" in r.json()["detail"]


def test_whitespace_database_url_fails_closed_503(monkeypatch):
    """#76 N4 (post-merge): a whitespace-only SEMATIK_PROJECT_DATABASE_URL is
    unconfigured, not a broken store: the governed routes fail closed with
    503 "not configured", never an unhandled 500 from store construction."""
    monkeypatch.setenv("SEMATIK_PROJECT_DATABASE_URL", "   ")
    m = client.get("/api/v1/fixture/demo-mapping").json()
    steps = client.get("/api/v1/fixture/demo-steps").json()
    copy_steps = [step for step in steps if step["op"] == "copy"]
    r = client.post("/api/v1/compile", json={
        "mapping": m, "steps": copy_steps, "approval_id": "a" * 64,
    })
    assert r.status_code == 503
    assert r.json()["detail"] == "governed control-store resolution is not configured"
