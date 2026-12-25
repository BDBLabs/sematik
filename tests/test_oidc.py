# AI-Model: Big Pickle (big-pickle)
# AI-Provider: opencode
# AI-Tool: OpenCode subagent
# AI-Role: Author
# Note: exact model version unavailable.

"""OIDC flow tests with a synthetic in-process provider (no network)."""

from __future__ import annotations

import base64
import hashlib
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlparse

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import Depends, FastAPI, Request
from fastapi.testclient import TestClient

from api import auth as auth_module
from api.auth import get_identity_provider, require_action
from api.auth_routes import CSRF_COOKIE, STATE_COOKIE, get_auth_store, router
from api.oidc import OIDCClient, OIDCConfigError, load_oidc_config
from sematik.access import Origin, Principal
from sematik.auth_store import AuthStore, hash_token

ISSUER = "https://idp.example"
AUDIENCE = "sematik-api"
CLIENT_ID = "sematik-client"


class SyntheticProvider:
    def __init__(self):
        self.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        public = self.key.public_key().public_numbers()
        self.jwk = {
            "kty": "RSA",
            "kid": "synthetic-key",
            "use": "sig",
            "alg": "RS256",
            "n": self._b64(public.n),
            "e": self._b64(public.e),
        }
        self.codes: dict[str, dict] = {}
        self.bad_audience = False
        self.bad_issuer = False
        self.token_override: str | None = None
        self.audience_override: list[str] | None = None
        self.azp_override: str | None = None

    @staticmethod
    def _b64(value: int) -> str:
        raw = value.to_bytes((value.bit_length() + 7) // 8, "big")
        return jwt.utils.base64url_encode(raw).decode("ascii")

    def metadata(self) -> dict:
        return {
            "issuer": ISSUER,
            "authorization_endpoint": f"{ISSUER}/authorize",
            "token_endpoint": f"{ISSUER}/token",
            "jwks_uri": f"{ISSUER}/jwks",
        }

    def transport(self) -> httpx.MockTransport:
        def handler(request: httpx.Request) -> httpx.Response:
            path = request.url.path
            if path == "/.well-known/openid-configuration":
                return httpx.Response(200, json=self.metadata())
            if path == "/jwks":
                return httpx.Response(200, json={"keys": [self.jwk]})
            if path == "/token":
                form = parse_qs(request.content.decode("utf-8"))
                code = form.get("code", [""])[0]
                entry = self.codes.get(code)
                if not entry:
                    return httpx.Response(400, json={"error": "invalid_grant"})
                if form.get("code_verifier", [""])[0] != entry["verifier"]:
                    return httpx.Response(400, json={"error": "invalid_grant"})
                token = self.token_override or self.sign(entry["nonce"], entry["subject"])
                return httpx.Response(200, json={"access_token": "opaque", "id_token": token,
                                                  "token_type": "Bearer", "expires_in": 3600})
            return httpx.Response(404)

        return httpx.MockTransport(handler)

    def issue_code(self, nonce: str, verifier: str, subject: str = "subject-1") -> str:
        code = "code-" + str(len(self.codes) + 1)
        self.codes[code] = {"nonce": nonce, "verifier": verifier, "subject": subject}
        return code

    def sign(self, nonce: str, subject: str = "subject-1") -> str:
        now = datetime.now(UTC)
        claims = {
            "iss": "https://evil.example" if self.bad_issuer else ISSUER,
            "aud": (self.audience_override if self.audience_override is not None
                    else ("wrong-audience" if self.bad_audience else AUDIENCE)),
            "sub": subject,
            "exp": now + timedelta(minutes=5),
            "iat": now,
            "nbf": now - timedelta(seconds=1),
            "nonce": nonce,
            # Claims that must never grant authority:
            "email": "attacker@evil.example",
            "tenant_id": "tenant-evil",
            "roles": ["project_owner"],
        }
        if self.azp_override is not None:
            claims["azp"] = self.azp_override
        return jwt.encode(claims, self.key, algorithm="RS256", headers={"kid": "synthetic-key"})


@pytest.fixture
def db_path(tmp_path):
    return tmp_path / "auth.sqlite3"


@pytest.fixture
def store(db_path):
    result = AuthStore(sqlite_path=db_path)
    result.initialize()
    result.upsert_membership(
        issuer=ISSUER,
        subject="subject-1",
        tenant_id="tenant-a",
        roles=["tenant_reader"],
        active=True,
        assigned_by="operator",
    )
    result.upsert_membership(
        issuer=ISSUER,
        subject="subject-1",
        tenant_id="tenant-b",
        roles=["project_owner"],
        active=True,
        assigned_by="operator",
    )
    return result


@pytest.fixture
def provider():
    return SyntheticProvider()


def oidc_env(monkeypatch):
    monkeypatch.setenv("SEMATIK_OIDC_ISSUER", ISSUER)
    monkeypatch.setenv("SEMATIK_OIDC_CLIENT_ID", CLIENT_ID)
    monkeypatch.setenv("SEMATIK_OIDC_AUDIENCE", AUDIENCE)


def make_app(store: AuthStore, provider: SyntheticProvider, monkeypatch):
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_auth_store] = lambda: store
    app.dependency_overrides[auth_module.get_session_auth_store] = lambda: store

    @app.get("/protected", dependencies=[Depends(require_action("tenant:read"))])
    def protected(request: Request):
        return {"actor_id": request.state.principal.actor_id,
                "tenant_id": request.state.principal.tenant_id}

    @app.post("/protected", dependencies=[Depends(require_action("tenant:read"))])
    def protected_post():
        return {"ok": True}

    def patched_client(self):
        return httpx.Client(timeout=10.0, transport=provider.transport(), follow_redirects=False)

    monkeypatch.setattr(OIDCClient, "_http_client", patched_client)
    return app


