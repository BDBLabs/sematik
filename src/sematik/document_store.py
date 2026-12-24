# AI-Model: Big Pickle (big-pickle)
# AI-Provider: opencode
# AI-Tool: OpenCode subagent
# AI-Role: Author (exact version unavailable)
"""Private document/evidence storage and metadata lifecycle.

Original bytes live in private object storage; only tenant-scoped metadata and
extracted passages live in the database. No public URLs or web-served paths.
"""

from __future__ import annotations

import hashlib
import io
import os
import re
import sqlite3
import tempfile
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol

from .access import Principal
from .db import postgres_sslrootcert

DOCUMENTS_TABLE = "sematik_documents_v1"
PASSAGES_TABLE = "sematik_passages_v1"
SCOPE = "issuer = ? AND tenant_id = ? AND actor_id = ?"
_SAFE_ID = re.compile(r"[A-Za-z0-9._-]+\Z")
MAX_NAME_LENGTH = 255
MAX_EXTRACTED_CHARS = 2_000_000
MAX_PDF_PAGES = 500
MAX_TEXT_PASSAGES = 20_000


class DocumentStoreError(RuntimeError):
    """Generic storage error; messages must not leak internals."""


class StorageUnavailable(DocumentStoreError):
    pass


class DocumentNotFound(DocumentStoreError):
    pass


class RevisionConflict(DocumentStoreError):
    pass


class DuplicateDocument(DocumentStoreError):
    def __init__(self, document_id: str):
        super().__init__("duplicate")
        self.document_id = document_id


class ObjectStore(Protocol):
    def put(self, key: str, data: bytes) -> None: ...
    def get(self, key: str) -> bytes: ...
    def delete(self, key: str) -> None: ...


def _default_object_dir() -> Path:
    return Path(tempfile.gettempdir()) / "sematik-private-objects"


def _validate_key_part(value: str, label: str) -> str:
    if not value or not _SAFE_ID.fullmatch(value) or ".." in value:
        raise DocumentStoreError("invalid storage key")
    return value


def _validate_storage_key(key: str) -> str:
    parts = key.split("/")
    if len(parts) != 5:
        raise DocumentStoreError("invalid storage key")
    tenant, actor, prefix, doc, name = parts
    _validate_key_part(tenant, "tenant")
    _validate_key_part(actor, "actor")
    _validate_key_part(doc, "document")
    if prefix != "documents" or name != "original":
        raise DocumentStoreError("invalid storage key")
    return key


def build_storage_key(principal: Principal, document_id: str) -> str:
    tenant = _validate_key_part(principal.tenant_id, "tenant")
    actor = _validate_key_part(principal.actor_id, "actor")
    doc = _validate_key_part(document_id, "document")
    return f"{tenant}/{actor}/documents/{doc}/original"


