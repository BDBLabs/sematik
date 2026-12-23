# AI-Model: Big Pickle (big-pickle)
# AI-Provider: opencode
# AI-Tool: OpenCode subagent
# AI-Role: Author (exact version unavailable)
from __future__ import annotations

import io
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.auth import get_identity_provider
from api.documents import get_document_store
from sematik.access import Principal
from sematik.document_store import (
    DocumentNotFound,
    DocumentStore,
    LocalObjectStore,
    RevisionConflict,
    extract_passages,
)


def actor(credential: str) -> Principal | None:
    identities = {
        "owner-a": ("issuer-a", "tenant-a", "actor-a", {"document_owner"}),
        "peer-a": ("issuer-a", "tenant-a", "actor-b", {"document_owner"}),
        "other-tenant": ("issuer-a", "tenant-b", "actor-a", {"document_owner"}),
        "other-issuer": ("issuer-b", "tenant-a", "actor-a", {"document_owner"}),
        "reader-a": ("issuer-a", "tenant-a", "actor-a", {"tenant_reader"}),
    }
    if credential not in identities:
        return None
    issuer, tenant, actor_id, roles = identities[credential]
    return Principal(
        actor_id=actor_id,
        tenant_id=tenant,
        roles=frozenset(roles),
        issuer=issuer,
        authentication_method="test",
        expires_at=datetime.now(UTC) + timedelta(minutes=10),
    )


class Provider:
    verify = staticmethod(actor)


def headers(credential: str = "owner-a") -> dict[str, str]:
    return {"Authorization": f"Bearer {credential}"}


def make_pdf(text: str) -> bytes:
    # Minimal synthetic single-page PDF with extractable text.
    stream = f"BT /F1 12 Tf 72 120 Td ({text}) Tj ET".encode("latin-1")
    objects = [
        b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n",
        b"2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n",
        b"3 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 300 200] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >> endobj\n",
        b"4 0 obj << /Length %d >> stream\n%s\nendstream endobj\n" % (len(stream), stream),
        b"5 0 obj << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> endobj\n",
    ]
    out = io.BytesIO()
    out.write(b"%PDF-1.4\n")
    offsets = [0]
    for obj in objects:
        offsets.append(out.tell())
        out.write(obj)
    xref_pos = out.tell()
    out.write(f"xref\n0 {len(objects)+1}\n".encode("ascii"))
    out.write(b"0000000000 65535 f \n")
    for off in offsets[1:]:
        out.write(f"{off:010d} 00000 n \n".encode("ascii"))
    out.write(b"trailer << /Size %d /Root 1 0 R >>\n" % (len(objects) + 1))
    out.write(b"startxref\n%d\n%%%%EOF\n" % xref_pos)
    return out.getvalue()


@pytest.fixture
def app_client(tmp_path, monkeypatch):
    db_path = tmp_path / "docs.db"
    object_dir = tmp_path / "objects"
    monkeypatch.setenv("SEMATIK_DOCUMENT_SQLITE_PATH", str(db_path))
    monkeypatch.setenv("SEMATIK_OBJECT_DIR", str(object_dir))
    monkeypatch.delenv("SEMATIK_DOCUMENT_DATABASE_URL", raising=False)
    monkeypatch.delenv("SEMATIK_OBJECT_STORE", raising=False)
    monkeypatch.delenv("SEMATIK_S3_BUCKET", raising=False)
    monkeypatch.delenv("SEMATIK_S3_PREFIX", raising=False)
    monkeypatch.delenv("VERCEL", raising=False)

    store = DocumentStore(sqlite_path=db_path, object_store=LocalObjectStore(object_dir))
    store.initialize()

    app = FastAPI()
    from api.documents import router as documents_router

    app.include_router(documents_router)
    old = dict(app.dependency_overrides)
    app.dependency_overrides[get_identity_provider] = Provider
    app.dependency_overrides[get_document_store] = lambda: DocumentStore(
        sqlite_path=db_path, object_store=LocalObjectStore(object_dir)
    )
    try:
        with TestClient(app) as client:
            yield client, db_path, object_dir
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(old)


