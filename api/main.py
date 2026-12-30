"""sematik web API — FastAPI backend wrapping the semantic conversion engine.

Exposes the full §73 lifecycle: profile -> hypothesis -> compile -> execute ->
reconcile -> entropy -> lineage -> manifest.  Deployed to Vercel; frontend
served from the same domain via static CDN + Python serverless function.

Run locally:  uvicorn api.main:app --reload --port 8000
"""

from __future__ import annotations

import json
import logging
import os
import pathlib
import sys
import tempfile
import time
import uuid
from typing import Annotated, Any

# Ensure src/ is on sys.path when running under Vercel's Python serverless
try:
    _src = pathlib.Path(__file__).resolve().parent.parent / "src"
    if str(_src) not in sys.path:
        sys.path.insert(0, str(_src))
except Exception:  # noqa: BLE001, S110 - sys.path setup is best-effort at import time
    pass  # pragma: no cover

from fastapi import Body, Depends, FastAPI, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from api.auth import authenticated_principal, authorize_resource, require_action
from api.auth_routes import router as auth_router
from api.control import bind_control_store, get_control_store
from api.control import router as control_router
from api.documents import router as document_router
from api.mapping_dto import MappingIn, StepIn, to_mapping, to_step
from api.projects import router as project_router
from sematik.access import Principal, ResourceScope
from sematik.compiler import (
    CompilationError,
    compile_mapping,
    compile_mapping_to_sql,
    sql_plan_digest,
)
from sematik.discovery import (
    candidate_relationships,
    hypotheses_for_column,
    profile_column,
)
from sematik.entropy import (
    UncalibratedConfidence,
    concept_entropy,
    semantic_entropy,
    semantic_entropy_flagged,
)
from sematik.model import Confidence, Provenance, SemanticHypothesis
from sematik.reconcile import (
    population_reconcile,
    semantic_reconcile,
)
from sematik.runner import run_conversion

FIXTURE_DIR = pathlib.Path(__file__).resolve().parent.parent / "tests" / "fixtures"

# ---------------------------------------------------------------------------
# Pydantic DTOs
# ---------------------------------------------------------------------------


class ColumnData(BaseModel):
    """A column to profile / generate hypotheses for."""

    name: str
    values: list[Any]


class HypothesisIn(BaseModel):
    candidate_meaning: str
    concept: str
    confidence: dict[str, Any]
    supporting: list[str] = Field(default_factory=list)
    contradicting: list[str] = Field(default_factory=list)
    alternatives: list[str] = Field(default_factory=list)
    affected_records: int = 0
    evidence_basis: str = ""


class ExecutionPayload(BaseModel):
    mapping: MappingIn
    steps: list[StepIn]
    approval_id: str | None = None
    synthetic: bool = False
    rows: list[dict[str, Any]]
    source_snapshot: str = "api-run"
    domain_pack_version: str = "cpasf@0.1.0"
    golden: list[dict[str, Any]] | None = None
    require_golden: bool = False
    # ADR-0024 §9.1 (D8): the installation namespace for identity resolution.
    # Omitted only where the deployment is explicitly configured
    # single-namespace; otherwise required. No silent fallback.
    source_namespace: str | None = None
    # P1.1: optional structural temporal scope. Maps TemporalContext
    # dimension names (effective_date, transaction_date,
    # system_recorded_date, observation_date, filing_date, period) to source
    # row keys. Absent/blank values stay unknown and surface in the run
    # report's temporal_uncertainty flags; declared-but-unparseable values
    # reject the record (phase "temporal"), never default.
    temporal_fields: dict[str, str] | None = None


class TableData(BaseModel):
    """Rows grouped by table name for candidate-relationship discovery."""

    tables: dict[str, list[dict[str, Any]]]


# ---------------------------------------------------------------------------
# Conversion helpers
# ---------------------------------------------------------------------------

_RECONCILE_FIELDS = {"source_key", "target_key", "numeric_pairs"}


def _temporal_hook(field_map: dict[str, str] | None):
    """Build the runner's per-row temporal extractor, or None (P1.1).

    Raises ``ValueError`` for dimension names outside the structural layer;
    callers translate that into a 400 before any record is processed."""
    if not field_map:
        return None
    from sematik.temporal import temporal_context_from_row, validate_temporal_field_map

    validate_temporal_field_map(field_map)

    def hook(row: dict[str, Any]):
        return temporal_context_from_row(row, field_map)

    return hook


