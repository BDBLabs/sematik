"""Explicit single-owner preview credential, never enabled in production."""
from __future__ import annotations

import hashlib
import hmac
import os
import re
from datetime import UTC, datetime

from sematik.access import Principal


class PreviewOwnerProvider:
    def __init__(self, digest: str, expiry: datetime):
        self.digest = digest
        self.expiry = expiry

    def verify(self, credential: str) -> Principal | None:
        if self.expiry <= datetime.now(UTC) or not re.fullmatch(r"[A-Za-z0-9_-]{43}", credential):
            return None
        if not hmac.compare_digest(hashlib.sha256(credential.encode("ascii")).hexdigest(), self.digest):
            return None
        return Principal("preview-owner", "sematik-preview", frozenset({"project_owner"}),
                         "sematik:preview-owner:v1", "expiring-preview-key", self.expiry,
                         frozenset({"project:manage"}))


def configured_preview_provider() -> PreviewOwnerProvider | None:
    if os.getenv("VERCEL_ENV") != "preview" or os.getenv("SEMATIK_PREVIEW_OWNER_ENABLED") != "1":
        return None
    digest = os.getenv("SEMATIK_PREVIEW_OWNER_SHA256", "")
    if not re.fullmatch(r"[a-f0-9]{64}", digest):
        return None
    try:
        expiry = datetime.fromisoformat(os.environ["SEMATIK_PREVIEW_OWNER_EXPIRES"])
        now = datetime.now(UTC)
        if expiry.tzinfo is None or expiry <= now or (expiry-now).total_seconds() > 7*86400:
            return None
    except (ValueError, KeyError):
        return None
    return PreviewOwnerProvider(digest, expiry)