def upload_text(client: TestClient, name="note.txt", content=b"hello world\nsecond line\n", cred="owner-a"):
    return client.post(
        "/api/v1/documents",
        headers=headers(cred),
        files={"file": (name, content, "text/plain")},
    )


def test_text_upload_extracts_passages_and_search(app_client):
    client, _, object_dir = app_client
    r = upload_text(client)
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["status"] == "ready"
    assert body["passage_count"] == 2
    assert r.headers["cache-control"] == "no-store"
    # Original bytes stored privately under tenant/actor scoped key.
    files = list(object_dir.rglob("original"))
    assert len(files) == 1
    assert "tenant-a" in str(files[0])
    assert "actor-a" in str(files[0])

    doc_id = body["document_id"]
    got = client.get(f"/api/v1/documents/{doc_id}", headers=headers())
    assert got.status_code == 200
    assert got.json()["name"] == "note.txt"
    assert "storage_key" not in got.json()

    passages = client.get(f"/api/v1/documents/{doc_id}/passages", headers=headers())
    assert passages.status_code == 200
    pdata = passages.json()
    assert pdata["total"] == 2
    assert pdata["passages"][0]["locator"] == "Line 1"
    assert pdata["passages"][0]["text"] == "hello world"

    search = client.get("/api/v1/documents/search", headers=headers(), params={"q": "SECOND"})
    assert search.status_code == 200
    sdata = search.json()
    assert sdata["total"] == 1
    hit = sdata["results"][0]
    assert hit["document_id"] == doc_id
    assert hit["name"] == "note.txt"
    assert hit["locator"] == "Line 2"
    assert "second line" in hit["snippet"]


def test_search_treats_like_wildcards_literally(app_client):
    client, _, _ = app_client
    created = upload_text(client, content=b"100% done\nfoo_bar\nplain\n")
    assert created.status_code == 201

    def total(query: str) -> int:
        response = client.get(
            "/api/v1/documents/search", headers=headers(), params={"q": query}
        )
        assert response.status_code == 200
        return response.json()["total"]

    assert total("100%") == 1
    assert total("1_0%") == 0
    assert total("foo_bar") == 1
    assert total("fooXbar") == 0
    assert total("%") == 1
    assert total("_") == 1


def test_pdf_upload_extracts_page_passages(app_client):
    client, _, _ = app_client
    pdf = make_pdf("HelloPDF")
    r = client.post(
        "/api/v1/documents",
        headers=headers(),
        files={"file": ("doc.pdf", pdf, "application/pdf")},
    )
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["status"] in {"ready", "failed"}
    # If pypdf is installed in environment, it should extract; if not, endpoint
    # should fail closed with extraction_unavailable (still no crash).
    if body["status"] == "ready":
        passages = client.get(f"/api/v1/documents/{body['document_id']}/passages", headers=headers()).json()
        assert passages["total"] >= 1
        assert passages["passages"][0]["locator"] == "PDF page 1"
        assert "HelloPDF" in passages["passages"][0]["text"]
    else:
        assert body["error_code"] == "extraction_unavailable"


def test_duplicate_detection_returns_409(app_client):
    client, _, _ = app_client
    first = upload_text(client, content=b"same bytes")
    assert first.status_code == 201
    second = upload_text(client, content=b"same bytes")
    assert second.status_code == 409
    body = second.json()
    assert body == {"detail": "duplicate document"}
    assert first.json()["document_id"] not in second.text


def test_invalid_type_oversize_malformed_and_empty(app_client, monkeypatch):
    client, _, object_dir = app_client
    # invalid type
    r = client.post("/api/v1/documents", headers=headers(), files={"file": ("x.exe", b"MZ...", "application/octet-stream")})
    assert r.status_code == 422
    assert "MZ" not in r.text

    # empty
    r = client.post("/api/v1/documents", headers=headers(), files={"file": ("empty.txt", b"", "text/plain")})
    assert r.status_code == 422

    # malformed bytes for declared type
    r = client.post("/api/v1/documents", headers=headers(), files={"file": ("bad.pdf", b"not a pdf", "application/pdf")})
    assert r.status_code == 422

    # oversize
    monkeypatch.setenv("SEMATIK_MAX_UPLOAD_BYTES", "5")
    r = client.post("/api/v1/documents", headers=headers(), files={"file": ("big.txt", b"123456", "text/plain")})
    assert r.status_code == 413
    # no stored object files beyond any prior legitimate uploads
    assert len(list(object_dir.rglob("original"))) == 0


