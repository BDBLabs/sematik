# AI-Model: Big Pickle (big-pickle)
# AI-Provider: opencode
# AI-Tool: OpenCode subagent
# AI-Role: Author
# Note: exact model version unavailable.

"""Generic OIDC authorization-code + PKCE helpers.

This module handles protocol/config validation and token verification.
It does not grant tenant or role authority; that comes from the durable
membership store.
"""

from __future__ import annotations

import base64
import hashlib
import os
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlencode, urlsplit

import httpx
import jwt
from jwt import PyJWKSet

from sematik.auth_store import random_token

ALLOWED_ALGS = {"RS256", "RS384", "RS512", "ES256", "ES384", "ES512"}
LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "::1"}


class OIDCConfigError(ValueError):
    pass


@dataclass(frozen=True)
class OIDCConfig:
    issuer: str
    client_id: str
    audience: str
    redirect_uri: str | None
    scopes: str
    discovery: bool
    authorization_endpoint: str | None
    token_endpoint: str | None
    jwks_uri: str | None

    @property
    def authorization_url(self) -> str | None:
        return self.authorization_endpoint

    @property
    def token_url(self) -> str | None:
        return self.token_endpoint


@dataclass(frozen=True)
class OIDCMetadata:
    issuer: str
    authorization_endpoint: str
    token_endpoint: str
    jwks_uri: str


@dataclass(frozen=True)
class VerifiedOIDCIdentity:
    issuer: str
    subject: str
    nonce: str | None
    claims: dict[str, Any]


def _required_env(name: str) -> str:
    value = os.getenv(name, "").strip()
    if not value:
        raise OIDCConfigError("oidc config missing")
    return value


def _split_http_url(value: str):
    try:
        parsed = urlsplit(value)
    except ValueError:
        return None
    if not parsed.hostname or parsed.username is not None or parsed.password is not None:
        return None
    return parsed


def _valid_issuer_url(value: str) -> bool:
    # urlsplit treats a bare trailing "?" or "#" as an empty query/fragment,
    # so reject both characters at the raw-string level. Issuers may carry a
    # path (e.g. https://idp.example/tenant1); query/fragment smuggling is
    # the only structural rejection beyond https.
    if "?" in value or "#" in value:
        return False
    parsed = _split_http_url(value)
    return (
        parsed is not None
        and parsed.scheme == "https"
        and not parsed.query
        and not parsed.fragment
    )


def _valid_endpoint_url(value: str) -> bool:
    # Endpoint metadata must not carry a query: build_authorization_url
    # appends "?state=..." and a pre-existing query would corrupt the URL.
    # Loopback http is allowed for local development and tests even when
    # SEMATIK_ENV=production; every non-loopback endpoint must be https.
    if "?" in value:
        return False
    parsed = _split_http_url(value)
    if parsed is None or parsed.fragment:
        return False
    if parsed.scheme == "https":
        return True
    return parsed.scheme == "http" and parsed.hostname in LOOPBACK_HOSTS


def _valid_redirect_uri(value: str) -> bool:
    return _valid_endpoint_url(value)


def load_oidc_config() -> OIDCConfig:
    issuer = _required_env("SEMATIK_OIDC_ISSUER")
    if not _valid_issuer_url(issuer):
        raise OIDCConfigError("oidc config invalid")
    client_id = _required_env("SEMATIK_OIDC_CLIENT_ID")
    audience = _required_env("SEMATIK_OIDC_AUDIENCE")
    scopes = os.getenv("SEMATIK_OIDC_SCOPES", "openid profile email").strip() or "openid profile email"
    discovery = os.getenv("SEMATIK_OIDC_DISCOVERY", "true").strip().lower() not in {"0", "false", "no"}
    redirect_uri = os.getenv("SEMATIK_OIDC_REDIRECT_URI", "").strip() or None
    if redirect_uri and not _valid_redirect_uri(redirect_uri):
        raise OIDCConfigError("oidc config invalid")
    authorization_endpoint = os.getenv("SEMATIK_OIDC_AUTHORIZATION_URL", "").strip() or None
    token_endpoint = os.getenv("SEMATIK_OIDC_TOKEN_URL", "").strip() or None
    jwks_uri = os.getenv("SEMATIK_OIDC_JWKS_URL", "").strip() or None
    for endpoint in (authorization_endpoint, token_endpoint, jwks_uri):
        if endpoint and not _valid_endpoint_url(endpoint):
            raise OIDCConfigError("oidc config invalid")
    if not discovery and not (authorization_endpoint and token_endpoint and jwks_uri):
        raise OIDCConfigError("oidc config missing")
    return OIDCConfig(
        issuer=issuer.rstrip("/"),
        client_id=client_id,
        audience=audience,
        redirect_uri=redirect_uri,
        scopes=scopes,
        discovery=discovery,
        authorization_endpoint=authorization_endpoint,
        token_endpoint=token_endpoint,
        jwks_uri=jwks_uri,
    )