def _to_hypotheses(hs: list[HypothesisIn]) -> list[SemanticHypothesis]:
    """Deserialize API hypotheses into SemanticHypothesis objects."""
    result: list[SemanticHypothesis] = []
    for h in hs:
        c = h.confidence
        confidence = Confidence(
            overall=c.get("overall", 0.5),
            drivers=tuple(c.get("drivers", ())),
            calibrated=c.get("calibrated", True),
        )
        result.append(SemanticHypothesis(
            candidate_meaning=h.candidate_meaning,
            concept=h.concept,
            confidence=confidence,
            evidence_basis=h.evidence_basis,
            supporting=list(h.supporting),
            contradicting=list(h.contradicting),
            alternatives=list(h.alternatives),
            affected_records=h.affected_records,
        ))
    return result


def _serialize_hypotheses(hyps: list[SemanticHypothesis]) -> list[dict[str, Any]]:
    """Convert SemanticHypothesis objects to JSON-safe dicts."""
    out = []
    for h in hyps:
        out.append({
            "candidate_meaning": h.candidate_meaning,
            "concept": h.concept,
            "confidence": {
                "overall": h.confidence.overall,
                "drivers": list(h.confidence.drivers),
                "calibrated": h.confidence.calibrated,
            },
            "evidence_basis": h.evidence_basis,
            "supporting": list(h.supporting),
            "contradicting": list(h.contradicting),
            "alternatives": list(h.alternatives),
            "affected_records": h.affected_records,
        })
    return out


# ---------------------------------------------------------------------------
# App
# ---------------------------------------------------------------------------

app = FastAPI(
    title="sematik API",
    description="Semantic Conversion Engine — meaning-based data conversion "
                "over the Semantic Intermediate Representation (§19/§73).",
    version="0.0.1",
)

_OPS_LOG = logging.getLogger("sematik.operational")
_PRIVATE_PATHS = (
    "/api/v1/auth", "/api/v1/documents", "/api/v1/projects", "/api/v1/control",
)
# ADR-0023 §3: governed responses AND governed errors are Cache-Control:
# no-store. The governed conversion routes are not under _PRIVATE_PATHS, so
# they are covered here explicitly (the "/api/v1/compile" prefix also covers
# "/api/v1/compile-sql"). HTTPException error responses (400/403/503) now
# carry the header via the middleware instead of only the success paths.
_GOVERNED_PATHS = ("/api/v1/compile", "/api/v1/execute")


def _log_event(event: str, **fields: Any) -> None:
    """Emit one JSON line. Never include bodies, URLs, headers or credentials."""
    record = {"event": event, **fields}
    _OPS_LOG.info(json.dumps(record, ensure_ascii=True, separators=(",", ":"), default=str))


@app.middleware("http")
async def request_context(request: Request, call_next):
    """Server-generated correlation ID, structured access log, cache controls."""
    request_id = uuid.uuid4().hex
    request.state.request_id = request_id
    started = time.monotonic()
    try:
        response = await call_next(request)
        status = response.status_code
    except Exception as exc:  # noqa: BLE001 - generic external error, no body/URL logged
        _log_event("request_failed", request_id=request_id, method=request.method,
                   status=500, error_type=type(exc).__name__)
        return JSONResponse({"detail": "internal error", "request_id": request_id},
                            status_code=500,
                            headers={"Cache-Control": "no-store", "X-Request-ID": request_id})
    elapsed_ms = round((time.monotonic() - started) * 1000, 1)
    principal = getattr(request.state, "principal", None)
    _log_event("request", request_id=request_id, method=request.method,
               route=getattr(request.scope.get("route"), "path", "<unmatched>"),
               status=status, duration_ms=elapsed_ms,
               actor=principal.actor_id if principal else "-",
               tenant=principal.tenant_id if principal else "-")
    response.headers["X-Request-ID"] = request_id
    if request.url.path.startswith(_PRIVATE_PATHS + _GOVERNED_PATHS):
        response.headers["Cache-Control"] = "no-store"
    return response


@app.exception_handler(Exception)
async def unhandled_exception(request: Request, exc: Exception) -> JSONResponse:
    request_id = getattr(request.state, "request_id", uuid.uuid4().hex)
    _log_event("unhandled_exception", request_id=request_id,
               error_type=type(exc).__name__)
    return JSONResponse({"detail": "internal error", "request_id": request_id},
                        status_code=500,
                        headers={"Cache-Control": "no-store", "X-Request-ID": request_id})


