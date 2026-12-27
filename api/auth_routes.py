# AI-Model: Big Pickle (big-pickle)
# AI-Provider: opencode
# AI-Tool: OpenCode subagent
# AI-Role: Author
# Note: exact model version unavailable.

"""OIDC login/callback/session/logout routes."""

from __future__ import annotations

import os
import uuid
from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse, RedirectResponse, Response
from pydantic import BaseModel

from api.oidc import (
    OIDCClient,
    OIDCConfigError,
    generate_nonce,
    generate_pkce_verifier,
    generate_state,
    load_oidc_config,
    pkce_challenge,
)
from sematik.access import Origin, Principal
from sematik.auth_store import (
    AuthStore,
    configured_auth_store,
    constant_time_equals,
    hash_token,
    random_token,
)

router = APIRouter(prefix="/api/v1/auth", tags=["authentication"])

SESSION_COOKIE = "sematik_session"
CSRF_COOKIE = "sematik_csrf"
STATE_COOKIE = "sematik_oidc_state"
STATE_COOKIE_PATH = "/api/v1/auth"
UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
PENDING_TTL = timedelta(minutes=10)


def get_auth_store() -> AuthStore | None:
    return configured_auth_store()


class SessionInfo(BaseModel):
    actor_id: str
    tenant_id: str
    issuer: str
    roles: list[str]
    expires_at: str
    authentication_method: str


def _request_id(request: Request) -> str:
    request_id = getattr(request.state, "request_id", None)
    if request_id is None:
        request_id = uuid.uuid4().hex
        request.state.request_id = request_id
    return request_id


def _source_ip(request: Request) -> str:
    # Direct peer address only; forwarded headers are caller-controlled.
    return request.client.host if request.client else "unknown"


def _is_local_env() -> bool:
    return os.getenv("SEMATIK_ENV", "production").strip().lower() in {
        "dev", "local", "development", "test",
    }


def _redirect_uri(request: Request) -> str:
    configured = os.getenv("SEMATIK_OIDC_REDIRECT_URI", "").strip()
    if configured:
        return configured
    # Host headers are caller-controlled; only local/development runs may
    # derive a loopback callback from the request origin.
    if not _is_local_env():
        raise OIDCConfigError("oidc redirect uri missing")
    base = str(request.base_url).rstrip("/")
    return f"{base}/api/v1/auth/callback"


def _secure_cookie() -> bool:
    return os.getenv("SEMATIK_ENV", "production").strip().lower() not in {"dev", "local", "development", "test"}


def _audit(
    store: AuthStore,
    *,
    request: Request,
    event_type: str,
    outcome: str,
    issuer: str | None = None,
    subject: str | None = None,
    tenant_id: str | None = None,
    detail: str | None = None,
) -> None:
    try:
        store.record_auth_event(
            event_type=event_type,
            issuer=issuer,
            subject=subject,
            tenant_id=tenant_id,
            source=_source_ip(request),
            outcome=outcome,
            request_id=_request_id(request),
            detail=detail,
        )
    except Exception:  # noqa: BLE001, S110 - audit failure must not leak identity
        pass


def _rate_limited(store: AuthStore, scope: str, key: str, request: Request) -> bool:
    limit = 10
    window = 300
    try:
        allowed = store.check_rate_limit(scope=scope, key=key, limit=limit, window_seconds=window)
    except Exception:  # noqa: BLE001 - limiter failure denies with 503, never allows
        raise HTTPException(503, "authentication unavailable") from None
    if not allowed:
        _audit(store, request=request, event_type="login_rate_limited", outcome="deny",
               detail=scope)
    return not allowed