def _ensure_private_dir(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    os.chmod(path, 0o700)


def _ensure_private_file(path: Path) -> None:
    os.chmod(path, 0o600)


def _is_under(path: Path, parent: Path) -> bool:
    try:
        path.resolve().relative_to(parent.resolve())
        return True
    except Exception:  # noqa: BLE001 - unresolved or hostile paths fail closed
        return False


@dataclass(frozen=True)
class StoredObject:
    storage_key: str
    storage_backend: str
    size: int
    sha256: str


class LocalObjectStore:
    backend_name = "local"

    def __init__(self, root: Path | None = None):
        root = (root or _default_object_dir()).resolve()
        repo_ui_dist = Path(__file__).resolve().parents[2] / "ui" / "dist"
        if _is_under(root, repo_ui_dist):
            raise DocumentStoreError("invalid object store location")
        self.root = root
        _ensure_private_dir(self.root)

    def _path_for(self, key: str) -> Path:
        key = _validate_storage_key(key)
        path = (self.root / Path(*key.split("/"))).resolve()
        if not _is_under(path, self.root):
            raise DocumentStoreError("invalid storage key")
        return path

    def put(self, key: str, data: bytes) -> None:
        path = self._path_for(key)
        _ensure_private_dir(path.parent)
        fd, tmp_name = tempfile.mkstemp(prefix=".tmp-", dir=str(path.parent))
        tmp = Path(tmp_name)
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            _ensure_private_file(tmp)
            os.replace(tmp, path)
            _ensure_private_file(path)
        except Exception:
            try:
                if tmp.exists():
                    tmp.unlink()
            except Exception:  # noqa: BLE001, S110 - best-effort cleanup preserves the original failure
                pass
            raise

    def get(self, key: str) -> bytes:
        path = self._path_for(key)
        try:
            return path.read_bytes()
        except FileNotFoundError as exc:
            raise DocumentNotFound("object not found") from exc

    def delete(self, key: str) -> None:
        path = self._path_for(key)
        try:
            path.unlink()
        except FileNotFoundError:
            return


class S3ObjectStore:
    backend_name = "s3"

    def __init__(self, *, bucket: str, prefix: str = "", client: Any | None = None):
        if not bucket:
            raise DocumentStoreError("invalid object store configuration")
        self.bucket = bucket
        self.prefix = prefix.strip("/").strip()
        if client is None:
            import boto3  # optional dependency, imported only when selected

            client = boto3.client("s3")
        self.client = client

    def _object_key(self, key: str) -> str:
        key = _validate_storage_key(key)
        if self.prefix:
            return f"{self.prefix}/{key}"
        return key

    def put(self, key: str, data: bytes) -> None:
        self.client.put_object(
            Bucket=self.bucket,
            Key=self._object_key(key),
            Body=data,
            ServerSideEncryption="AES256",
            BucketKeyEnabled=True,
        )

    def get(self, key: str) -> bytes:
        try:
            response = self.client.get_object(Bucket=self.bucket, Key=self._object_key(key))
        except Exception as exc:
            # Avoid leaking bucket/key details.
            code = getattr(getattr(exc, "response", None), "get", lambda *_: {})("Error", {}).get("Code")
            if code in {"NoSuchKey", "404", "NotFound"}:
                raise DocumentNotFound("object not found") from exc
            raise StorageUnavailable("storage unavailable") from exc
        body = response.get("Body")
        if body is None:
            raise StorageUnavailable("storage unavailable")
        return body.read()

    def delete(self, key: str) -> None:
        try:
            self.client.delete_object(Bucket=self.bucket, Key=self._object_key(key))
        except Exception as exc:
            code = getattr(getattr(exc, "response", None), "get", lambda *_: {})("Error", {}).get("Code")
            if code in {"NoSuchKey", "404", "NotFound"}:
                return
            raise StorageUnavailable("storage unavailable") from exc


def configured_object_store(*, backend: str | None = None) -> ObjectStore:
    selected = (backend or os.getenv("SEMATIK_OBJECT_STORE", "local")).strip().lower() or "local"
    if selected == "local":
        root = os.getenv("SEMATIK_OBJECT_DIR")
        return LocalObjectStore(Path(root) if root else None)
    if selected == "s3":
        bucket = os.getenv("SEMATIK_S3_BUCKET", "")
        prefix = os.getenv("SEMATIK_S3_PREFIX", "")
        return S3ObjectStore(bucket=bucket, prefix=prefix)
    raise DocumentStoreError("invalid object store configuration")


@dataclass(frozen=True)
class PassageRecord:
    locator: str
    text: str
    ordinal: int


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _normalize_name(name: str) -> str:
    name = (name or "").strip()
    if not name or len(name) > MAX_NAME_LENGTH or "/" in name or "\\" in name or "\x00" in name:
        raise ValueError("invalid name")
    return name


def detect_media_type(name: str, data: bytes) -> str:
    lower = name.lower()
    if lower.endswith(".pdf"):
        if not data.startswith(b"%PDF-"):
            raise ValueError("invalid pdf")
        return "application/pdf"
    if lower.endswith((".txt", ".md")):
        _decode_text(data)
        return "text/plain" if lower.endswith(".txt") else "text/markdown"
    raise ValueError("unsupported type")


def _decode_text(data: bytes) -> str:
    if b"\x00" in data:
        raise ValueError("invalid text")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError("invalid text") from exc


def _like_contains(value: str) -> str:
    escaped = value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def extract_passages(name: str, media_type: str, data: bytes) -> list[PassageRecord]:
    def add(passages: list[PassageRecord], locator: str, text: str, total: int) -> int:
        if len(passages) >= MAX_TEXT_PASSAGES:
            raise ValueError("extraction limit exceeded")
        total += len(text)
        if total > MAX_EXTRACTED_CHARS:
            raise ValueError("extraction limit exceeded")
        passages.append(PassageRecord(locator=locator, text=text, ordinal=len(passages)))
        return total

    if media_type in {"text/plain", "text/markdown"}:
        text = _decode_text(data)
        # Preserve logical lines; normalize line endings.
        lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
        passages: list[PassageRecord] = []
        total = 0
        for i, line in enumerate(lines, start=1):
            if line.strip():
                total = add(passages, f"Line {i}", line, total)
        return passages
    if media_type == "application/pdf":
        try:
            from pypdf import PdfReader  # type: ignore
        except Exception as exc:
            raise RuntimeError("extraction_unavailable") from exc
        try:
            reader = PdfReader(io.BytesIO(data))
            if len(reader.pages) > MAX_PDF_PAGES:
                raise ValueError("extraction limit exceeded")
            passages = []
            total = 0
            for page_num, page in enumerate(reader.pages, start=1):
                if page_num > MAX_PDF_PAGES:
                    raise ValueError("extraction limit exceeded")
                text = page.extract_text() or ""
                text = text.replace("\r\n", "\n").replace("\r", "\n").strip()
                if text:
                    total = add(passages, f"PDF page {page_num}", text, total)
            return passages
        except ValueError:
            raise
        except RuntimeError:
            raise
        except Exception as exc:
            raise ValueError("invalid pdf content") from exc
    raise ValueError("unsupported type")


class DocumentStore:
    def __init__(self, *, sqlite_path: Path | None = None, postgres_dsn: str | None = None,
                 object_store: ObjectStore | None = None):
        if (sqlite_path is None) == (postgres_dsn is None):
            raise ValueError("Configure exactly one database")
        self.sqlite_path = sqlite_path
        self.postgres_dsn = postgres_dsn
        self.object_store = object_store or configured_object_store()

    @contextmanager
    def connection(self, tenant_id: str | None = None):
        if self.postgres_dsn:
            try:
                import psycopg
                from psycopg.rows import dict_row
            except Exception as exc:
                raise StorageUnavailable("storage unavailable") from exc
            try:
                conn = psycopg.connect(
                    self.postgres_dsn,
                    connect_timeout=5,
                    sslmode="verify-full",
                    sslrootcert=postgres_sslrootcert(),
                    row_factory=dict_row,
                )
            except Exception as exc:
                raise StorageUnavailable("storage unavailable") from exc
            try:
                with conn:
                    if tenant_id is not None:
                        # Tenant context is transaction-local (true) for RLS policies.
                        conn.execute(
                            "SELECT set_config('app.tenant_id', %s, true)",
                            (tenant_id,),
                        )
                    yield conn
            except StorageUnavailable:
                raise
            except DocumentStoreError:
                raise
            except Exception as exc:
                # Generic; callers map to 503/404/409 as appropriate.
                raise StorageUnavailable("storage unavailable") from exc
            finally:
                conn.close()
        else:
            if self.sqlite_path is None:
                raise StorageUnavailable("storage unavailable")
            try:
                conn = sqlite3.connect(
                    self.sqlite_path.resolve().as_uri() + "?mode=rw",
                    uri=True,
                    timeout=5,
                )
            except Exception as exc:
                raise StorageUnavailable("storage unavailable") from exc
            conn.row_factory = sqlite3.Row
            try:
                with conn:
                    conn.execute("PRAGMA foreign_keys = ON")
                    yield conn
            except DocumentStoreError:
                raise
            except Exception as exc:
                raise StorageUnavailable("storage unavailable") from exc
            finally:
                conn.close()

    def _execute(self, conn: Any, sql: str, params: tuple[Any, ...] = ()):
        query = sql.replace("?", "%s") if self.postgres_dsn else sql
        return conn.execute(query, params)

    def initialize(self) -> None:
        """Explicit operator migration; never performed on a request."""
        if self.sqlite_path is not None and not self.sqlite_path.exists():
            fd = os.open(self.sqlite_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            os.close(fd)
        with self.connection() as conn:
            self._execute(
                conn,
                f"""
                CREATE TABLE IF NOT EXISTS {DOCUMENTS_TABLE} (
                    issuer TEXT NOT NULL,
                    tenant_id TEXT NOT NULL,
                    actor_id TEXT NOT NULL,
                    document_id TEXT NOT NULL,
                    name TEXT NOT NULL,
                    media_type TEXT NOT NULL,
                    size INTEGER NOT NULL,
                    sha256 TEXT NOT NULL,
                    version INTEGER NOT NULL,
                    status TEXT NOT NULL,
                    storage_key TEXT NOT NULL,
                    storage_backend TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    revision INTEGER NOT NULL,
                    error_code TEXT,
                    PRIMARY KEY (issuer, tenant_id, actor_id, document_id)
                )
                """,
            )
            self._execute(
                conn,
                f"""
                CREATE UNIQUE INDEX IF NOT EXISTS idx_{DOCUMENTS_TABLE}_sha
                ON {DOCUMENTS_TABLE} (issuer, tenant_id, actor_id, sha256)
                """,
            )
            self._execute(
                conn,
                f"""
                CREATE TABLE IF NOT EXISTS {PASSAGES_TABLE} (
                    issuer TEXT NOT NULL,
                    tenant_id TEXT NOT NULL,
                    actor_id TEXT NOT NULL,
                    document_id TEXT NOT NULL,
                    ordinal INTEGER NOT NULL,
                    locator TEXT NOT NULL,
                    text TEXT NOT NULL,
                    PRIMARY KEY (issuer, tenant_id, actor_id, document_id, ordinal),
                    FOREIGN KEY (issuer, tenant_id, actor_id, document_id)
                        REFERENCES {DOCUMENTS_TABLE}(issuer, tenant_id, actor_id, document_id)
                        ON DELETE CASCADE
                )
                """,
            )
            self._execute(
                conn,
                f"""
                CREATE INDEX IF NOT EXISTS idx_{PASSAGES_TABLE}_doc
                ON {PASSAGES_TABLE} (issuer, tenant_id, actor_id, document_id, ordinal)
                """,
            )

    @staticmethod
    def _scope(principal: Principal) -> tuple[str, str, str]:
        return (principal.issuer, principal.tenant_id, principal.actor_id)

    def _row_to_metadata(self, row: Any) -> dict[str, Any]:
        record = dict(row)
        record.pop("storage_key", None)
        record.pop("storage_backend", None)
        # keep error_code only when present? include field consistently
        return record

    def _get_doc_row(self, conn: Any, principal: Principal, document_id: str) -> dict[str, Any] | None:
        row = self._execute(
            conn,
            f"""
            SELECT issuer, tenant_id, actor_id, document_id, name, media_type, size, sha256,
                   version, status, storage_key, storage_backend, created_at, updated_at, revision, error_code
            FROM {DOCUMENTS_TABLE}
            WHERE {SCOPE} AND document_id = ?
            """,
            (*self._scope(principal), document_id),
        ).fetchone()
        return dict(row) if row is not None else None

    def find_duplicate(self, principal: Principal, sha256: str) -> dict[str, Any] | None:
        with self.connection(principal.tenant_id) as conn:
            row = self._execute(
                conn,
                f"""
                SELECT document_id, name, status, revision, sha256
                FROM {DOCUMENTS_TABLE}
                WHERE {SCOPE} AND sha256 = ?
                """,
                (*self._scope(principal), sha256),
            ).fetchone()
        return dict(row) if row is not None else None

    def list_documents(self, principal: Principal, *, limit: int = 100, offset: int = 0) -> list[dict[str, Any]]:
        limit = max(0, min(int(limit), 200))
        offset = max(0, int(offset))
        with self.connection(principal.tenant_id) as conn:
            rows = self._execute(
                conn,
                f"""
                SELECT document_id, name, media_type, size, sha256, version, status,
                       created_at, updated_at, revision, error_code
                FROM {DOCUMENTS_TABLE}
                WHERE {SCOPE}
                ORDER BY created_at DESC, document_id DESC
                LIMIT ? OFFSET ?
                """,
                (*self._scope(principal), limit, offset),
            ).fetchall()
        return [dict(row) for row in rows]

    def get_document(self, principal: Principal, document_id: str) -> dict[str, Any]:
        with self.connection(principal.tenant_id) as conn:
            row = self._get_doc_row(conn, principal, document_id)
        if row is None:
            raise DocumentNotFound("not found")
        return self._row_to_metadata(row)

    def get_passages(
        self,
        principal: Principal,
        document_id: str,
        *,
        q: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> dict[str, Any]:
        limit = max(0, min(int(limit), 200))
        offset = max(0, int(offset))
        needle = (q or "").strip().lower()
        with self.connection(principal.tenant_id) as conn:
            doc = self._get_doc_row(conn, principal, document_id)
            if doc is None:
                raise DocumentNotFound("not found")
            params: list[Any] = [*self._scope(principal), document_id]
            where = f"WHERE {SCOPE} AND document_id = ?"
            if needle:
                where += " AND lower(text) LIKE ? ESCAPE '\\'"
                params.append(_like_contains(needle))
            count_row = self._execute(
                conn,
                f"SELECT COUNT(*) AS n FROM {PASSAGES_TABLE} {where}",
                tuple(params),
            ).fetchone()
            total = int(dict(count_row)["n"]) if count_row is not None else 0
            params_page = list(params) + [limit, offset]
            rows = self._execute(
                conn,
                f"""
                SELECT ordinal, locator, text
                FROM {PASSAGES_TABLE}
                {where}
                ORDER BY ordinal ASC
                LIMIT ? OFFSET ?
                """,
                tuple(params_page),
            ).fetchall()
        return {
            "document_id": document_id,
            "passages": [dict(row) for row in rows],
            "total": total,
            "limit": limit,
            "offset": offset,
        }

    def search_passages(
        self,
        principal: Principal,
        *,
        q: str,
        limit: int = 20,
        offset: int = 0,
    ) -> dict[str, Any]:
        query = (q or "").strip()
        if not query:
            raise ValueError("query required")
        limit = max(0, min(int(limit), 100))
        offset = max(0, int(offset))
        needle = _like_contains(query.lower())
        with self.connection(principal.tenant_id) as conn:
            count_row = self._execute(
                conn,
                f"""
                SELECT COUNT(*) AS n
                FROM {PASSAGES_TABLE} p
                JOIN {DOCUMENTS_TABLE} d
                  ON d.issuer = p.issuer AND d.tenant_id = p.tenant_id
                 AND d.actor_id = p.actor_id AND d.document_id = p.document_id
                WHERE p.issuer = ? AND p.tenant_id = ? AND p.actor_id = ?
                  AND d.status = 'ready'
                  AND lower(p.text) LIKE ? ESCAPE '\\'
                """,
                (*self._scope(principal), needle),
            ).fetchone()
            total = int(dict(count_row)["n"]) if count_row is not None else 0
            rows = self._execute(
                conn,
                f"""
                SELECT p.document_id, d.name, p.locator, p.text
                FROM {PASSAGES_TABLE} p
                JOIN {DOCUMENTS_TABLE} d
                  ON d.issuer = p.issuer AND d.tenant_id = p.tenant_id
                 AND d.actor_id = p.actor_id AND d.document_id = p.document_id
                WHERE p.issuer = ? AND p.tenant_id = ? AND p.actor_id = ?
                  AND d.status = 'ready'
                  AND lower(p.text) LIKE ? ESCAPE '\\'
                ORDER BY d.created_at DESC, p.document_id DESC, p.ordinal ASC
                LIMIT ? OFFSET ?
                """,
                (*self._scope(principal), needle, limit, offset),
            ).fetchall()
        results = []
        for row in rows:
            item = dict(row)
            text = item.pop("text")
            snippet = text.strip().replace("\n", " ")
            if len(snippet) > 240:
                snippet = snippet[:237] + "..."
            item["snippet"] = snippet
            results.append(item)
        return {"query": query, "results": results, "total": total, "limit": limit, "offset": offset}

    def read_original(self, principal: Principal, document_id: str) -> tuple[dict[str, Any], bytes]:
        with self.connection(principal.tenant_id) as conn:
            row = self._get_doc_row(conn, principal, document_id)
        if row is None:
            raise DocumentNotFound("not found")
        key = row.get("storage_key")
        if not isinstance(key, str):
            raise StorageUnavailable("storage unavailable")
        try:
            data = self.object_store.get(key)
        except DocumentNotFound:
            raise
        except Exception as exc:
            raise StorageUnavailable("storage unavailable") from exc
        return self._row_to_metadata(row), data

    def _replace_passages(self, conn: Any, principal: Principal, document_id: str, passages: list[PassageRecord]) -> None:
        self._execute(
            conn,
            f"DELETE FROM {PASSAGES_TABLE} WHERE {SCOPE} AND document_id = ?",
            (*self._scope(principal), document_id),
        )
        for passage in passages:
            self._execute(
                conn,
                f"""
                INSERT INTO {PASSAGES_TABLE}
                    (issuer, tenant_id, actor_id, document_id, ordinal, locator, text)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (*self._scope(principal), document_id, passage.ordinal, passage.locator, passage.text),
            )

    def _store_original(self, principal: Principal, document_id: str, data: bytes) -> StoredObject:
        key = build_storage_key(principal, document_id)
        sha = hashlib.sha256(data).hexdigest()
        try:
            self.object_store.put(key, data)
        except Exception as exc:
            raise StorageUnavailable("storage unavailable") from exc
        return StoredObject(storage_key=key, storage_backend=getattr(self.object_store, "backend_name", "unknown"), size=len(data), sha256=sha)

    def create_document(self, principal: Principal, *, name: str, data: bytes) -> dict[str, Any]:
        name = _normalize_name(name)
        if not data:
            raise ValueError("empty file")
        media_type = detect_media_type(name, data)
        sha256 = hashlib.sha256(data).hexdigest()
        existing = self.find_duplicate(principal, sha256)
        if existing is not None:
            raise DuplicateDocument(existing["document_id"])

        document_id = uuid.uuid4().hex
        stored = self._store_original(principal, document_id, data)
        now = _now()
        status = "uploaded"
        error_code = None
        passages: list[PassageRecord] = []

        try:
            with self.connection(principal.tenant_id) as conn:
                self._execute(
                    conn,
                    f"""
                    INSERT INTO {DOCUMENTS_TABLE}
                        (issuer, tenant_id, actor_id, document_id, name, media_type, size, sha256,
                         version, status, storage_key, storage_backend, created_at, updated_at, revision, error_code)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?, ?, 1, ?)
                    """,
                    (
                        *self._scope(principal), document_id, name, media_type, stored.size, sha256,
                        status, stored.storage_key, stored.storage_backend, now, now, error_code,
                    ),
                )
        except DuplicateDocument:
            raise
        except StorageUnavailable:
            try:
                self.object_store.delete(stored.storage_key)
            except Exception:  # noqa: BLE001, S110 - best-effort cleanup preserves the original failure
                pass
            raise
        except Exception as exc:
            msg = str(exc).lower()
            try:
                self.object_store.delete(stored.storage_key)
            except Exception:  # noqa: BLE001, S110 - best-effort cleanup preserves the original failure
                pass
            if "unique" in msg or "duplicate" in msg:
                existing = self.find_duplicate(principal, sha256)
                if existing is not None:
                    raise DuplicateDocument(existing["document_id"]) from exc
            raise StorageUnavailable("storage unavailable") from exc

        try:
            passages = extract_passages(name, media_type, data)
            status = "ready"
            error_code = None
        except RuntimeError as exc:
            # Known extraction-unavailable condition (e.g. missing pypdf).
            status = "failed"
            error_code = str(exc) or "extraction_failed"
            passages = []
        except ValueError:
            # Invalid content after type detection; fail closed and remove object + row.
            try:
                with self.connection(principal.tenant_id) as conn:
                    self._execute(
                        conn,
                        f"DELETE FROM {DOCUMENTS_TABLE} WHERE {SCOPE} AND document_id = ?",
                        (*self._scope(principal), document_id),
                    )
            except Exception:  # noqa: BLE001, S110 - best-effort cleanup preserves the original failure
                pass
            try:
                self.object_store.delete(stored.storage_key)
            except Exception:  # noqa: BLE001, S110 - best-effort cleanup preserves the original failure
                pass
            raise

        try:
            with self.connection(principal.tenant_id) as conn:
                self._execute(
                    conn,
                    f"""
                    UPDATE {DOCUMENTS_TABLE}
                    SET status = ?, error_code = ?, updated_at = ?
                    WHERE {SCOPE} AND document_id = ? AND revision = 1
                    """,
                    (status, error_code, _now(), *self._scope(principal), document_id),
                )
                if status == "ready":
                    self._replace_passages(conn, principal, document_id, passages)
                row = self._get_doc_row(conn, principal, document_id)
        except StorageUnavailable:
            # Leave uploaded row/object for retry/inspection; extraction state is durable.
            raise
        except Exception:  # noqa: BLE001 - normalize backend failures for the HTTP boundary
            raise StorageUnavailable("storage unavailable")

        if row is None:
            raise StorageUnavailable("storage unavailable")
        meta = self._row_to_metadata(row)
        meta["passage_count"] = len(passages) if meta.get("status") == "ready" else 0
        return meta

    def retry_extraction(self, principal: Principal, document_id: str, *, revision: int) -> dict[str, Any]:
        with self.connection(principal.tenant_id) as conn:
            row = self._get_doc_row(conn, principal, document_id)
            if row is None:
                raise DocumentNotFound("not found")
            if int(row["revision"]) != int(revision):
                raise RevisionConflict("revision conflict")
            key = row.get("storage_key")
            name = row.get("name")
            media_type = row.get("media_type")
            if not isinstance(key, str) or not isinstance(name, str) or not isinstance(media_type, str):
                raise StorageUnavailable("storage unavailable")
        try:
            data = self.object_store.get(key)
        except DocumentNotFound:
            raise
        except Exception as exc:
            raise StorageUnavailable("storage unavailable") from exc

        now = _now()
        try:
            passages = extract_passages(name, media_type, data)
            status = "ready"
            error_code = None
        except RuntimeError as exc:
            passages = []
            status = "failed"
            error_code = str(exc) or "extraction_failed"
        except ValueError as exc:
            raise ValueError("invalid content") from exc

        with self.connection(principal.tenant_id) as conn:
            current = self._get_doc_row(conn, principal, document_id)
            if current is None:
                raise DocumentNotFound("not found")
            if int(current["revision"]) != int(revision):
                raise RevisionConflict("revision conflict")
            self._execute(
                conn,
                f"""
                UPDATE {DOCUMENTS_TABLE}
                SET status = ?, error_code = ?, updated_at = ?, revision = revision + 1
                WHERE {SCOPE} AND document_id = ? AND revision = ?
                """,
                (status, error_code, now, *self._scope(principal), document_id, revision),
            )
            if status == "ready":
                self._replace_passages(conn, principal, document_id, passages)
            else:
                self._execute(
                    conn,
                    f"DELETE FROM {PASSAGES_TABLE} WHERE {SCOPE} AND document_id = ?",
                    (*self._scope(principal), document_id),
                )
            row2 = self._get_doc_row(conn, principal, document_id)
        if row2 is None:
            raise DocumentNotFound("not found")
        meta = self._row_to_metadata(row2)
        meta["passage_count"] = len(passages) if status == "ready" else 0
        return meta

    def delete_document(self, principal: Principal, document_id: str, *, revision: int) -> None:
        with self.connection(principal.tenant_id) as conn:
            row = self._get_doc_row(conn, principal, document_id)
            if row is None:
                raise DocumentNotFound("not found")
            if int(row["revision"]) != int(revision):
                raise RevisionConflict("revision conflict")
            key = row.get("storage_key")
            if not isinstance(key, str):
                raise StorageUnavailable("storage unavailable")
            # Commit the metadata deletion first (authoritative store), then
            # remove the private object best-effort. A transient object-store
            # failure must not roll back metadata after S3 may already have
            # removed the object, and cross-tenant/stale callers never reach
            # object deletion because the row scope/revision check aborts.
            self._execute(
                conn,
                f"DELETE FROM {PASSAGES_TABLE} WHERE {SCOPE} AND document_id = ?",
                (*self._scope(principal), document_id),
            )
            result = self._execute(
                conn,
                f"DELETE FROM {DOCUMENTS_TABLE} WHERE {SCOPE} AND document_id = ? AND revision = ?",
                (*self._scope(principal), document_id, revision),
            )
            if getattr(result, "rowcount", 0) != 1:
                raise RevisionConflict("revision conflict")
        # Transaction has committed here. Orphaned private objects (if any)
        # are not reachable through tenant-scoped APIs and can be cleaned up
        # by retention tooling; metadata remains the source of truth.
        try:
            self.object_store.delete(key)
        except DocumentNotFound:
            pass
        except Exception:  # noqa: BLE001, S110 - metadata is already deleted
            pass