@pytest.fixture
def client(store, provider, monkeypatch):
    oidc_env(monkeypatch)
    monkeypatch.setenv("SEMATIK_ENV", "test")
    app = make_app(store, provider, monkeypatch)
    with TestClient(app) as test_client:
        yield test_client


def start_login(client: TestClient, requested_tenant: str | None = None):
    url = "/api/v1/auth/login"
    if requested_tenant:
        url += f"?requested_tenant={requested_tenant}"
    response = client.get(url, follow_redirects=False)
    assert response.status_code == 302
    parsed = urlparse(response.headers["location"])
    query = parse_qs(parsed.query)
    assert parsed.path == "/authorize"
    assert query["response_type"] == ["code"]
    assert query["client_id"] == [CLIENT_ID]
    assert query["code_challenge_method"] == ["S256"]
    assert len(query["state"][0]) >= 32
    assert query["nonce"][0]
    assert query["code_challenge"][0]
    return query, dict(response.cookies)


def verifier_for(store: AuthStore, state: str) -> str:
    with store.connection() as conn:
        row = conn.execute(
            "SELECT code_verifier FROM sematik_oidc_states_v1 WHERE state_hash = ?",
            (hash_token(state),),
        ).fetchone()
    assert row is not None
    return row["code_verifier"]


def do_callback(client: TestClient, provider: SyntheticProvider, store: AuthStore,
                query: dict, subject="subject-1"):
    state = query["state"][0]
    code = provider.issue_code(query["nonce"][0], verifier_for(store, state), subject=subject)
    return client.get(
        "/api/v1/auth/callback",
        params={"code": code, "state": state},
        follow_redirects=False,
    )


def complete_login(client, provider, store, requested_tenant="tenant-a"):
    query, _ = start_login(client, requested_tenant=requested_tenant)
    return query, do_callback(client, provider, store, query)


def test_login_redirect_and_pkce(client, store):
    query, cookies = start_login(client)
    with store.connection() as conn:
        row = conn.execute(
            "SELECT nonce, code_verifier, redirect_uri FROM sematik_oidc_states_v1 WHERE state_hash = ?",
            (hash_token(query["state"][0]),),
        ).fetchone()
    assert row is not None
    assert row["nonce"] == query["nonce"][0]
    assert row["code_verifier"]
    assert row["redirect_uri"] == "http://testserver/api/v1/auth/callback"
    challenge = base64.urlsafe_b64encode(
        hashlib.sha256(row["code_verifier"].encode()).digest()
    ).decode().rstrip("=")
    assert query["code_challenge"][0] == challenge
    assert "sematik_oidc_state" in cookies


def test_callback_success_session_and_protected_get(client, provider, store):
    _, response = complete_login(client, provider, store)
    assert response.status_code == 302
    assert response.headers["location"] == "/"
    cookies = dict(response.cookies)
    assert "sematik_session" in cookies
    assert "sematik_csrf" in cookies
    session = client.get("/api/v1/auth/session")
    assert session.status_code == 200
    data = session.json()
    assert data["tenant_id"] == "tenant-a"
    assert data["actor_id"] == "subject-1"
    assert data["roles"] == ["tenant_reader"]
    protected = client.get("/protected")
    assert protected.status_code == 200
    assert protected.json() == {"actor_id": "subject-1", "tenant_id": "tenant-a"}


