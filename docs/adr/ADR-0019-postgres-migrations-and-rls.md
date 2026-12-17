# ADR-0019: Controlled PostgreSQL migrations and tenant isolation

Status: Proposed.

## Context

Project snapshots already use parameterized PostgreSQL/SQLite storage with issuer/tenant/actor scoping and revision checks. Preview Neon configuration is preview-scoped. Production requires controlled schema changes, least privilege and defense beyond application filtering.

## Decision

1. Schema changes are version-controlled, operator-run migrations with a ledger and checksum. No request path creates tables.
2. Migration credentials are distinct from application credentials where the provider permits it. Application connections require TLS with full verification; pooling uses the provider's pooled endpoint.
3. Tenant-scoped tables enable PostgreSQL row-level security with a transaction-local `app.tenant_id` set from the authenticated principal via parameterized `set_config`. Application filtering remains in place as a second layer.
4. Tenant-aware indexes cover `(tenant_id, actor_id, updated_at)` and `(issuer, tenant_id, actor_id, id)` patterns. Revision checks and digests protect concurrency and integrity.
5. Preview and production databases are separate. Preview data is synthetic; no preview promotion without explicit migration and owner approval.
6. Backup retention is documented truthfully: deleting a row does not erase backups or historical copies.

## Consequences

- Tenant-isolation acceptance requires actual two-tenant database operations, not only unit tests.
- Production database and credentials remain an owner dependency (R-02).
- RLS must be verified on every store that opens PostgreSQL connections.

AI-Model: Big Pickle (big-pickle) | AI-Provider: opencode | AI-Tool: OpenCode | AI-Role: Drafted
