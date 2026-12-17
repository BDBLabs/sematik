# AI-Model: Big Pickle (big-pickle)
# AI-Provider: opencode
# AI-Tool: OpenCode subagent
# AI-Role: Author (exact version unavailable)
"""Authenticated, tenant-scoped private document/evidence endpoints."""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from fastapi.responses import JSONResponse, Response

from api.auth import require_action
from sematik.access import Principal
from sematik.document_store import (
    DocumentNotFound,
    DocumentStore,
    DuplicateDocument,
    RevisionConflict,
    StorageUnavailable,
    configured_object_store,
)

router = APIRouter(prefix="/api/v1/documents", tags=["documents"])
DEFAULT_MAX_UPLOAD_BYTES = 10 * 1024 * 1024
_FILENAME_SAFE = re.compile(r"[^A-Za-z0-9._ -]+")


def _max_upload_bytes() -> int:
    raw = os.getenv("SEMATIK_MAX_UPLOAD_BYTES")
    if raw is None or raw == "":
        return DEFAULT_MAX_UPLOAD_BYTES
    try:
        value = int(raw)
    except ValueError:
        return DEFAULT_MAX_UPLOAD_BYTES
    if value < 1:
        return DEFAULT_MAX_UPLOAD_BYTES
    # hard cap to avoid absurd config; still respects env for smaller values
    return min(value, 100 * 1024 * 1024)


def get_document_store() -> DocumentStore:
    # Document-specific configuration overrides the shared project database;
    # a single production database is the normal deployment.
    path = os.getenv("SEMATIK_DOCUMENT_SQLITE_PATH")
    dsn = os.getenv("SEMATIK_DOCUMENT_DATABASE_URL")
    if not path and not dsn:
        path = os.getenv("SEMATIK_PROJECT_SQLITE_PATH")
        dsn = os.getenv("SEMATIK_PROJECT_DATABASE_URL")
    if bool(path) == bool(dsn) or (path and os.getenv("VERCEL")):
        raise HTTPException(503, "document storage unavailable", headers={"Cache-Control": "no-store"})
    try:
        store = DocumentStore(
            sqlite_path=Path(path) if path else None,
            postgres_dsn=dsn,
            object_store=configured_object_store(),
        )
    except Exception:  # noqa: BLE001 - construction errors must not leak configuration
        raise HTTPException(503, "document storage unavailable", headers={"Cache-Control": "no-store"}) from None
    return store


def _no_store(content: dict | list, status_code: int = 200) -> JSONResponse:
    return JSONResponse(content, status_code=status_code, headers={"Cache-Control": "no-store"})


def _no_store_response(response: Response) -> Response:
    response.headers["Cache-Control"] = "no-store"
    return response


def _map_error(exc: Exception) -> HTTPException:
    headers = {"Cache-Control": "no-store"}
    if isinstance(exc, DocumentNotFound):
        return HTTPException(404, "document not found", headers=headers)
    if isinstance(exc, RevisionConflict):
        return HTTPException(409, "document revision conflict", headers=headers)
    if isinstance(exc, DuplicateDocument):
        return HTTPException(409, "duplicate document", headers=headers)
    if isinstance(exc, StorageUnavailable):
        return HTTPException(503, "document storage unavailable", headers=headers)
    if isinstance(exc, ValueError):
        msg = str(exc)
        if msg == "empty file":
            return HTTPException(422, "invalid document", headers=headers)
        if msg in {"unsupported type", "invalid pdf", "invalid text", "invalid name", "invalid pdf content"}:
            return HTTPException(422, "invalid document", headers=headers)
        if msg == "query required":
            return HTTPException(422, "invalid query", headers=headers)
        return HTTPException(422, "invalid document", headers=headers)
    return HTTPException(503, "document storage unavailable", headers=headers)


async def _read_upload(file: UploadFile, max_bytes: int) -> bytes:
    # Stream with a strict size cap.
    total = 0
    chunks: list[bytes] = []
    try:
        while True:
            chunk = await file.read(1024 * 64)
            if not chunk:
                break
            total += len(chunk)
            if total > max_bytes:
                raise HTTPException(413, "document too large", headers={"Cache-Control": "no-store"})
            chunks.append(chunk)
    finally:
        await file.close()
    data = b"".join(chunks)
    if not data:
        raise HTTPException(422, "invalid document", headers={"Cache-Control": "no-store"})
    return data