def test_state_is_single_use(client, provider, store):
    query, _ = start_login(client)
    assert do_callback(client, provider, store, query).status_code == 302
    assert do_callback(client, provider, store, query).status_code == 401


def test_csrf_enforcement(client, provider, store):
    _, response = complete_login(client, provider, store)
    assert response.status_code == 302
    assert client.post("/protected", json={}).status_code == 403
    csrf = client.cookies.get(CSRF_COOKIE)
    allowed = client.post("/protected", json={}, headers={"X-CSRF-Token": csrf})
    assert allowed.status_code == 200


def test_logout_revokes_session(client, provider, store):
    _, response = complete_login(client, provider, store)
    assert response.status_code == 302
    csrf = client.cookies.get(CSRF_COOKIE)
    logout = client.post("/api/v1/auth/logout", headers={"X-CSRF-Token": csrf})
    assert logout.status_code == 204
    assert client.get("/api/v1/auth/session").status_code == 401
    response2 = client.get("/protected")
    assert response2.status_code in (401, 503)


def test_revoked_and_expired_session_denied(client, provider, store):
    _, response = complete_login(client, provider, store)
    assert response.status_code == 302
    session_token = client.cookies.get("sematik_session")
    assert store.revoke_session(session_token=session_token, tenant_id="tenant-a")
    assert client.get("/protected").status_code in (401, 503)

    _, response = complete_login(client, provider, store)
    assert response.status_code == 302
    with store.connection() as conn:
        conn.execute(
            "UPDATE sematik_auth_sessions_v1 SET expires_at = ? WHERE revoked_at IS NULL",
            ((datetime.now(UTC) - timedelta(seconds=1)).isoformat(),),
        )
    assert client.get("/protected").status_code == 401


def test_cross_tenant_membership_denial(client, provider, store):
    _, response = complete_login(client, provider, store, requested_tenant="tenant-b")
    assert response.status_code == 302
    session = client.get("/api/v1/auth/session")
    assert session.status_code == 200
    assert session.json()["tenant_id"] == "tenant-b"

    client.cookies.clear()
    query, _ = start_login(client, requested_tenant="tenant-evil")
    denied = do_callback(client, provider, store, query)
    assert denied.status_code == 403
    assert client.get("/api/v1/auth/session").status_code == 401


def test_callback_requires_browser_bound_state_cookie(client, provider, store):
    query, cookies = start_login(client)
    state = query["state"][0]
    assert cookies[STATE_COOKIE] == state
    code = provider.issue_code(query["nonce"][0], verifier_for(store, state))

    # A callback presented without the initiating browser's cookie must fail
    # closed and must not consume the server-side state.
    client.cookies.clear()
    denied = client.get(
        "/api/v1/auth/callback",
        params={"code": code, "state": state},
        follow_redirects=False,
    )
    assert denied.status_code == 401
    assert client.get("/api/v1/auth/session").status_code == 401

    # A mismatched cookie is also denied.
    client.cookies.set(STATE_COOKIE, "wrong-state-cookie", path="/api/v1/auth")
    denied_wrong = client.get(
        "/api/v1/auth/callback",
        params={"code": code, "state": state},
        follow_redirects=False,
    )
    assert denied_wrong.status_code == 401

    # Restoring the original binding allows the still-unconsumed state to
    # complete once, proving the failed attempts did not burn it.
    client.cookies.set(STATE_COOKIE, cookies[STATE_COOKIE], path="/api/v1/auth")
    allowed = client.get(
        "/api/v1/auth/callback",
        params={"code": code, "state": state},
        follow_redirects=False,
    )
    assert allowed.status_code == 302
    assert client.get("/api/v1/auth/session").status_code == 200
    state_cookie_headers = [
        header for header in allowed.headers.get_list("set-cookie")
        if header.startswith(f"{STATE_COOKIE}=")
    ]
    assert state_cookie_headers and "Max-Age=0" in state_cookie_headers[0]


def test_missing_config_fails_closed(client, monkeypatch):
    monkeypatch.delenv("SEMATIK_OIDC_ISSUER")
    assert client.get("/api/v1/auth/login", follow_redirects=False).status_code == 503
    callback = client.get("/api/v1/auth/callback", params={"code": "x", "state": "y"})
    assert callback.status_code == 503