# CORS is a browser policy, not authentication. Same-origin deployments need
# no entry; local dev origins are explicit and deployment overrides must list
# individual origins. No wildcard or credentialed cross-origin access.
_allowed_origins = tuple(
    origin.strip() for origin in os.getenv(
        "SEMATIK_ALLOWED_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173"
    ).split(",") if origin.strip() and "*" not in origin
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=list(_allowed_origins),
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "X-CSRF-Token"],
)


@app.get("/api/v1/health")
def health() -> dict[str, str]:
    return {"status": "ok", "service": "sematik", "version": "0.0.1"}


def _database_ready() -> bool:
    """Read-only liveness probe for configured project storage."""
    from sematik.project_store import ProjectStore
    path = os.getenv("SEMATIK_PROJECT_SQLITE_PATH")
    dsn = os.getenv("SEMATIK_PROJECT_DATABASE_URL")
    if bool(path) == bool(dsn) or (path and os.getenv("VERCEL")):
        return False
    try:
        store = ProjectStore(sqlite_path=pathlib.Path(path) if path else None, postgres_dsn=dsn)
        with store.connection() as conn:
            return store._execute(conn, "SELECT 1").fetchone() is not None
    except Exception:  # noqa: BLE001 - readiness exposes no driver detail
        return False


def _object_storage_ready() -> bool:
    """Configuration probe; private bucket contents are never exposed."""
    # The document store selects its backend with SEMATIK_OBJECT_STORE.
    backend = (os.getenv("SEMATIK_OBJECT_STORE") or "local").strip().lower()
    if backend == "s3":
        if not os.getenv("SEMATIK_S3_BUCKET"):
            return False
        try:
            import boto3  # noqa: F401 - configuration check only; no network call
        except Exception:  # noqa: BLE001 - missing optional dependency fails closed
            return False
        return True
    if backend == "local":
        path = pathlib.Path(
            os.getenv("SEMATIK_OBJECT_DIR", tempfile.gettempdir() + "/sematik-private-objects")
        )
        parent = path if path.exists() else path.parent
        return os.access(parent, os.W_OK)
    return False


def _configured_identity_namespaces() -> set[str] | None:
    """ADR-0024 §9.1 (D8): namespaces configured/permitted for this
    deployment's identity registry. Unset/empty means unconfigured: governed
    operations must then supply an explicit namespace — there is no silent
    "default" fallback."""
    raw = os.getenv("SEMATIK_IDENTITY_NAMESPACES", "").strip()
    if not raw:
        return None
    names = {part.strip() for part in raw.split(",") if part.strip()}
    return names or None


def _resolve_source_namespace(payload: ExecutionPayload) -> str:
    """ADR-0024 §9.1 namespace resolution; fails closed on every violation."""
    configured = _configured_identity_namespaces()
    supplied = payload.source_namespace
    if supplied is not None:
        if not supplied.strip():
            raise HTTPException(400, "source_namespace must not be empty")
        if any(ch <= "\x1f" or ch == "\x7f" for ch in supplied):
            raise HTTPException(
                400, "source_namespace must not contain NUL or control characters")
        if configured is not None and supplied not in configured:
            raise HTTPException(
                400, "source_namespace is inconsistent with the configured installation")
        return supplied
    if configured is not None and len(configured) == 1:
        # Explicitly configured single-namespace deployment: the effective
        # namespace is the configured entry ("default" for the standard name).
        return next(iter(configured))
    raise HTTPException(
        400,
        "source_namespace is required: the deployment is not configured "
        "single-namespace (set SEMATIK_IDENTITY_NAMESPACES or supply the namespace)",
    )


@app.get("/api/v1/ready", dependencies=[Depends(require_action("tenant:read"))])
def ready() -> JSONResponse:
    dependencies = {"database": _database_ready(), "object_storage": _object_storage_ready()}
    ok = all(dependencies.values())
    return JSONResponse(
        {"status": "ready" if ok else "unavailable", "dependencies": dependencies},
        status_code=200 if ok else 503,
        headers={"Cache-Control": "no-store"},
    )