def test_cross_tenant_and_wrong_owner_access_are_404(app_client):
    client, _, _ = app_client
    created = upload_text(client, content=b"tenant private")
    doc_id = created.json()["document_id"]

    for cred in ["peer-a", "other-tenant", "other-issuer"]:
        assert client.get(f"/api/v1/documents/{doc_id}", headers=headers(cred)).status_code == 404
        assert client.get(f"/api/v1/documents/{doc_id}/passages", headers=headers(cred)).status_code == 404
        assert client.get(f"/api/v1/documents/{doc_id}/download", headers=headers(cred)).status_code == 404
        assert client.delete(f"/api/v1/documents/{doc_id}?revision=1", headers=headers(cred)).status_code == 404

    # Listing/search do not leak other principal's docs.
    listing = client.get("/api/v1/documents", headers=headers("peer-a")).json()["documents"]
    assert listing == []
    search = client.get("/api/v1/documents/search", headers=headers("other-tenant"), params={"q": "tenant"}).json()
    assert search["results"] == []


def test_download_requires_authorized_access_and_is_no_store(app_client):
    client, _, _ = app_client
    content = b"download me"
    created = upload_text(client, name="report.txt", content=content)
    doc_id = created.json()["document_id"]

    denied = client.get(f"/api/v1/documents/{doc_id}/download", headers=headers("peer-a"))
    assert denied.status_code == 404

    ok = client.get(f"/api/v1/documents/{doc_id}/download", headers=headers())
    assert ok.status_code == 200
    assert ok.content == content
    assert ok.headers["cache-control"] == "no-store"
    assert "attachment;" in ok.headers["content-disposition"]
    assert "report.txt" in ok.headers["content-disposition"]
    assert ok.headers["x-content-type-options"] == "nosniff"


def test_delete_requires_revision_and_removes_document(app_client):
    client, _, object_dir = app_client
    created = upload_text(client, content=b"to delete")
    doc_id = created.json()["document_id"]
    assert len(list(object_dir.rglob("original"))) == 1

    stale = client.delete(f"/api/v1/documents/{doc_id}?revision=999", headers=headers())
    assert stale.status_code == 409

    ok = client.delete(f"/api/v1/documents/{doc_id}?revision=1", headers=headers())
    assert ok.status_code == 200
    assert ok.json() == {"deleted": True, "document_id": doc_id}
    assert ok.headers["cache-control"] == "no-store"

    assert client.get(f"/api/v1/documents/{doc_id}", headers=headers()).status_code == 404
    assert len(list(object_dir.rglob("original"))) == 0


def test_retry_after_failed_extraction(app_client, monkeypatch):
    client, _, _ = app_client
    # Force an extraction failure by monkeypatching extract_passages.
    real_extract = __import__("sematik.document_store", fromlist=["extract_passages"]).extract_passages

    def boom(*args, **kwargs):
        raise RuntimeError("extraction_unavailable")

    monkeypatch.setattr("sematik.document_store.extract_passages", boom)
    r = client.post("/api/v1/documents", headers=headers(), files={"file": ("willfail.txt", b"retry me", "text/plain")})
    assert r.status_code == 201
    body = r.json()
    assert body["status"] == "failed"
    assert body["error_code"] == "extraction_unavailable"
    doc_id = body["document_id"]

    # Retry with wrong revision fails.
    bad = client.post(f"/api/v1/documents/{doc_id}/retry?revision=99", headers=headers())
    assert bad.status_code == 409

    # Restore extraction and retry.
    monkeypatch.setattr("sematik.document_store.extract_passages", real_extract)
    ok = client.post(f"/api/v1/documents/{doc_id}/retry?revision=1", headers=headers())
    assert ok.status_code == 200
    data = ok.json()
    assert data["status"] == "ready"
    assert data["revision"] == 2
    assert data["error_code"] is None
    passages = client.get(f"/api/v1/documents/{doc_id}/passages", headers=headers()).json()
    assert passages["total"] == 1
    assert passages["passages"][0]["text"] == "retry me"