@pytest.mark.parametrize("mode", ["signature", "audience", "issuer"])
def test_invalid_tokens_denied(client, provider, store, mode):
    query, _ = start_login(client)
    state = query["state"][0]
    code = provider.issue_code(query["nonce"][0], verifier_for(store, state))
    if mode == "signature":
        other = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        now = datetime.now(UTC)
        provider.token_override = jwt.encode(
            {"iss": ISSUER, "aud": AUDIENCE, "sub": "subject-1",
             "exp": now + timedelta(minutes=5), "iat": now, "nonce": query["nonce"][0]},
            other, algorithm="RS256", headers={"kid": "synthetic-key"},
        )
    elif mode == "audience":
        provider.bad_audience = True
    else:
        provider.bad_issuer = True
    response = client.get("/api/v1/auth/callback", params={"code": code, "state": state})
    assert response.status_code == 401
    assert client.get("/api/v1/auth/session").status_code == 401


def test_rate_limit(client, provider, store):
    for index in range(12):
        response = client.get("/api/v1/auth/login", follow_redirects=False)
        if index >= 10:
            assert response.status_code == 429
        else:
            assert response.status_code == 302


def test_rate_limit_store_failure_denies_with_503(client, store, monkeypatch):
    def broken(**kwargs):
        raise RuntimeError("rate limiter down")

    monkeypatch.setattr(store, "check_rate_limit", broken)
    response = client.get("/api/v1/auth/login", follow_redirects=False)
    assert response.status_code == 503
    assert response.json() == {"detail": "authentication unavailable"}
    assert "location" not in response.headers


def test_production_requires_explicit_redirect_uri(client, monkeypatch):
    monkeypatch.setenv("SEMATIK_ENV", "production")
    monkeypatch.delenv("SEMATIK_OIDC_REDIRECT_URI", raising=False)
    response = client.get("/api/v1/auth/login", follow_redirects=False)
    assert response.status_code == 503


@pytest.mark.parametrize("bad_url", [
    "http://localhost.evil.example/callback",
    "https://user:pass@idp.example/callback",
    "https://idp.example/callback#fragment",
])
def test_redirect_uri_validation_rejects_spoofed_loopback_and_userinfo(
    client, monkeypatch, bad_url
):
    monkeypatch.setenv("SEMATIK_ENV", "production")
    monkeypatch.setenv("SEMATIK_OIDC_REDIRECT_URI", bad_url)
    response = client.get("/api/v1/auth/login", follow_redirects=False)
    assert response.status_code == 503
    assert "location" not in response.headers


def test_explicit_https_and_loopback_redirect_uris_are_accepted(client, monkeypatch):
    monkeypatch.setenv("SEMATIK_ENV", "production")
    for good_url in (
        "https://app.example/api/v1/auth/callback",
        "http://localhost:8000/api/v1/auth/callback",
        "http://127.0.0.1:8000/api/v1/auth/callback",
    ):
        monkeypatch.setenv("SEMATIK_OIDC_REDIRECT_URI", good_url)
        response = client.get("/api/v1/auth/login", follow_redirects=False)
        assert response.status_code == 302
        assert response.headers["location"].startswith(f"{ISSUER}/authorize?")


@pytest.mark.parametrize("bad_issuer", [
    "http://idp.example",
    "https://",
    "https://idp.example/path?query=1",
    "https://user:pass@idp.example",
])
def test_issuer_config_validation_rejects_non_https_or_ambiguous_urls(monkeypatch, bad_issuer):
    oidc_env(monkeypatch)
    monkeypatch.setenv("SEMATIK_OIDC_ISSUER", bad_issuer)
    with pytest.raises(OIDCConfigError):
        load_oidc_config()


@pytest.mark.parametrize("mode", ["missing_azp", "wrong_azp"])
def test_multiple_audience_requires_matching_azp(client, provider, store, mode):
    provider.audience_override = [AUDIENCE, "another-audience"]
    if mode == "wrong_azp":
        provider.azp_override = "different-client"
    query, _ = start_login(client)
    response = do_callback(client, provider, store, query)
    assert response.status_code == 401
    assert client.get("/api/v1/auth/session").status_code == 401


def test_multiple_audience_with_matching_azp_is_accepted(client, provider, store):
    provider.audience_override = [AUDIENCE, "another-audience"]
    provider.azp_override = CLIENT_ID
    _, response = complete_login(client, provider, store)
    assert response.status_code == 302
    assert client.get("/api/v1/auth/session").status_code == 200