@app.get("/api/v1/tenants/{tenant_id}/access")
def tenant_access(tenant_id: str, request: Request,
                  principal: Annotated[Principal, Depends(require_action("tenant:read"))]) -> dict[str, str]:
    """Minimal resource-tenant boundary exercised by the real API path.

    This exposes no client knowledge. Future stored-resource routes must load
    their resource scope from the store and perform the same check.
    """
    authorize_resource(request, principal, "tenant:read", ResourceScope(tenant_id))
    return {"actor_id": principal.actor_id, "tenant_id": principal.tenant_id}


# ---------------------------------------------------------------------------
# Discovery plane — profile → hypothesis → candidate relationships
# ---------------------------------------------------------------------------

@app.post("/api/v1/profile", dependencies=[Depends(require_action("discovery:analyze"))])
def profile(data: ColumnData) -> dict[str, Any]:
    """Profile a single column from raw values (spec §5)."""
    return profile_column(data.values)


@app.post("/api/v1/hypotheses", dependencies=[Depends(require_action("discovery:analyze"))])
def hypotheses(data: ColumnData) -> list[dict[str, Any]]:
    """Generate discovery hypotheses for a profiled column.

    Returns hypotheses with ordinal evidence strength (uncalibrated) and
    a stated ``evidence_basis`` (#36).  See also ``/api/v1/entropy/semantic``
    to compute entropy over these hypotheses.
    """
    prof = profile_column(data.values)
    return _serialize_hypotheses(hypotheses_for_column(data.name, prof))


@app.post("/api/v1/candidates", dependencies=[Depends(require_action("discovery:analyze"))])
def candidates(data: TableData) -> list[dict[str, Any]]:
    """Heuristic FK-like candidate relationships (spec §12, issue #37).

    Uses ``min_cardinality=3`` to suppress spurious matches between
    low-cardinality columns (booleans, flags, status codes)."""
    rels = candidate_relationships(data.tables)
    # Serialize Confidence objects to dicts for JSON.
    for r in rels:
        if isinstance(r.get("confidence"), Confidence):
            r["confidence"] = {
                "overall": r["confidence"].overall,
                "drivers": list(r["confidence"].drivers),
                "calibrated": r["confidence"].calibrated,
            }
    return rels


# ---------------------------------------------------------------------------
# Compilation plane — approve → compile → SQL
# ---------------------------------------------------------------------------

@app.post("/api/v1/mapping/digest", dependencies=[Depends(require_action("conversion:plan"))])
def mapping_digest(m: MappingIn) -> dict[str, Any]:
    """Compute a mapping's digest, completeness, and approval status."""
    mapping = to_mapping(m)
    return {
        "digest": mapping.digest(),
        "complete": mapping.complete(),
        "structural_complete": mapping.approved(),
        "structural_problems": mapping.structural_problems(),
    }


@app.post("/api/v1/demo/compile", dependencies=[Depends(require_action("conversion:plan"))])
def demo_compile(mapping: MappingIn, steps: list[StepIn]) -> dict[str, Any]:
    """Synthetic, explicitly unverified compile-only demo route."""
    m = to_mapping(mapping)
    try:
        plan = compile_mapping(m, [to_step(s) for s in steps], demo=True)
    except CompilationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {
        "approval": "demo-unverified",
        "plan_digest": plan.digest(),
        "target_artifact": plan.target_artifact,
        "mapping_digest": plan.mapping_digest,
        "steps": [{"op": s.op, "args": dict(s.args)} for s in plan.steps],
    }


@app.post("/api/v1/compile", dependencies=[Depends(require_action("conversion:plan"))])
def compile(request: Request,
            mapping: MappingIn, steps: list[StepIn], approval_id: str | None = Body(None),
            store: Annotated[Any, Depends(get_control_store)] = None,
            # Enforced once by the route decorator; supplies the cached
            # principal only (no second policy evaluation/audit — #76 N1).
            principal: Annotated[Principal, Depends(authenticated_principal)] = None,
            response: Response = None) -> dict[str, Any]:
    """Compile an approved Mapping + steps into an executable TransformationPlan."""
    if not approval_id:
        raise HTTPException(status_code=400, detail="verified approval_id is required")
    if store is None:
        raise HTTPException(status_code=503, detail="governed control-store resolution is not configured")
    m = to_mapping(mapping)
    try:
        plan = compile_mapping(m, [to_step(s) for s in steps], demo=True)
    except CompilationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    from sematik.control import verify_approval
    scoped = bind_control_store(store, principal)
    try:
        token, problems = verify_approval(
            scoped, approval_id, m.digest(), plan.digest(), artifact=m.source_artifact,
        )
    except HTTPException:
        raise
    except Exception:  # noqa: BLE001 - storage failures fail closed
        raise HTTPException(status_code=503, detail="control store unavailable") from None
    if token is None:
        raise HTTPException(status_code=403, detail="; ".join(problems))
    try:
        governed = compile_mapping(m, [to_step(s) for s in steps], approval=token)
    except CompilationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if response is not None:
        response.headers["Cache-Control"] = "no-store"
    return {
        "approval_id": approval_id,
        "plan_digest": governed.digest(),
        "mapping_digest": governed.mapping_digest,
        "target_artifact": governed.target_artifact,
        "steps": [{"op": s.op, "args": dict(s.args)} for s in governed.steps],
    }