def _safe_filename(name: str) -> str:
    # Content-Disposition filename is a fallback; never trust user path segments.
    base = name.rsplit("/", 1)[-1].rsplit("\\", 1)[-1].strip() or "document"
    base = _FILENAME_SAFE.sub("_", base)[:120]
    return base or "document"


DocManage = Annotated[Principal, Depends(require_action("document:manage"))]
DocRead = Annotated[Principal, Depends(require_action("document:read"))]
Store = Annotated[DocumentStore, Depends(get_document_store)]


@router.post("")
async def upload_document(
    principal: DocManage,
    store: Store,
    file: UploadFile = File(...),  # noqa: B008 - FastAPI resolves UploadFile at request time
):
    max_bytes = _max_upload_bytes()
    data = await _read_upload(file, max_bytes)
    name = (file.filename or "").strip()
    try:
        record = store.create_document(principal, name=name, data=data)
    except DuplicateDocument as exc:
        return _no_store(
            {"detail": "duplicate document", "existing_document_id": exc.document_id},
            status_code=409,
        )
    except Exception as exc:  # noqa: BLE001 - all backend failures map to generic errors
        raise _map_error(exc) from None
    return _no_store(record, status_code=201)


@router.get("")
def list_documents(
    principal: DocRead,
    store: Store,
    limit: int = Query(100, ge=0, le=200),
    offset: int = Query(0, ge=0, le=100000),
):
    try:
        items = store.list_documents(principal, limit=limit, offset=offset)
    except Exception as exc:  # noqa: BLE001 - all backend failures map to generic errors
        raise _map_error(exc) from None
    return _no_store({"documents": items})


@router.get("/search")
def search_documents(
    principal: DocRead,
    store: Store,
    q: str = Query(..., min_length=1, max_length=500),
    limit: int = Query(20, ge=0, le=100),
    offset: int = Query(0, ge=0, le=100000),
):
    try:
        result = store.search_passages(principal, q=q, limit=limit, offset=offset)
    except Exception as exc:  # noqa: BLE001 - all backend failures map to generic errors
        raise _map_error(exc) from None
    return _no_store(result)


@router.get("/{document_id}")
def get_document(document_id: str, principal: DocRead, store: Store):
    try:
        doc = store.get_document(principal, document_id)
    except Exception as exc:  # noqa: BLE001 - all backend failures map to generic errors
        raise _map_error(exc) from None
    return _no_store(doc)


@router.get("/{document_id}/passages")
def get_document_passages(
    document_id: str,
    principal: DocRead,
    store: Store,
    q: str | None = Query(None, max_length=500),
    limit: int = Query(100, ge=0, le=200),
    offset: int = Query(0, ge=0, le=100000),
):
    try:
        result = store.get_passages(principal, document_id, q=q, limit=limit, offset=offset)
    except Exception as exc:  # noqa: BLE001 - all backend failures map to generic errors
        raise _map_error(exc) from None
    return _no_store(result)


@router.get("/{document_id}/download")
def download_document(document_id: str, principal: DocRead, store: Store):
    try:
        meta, data = store.read_original(principal, document_id)
    except Exception as exc:  # noqa: BLE001 - all backend failures map to generic errors
        raise _map_error(exc) from None
    filename = _safe_filename(str(meta.get("name", "document")))
    media_type = str(meta.get("media_type", "application/octet-stream"))
    headers = {
        "Cache-Control": "no-store",
        "Content-Disposition": f'attachment; filename="{filename}"',
        "X-Content-Type-Options": "nosniff",
    }
    return _no_store_response(Response(content=data, media_type=media_type, headers=headers))


@router.post("/{document_id}/retry")
def retry_document_extraction(
    document_id: str,
    principal: DocManage,
    store: Store,
    revision: int = Query(..., ge=1, le=2147483647),
):
    try:
        result = store.retry_extraction(principal, document_id, revision=revision)
    except DocumentNotFound:
        # Hide existence from wrong-owner callers while keeping manage permission.
        raise HTTPException(404, "document not found", headers={"Cache-Control": "no-store"}) from None
    except Exception as exc:  # noqa: BLE001 - all backend failures map to generic errors
        raise _map_error(exc) from None
    return _no_store(result)


@router.delete("/{document_id}")
def delete_document(
    document_id: str,
    principal: DocManage,
    store: Store,
    revision: int = Query(..., ge=1, le=2147483647),
):
    try:
        store.delete_document(principal, document_id, revision=revision)
    except Exception as exc:  # noqa: BLE001 - all backend failures map to generic errors
        raise _map_error(exc) from None
    return _no_store({"deleted": True, "document_id": document_id})