def test_login_metadata_failure_fails_closed_without_state(client, store, monkeypatch):
    def fail_metadata(self):
        raise RuntimeError("identity provider unavailable")

    monkeypatch.setattr(OIDCClient, "metadata", fail_metadata)
    response = client.get("/api/v1/auth/login", follow_redirects=False)
    assert response.status_code == 503
    assert response.json() == {"detail": "authentication unavailable"}
    assert "location" not in response.headers
    with store.connection() as conn:
        count = conn.execute("SELECT COUNT(*) AS count FROM sematik_oidc_states_v1").fetchone()["count"]
    assert count == 0


def test_logout_revocation_failure_fails_closed(client, provider, store, monkeypatch):
    _, response = complete_login(client, provider, store)
    assert response.status_code == 302
    csrf = client.cookies.get(CSRF_COOKIE)

    def broken(**_kwargs):
        raise RuntimeError("session store down")

    monkeypatch.setattr(store, "revoke_session", broken)
    logout = client.post("/api/v1/auth/logout", headers={"X-CSRF-Token": csrf})
    assert logout.status_code == 503
    assert logout.json() == {"detail": "authentication unavailable"}
    assert client.get("/api/v1/auth/session").status_code == 200


def test_session_and_logout_lookup_failure_fail_closed(client, provider, store, monkeypatch):
    _, response = complete_login(client, provider, store)
    assert response.status_code == 302
    csrf = client.cookies.get(CSRF_COOKIE)

    def broken(**_kwargs):
        raise RuntimeError("session store down")

    monkeypatch.setattr(store, "get_session", broken)
    session = client.get("/api/v1/auth/session")
    assert session.status_code == 503
    assert session.json() == {"detail": "authentication unavailable"}
    logout = client.post("/api/v1/auth/logout", headers={"X-CSRF-Token": csrf})
    assert logout.status_code == 503
    assert logout.json() == {"detail": "authentication unavailable"}


def test_missing_kid_is_denied(client, provider, store):
    query, _ = start_login(client)
    state = query["state"][0]
    code = provider.issue_code(query["nonce"][0], verifier_for(store, state))
    now = datetime.now(UTC)
    provider.token_override = jwt.encode(
        {"iss": ISSUER, "aud": AUDIENCE, "sub": "subject-1",
         "exp": now + timedelta(minutes=5), "iat": now, "nonce": query["nonce"][0]},
        provider.key, algorithm="RS256",
    )
    response = client.get("/api/v1/auth/callback", params={"code": code, "state": state})
    assert response.status_code == 401


def test_membership_role_change_revokes_existing_sessions(client, provider, store):
    _, response = complete_login(client, provider, store, requested_tenant="tenant-a")
    assert response.status_code == 302
    assert client.get("/protected").status_code == 200
    store.upsert_membership(
        issuer=ISSUER,
        subject="subject-1",
        tenant_id="tenant-a",
        roles=["project_owner"],
        active=True,
        assigned_by="operator",
    )
    assert client.get("/protected").status_code in (401, 503)


def test_no_single_backend_config_fails_closed(client, monkeypatch):
    # Bypass the route store override so the factory sees the real environment.
    client.app.dependency_overrides.pop(get_auth_store, None)
    monkeypatch.delenv("SEMATIK_PROJECT_SQLITE_PATH", raising=False)
    monkeypatch.delenv("SEMATIK_PROJECT_DATABASE_URL", raising=False)
    response = client.get("/api/v1/auth/login", follow_redirects=False)
    assert response.status_code == 503


def test_preview_bearer_still_works(store, provider, monkeypatch):
    oidc_env(monkeypatch)
    monkeypatch.setenv("SEMATIK_ENV", "test")
    app = make_app(store, provider, monkeypatch)
    app.dependency_overrides[get_identity_provider] = lambda: PreviewProvider()
    with TestClient(app) as preview_client:
        response = preview_client.get("/protected", headers={"Authorization": "Bearer valid"})
        assert response.status_code == 200
        assert response.json() == {"actor_id": "preview-owner", "tenant_id": "sematik-preview"}


class PreviewProvider:
    expires = datetime.now(UTC) + timedelta(hours=1)

    def verify(self, credential: str):
        if credential != "valid":
            return None
        return Principal("preview-owner", "sematik-preview", frozenset({"tenant_reader"}),
                         "sematik:preview-owner:v1", "expiring-preview-key", self.expires,
                         origin=Origin.EXTERNAL)