@app.post("/api/v1/demo/compile-sql", dependencies=[Depends(require_action("conversion:plan"))])
def demo_compile_sql(mapping: MappingIn, steps: list[StepIn],
                source_table: str = Body(...),
                dialect: str = Body("postgres")) -> dict[str, Any]:
    """Lower a plan to an equivalent SQL SELECT (spec §19, issue #30).

    Fail-closed: ``code_translate`` and ``assert_not_null`` have no safe
    single-SELECT lowering and are refused.  SQL comment fields are
    sanitized to prevent injection (#30 HIGH follow-up)."""
    m = to_mapping(mapping)
    try:
        sql = compile_mapping_to_sql(
            m, [to_step(s) for s in steps], source_table=source_table,
            dialect=dialect,
            demo=True,
        )
    except CompilationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"approval": "demo-unverified", "sql": sql}


@app.post("/api/v1/compile-sql", dependencies=[Depends(require_action("conversion:plan"))])
def compile_sql(request: Request,
                mapping: MappingIn, steps: list[StepIn],
                source_table: str = Body(...),
                dialect: str = Body("postgres"),
                approval_id: str | None = Body(None),
                store: Annotated[Any, Depends(get_control_store)] = None,
                principal: Annotated[Principal, Depends(authenticated_principal)] = None,
                response: Response = None) -> dict[str, Any]:
    """Governed SQL lowering; control-store resolution is required."""
    if not approval_id:
        raise HTTPException(status_code=400, detail="verified approval_id is required")
    if store is None:
        raise HTTPException(status_code=503, detail="governed control-store resolution is not configured")
    m = to_mapping(mapping)
    sql_steps = [to_step(s) for s in steps]
    try:
        sql = compile_mapping_to_sql(m, sql_steps, source_table=source_table,
                                     dialect=dialect, demo=True)
    except CompilationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    from sematik.control import verify_approval
    scoped = bind_control_store(store, principal)
    try:
        # Pre-store structural gate: a structurally incomplete mapping is a
        # client error (400), never an unhandled 500 (post-merge N2).
        compile_mapping(m, sql_steps, demo=True)
    except CompilationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    sql_digest = sql_plan_digest(m, sql_steps, source_table=source_table, dialect=dialect)
    try:
        token, problems = verify_approval(
            scoped, approval_id, m.digest(), sql_digest, artifact=m.source_artifact,
        )
    except HTTPException:
        raise
    except Exception:  # noqa: BLE001 - storage failures fail closed
        raise HTTPException(status_code=503, detail="control store unavailable") from None
    if token is None:
        raise HTTPException(status_code=403, detail="; ".join(problems))
    try:
        sql = compile_mapping_to_sql(m, sql_steps, source_table=source_table,
                                     dialect=dialect, approval=token)
    except CompilationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if response is not None:
        response.headers["Cache-Control"] = "no-store"
    return {"approval_id": approval_id, "sql": sql}


# ---------------------------------------------------------------------------
# Execution plane — execute → reconcile → manifest
# ---------------------------------------------------------------------------