@router.get("/login")
def login(
    request: Request,
    requested_tenant: str | None = Query(default=None, max_length=200),
    store: Annotated[AuthStore | None, Depends(get_auth_store)] = None,
):
    if store is None:
        raise HTTPException(503, "authentication unavailable")
    if requested_tenant is not None and not requested_tenant.strip():
        # An explicitly empty hint is malformed input, not "absent": reject
        # it instead of silently falling back to the first membership.
        _audit(store, request=request, event_type="login", outcome="deny",
               detail="empty_requested_tenant")
        raise HTTPException(400, "requested_tenant must not be empty")
    try:
        config = load_oidc_config()
        redirect_uri = _redirect_uri(request)
        client = OIDCClient(config)
    except OIDCConfigError:
        _audit(store, request=request, event_type="login", outcome="deny")
        raise HTTPException(503, "authentication unavailable")
    if _rate_limited(store, "source", _source_ip(request), request):
        raise HTTPException(429, "too many requests")
    state = generate_state()
    nonce = generate_nonce()
    verifier = generate_pkce_verifier()
    try:
        authorization_url = client.build_authorization_url(
            redirect_uri=redirect_uri,
            state=state,
            nonce=nonce,
            code_challenge=pkce_challenge(verifier),
        )
    except Exception:  # noqa: BLE001 - discovery/config failures fail closed
        _audit(store, request=request, event_type="login", outcome="deny")
        raise HTTPException(503, "authentication unavailable")
    now = datetime.now(UTC)
    try:
        store.save_oidc_state(
            state=state,
            nonce=nonce,
            code_verifier=verifier,
            requested_tenant=requested_tenant,
            redirect_uri=redirect_uri,
            expires_at=now + PENDING_TTL,
        )
    except Exception:  # noqa: BLE001
        _audit(store, request=request, event_type="login", outcome="deny")
        raise HTTPException(503, "authentication unavailable")
    # State hash + expiry + verifier live server-side. The state value is also
    # the double-submit browser binding cookie; callback requires an exact
    # constant-time match before consuming the server-side state.
    response = RedirectResponse(authorization_url, status_code=302)
    response.set_cookie(
        STATE_COOKIE,
        state,
        httponly=True,
        secure=_secure_cookie(),
        samesite="lax",
        path=STATE_COOKIE_PATH,
        max_age=int(PENDING_TTL.total_seconds()),
    )
    _audit(store, request=request, event_type="login", outcome="allow")
    return response


def _subject_rate_limited(store: AuthStore, *, issuer: str, subject: str, request: Request) -> bool:
    return _rate_limited(store, "subject", f"{issuer}\x00{subject}", request)


@router.get("/callback")
def callback(
    request: Request,
    code: str | None = Query(default=None, max_length=4096),
    state: str | None = Query(default=None, max_length=512),
    error: str | None = Query(default=None, max_length=200),
    store: Annotated[AuthStore | None, Depends(get_auth_store)] = None,
):
    try:
        return _callback(request=request, code=code, state=state, error=error, store=store)
    except HTTPException as exc:
        # Clear the state cookie on every failure path. The server-side state
        # is single-use regardless, but the browser must not retain a stale
        # binding cookie up to its max_age after a failed callback.
        response = JSONResponse(
            {"detail": exc.detail},
            status_code=exc.status_code,
            headers=exc.headers,
        )
        response.delete_cookie(STATE_COOKIE, path=STATE_COOKIE_PATH)
        return response


