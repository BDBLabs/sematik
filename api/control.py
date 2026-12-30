"""Tenant-scoped Control approval API (ADR-0008, ADR-0022, ADR-0019).

All writes append immutable events for the authenticated principal's tenant.
Approver identity, mapping/plan digests, and golden-run results are derived
server-side; request bodies cannot supply actor, approver, or a claimed PASS.
A configured PostgreSQL Control store is required; local/test adapters are
injected only through FastAPI dependency overrides.
"""

from __future__ import annotations

import hashlib
import json
import os
import secrets
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from api.auth import authenticated_principal, require_action
from api.mapping_dto import MappingIn, StepIn, to_mapping, to_step
from sematik.access import Principal
from sematik.compiler import (
    CompilationError,
    compile_mapping,
    compile_mapping_to_sql,
    sql_plan_digest,
)
from sematik.control import (
    ControlEvent,
    EventKind,
    MappingApproved,
    approval_event_problems,
)
from sematik.golden import run_golden_records

router = APIRouter(prefix="/api/v1/control", tags=["control"])

_HEX64 = r"^[a-f0-9]{64}$"
_NO_STORE = {"Cache-Control": "no-store"}


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class EvidenceIn(StrictModel):
    mapping_digest: str = Field(pattern=_HEX64)
    artifact: str = Field(min_length=1, max_length=512)
    stance: Literal["SUPPORTS", "CONTRADICTS"]
    source_ref: str = Field(min_length=1, max_length=512)
    locator: str = Field(min_length=1, max_length=512)
    content_digest: str = Field(pattern=_HEX64)
    rationale: str = Field(default="", max_length=2000)

    @model_validator(mode="after")
    def nonblank(self):
        for name in ("artifact", "source_ref", "locator"):
            if not getattr(self, name).strip():
                raise ValueError(f"{name} must not be blank")
        return self


class QuestionIn(StrictModel):
    mapping_digest: str = Field(pattern=_HEX64)
    artifact: str = Field(min_length=1, max_length=512)
    prompt: str = Field(min_length=1, max_length=4000)

    @model_validator(mode="after")
    def nonblank(self):
        if not self.artifact.strip() or not self.prompt.strip():
            raise ValueError("artifact and prompt must not be blank")
        return self


class ResolutionIn(StrictModel):
    resolution: str = Field(min_length=1, max_length=4000)
    rationale: str = Field(default="", max_length=2000)
    cited_evidence_ids: list[str] = Field(default_factory=list, max_length=100)

    @field_validator("cited_evidence_ids")
    @classmethod
    def valid_citations(cls, value: list[str]) -> list[str]:
        if len(set(value)) != len(value):
            raise ValueError("cited_evidence_ids must be unique")
        for item in value:
            if not isinstance(item, str) or len(item) != 64 or any(
                ch not in "0123456789abcdef" for ch in item
            ):
                raise ValueError("cited evidence ids must be SHA-256 hex digests")
        return value

    @model_validator(mode="after")
    def nonblank(self):
        if not self.resolution.strip():
            raise ValueError("resolution must not be blank")
        return self


class PlanSpec(StrictModel):
    kind: Literal["python", "sql"]
    mapping: MappingIn
    steps: list[StepIn] = Field(min_length=1, max_length=1000)
    source_table: str | None = Field(default=None, max_length=512)
    dialect: Literal["postgres", "sqlite", "duckdb"] | None = None

    @model_validator(mode="after")
    def valid_plan_target(self):
        if not self.mapping.source_artifact.strip():
            raise ValueError("source_artifact is required for a governed plan")
        if self.kind == "sql":
            if self.source_table is None or not self.source_table.strip():
                raise ValueError("SQL plan requires source_table")
            if self.dialect is None:
                raise ValueError("SQL plan requires dialect")
        elif self.source_table is not None or self.dialect is not None:
            raise ValueError("Python plan must not include SQL target fields")
        return self


class GoldenCase(StrictModel):
    name: str = Field(min_length=1, max_length=200)
    input: dict[str, Any]
    expected: dict[str, Any]