@app.post("/api/v1/demo/execute", dependencies=[Depends(require_action("conversion:execute"))])
def demo_execute(payload: ExecutionPayload) -> dict[str, Any]:
    """Synthetic, explicitly unverified demo execution route."""
    if not payload.synthetic:
        raise HTTPException(status_code=400, detail="synthetic=true is required for demo execution")
    source_namespace = _resolve_source_namespace(payload)
    from sematik.identity_registry import InMemoryIdentityRegistry
    # ADR-0024 §4/§9: demo identity resolution is explicitly non-durable;
    # the label is surfaced in the response and demo output is never
    # represented as governed identity.
    identity_registry = InMemoryIdentityRegistry(
        label="demo-in-memory",
        permitted_namespaces=_configured_identity_namespaces(),
    )
    try:
        temporal_of = _temporal_hook(payload.temporal_fields)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    m = to_mapping(payload.mapping)
    steps = [to_step(s) for s in payload.steps]
    try:
        plan = compile_mapping(m, steps, demo=True)
        run = run_conversion(
            payload.rows, plan, m,
            source_snapshot=payload.source_snapshot,
            domain_pack_version=payload.domain_pack_version,
            engine_version="0.0.1",
            provenance_of=lambda r: Provenance(
                source_system="api", source_record=str(r.get("_id", "?"))),
            identity_registry=identity_registry,
            source_namespace=source_namespace,
            temporal_of=temporal_of,
            demo=True,
            golden=payload.golden,
            require_golden=payload.require_golden,
        )
    except CompilationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {
        "approval": "demo-unverified",
        "converted": run.converted,
        "rejected": run.rejected,
        "total": run.total_records,
        "outputs": run.outputs,
        "exceptions": [vars(e) for e in run.exceptions],
        "assertions": [],
        "manifest_hash": run.manifest_hash(),
        "plan_digest": plan.digest(),
        "identity_registered": run.identity_registered,
        "identity_resolved": run.identity_resolved,
        "identity_details": run.identity_details,
        "identity_storage": "in-memory-non-durable",
        "temporal_coverage": run.temporal_coverage,
        "temporal_uncertainty": run.temporal_uncertainty,
    }


@app.post("/api/v1/execute", dependencies=[Depends(require_action("conversion:execute"))])
def execute(request: Request,
            payload: ExecutionPayload,
            store: Annotated[Any, Depends(get_control_store)] = None,
            # Enforced once by the route decorator; supplies the cached
            # principal only (no second policy evaluation/audit — #76 N1).
            principal: Annotated[Principal, Depends(authenticated_principal)] = None,
            response: Response = None) -> dict[str, Any]:
    """Run a compiled plan over source rows (spec §29/§30)."""
    m = to_mapping(payload.mapping)
    if not payload.approval_id:
        raise HTTPException(status_code=400, detail="verified approval_id is required")
    if store is None:
        raise HTTPException(status_code=503, detail="governed control-store resolution is not configured")
    # ADR-0024 §9.1 (D8): fail closed before any conversion work.
    source_namespace = _resolve_source_namespace(payload)

    try:
        temporal_of = _temporal_hook(payload.temporal_fields)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    steps = [to_step(s) for s in payload.steps]
    try:
        plan = compile_mapping(m, steps, demo=True)
    except CompilationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    from sematik.control import verify_approval
    scoped = bind_control_store(store, principal)
    try:
        token, problems = verify_approval(
            scoped, payload.approval_id, m.digest(), plan.digest(), artifact=m.source_artifact,
        )
    except HTTPException:
        raise
    except Exception:  # noqa: BLE001 - storage failures fail closed
        raise HTTPException(status_code=503, detail="control store unavailable") from None
    if token is None:
        raise HTTPException(status_code=403, detail="; ".join(problems))
    try:
        plan = compile_mapping(m, steps, approval=token)
    except CompilationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    # ADR-0024 §7.2/§9: governed execution uses durable identity resolution;
    # construction replays the tenant's identity ledger once (§7.3) and any
    # infrastructure failure fails closed — never a silent in-memory fallback.
    from sematik.identity import IdentityRegistryError
    from sematik.identity_registry import DurableIdentityRegistry
    try:
        identity_registry = DurableIdentityRegistry(
            scoped, permitted_namespaces=_configured_identity_namespaces())
    except Exception:  # noqa: BLE001 - identity store failures fail closed
        raise HTTPException(status_code=503, detail="identity store unavailable") from None
    try:
        run = run_conversion(
            payload.rows, plan, m,
            source_snapshot=payload.source_snapshot,
            domain_pack_version=payload.domain_pack_version,
            engine_version="0.0.1",
            provenance_of=lambda r: Provenance(
                source_system="api", source_record=str(r.get("_id", "?"))),
            identity_registry=identity_registry,
            source_namespace=source_namespace,
            approval=token,
            temporal_of=temporal_of,
            golden=payload.golden,
            require_golden=payload.require_golden,
        )
    except CompilationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except IdentityRegistryError:
        raise HTTPException(status_code=503, detail="identity resolution unavailable") from None
    if response is not None:
        response.headers["Cache-Control"] = "no-store"
    return {
        "converted": run.converted,
        "rejected": run.rejected,
        "total": run.total_records,
        "outputs": run.outputs,
        "exceptions": [vars(e) for e in run.exceptions],
        "assertions": [
            {"concept": a.concept, "value": a.value,
             "source": a.provenance.ref(),
             "history": list(a.transformation_history),
             "canonical_identity": a.canonical_identity}
            for a in run.assertions
        ],
        "manifest_hash": run.manifest_hash(),
        "plan_digest": plan.digest(),
        "identity_registered": run.identity_registered,
        "identity_resolved": run.identity_resolved,
        "identity_details": run.identity_details,
        "temporal_coverage": run.temporal_coverage,
        "temporal_uncertainty": run.temporal_uncertainty,
    }