class OIDCClient:
    def __init__(self, config: OIDCConfig, *, transport: httpx.BaseTransport | None = None):
        self.config = config
        self._transport = transport
        self._metadata: OIDCMetadata | None = None
        self._jwks: PyJWKSet | None = None

    def _http_client(self) -> httpx.Client:
        return httpx.Client(timeout=10.0, transport=self._transport, follow_redirects=False)

    def metadata(self) -> OIDCMetadata:
        if self._metadata is not None:
            return self._metadata
        if not self.config.discovery:
            assert self.config.authorization_endpoint and self.config.token_endpoint and self.config.jwks_uri
            metadata = OIDCMetadata(
                issuer=self.config.issuer,
                authorization_endpoint=self.config.authorization_endpoint,
                token_endpoint=self.config.token_endpoint,
                jwks_uri=self.config.jwks_uri,
            )
        else:
            url = f"{self.config.issuer}/.well-known/openid-configuration"
            with self._http_client() as client:
                response = client.get(url, headers={"Accept": "application/json"})
                response.raise_for_status()
                data = response.json()
            metadata = OIDCMetadata(
                issuer=str(data["issuer"]).rstrip("/"),
                authorization_endpoint=str(data["authorization_endpoint"]),
                token_endpoint=str(data["token_endpoint"]),
                jwks_uri=str(data["jwks_uri"]),
            )
        if metadata.issuer != self.config.issuer:
            raise OIDCConfigError("oidc metadata invalid")
        for value in (
            metadata.authorization_endpoint,
            metadata.token_endpoint,
            metadata.jwks_uri,
        ):
            if not _valid_endpoint_url(value):
                raise OIDCConfigError("oidc metadata invalid")
        self._metadata = metadata
        return metadata

    def build_authorization_url(self, *, redirect_uri: str, state: str, nonce: str, code_challenge: str) -> str:
        meta = self.metadata()
        query = urlencode(
            {
                "response_type": "code",
                "client_id": self.config.client_id,
                "redirect_uri": redirect_uri,
                "scope": self.config.scopes,
                "state": state,
                "nonce": nonce,
                "code_challenge": code_challenge,
                "code_challenge_method": "S256",
            }
        )
        return f"{meta.authorization_endpoint}?{query}"

    def exchange_code(self, *, code: str, redirect_uri: str, code_verifier: str) -> dict[str, Any]:
        meta = self.metadata()
        data = {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": redirect_uri,
            "client_id": self.config.client_id,
            "code_verifier": code_verifier,
        }
        with self._http_client() as client:
            response = client.post(
                meta.token_endpoint,
                data=data,
                headers={"Accept": "application/json", "Content-Type": "application/x-www-form-urlencoded"},
            )
            response.raise_for_status()
            payload = response.json()
        if not isinstance(payload, dict) or "id_token" not in payload:
            raise ValueError("token response invalid")
        return payload

    def _jwks_set(self) -> PyJWKSet:
        if self._jwks is None:
            meta = self.metadata()
            with self._http_client() as client:
                response = client.get(meta.jwks_uri, headers={"Accept": "application/json"})
                response.raise_for_status()
                self._jwks = PyJWKSet.from_dict(response.json())
            if not self._jwks.keys:
                raise ValueError("jwks empty")
        return self._jwks

    def verify_id_token(self, id_token: str, *, nonce: str) -> VerifiedOIDCIdentity:
        if not isinstance(id_token, str) or not id_token:
            raise ValueError("id_token missing")
        header = jwt.get_unverified_header(id_token)
        alg = header.get("alg")
        if alg not in ALLOWED_ALGS:
            raise ValueError("id_token alg not allowed")
        kid = header.get("kid")
        if not isinstance(kid, str) or not kid:
            raise ValueError("id_token kid missing")
        keys = [key for key in self._jwks_set().keys if key.key_id == kid]
        if not keys:
            raise ValueError("signing key not found")
        signing_key = keys[0]
        claims = jwt.decode(
            id_token,
            signing_key.key,
            algorithms=sorted(ALLOWED_ALGS),
            audience=self.config.audience,
            issuer=self.config.issuer,
            options={
                "require": ["exp", "iat", "iss", "aud", "sub"],
                "verify_signature": True,
                "verify_exp": True,
                "verify_nbf": True,
                "verify_iat": True,
                "verify_aud": True,
                "verify_iss": True,
            },
        )
        subject = claims.get("sub")
        if not isinstance(subject, str) or not subject:
            raise ValueError("id_token subject missing")
        aud = claims.get("aud")
        azp = claims.get("azp")
        # Policy choice (stricter than the OIDC core requirement): any
        # presented azp must identify this client, even for single-audience
        # tokens. The multi-audience check is subsumed by this one but kept
        # to make the core-protocol requirement explicit.
        if isinstance(aud, list) and len(aud) > 1 and azp != self.config.client_id:
            raise ValueError("id_token azp mismatch")
        if azp is not None and azp != self.config.client_id:
            raise ValueError("id_token azp mismatch")
        token_nonce = claims.get("nonce")
        if token_nonce != nonce:
            raise ValueError("id_token nonce mismatch")
        return VerifiedOIDCIdentity(
            issuer=str(claims["iss"]).rstrip("/"),
            subject=subject,
            nonce=token_nonce if isinstance(token_nonce, str) else None,
            claims=claims,
        )


def pkce_challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")


def generate_pkce_verifier() -> str:
    # RFC 7636 allows 43-128 chars from the unreserved set; token_urlsafe is fine.
    return random_token(64)


def generate_nonce() -> str:
    return random_token(24)


def generate_state() -> str:
    return random_token(24)