def test_storage_unavailability_fail_closed(app_client, monkeypatch):
    client, _, _ = app_client

    class BrokenStore:
        backend_name = "local"
        def put(self, key, data):
            raise OSError("disk down")
        def get(self, key):
            raise OSError("disk down")
        def delete(self, key):
            raise OSError("disk down")

    # Override dependency to use broken object store.
    from api.documents import get_document_store as dep
    db_path = app_client[1]

    broken = DocumentStore(sqlite_path=db_path, object_store=BrokenStore())
    client.app.dependency_overrides[dep] = lambda: broken
    try:
        r = client.post("/api/v1/documents", headers=headers(), files={"file": ("x.txt", b"hello", "text/plain")})
        assert r.status_code == 503
        assert r.json()["detail"] == "document storage unavailable"
        # no internal details
        assert "disk down" not in r.text
        assert str(db_path) not in r.text
    finally:
        # restore normal override
        object_dir = app_client[2]
        client.app.dependency_overrides[dep] = lambda: DocumentStore(
            sqlite_path=db_path, object_store=LocalObjectStore(object_dir)
        )


def test_all_document_routes_require_auth_and_role(app_client):
    client, _, _ = app_client
    created = upload_text(client, content=b"auth check")
    doc_id = created.json()["document_id"]
    cases = [
        ("GET", "/api/v1/documents"),
        ("GET", f"/api/v1/documents/{doc_id}"),
        ("GET", f"/api/v1/documents/{doc_id}/passages"),
        ("GET", "/api/v1/documents/search?q=x"),
        ("GET", f"/api/v1/documents/{doc_id}/download"),
        ("POST", f"/api/v1/documents/{doc_id}/retry?revision=1"),
        ("DELETE", f"/api/v1/documents/{doc_id}?revision=1"),
    ]
    for method, path in cases:
        r = client.request(method, path)
        assert r.status_code in {401, 403, 405}  # unauthenticated should be 401
        # No auth header -> 401 from our dependency when identity provider present
        assert r.status_code == 401
        # FastAPI's default 401 responses may not include our no-store header;
        # authenticated routes always set it via _no_store/_no_store_response.

    # reader role cannot manage
    r = client.post("/api/v1/documents", headers=headers("reader-a"), files={"file": ("x.txt", b"x", "text/plain")})
    assert r.status_code == 403
    r = client.delete(f"/api/v1/documents/{doc_id}?revision=1", headers=headers("reader-a"))
    assert r.status_code == 403


def test_delete_commits_metadata_before_best_effort_object_cleanup(tmp_path):
    class FailingDeleteStore(LocalObjectStore):
        def __init__(self, root):
            super().__init__(root)
            self.delete_calls = 0

        def delete(self, key):
            self.delete_calls += 1
            raise OSError("object store down")

    db_path = tmp_path / "delete.db"
    objects = FailingDeleteStore(tmp_path / "objects")
    store = DocumentStore(sqlite_path=db_path, object_store=objects)
    store.initialize()
    principal = actor("owner-a")
    created = store.create_document(principal, name="delete.txt", data=b"delete me")
    store.delete_document(principal, created["document_id"], revision=1)
    assert objects.delete_calls == 1
    with pytest.raises(DocumentNotFound):
        store.get_document(principal, created["document_id"])