@app.post("/api/v1/reconcile/population", dependencies=[Depends(require_action("conversion:reconcile"))])
def reconcile_population(rows: list[dict[str, Any]],
                         outputs: list[dict[str, Any]],
                         source_key: str = Body(...),
                         target_key: str = Body(...)) -> dict[str, Any]:
    return population_reconcile(
        rows, outputs, source_key=source_key, target_key=target_key)


@app.post("/api/v1/reconcile/records", dependencies=[Depends(require_action("conversion:reconcile"))])
def reconcile_records(rows: list[dict[str, Any]],
                      outputs: list[dict[str, Any]],
                      source_key: str = Body(...),
                      target_key: str = Body(...),
                      numeric_pairs: list[list[str]] = Body(...)) -> dict[str, Any]:  # noqa: B008
    from sematik.reconcile import reconcile_records as _rec
    return _rec(rows, outputs,
                source_key=source_key, target_key=target_key,
                numeric_pairs=[tuple(p) for p in numeric_pairs])


@app.post("/api/v1/reconcile/semantic", dependencies=[Depends(require_action("conversion:reconcile"))])
def reconcile_semantic(assertions: list[dict[str, Any]],
                       invariants: list[list[str]] | None = None) -> dict[str, Any]:
    """Run semantic invariants (§29). Optionally pass custom invariants
    as [description, condition-name] pairs; defaults to CPASF invariants."""
    from sematik.cpasf_pack import CPASF_INVARIANTS
    from sematik.model import Assertion, DerivationStatus, Provenance

    if invariants is None:
        inv = CPASF_INVARIANTS
    else:
        # Build invariants from [description, kind] pairs.
        # This is a simplified path for ad-hoc testing.
        raise HTTPException(
            400, "custom invariants not supported; use default CPASF invariants "
                 "(omit 'invariants' field).")
    asrt_objs = []
    for a in assertions:
        asrt_objs.append(Assertion(
            concept=a["concept"], value=a["value"],
            derivation=DerivationStatus(a.get("derivation", "observed_fact")),
            provenance=Provenance(source_system=a.get("source_system", "")),
        ))
    return semantic_reconcile(asrt_objs, inv)


# ---------------------------------------------------------------------------
# Entropy plane — §76
# ---------------------------------------------------------------------------

@app.post("/api/v1/entropy/concept", dependencies=[Depends(require_action("discovery:analyze"))])
def concept_entropy_endpoint(hypotheses: list[HypothesisIn]) -> dict[str, Any]:
    """Per-concept entropy over competing hypotheses (§76).

    Refuses uncalibrated confidences — returns 422 with an explanation.
    Use /api/v1/entropy/semantic-flagged for a best-effort score."""
    try:
        hyps = _to_hypotheses(hypotheses)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    try:
        return {"entropy": concept_entropy(hyps)}
    except UncalibratedConfidence as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.post("/api/v1/entropy/semantic", dependencies=[Depends(require_action("discovery:analyze"))])
def semantic_entropy_endpoint(hypotheses: list[HypothesisIn]) -> dict[str, Any]:
    """Weighted-mean semantic entropy across concepts (§76).

    Raises 422 if any hypothesis is uncalibrated (#36)."""
    try:
        hyps = _to_hypotheses(hypotheses)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    try:
        return {"entropy": semantic_entropy(hyps)}
    except UncalibratedConfidence as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.post("/api/v1/entropy/semantic-flagged", dependencies=[Depends(require_action("discovery:analyze"))])