def _callback(
    request: Request,
    code: str | None,
    state: str | None,
    error: str | None,
    store: AuthStore | None,
) -> Response:
    if store is None:
        raise HTTPException(503, "authentication unavailable")
    if error or not code or not state:
        _audit(store, request=request, event_type="callback", outcome="deny")
        raise HTTPException(401, "authentication failed")
    if _rate_limited(store, "source", _source_ip(request), request):
        raise HTTPException(429, "too many requests")
    try:
        config = load_oidc_config()
        client = OIDCClient(config)
    except OIDCConfigError:
        _audit(store, request=request, event_type="callback", outcome="deny")
        raise HTTPException(503, "authentication unavailable")
    state_cookie = request.cookies.get(STATE_COOKIE, "")
    if not state_cookie or not constant_time_equals(state_cookie, state):
        _audit(store, request=request, event_type="callback", outcome="deny",
               detail="state_cookie_mismatch")
        raise HTTPException(401, "authentication failed")
    try:
        oidc_state = store.consume_oidc_state(state=state)
    except Exception:  # noqa: BLE001 - a storage outage must not look like invalid state
        _audit(store, request=request, event_type="callback", outcome="deny",
               detail="state_store_unavailable")
        raise HTTPException(503, "authentication unavailable") from None
    if oidc_state is None:
        _audit(store, request=request, event_type="callback", outcome="deny", detail="invalid_state")
        raise HTTPException(401, "authentication failed")
    try:
        tokens = client.exchange_code(
            code=code,
            redirect_uri=oidc_state.redirect_uri,
            code_verifier=oidc_state.code_verifier,
        )
        identity = client.verify_id_token(tokens["id_token"], nonce=oidc_state.nonce)
    except Exception:  # noqa: BLE001 - never echo token/provider errors
        _audit(store, request=request, event_type="callback", outcome="deny", detail="token_verification_failed")
        raise HTTPException(401, "authentication failed")
    if _subject_rate_limited(store, issuer=identity.issuer, subject=identity.subject, request=request):
        raise HTTPException(429, "too many requests")
    try:
        memberships = store.get_active_memberships(issuer=identity.issuer, subject=identity.subject)
    except Exception:  # noqa: BLE001 - a storage outage must not escape as 500
        _audit(store, request=request, event_type="callback", outcome="deny",
               issuer=identity.issuer, subject=identity.subject,
               detail="membership_store_unavailable")
        raise HTTPException(503, "authentication unavailable") from None
    if not memberships:
        _audit(store, request=request, event_type="callback", outcome="deny", issuer=identity.issuer,
               subject=identity.subject, detail="no_active_membership")
        raise HTTPException(403, "access denied")
    # Server-controlled mapping. Only durable memberships can choose tenant/roles;
    # requested_tenant is a lookup hint that must match one of the caller's
    # active memberships, otherwise login fails closed. An empty stored hint
    # (legacy rows) can never match a membership and fails closed too.
    if oidc_state.requested_tenant is not None:
        membership = next(
            (m for m in memberships if m["tenant_id"] == oidc_state.requested_tenant),
            None,
        )
        if membership is None:
            _audit(store, request=request, event_type="callback", outcome="deny",
                   issuer=identity.issuer, subject=identity.subject,
                   detail="requested_tenant_not_member")
            raise HTTPException(403, "access denied")
    else:
        membership = memberships[0]
    tenant_id = membership["tenant_id"]
    roles = membership["roles"]
    if not roles:
        _audit(store, request=request, event_type="callback", outcome="deny", issuer=identity.issuer,
               subject=identity.subject, tenant_id=tenant_id, detail="no_roles")
        raise HTTPException(403, "access denied")
    session_ttl = _session_ttl()
    principal = Principal(
        actor_id=identity.subject,
        tenant_id=tenant_id,
        roles=frozenset(roles),
        issuer=identity.issuer,
        authentication_method="oidc-authorization-code-pkce",
        expires_at=datetime.now(UTC) + timedelta(seconds=session_ttl),
        origin=Origin.EXTERNAL,
    )
    session_token = random_token(32)  # 256 bits
    csrf_token = random_token(32)
    try:
        store.create_session(
            session_token=session_token,
            csrf_token=csrf_token,
            principal=principal,
            expires_at=principal.expires_at,
        )
    except Exception:  # noqa: BLE001
        _audit(store, request=request, event_type="callback", outcome="deny",
               issuer=identity.issuer, subject=identity.subject, tenant_id=tenant_id)
        raise HTTPException(503, "authentication unavailable")
    _audit(store, request=request, event_type="callback", outcome="allow", issuer=identity.issuer,
           subject=identity.subject, tenant_id=tenant_id)
    response = RedirectResponse("/", status_code=302)
    _set_session_cookies(response, session_token, csrf_token, session_ttl)
    response.delete_cookie(STATE_COOKIE, path=STATE_COOKIE_PATH)
    return response


