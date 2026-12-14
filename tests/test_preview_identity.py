from datetime import UTC, datetime, timedelta
import hashlib
import secrets

from api.preview_identity import configured_preview_provider
from sematik.access import authorize, ResourceScope


def configure(monkeypatch):
    key = secrets.token_urlsafe(32)
    monkeypatch.setenv("VERCEL_ENV", "preview")
    monkeypatch.setenv("SEMATIK_PREVIEW_OWNER_ENABLED", "1")
    monkeypatch.setenv("SEMATIK_PREVIEW_OWNER_SHA256", hashlib.sha256(key.encode()).hexdigest())
    monkeypatch.setenv("SEMATIK_PREVIEW_OWNER_EXPIRES", (datetime.now(UTC)+timedelta(hours=1)).isoformat())
    return key


def test_verified_key_has_only_project_scope(monkeypatch):
    key = configure(monkeypatch)
    provider = configured_preview_provider()
    principal = provider.verify(key)
    assert principal and principal.tenant_id == "sematik-preview"
    assert authorize(principal, "project:manage", ResourceScope(principal.tenant_id))
    assert not authorize(principal, "conversion:execute", ResourceScope(principal.tenant_id))
    assert not authorize(principal, "project:manage", ResourceScope("other"))
    assert provider.verify(secrets.token_urlsafe(32)) is None


def test_no_production_or_unconfigured_auth(monkeypatch):
    configure(monkeypatch)
    for env in ("production", "development", ""):
        monkeypatch.setenv("VERCEL_ENV", env)
        assert configured_preview_provider() is None
    monkeypatch.setenv("VERCEL_ENV", "preview")
    monkeypatch.delenv("SEMATIK_PREVIEW_OWNER_ENABLED")
    assert configured_preview_provider() is None


def test_expired_malformed_or_overlong_expiry_fails(monkeypatch):
    configure(monkeypatch)
    for expiry in ("bad", "2026-01-01T00:00:00", (datetime.now(UTC)-timedelta(seconds=1)).isoformat(), (datetime.now(UTC)+timedelta(days=8)).isoformat()):
        monkeypatch.setenv("SEMATIK_PREVIEW_OWNER_EXPIRES", expiry)
        assert configured_preview_provider() is None


def test_invalid_digest_fails(monkeypatch):
    configure(monkeypatch)
    monkeypatch.setenv("SEMATIK_PREVIEW_OWNER_SHA256", "bad")
    assert configured_preview_provider() is None