def semantic_entropy_flagged_endpoint(hypotheses: list[HypothesisIn]) -> dict[str, Any]:
    """Best-effort semantic entropy with warnings for uncalibrated inputs (#36).

    Never raises — returns a numeric score plus a list of warning strings."""
    try:
        hyps = _to_hypotheses(hypotheses)
    except ValueError as exc:
        return {"entropy": None, "warnings": [str(exc)]}
    score, warnings = semantic_entropy_flagged(hyps)
    return {"entropy": score, "warnings": warnings}


# ---------------------------------------------------------------------------
# Fixtures — convenient seed data for the UI
# ---------------------------------------------------------------------------

@app.get("/api/v1/fixture/legacy_parcels", dependencies=[Depends(require_action("discovery:analyze"))])
def fixture_legacy_parcels() -> list[dict[str, Any]]:
    """The demo fixture: California legacy parcel assessments (4 rows)."""
    path = FIXTURE_DIR / "legacy_parcels.json"
    return json.loads(path.read_text()).get("rows", [])


@app.get("/api/v1/fixture/demo-mapping", dependencies=[Depends(require_action("discovery:analyze"))])
def fixture_demo_mapping() -> dict[str, Any]:
    """Structurally complete synthetic demo Mapping (mirrors demo.py) for UI prefilling.

    Approval-like fields (``approved_by``, ``approval_ref``) are non-authoritative
    display metadata for the synthetic demo, never governance approval.
    """
    return {
        "source_artifact": "LEGACYDB.PARCEL",
        "canonical_concept": "Assessment.Valuation[type=LAND+IMP].total",
        "target_artifact": "total_assessed",
        "confidence": {"overall": 0.9, "drivers": ["domain-rule", "reconciliation"],
                       "calibrated": True},
        "rule_refs": ["RTC-110"],
        "domain_pack": "cpasf@0.1.0",
        "approved_by": "demo-operator",
        "approval_ref": "demo-approval",
        "version": "0.1.0",
        "evidence_refs": ["handbook:parcel-assessment-rules",
                          "court-record:enrollment-2026"],
        "golden_plan_digest": "golden:fixture-golden-plan",
        "levels": [
            {"level": 1, "kind": "physical",
             "statement": "LNDVAL+AV_IMP → staging.total_assessed"},
            {"level": 2, "kind": "semantic",
             "statement": "LNDVAL/AV_IMP → assessed value components"},
            {"level": 3, "kind": "canonical",
             "statement": "Assessment.Valuation.total"},
            {"level": 4, "kind": "context",
             "statement": "roll_type=REGULAR"},
            {"level": 5, "kind": "temporal",
             "statement": "applies to represented roll period"},
            {"level": 6, "kind": "authority",
             "statement": "RTC-110 + assessor enrollment record"},
            {"level": 7, "kind": "target",
             "statement": "total_assessed numeric"},
        ],
    }


@app.get("/api/v1/fixture/demo-steps", dependencies=[Depends(require_action("discovery:analyze"))])
def fixture_demo_steps() -> list[dict[str, Any]]:
    """Demo compilation plan steps."""
    return [
        {"op": "derive_sum", "args": {"parts": ["LNDVAL", "AV_IMP"], "to": "total_assessed"}},
        {"op": "copy", "args": {"from": "APN", "to": "apn"}},
        {"op": "code_translate", "args": {"from": "XFER", "to": "transfer_kind",
                                          "table": {"REG": "regular", "PT": "partial"}}},
    ]


# ---------------------------------------------------------------------------
# Frontend static mount (built React app, served from same container)
# ---------------------------------------------------------------------------

@app.middleware("http")
async def project_cache_policy(request: Request, call_next):
    response = await call_next(request)
    if request.url.path == "/api/v1/projects" or request.url.path.startswith("/api/v1/projects/"):
        response.headers["Cache-Control"] = "no-store"
    return response


app.include_router(project_router)
app.include_router(control_router)
app.include_router(auth_router)
app.include_router(document_router)

UI_STATIC = pathlib.Path(__file__).resolve().parent.parent / "ui" / "dist"
if UI_STATIC.exists():
    app.mount("/", StaticFiles(directory=str(UI_STATIC), html=True, check_dir=False), name="ui")
