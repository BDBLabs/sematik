"""Fail-closed FastAPI authentication boundary.

Production uses verified OIDC sessions or an explicitly configured provider.
Tests inject a verifier through FastAPI dependency overrides; no environment
flag enables test credentials.
"""

from __future__ import annotations

import logging
import re
import uuid
from datetime import UTC, datetime
from typing import Annotated, NoReturn, Protocol

from fastapi import Depends, HTTPException, Request

from sematik.access import Origin, Principal, ResourceScope, authorize
from sematik.auth_store import (
    AuthStore,
    configurable_session_auth,
    constant_time_equals,
    hash_token,
)

_LOG = logging.getLogger("sematik.authorization")
_BEARER = re.compile(r"Bearer ([A-Za-z0-9._~+/-]+=*)\Z", re.IGNORECASE)


class IdentityProvider(Protocol):
    def verify(self, credential: str) -> Principal | None:
        """Validate credential cryptographically or against a trusted store."""


def get_identity_provider() -> IdentityProvider | None:
    """Only explicitly configured, expiring preview owner access is supported."""
    from api.preview_identity import configured_preview_provider
    return configured_preview_provider()


def _audit(request: Request, *, result: str, reason: str,
           principal: Principal | None = None) -> None:
    # A server-generated ID prevents caller-supplied log-injection identifiers.
    request_id = getattr(request.state, "request_id", None)
    if request_id is None:
        request_id = uuid.uuid4().hex
        request.state.request_id = request_id
    _LOG.info(
        "authorization request_id=%s method=%s path=%s actor=%r tenant=%r result=%s reason=%s",
        request_id, request.method, getattr(request.scope.get("route"), "path", "<unmatched>"),
        principal.actor_id if principal else "-",
        principal.tenant_id if principal else "-", result, reason,
    )


def get_session_auth_store() -> AuthStore | None:
    return configurable_session_auth()


def _session_principal(request: Request, store: AuthStore | None) -> Principal | None:
    from api.auth_routes import SESSION_COOKIE, UNSAFE_METHODS

    token = request.cookies.get(SESSION_COOKIE, "")
    if not token:
        return None
    if store is None:
        _audit(request, result="deny", reason="session_unavailable")
        raise HTTPException(401, "authentication required", headers={"WWW-Authenticate": "Bearer"})

    def denied(reason: str) -> NoReturn:
        _audit(request, result="deny", reason=reason)
        raise HTTPException(401, "authentication required", headers={"WWW-Authenticate": "Bearer"})

    def check_csrf(record) -> None:
        if request.method in UNSAFE_METHODS:
            csrf = request.headers.get("X-CSRF-Token", "")
            if not csrf or not constant_time_equals(hash_token(csrf), record.csrf_token_hash):
                _audit(request, result="deny", reason="csrf_failed")
                raise HTTPException(403, "access denied")
    try:
        record = store.get_session(session_token=token)
    except Exception:  # noqa: BLE001 - a storage outage must not look like invalid auth
        _audit(request, result="deny", reason="session_store_unavailable")
        raise HTTPException(503, "authentication unavailable") from None
    if record is None:
        denied("session_invalid_or_expired")
    check_csrf(record)
    principal = Principal(
        actor_id=record.subject,
        tenant_id=record.tenant_id,
        roles=frozenset(record.roles),
        issuer=record.issuer,
        authentication_method="oidc-session",
        expires_at=record.expires_at,
        origin=Origin.EXTERNAL,
    )
    request.state.session_tenant_id = record.tenant_id
    return principal


def authenticated_principal(
    request: Request,
    provider: Annotated[IdentityProvider | None, Depends(get_identity_provider)],
    session_store: Annotated[AuthStore | None, Depends(get_session_auth_store)] = None,
) -> Principal:
    match = _BEARER.fullmatch(request.headers.get("authorization", ""))
    if match is not None:
        if provider is None:
            _audit(request, result="deny", reason="provider_unconfigured")
            raise HTTPException(503, "authentication unavailable")
        try:
            principal = provider.verify(match.group(1))
        except Exception:  # noqa: BLE001 - an untrusted provider failure must deny generically
            _audit(request, result="deny", reason="credential_verification_failed")
            raise HTTPException(401, "authentication required", headers={"WWW-Authenticate": "Bearer"}) from None
        if principal is None or not isinstance(principal, Principal):
            _audit(request, result="deny", reason="credential_verification_failed")
            raise HTTPException(401, "authentication required", headers={"WWW-Authenticate": "Bearer"})
        # A verified identity still needs role, tenant, issuer, expiry and origin.
        if not principal.actor_id or not principal.tenant_id or not principal.issuer or not principal.authentication_method:
            _audit(request, result="deny", reason="identity_incomplete")
            raise HTTPException(401, "authentication required", headers={"WWW-Authenticate": "Bearer"})
        if principal.expires_at.tzinfo is None or principal.expires_at <= datetime.now(UTC):
            _audit(request, result="deny", reason="credential_expired")
            raise HTTPException(401, "authentication required", headers={"WWW-Authenticate": "Bearer"})
        request.state.principal = principal
        return principal
    principal = _session_principal(request, session_store)
    if principal is not None:
        request.state.principal = principal
        return principal
    if provider is None:
        _audit(request, result="deny", reason="provider_unconfigured")
        raise HTTPException(503, "authentication unavailable")
    _audit(request, result="deny", reason="credential_missing_or_invalid")
    raise HTTPException(401, "authentication required", headers={"WWW-Authenticate": "Bearer"})


def require_action(action: str):
    """FastAPI dependency enforcing a permission for the principal's tenant.

    Routes with stored resources must additionally check the resource's tenant
    after trusted lookup. PR 1 contains no tenant-owned resource endpoints.
    """
    def check(request: Request,
              principal: Annotated[Principal, Depends(authenticated_principal)]) -> Principal:
        if not authorize(principal, action, ResourceScope(principal.tenant_id)):
            _audit(request, result="deny", reason="permission_or_identity", principal=principal)
            raise HTTPException(403, "access denied")
        _audit(request, result="allow", reason=action, principal=principal)
        return principal

    return check


def authorize_resource(request: Request, principal: Principal, action: str,
                       resource: ResourceScope) -> None:
    if not authorize(principal, action, resource):
        _audit(request, result="deny", reason="resource_scope", principal=principal)
        # Hide whether a different tenant's resource exists.
        raise HTTPException(404, "not found")
    _audit(request, result="allow", reason=action, principal=principal)