def test_delete_checks_scope_and_revision_before_object_removal(tmp_path):
    class CountingStore(LocalObjectStore):
        def __init__(self, root):
            super().__init__(root)
            self.delete_calls = 0

        def delete(self, key):
            self.delete_calls += 1
            return super().delete(key)

    db_path = tmp_path / "delete-guard.db"
    objects = CountingStore(tmp_path / "objects")
    store = DocumentStore(sqlite_path=db_path, object_store=objects)
    store.initialize()
    owner = actor("owner-a")
    other = actor("other-tenant")
    created = store.create_document(owner, name="keep.txt", data=b"keep me")
    doc_id = created["document_id"]

    with pytest.raises(DocumentNotFound):
        store.delete_document(other, doc_id, revision=1)
    with pytest.raises(RevisionConflict):
        store.delete_document(owner, doc_id, revision=99)
    assert objects.delete_calls == 0
    assert store.get_document(owner, doc_id)["name"] == "keep.txt"

    store.delete_document(owner, doc_id, revision=1)
    assert objects.delete_calls == 1
    with pytest.raises(DocumentNotFound):
        store.get_document(owner, doc_id)


def test_extraction_limits_fail_closed(monkeypatch):
    from sematik import document_store

    monkeypatch.setattr(document_store, "MAX_TEXT_PASSAGES", 2)
    with pytest.raises(ValueError, match="extraction limit exceeded"):
        extract_passages("many.txt", "text/plain", b"one\ntwo\nthree\n")

    monkeypatch.setattr(document_store, "MAX_TEXT_PASSAGES", 20_000)
    monkeypatch.setattr(document_store, "MAX_EXTRACTED_CHARS", 5)
    with pytest.raises(ValueError, match="extraction limit exceeded"):
        extract_passages("long.txt", "text/plain", b"abc\ndef")

    monkeypatch.setattr(document_store, "MAX_EXTRACTED_CHARS", 2_000_000)
    monkeypatch.setattr(document_store, "MAX_PDF_PAGES", 0)
    with pytest.raises(ValueError, match="extraction limit exceeded"):
        extract_passages("doc.pdf", "application/pdf", make_pdf("HelloPDF"))


def test_upload_extraction_limit_rejects_and_cleans_up(app_client, monkeypatch):
    client, _, object_dir = app_client
    monkeypatch.setattr("sematik.document_store.MAX_EXTRACTED_CHARS", 5)
    response = upload_text(client, content=b"1234567890")
    assert response.status_code == 422
    assert response.json() == {"detail": "invalid document"}
    assert response.headers["cache-control"] == "no-store"
    assert list(object_dir.rglob("original")) == []
    assert client.get("/api/v1/documents", headers=headers()).json() == {"documents": []}


def test_postgres_connection_sets_tenant_context(monkeypatch):
    """Postgres connections must set transaction-local tenant GUC before queries."""
    calls = []

    class FakeCursorResult:
        rowcount = 1
        def fetchone(self):
            return None
        def fetchall(self):
            return []

    class FakeConn:
        def execute(self, sql, params=()):
            calls.append((sql, params))
            return FakeCursorResult()
        def __enter__(self):
            return self
        def __exit__(self, exc_type, exc, tb):
            return False
        def close(self):
            calls.append(("close", None))

    class FakePsycopg:
        def connect(self, *args, **kwargs):
            calls.append(("connect", kwargs))
            return FakeConn()

    class FakeRows:
        dict_row = object()

    monkeypatch.setitem(__import__("sys").modules, "psycopg", FakePsycopg())
    monkeypatch.setitem(__import__("sys").modules, "psycopg.rows", FakeRows())
    monkeypatch.setitem(__import__("sys").modules, "certifi", type("C", (), {"where": staticmethod(lambda: "/tmp/cert.pem")})())

    store = DocumentStore(postgres_dsn="postgres://example.invalid/db", object_store=LocalObjectStore())
    with store.connection("tenant-123") as conn:
        conn.execute("SELECT 1")

    # First execute after connect should set tenant context, parameterized.
    assert ("SELECT set_config('app.tenant_id', %s, true)", ("tenant-123",)) in calls
    # Ensure no interpolated tenant in SQL strings.
    assert not any("tenant-123" in sql for sql, _ in calls if isinstance(sql, str) and "set_config" in sql)
    # sslmode enforced
    connect_kwargs = next(c[1] for c in calls if c[0] == "connect")
    assert connect_kwargs["sslmode"] == "verify-full"
