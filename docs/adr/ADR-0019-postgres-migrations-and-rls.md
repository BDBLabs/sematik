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
- Implementation note (2026-12-23, review notes N2 / R-14): `migrations/0001_rls_postgres.sql` now enables and forces RLS on all 8 tables with narrow pre-auth lookup policies keyed by server-set transaction-local GUCs (`app.tenant_id`, `app.auth_issuer`/`app.auth_subject`, `app.session_digest`, `app.oidc_state_hash`, `app.rate_limit_scope`/`app.rate_limit_key`, `app.auth_event_scope=global`). The policy definitions were rewritten during review before any production database existed; a development database that applied the earlier checksum retains the old policies and fails drift checks, so it must be recreated or have policies replaced manually. Fresh databases get the new policies. Verified on disposable PostgreSQL 16 with non-superuser roles and `sslmode=verify-full` (`tests/test_postgres_rls.py`).

AI-Model: Big Pickle (big-pickle) | AI-Provider: opencode | AI-Tool: OpenCode | AI-Role: Drafted
AI-Model: DeepSeek V4.1 Flash 1214 Free (deepseek-v4.1-flash-free) (2026-12-23 implementation note) | AI-Provider: opencode | AI-Tool: OpenCode | AI-Role: Author