def _session_ttl() -> int:
    try:
        ttl = int(os.getenv("SEMATIK_SESSION_MAX_AGE", "3600"))
    except ValueError:
        ttl = 3600
    return min(max(ttl, 60), 86400)


def _set_session_cookies(response: Response, session_token: str, csrf_token: str, max_age: int) -> None:
    secure = _secure_cookie()
    response.set_cookie(
        SESSION_COOKIE,
        session_token,
        httponly=True,
        secure=secure,
        samesite="lax",
        path="/",
        max_age=max_age,
    )
    response.set_cookie(
        CSRF_COOKIE,
        csrf_token,
        httponly=False,
        secure=secure,
        samesite="lax",
        path="/",
        max_age=max_age,
    )


@router.get("/session")
def session(
    request: Request,
    store: Annotated[AuthStore | None, Depends(get_auth_store)] = None,
):
    if store is None:
        raise HTTPException(503, "authentication unavailable")
    session_token = request.cookies.get(SESSION_COOKIE, "")
    if not session_token:
        raise HTTPException(401, "authentication required")
    try:
        record = store.get_session(session_token=session_token)
    except Exception:  # noqa: BLE001 - storage failures fail closed
        raise HTTPException(503, "authentication unavailable") from None
    if record is None:
        raise HTTPException(401, "authentication required")
    return SessionInfo(
        actor_id=record.subject,
        tenant_id=record.tenant_id,
        issuer=record.issuer,
        roles=sorted(record.roles),
        expires_at=record.expires_at.isoformat(),
        authentication_method="oidc-authorization-code-pkce",
    )


@router.post("/logout")
def logout(
    request: Request,
    store: Annotated[AuthStore | None, Depends(get_auth_store)] = None,
):
    if store is None:
        raise HTTPException(503, "authentication unavailable")
    session_token = request.cookies.get(SESSION_COOKIE, "")
    if session_token:
        try:
            record = store.get_session(session_token=session_token)
        except Exception:  # noqa: BLE001 - storage failures fail closed
            _audit(store, request=request, event_type="logout", outcome="deny",
                   detail="logout_lookup_failed")
            raise HTTPException(503, "authentication unavailable") from None
        csrf = request.headers.get("X-CSRF-Token", "")
        if request.method in UNSAFE_METHODS and (
            not record or not csrf or not constant_time_equals(hash_token(csrf), record.csrf_token_hash)
        ):
            _audit(store, request=request, event_type="logout", outcome="deny", detail="csrf_failed",
                   tenant_id=record.tenant_id if record else None)
            raise HTTPException(403, "access denied")
        try:
            revoked = store.revoke_session(
                session_token=session_token,
                tenant_id=record.tenant_id if record else None,
            )
        except Exception:  # noqa: BLE001 - do not claim logout without server revocation
            _audit(store, request=request, event_type="logout", outcome="deny",
                   detail="logout_revoke_failed", tenant_id=record.tenant_id if record else None)
            raise HTTPException(503, "authentication unavailable") from None
        if not revoked:
            # The row was concurrently revoked or vanished between lookup and
            # revoke; do not claim a successful logout the store did not apply.
            _audit(store, request=request, event_type="logout", outcome="deny",
                   detail="logout_revoke_not_applied",
                   tenant_id=record.tenant_id if record else None)
            raise HTTPException(503, "authentication unavailable") from None
        _audit(store, request=request, event_type="logout", outcome="allow",
               issuer=record.issuer if record else None,
               subject=record.subject if record else None,
               tenant_id=record.tenant_id if record else None)
    else:
        # Idempotent logout: without a session cookie there is no server-side
        # state to revoke and no CSRF-protected mutation to forge. Audited so
        # the no-op is explicit rather than silent.
        _audit(store, request=request, event_type="logout", outcome="allow",
               detail="no_session")
    response = Response(status_code=204)
    response.delete_cookie(SESSION_COOKIE, path="/")
    response.delete_cookie(CSRF_COOKIE, path="/")
    response.delete_cookie(STATE_COOKIE, path=STATE_COOKIE_PATH)
    return response