class GoldenRunIn(StrictModel):
    plan: PlanSpec
    golden: list[GoldenCase] = Field(min_length=1, max_length=1000)


def _valid_hex_ids(value: list[str]) -> list[str]:
    if len(set(value)) != len(value):
        raise ValueError("ids must be unique")
    for item in value:
        if not isinstance(item, str) or len(item) != 64 or any(
            ch not in "0123456789abcdef" for ch in item
        ):
            raise ValueError("ids must be SHA-256 hex digests")
    return value


class ApprovalIn(StrictModel):
    plan: PlanSpec
    golden_run_id: str = Field(pattern=_HEX64)
    evidence_ids: list[str] = Field(default_factory=list, max_length=200)
    resolved_question_ids: list[str] = Field(default_factory=list, max_length=200)
    policy_id: str = Field(min_length=1, max_length=128)

    @field_validator("evidence_ids", "resolved_question_ids")
    @classmethod
    def valid_ids(cls, value: list[str]) -> list[str]:
        return _valid_hex_ids(value)

    @model_validator(mode="after")
    def nonblank(self):
        if not self.policy_id.strip():
            raise ValueError("policy_id must not be blank")
        return self


class RevocationIn(StrictModel):
    reason: str = Field(min_length=1, max_length=2000)

    @model_validator(mode="after")
    def nonblank(self):
        if not self.reason.strip():
            raise ValueError("reason must not be blank")
        return self


def get_control_store():
    """Return configured durable Control store, or None when unconfigured.

    Only PostgreSQL is accepted for governed Control operations. Returning None
    keeps route-level fail-closed status ordering explicit.
    """
    # A whitespace-only DSN is unconfigured, not a broken store: fail closed
    # as 503 "not configured" at the route, never an unhandled 500 (post-
    # merge N4). Stripping is safe: surrounding whitespace is not part of a
    # DSN's meaning.
    dsn = (os.getenv("SEMATIK_PROJECT_DATABASE_URL") or "").strip()
    if not dsn:
        return None
    from sematik.control import PostgresControlStore

    return PostgresControlStore(postgres_dsn=dsn)


def bind_control_store(store: Any, principal: Principal) -> Any:
    """Bind a configured store to the authenticated tenant/issuer/actor."""
    if store is None:
        raise HTTPException(
            503, "governed control-store resolution is not configured"
        )
    try:
        scoped = store.scoped(
            tenant_id=principal.tenant_id,
            issuer=principal.issuer,
            actor_id=principal.actor_id,
        )
    except Exception:  # noqa: BLE001 - configuration/storage failure fails closed
        raise HTTPException(503, "control store unavailable") from None
    if scoped is None:
        raise HTTPException(503, "control store unavailable")
    return scoped


def get_bound_control_store(
    principal: Annotated[Principal, Depends(authenticated_principal)],
    store: Annotated[Any, Depends(get_control_store)],
) -> Any:
    return bind_control_store(store, principal)


