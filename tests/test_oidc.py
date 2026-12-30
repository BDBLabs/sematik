# AI-Model: Big Pickle (big-pickle)
# AI-Provider: opencode
# AI-Tool: OpenCode subagent
# AI-Role: Author
# Note: exact model version unavailable.

"""OIDC flow tests with a synthetic in-process provider (no network)."""

from __future__ import annotations

import base64
import hashlib
import threading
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
    # The valid-selection half of this flow is covered by
    # test_requested_tenant_selects_durable_membership; this test pins the
    # denial: a requested tenant without an active membership fails closed.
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


# ---------------------------------------------------------------------------
# Cross-model review follow-up coverage (Flint v1.1 findings F1-F10)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("bad_issuer", [
    "https://idp.example#",
    "https://idp.example?",
    "https://idp.example/#",
])
def test_issuer_config_rejects_bare_trailing_query_or_fragment(monkeypatch, bad_issuer):
    oidc_env(monkeypatch)
    monkeypatch.setenv("SEMATIK_OIDC_ISSUER", bad_issuer)
    with pytest.raises(OIDCConfigError):
        load_oidc_config()


def test_endpoint_env_with_query_is_rejected(monkeypatch):
    oidc_env(monkeypatch)
    monkeypatch.setenv("SEMATIK_OIDC_DISCOVERY", "false")
    monkeypatch.setenv("SEMATIK_OIDC_TOKEN_URL", "https://idp.example/token")
    monkeypatch.setenv("SEMATIK_OIDC_JWKS_URL", "https://idp.example/jwks")
    monkeypatch.setenv("SEMATIK_OIDC_AUTHORIZATION_URL", "https://idp.example/authorize?x=1")
    with pytest.raises(OIDCConfigError):
        load_oidc_config()
    # Clean endpoint URLs are accepted (positive control).
    monkeypatch.setenv("SEMATIK_OIDC_AUTHORIZATION_URL", "https://idp.example/authorize")
    config = load_oidc_config()
    assert config.authorization_endpoint == "https://idp.example/authorize"


def test_callback_state_store_failure_returns_503(client, provider, store, monkeypatch):
    query, _ = start_login(client)
    state = query["state"][0]

    def broken(**_kwargs):
        raise RuntimeError("state store down")

    monkeypatch.setattr(store, "consume_oidc_state", broken)
    code = provider.issue_code(query["nonce"][0], verifier_for(store, state))
    response = client.get(
        "/api/v1/auth/callback", params={"code": code, "state": state},
        follow_redirects=False,
    )
    assert response.status_code == 503
    assert response.json() == {"detail": "authentication unavailable"}
    assert client.get("/api/v1/auth/session").status_code == 401


def test_callback_membership_store_failure_returns_503(client, provider, store, monkeypatch):
    def broken(**_kwargs):
        raise RuntimeError("membership store down")

    monkeypatch.setattr(store, "get_active_memberships", broken)
    response = do_callback(client, provider, store, start_login(client)[0])
    assert response.status_code == 503
    assert response.json() == {"detail": "authentication unavailable"}


def test_login_rejects_empty_requested_tenant(client):
    response = client.get("/api/v1/auth/login?requested_tenant=", follow_redirects=False)
    assert response.status_code == 400
    assert response.json() == {"detail": "requested_tenant must not be empty"}


def test_callback_empty_stored_tenant_hint_fails_closed(client, provider, store):
    query, _ = start_login(client)
    state = query["state"][0]
    with store.connection() as conn:
        conn.execute(
            "UPDATE sematik_oidc_states_v1 SET requested_tenant = '' WHERE state_hash = ?",
            (hash_token(state),),
        )
    response = do_callback(client, provider, store, query)
    assert response.status_code == 403
    assert client.get("/api/v1/auth/session").status_code == 401


def test_failed_callback_clears_state_cookie(client, provider, store):
    # start_login binds the state cookie in the client jar; the tampered
    # state parameter below then fails the cookie binding check.
    start_login(client)
    response = client.get(
        "/api/v1/auth/callback",
        params={"code": "x", "state": "y" * 64},
        follow_redirects=False,
    )
    assert response.status_code == 401
    set_cookies = response.headers.get_list("set-cookie")
    assert any(
        "sematik_oidc_state" in cookie and "Max-Age=0" in cookie
        for cookie in set_cookies
    ), set_cookies


def test_logout_when_revoke_not_applied_returns_503(client, provider, store, monkeypatch):
    complete_login(client, provider, store)
    csrf = client.cookies.get(CSRF_COOKIE)

    def not_revoked(**_kwargs):
        return False

    monkeypatch.setattr(store, "revoke_session", not_revoked)
    response = client.post("/api/v1/auth/logout", headers={"X-CSRF-Token": csrf})
    assert response.status_code == 503
    assert response.json() == {"detail": "authentication unavailable"}
    # The session was not revoked, so it must still work.
    assert client.get("/api/v1/auth/session").status_code == 200


def test_logout_without_session_is_idempotent(client):
    response = client.post("/api/v1/auth/logout")
    assert response.status_code == 204


