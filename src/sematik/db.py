"""Shared PostgreSQL connection safeguards."""

from __future__ import annotations

import os


def postgres_sslrootcert() -> str:
    """Return the trusted CA bundle; defaults to certifi's public roots.

    A deployment or test environment may point at a private CA bundle while
    retaining full certificate and hostname verification (``sslmode=verify-full``).
    """
    configured = os.getenv("SEMATIK_DATABASE_SSLROOTCERT", "").strip()
    if configured:
        return configured
    import certifi

    return certifi.where()
