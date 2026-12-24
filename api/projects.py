"""Authenticated, owner-only snapshot endpoints. No approval or ingestion authority."""
from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from api.auth import require_action
from sematik.access import Principal
from sematik.project_store import ProjectStore

router = APIRouter(prefix="/api/v1/projects", tags=["project snapshots"])
MAX_BYTES = 3 * 1024 * 1024


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Passage(StrictModel):
    locator: str = Field(min_length=1, max_length=32)
    text: str = Field(min_length=1, max_length=2_000_000)


class Document(StrictModel):
    name: str = Field(min_length=1, max_length=1024)
    sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    size: int = Field(ge=1, le=25*1024*1024)
    passages: list[Passage] = Field(min_length=1, max_length=20000)
    emptyPages: list[int] = Field(max_length=500)

    @model_validator(mode="after")
    def valid_locations(self):
        pdf = self.name.lower().endswith(".pdf")
        if not pdf and not re.search(r"\.(txt|md|csv|json|jsonl)$", self.name, re.I):
            raise ValueError("Unsupported source type")
        limit = 500 if pdf else 20000
        prefix = "PDF page " if pdf else "Line "
        seen = set()
        for p in self.passages:
            m = re.fullmatch(re.escape(prefix) + r"([1-9][0-9]*)", p.locator)
            if not m or int(m[1]) > limit or p.locator in seen or not p.text.strip():
                raise ValueError("Invalid or duplicate locator")
            seen.add(p.locator)
        if ((not pdf and self.emptyPages) or len(set(self.emptyPages)) != len(self.emptyPages)
            or any(n < 1 or n > 500 or "PDF page "+str(n) in seen for n in self.emptyPages)):
            raise ValueError("Invalid empty pages")
        return self


class Snapshot(StrictModel):
    schemaVersion: Literal[1]
    kind: Literal["sematik-local-project"]
    name: str = Field(min_length=1, max_length=120)
    documents: list[Document] = Field(max_length=20)
    requirements: str = Field(max_length=100000)
    query: str = Field(max_length=2000)
    active: Literal["search", "compare"]

    @model_validator(mode="after")
    def limits(self):
        if (not self.name.strip()
            or len({d.sha256 for d in self.documents}) != len(self.documents)
            or sum(len(p.text) for d in self.documents for p in d.passages) > 2_000_000):
            raise ValueError("Invalid snapshot limits")
        return self


def get_project_store() -> ProjectStore:
    path = os.getenv("SEMATIK_PROJECT_SQLITE_PATH")
    dsn = os.getenv("SEMATIK_PROJECT_DATABASE_URL")
    if bool(path) == bool(dsn) or (path and os.getenv("VERCEL")):
        raise HTTPException(503, "project storage unavailable")
    return ProjectStore(sqlite_path=Path(path) if path else None, postgres_dsn=dsn)


async def read_snapshot(request: Request):
    if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/json":
        raise HTTPException(415, "JSON snapshot required")
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > MAX_BYTES:
            raise HTTPException(413, "snapshot too large")
        body.extend(chunk)
    try:
        return Snapshot.model_validate_json(body).model_dump()
    except (ValidationError, ValueError, RecursionError):
        # Do not echo validation inputs containing institutional records.
        raise HTTPException(422, "invalid project snapshot") from None


def result(content, status=200):
    return JSONResponse(content, status_code=status, headers={"Cache-Control": "no-store"})


def storage_call(fn, *args):
    try:
        return fn(*args)
    except Exception:
        # Do not expose SQL, payload, configuration or driver credentials.
        raise HTTPException(503, "project storage unavailable") from None


Actor = Annotated[Principal, Depends(require_action("project:manage"))]
Store = Annotated[ProjectStore, Depends(get_project_store)]


@router.get("")
def list_projects(principal: Actor, store: Store, offset: int = Query(0, ge=0, le=100000)):
    return result({"projects": storage_call(store.list, principal, offset)})


@router.post("")
async def create_project(request: Request, principal: Actor, store: Store):
    from starlette.concurrency import run_in_threadpool
    snapshot = await read_snapshot(request)
    return result(await run_in_threadpool(storage_call, store.create, principal, snapshot), 201)


@router.get("/{project_id}")
def get_project(project_id: str, principal: Actor, store: Store):
    record = storage_call(store.get, principal, project_id)
    if record is None:
        raise HTTPException(404, "project not found")
    return result(record)


@router.put("/{project_id}")
async def replace_project(project_id: str, request: Request, principal: Actor, store: Store,
                          revision: int = Query(..., ge=1, le=2147483646)):
    from starlette.concurrency import run_in_threadpool
    snapshot = await read_snapshot(request)
    record = await run_in_threadpool(storage_call, store.replace, principal, project_id, revision, snapshot)
    if record is None:
        raise HTTPException(409, "project missing or revision changed")
    return result(record)


@router.delete("/{project_id}")
def delete_project(project_id: str, principal: Actor, store: Store, revision: int = Query(..., ge=1, le=2147483646)):
    if not storage_call(store.delete, principal, project_id, revision):
        raise HTTPException(409, "project missing or revision changed")
    return result({"deleted": True})