def test_consume_state_expired_by_database_clock(client, store):
    store.save_oidc_state(
        state="expired-state", nonce="nonce-x", code_verifier="verifier-x",
        requested_tenant=None, redirect_uri="http://localhost:8000/api/v1/auth/callback",
        expires_at=datetime.now(UTC) - timedelta(seconds=5),
    )
    assert store.consume_oidc_state(state="expired-state") is None
    # A freshly saved state is consumable, and the injected `now` pre-check
    # still honours an explicitly future clock for testability.
    store.save_oidc_state(
        state="fresh-state", nonce="nonce-y", code_verifier="verifier-y",
        requested_tenant=None, redirect_uri="http://localhost:8000/api/v1/auth/callback",
        expires_at=datetime.now(UTC) + timedelta(minutes=5),
    )
    # An injected future clock fails the pre-check without consuming the row.
    assert store.consume_oidc_state(
        state="fresh-state", now=datetime.now(UTC) + timedelta(days=1)
    ) is None
    # A valid clock consumes exactly once; the conditional UPDATE is the barrier.
    record = store.consume_oidc_state(state="fresh-state")
    assert record is not None and record.nonce == "nonce-y"
    assert store.consume_oidc_state(state="fresh-state") is None


def test_concurrent_state_consumption_allows_exactly_one(store):
    store.save_oidc_state(
        state="race-state", nonce="nonce-r", code_verifier="verifier-r",
        requested_tenant=None, redirect_uri="http://localhost:8000/api/v1/auth/callback",
        expires_at=datetime.now(UTC) + timedelta(minutes=5),
    )
    results: list = []
    barrier = threading.Barrier(2)

    def consume():
        barrier.wait()
        results.append(store.consume_oidc_state(state="race-state"))

    threads = [threading.Thread(target=consume) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sum(1 for result in results if result is not None) == 1
    assert sum(1 for result in results if result is None) == 1


def test_protected_route_session_store_failure_returns_503(client, provider, store, monkeypatch):
    complete_login(client, provider, store)

    def broken(**_kwargs):
        raise RuntimeError("session store down")

    monkeypatch.setattr(store, "get_session", broken)
    response = client.get("/protected")
    assert response.status_code == 503
    assert response.json() == {"detail": "authentication unavailable"}


def _custom_token(provider, nonce, *, exp_delta=timedelta(minutes=5),
                  nbf_delta=timedelta(seconds=-1), extra_claims=None,
                  algorithm="RS256", key=None, headers=None):
    now = datetime.now(UTC)
    claims = {
        "iss": ISSUER, "aud": AUDIENCE, "sub": "subject-1",
        "exp": now + exp_delta, "iat": now, "nbf": now + nbf_delta,
        "nonce": nonce,
    }
    if extra_claims:
        claims.update(extra_claims)
    return jwt.encode(
        claims,
        key if key is not None else provider.key,
        algorithm=algorithm,
        headers=headers if headers is not None else {"kid": "synthetic-key"},
    )


@pytest.mark.parametrize("mode", [
    "expired_exp", "future_nbf", "alg_confusion", "unknown_kid", "wrong_azp_single_aud",
])
def test_invalid_id_token_variants_denied(client, provider, store, mode):
    query, _ = start_login(client)
    state = query["state"][0]
    nonce = query["nonce"][0]
    code = provider.issue_code(nonce, verifier_for(store, state))
    if mode == "expired_exp":
        provider.token_override = _custom_token(
            provider, nonce, exp_delta=timedelta(minutes=-5)
        )
    elif mode == "future_nbf":
        provider.token_override = _custom_token(
            provider, nonce, nbf_delta=timedelta(minutes=5)
        )
    elif mode == "alg_confusion":
        # Algorithm-confusion probe: an HS256-signed token presented to an
        # RS256-only verifier. (Modern PyJWT refuses PEM/DER asymmetric keys
        # as HMAC secrets, so the probe uses a plain secret; the decoder-side
        # allowlist is what must reject the token either way.)
        provider.token_override = _custom_token(
            provider, nonce, algorithm="HS256",
            key=b"algorithm-confusion-probe-secret-key-32b",
        )
    elif mode == "unknown_kid":
        provider.token_override = _custom_token(
            provider, nonce, headers={"kid": "unknown-key"}
        )
    else:
        provider.token_override = _custom_token(
            provider, nonce, extra_claims={"azp": "other-client"}
        )
    response = client.get(
        "/api/v1/auth/callback", params={"code": code, "state": state},
        follow_redirects=False,
    )
    assert response.status_code == 401
    assert client.get("/api/v1/auth/session").status_code == 401


def test_active_memberships_are_deterministically_ordered(client, store):
    for tenant in ("tenant-c", "tenant-a", "tenant-b"):
        store.upsert_membership(
            issuer=ISSUER, subject="subject-order", tenant_id=tenant,
            roles=["tenant_reader"], active=True, assigned_by="operator",
        )
    rows = store.get_active_memberships(issuer=ISSUER, subject="subject-order")
    assert [row["tenant_id"] for row in rows] == ["tenant-a", "tenant-b", "tenant-c"]


def test_requested_tenant_selects_durable_membership(client, provider, store):
    _, response = complete_login(client, provider, store, requested_tenant="tenant-b")
    assert response.status_code == 302
    session = client.get("/api/v1/auth/session")
    assert session.status_code == 200
    assert session.json()["tenant_id"] == "tenant-b"