def _read(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except HTTPException:
        raise
    except Exception:  # noqa: BLE001 - storage detail must not escape
        raise HTTPException(503, "control store unavailable") from None


def _append(store: Any, event: ControlEvent) -> str:
    try:
        return store.append(event)
    except ValueError:
        raise HTTPException(409, "control event conflict") from None
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001 - storage detail must not escape
        if getattr(exc, "sqlstate", None) == "23505":
            raise HTTPException(409, "control event conflict") from None
        raise HTTPException(503, "control store unavailable") from None


def _plan_identity(spec: PlanSpec):
    """Derive mapping, executable Python plan, and digest server-side."""
    try:
        mapping = to_mapping(spec.mapping)
        steps = [to_step(step) for step in spec.steps]
        plan = compile_mapping(mapping, steps, demo=True)
        if spec.kind == "sql":
            compile_mapping_to_sql(
                mapping,
                steps,
                source_table=spec.source_table,
                dialect=spec.dialect,
                demo=True,
            )
            digest = sql_plan_digest(
                mapping,
                steps,
                source_table=spec.source_table,
                dialect=spec.dialect,
            )
        else:
            digest = plan.digest()
    except HTTPException:
        raise
    except CompilationError as exc:
        raise HTTPException(400, str(exc)) from exc
    except (TypeError, ValueError) as exc:
        raise HTTPException(400, "invalid mapping or steps") from exc
    return mapping, plan, digest


def _golden_set_digest(golden: list[GoldenCase]) -> str:
    cases = sorted(
        json.dumps(case.model_dump(), sort_keys=True, separators=(",", ":"), default=str)
        for case in golden
    )
    payload = json.dumps(
        {"version": "golden-set-v1", "cases": cases},
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _event_response(body: dict[str, Any], status_code: int = 201) -> JSONResponse:
    return JSONResponse(
        jsonable_encoder(body), status_code=status_code, headers=_NO_STORE
    )


def _serialize_event(event: ControlEvent) -> dict[str, Any]:
    return {
        "event_id": event.id(),
        "kind": event.kind.value,
        "subject": event.subject,
        "actor": event.actor,
        "prev": event.prev,
        "recorded_at": event.recorded_at,
        "seq": event.seq,
        "payload": event.payload,
    }


@router.post("/evidence", status_code=201)
def attach_evidence(
    payload: EvidenceIn,
    principal: Annotated[Principal, Depends(require_action("control:evidence"))],
    store: Annotated[Any, Depends(get_bound_control_store)],
):
    event = ControlEvent(
        kind=EventKind.EVIDENCE_ATTACHED,
        subject=f"mapping:{payload.mapping_digest}",
        actor=principal.actor_id,
        payload={
            "mapping_digest": payload.mapping_digest,
            "artifact": payload.artifact.strip(),
            "stance": payload.stance,
            "source_ref": payload.source_ref.strip(),
            "locator": payload.locator.strip(),
            "content_digest": payload.content_digest,
            "rationale": payload.rationale.strip(),
        },
    )
    event_id = _append(store, event)
    return _event_response({
        "event_id": event_id,
        "mapping_digest": payload.mapping_digest,
        "artifact": payload.artifact.strip(),
        "stance": payload.stance,
        "actor": principal.actor_id,
        "recorded_at": event.recorded_at,
    })


@router.post("/questions", status_code=201)
def raise_question(
    payload: QuestionIn,
    principal: Annotated[Principal, Depends(require_action("control:evidence"))],
    store: Annotated[Any, Depends(get_bound_control_store)],
):
    question_id = "q_" + secrets.token_hex(12)
    event = ControlEvent(
        kind=EventKind.QUESTION_RAISED,
        subject=f"artifact:{payload.artifact.strip()}",
        actor=principal.actor_id,
        payload={
            "question_id": question_id,
            "mapping_digest": payload.mapping_digest,
            "artifact": payload.artifact.strip(),
            "prompt": payload.prompt.strip(),
        },
    )
    event_id = _append(store, event)
    return _event_response({
        "event_id": event_id,
        "question_id": question_id,
        "mapping_digest": payload.mapping_digest,
        "artifact": payload.artifact.strip(),
        "actor": principal.actor_id,
        "recorded_at": event.recorded_at,
    })


@router.post("/questions/{question_event_id}/resolve", status_code=201)
def resolve_question(
    question_event_id: str,
    payload: ResolutionIn,
    principal: Annotated[Principal, Depends(require_action("control:question:resolve"))],
    store: Annotated[Any, Depends(get_bound_control_store)],
):
    raised = _read(store.get, question_event_id)
    if raised is None:
        raise HTTPException(404, "question not found")
    if raised.kind != EventKind.QUESTION_RAISED:
        raise HTTPException(409, "event is not a raised question")
    question_id = str(raised.payload.get("question_id") or question_event_id)
    mapping_digest = raised.payload.get("mapping_digest")
    artifact = raised.payload.get("artifact")
    if not all(isinstance(v, str) and v for v in (mapping_digest, artifact)):
        raise HTTPException(409, "raised question is missing governance binding")

    for evidence_id in payload.cited_evidence_ids:
        evidence = _read(store.get, evidence_id)
        if (
            evidence is None
            or evidence.kind != EventKind.EVIDENCE_ATTACHED
            or evidence.payload.get("mapping_digest") != mapping_digest
            or evidence.payload.get("artifact") != artifact
        ):
            raise HTTPException(400, "cited evidence is missing or unrelated")

    event = ControlEvent(
        kind=EventKind.QUESTION_RESOLVED,
        subject=f"artifact:{artifact}",
        actor=principal.actor_id,
        payload={
            "question_id": question_id,
            "raised_event_id": question_event_id,
            "mapping_digest": mapping_digest,
            "artifact": artifact,
            "resolution": payload.resolution.strip(),
            "rationale": payload.rationale.strip(),
            "cited_evidence_ids": list(payload.cited_evidence_ids),
        },
    )
    event_id = _append(store, event)
    return _event_response({
        "event_id": event_id,
        "question_id": question_id,
        "raised_event_id": question_event_id,
        "mapping_digest": mapping_digest,
        "artifact": artifact,
        "resolution": payload.resolution.strip(),
        "cited_evidence_ids": list(payload.cited_evidence_ids),
        "actor": principal.actor_id,
        "recorded_at": event.recorded_at,
    })


@router.post("/golden-runs", status_code=201)
def record_golden_run(
    payload: GoldenRunIn,
    principal: Annotated[Principal, Depends(require_action("control:golden"))],
    store: Annotated[Any, Depends(get_bound_control_store)],
):
    mapping, plan, plan_digest = _plan_identity(payload.plan)
    golden_set_digest = _golden_set_digest(payload.golden)
    result = run_golden_records(
        plan, [case.model_dump() for case in payload.golden]
    )
    checked = len(payload.golden)
    failures = result["failures"]
    passed = bool(result["ok"]) and checked > 0
    outcome = "PASS" if passed else "FAIL"
    event_payload: dict[str, Any] = {
        "plan_kind": payload.plan.kind,
        "mapping_digest": mapping.digest(),
        "plan_digest": plan_digest,
        "golden_set_digest": golden_set_digest,
        "checked": checked,
        "failed": len(failures),
        "result": outcome,
    }
    if payload.plan.kind == "sql":
        event_payload["source_table"] = payload.plan.source_table
        event_payload["dialect"] = payload.plan.dialect
    event = ControlEvent(
        kind=EventKind.GOLDEN_RUN_RECORDED,
        subject=f"plan:{plan_digest}",
        actor=principal.actor_id,
        payload=event_payload,
    )
    event_id = _append(store, event)
    return _event_response({
        "event_id": event_id,
        "mapping_digest": mapping.digest(),
        "plan_digest": plan_digest,
        "plan_kind": payload.plan.kind,
        "source_table": event_payload.get("source_table"),
        "dialect": event_payload.get("dialect"),
        "golden_set_digest": golden_set_digest,
        "checked": checked,
        "failed": len(failures),
        "result": outcome,
        "failures": failures,
        "actor": principal.actor_id,
        "recorded_at": event.recorded_at,
    })


@router.post("/approvals", status_code=201)
def create_approval(
    payload: ApprovalIn,
    principal: Annotated[Principal, Depends(require_action("control:approve"))],
    store: Annotated[Any, Depends(get_bound_control_store)],
):
    mapping, _plan, plan_digest = _plan_identity(payload.plan)
    mapping_digest = mapping.digest()
    candidate = MappingApproved.create(
        mapping_digest=mapping_digest,
        plan_digest=plan_digest,
        golden_run_id=payload.golden_run_id,
        evidence_ids=tuple(payload.evidence_ids),
        resolved_question_ids=tuple(payload.resolved_question_ids),
        approver=principal.actor_id,
        policy_id=payload.policy_id.strip(),
        actor=principal.actor_id,
    )
    try:
        problems = approval_event_problems(
            store,
            candidate,
            mapping_digest,
            plan_digest,
            artifact=mapping.source_artifact,
        )
    except HTTPException:
        raise
    except Exception:  # noqa: BLE001 - storage failure fails closed
        raise HTTPException(503, "control store unavailable") from None
    if problems:
        raise HTTPException(
            409, "approval requirements not met: " + "; ".join(problems)
        )
    approval_id = _append(store, candidate)
    return _event_response({
        "approval_id": approval_id,
        "mapping_digest": mapping_digest,
        "plan_digest": plan_digest,
        "plan_kind": payload.plan.kind,
        "golden_run_id": payload.golden_run_id,
        "evidence_ids": list(payload.evidence_ids),
        "resolved_question_ids": list(payload.resolved_question_ids),
        "approver": principal.actor_id,
        "policy_id": payload.policy_id.strip(),
        "actor": principal.actor_id,
        "recorded_at": candidate.recorded_at,
    })


def _revocation_for(store: Any, approval_id: str):
    """Return (event_id, event) for the first revocation, if any."""
    for subject_id in (f"approval:{approval_id}", approval_id):
        for event_id in _read(store.resolve_subject, subject_id):
            event = _read(store.get, event_id)
            if event is not None and event.kind == EventKind.APPROVAL_REVOKED:
                return event_id, event
    return None, None


@router.get("/approvals/{approval_id}")
def get_approval(
    approval_id: str,
    principal: Annotated[Principal, Depends(require_action("control:read"))],
    store: Annotated[Any, Depends(get_bound_control_store)],
):
    approval = _read(store.get, approval_id)
    if (
        approval is None
        or approval.kind != EventKind.MAPPING_APPROVED
        or not isinstance(approval, MappingApproved)
    ):
        raise HTTPException(404, "approval not found")
    revocation_event_id, revocation = _revocation_for(store, approval_id)
    revocation_reason = None if revocation is None else revocation.payload.get("reason")
    return _event_response(
        {
            "approval_id": approval_id,
            "mapping_digest": approval.mapping_digest,
            "plan_digest": approval.plan_digest,
            "golden_run_id": approval.golden_run_id,
            "evidence_ids": list(approval.evidence_ids),
            "resolved_question_ids": list(approval.resolved_question_ids),
            "approver": approval.approver,
            "policy_id": approval.policy_id,
            "revoked": revocation_event_id is not None,
            "revocation_event_id": revocation_event_id,
            "revocation_reason": revocation_reason,
            "recorded_at": approval.recorded_at,
        },
        status_code=200,
    )


@router.post("/approvals/{approval_id}/revoke", status_code=200)
def revoke_approval(
    approval_id: str,
    payload: RevocationIn,
    principal: Annotated[Principal, Depends(require_action("control:revoke"))],
    store: Annotated[Any, Depends(get_bound_control_store)],
):
    approval = _read(store.get, approval_id)
    if (
        approval is None
        or approval.kind != EventKind.MAPPING_APPROVED
        or not isinstance(approval, MappingApproved)
    ):
        raise HTTPException(404, "approval not found")
    if _revocation_for(store, approval_id)[0] is not None:
        raise HTTPException(409, "approval already revoked")
    event = ControlEvent(
        kind=EventKind.APPROVAL_REVOKED,
        subject=f"approval:{approval_id}",
        actor=principal.actor_id,
        payload={"approval_id": approval_id, "reason": payload.reason.strip()},
    )
    event_id = _append(store, event)
    return _event_response({
        "approval_id": approval_id,
        "revoked": True,
        "revocation_event_id": event_id,
        "actor": principal.actor_id,
        "recorded_at": event.recorded_at,
    }, status_code=200)


@router.get("/events/{event_id}")
def get_event(
    event_id: str,
    principal: Annotated[Principal, Depends(require_action("control:read"))],
    store: Annotated[Any, Depends(get_bound_control_store)],
):
    event = _read(store.get, event_id)
    if event is None:
        raise HTTPException(404, "event not found")
    return _event_response(_serialize_event(event), status_code=200)
