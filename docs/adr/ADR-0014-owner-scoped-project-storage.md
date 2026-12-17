# ADR-0014: Owner-scoped server project snapshots

Status: Proposed; implementation and dedicated preview database prepared for
review. No accepted ADR is superseded. Owner directed server/storage work
and a new Vercel preview on 2026-12-13.

## Decision

Extend ADR-0013 with an authenticated snapshot API. Persist only the explicitly
submitted, validated project snapshot. Treat its original file digests and
extracted text as unverified claims. Neither storage nor authentication approves
a semantic assertion, authorizes conversion, or establishes original evidence.

- Reuse the existing authenticated Principal boundary. A new, narrow
  project_owner role permits project:manage only. No default identity provider,
  test-auth flag, caller-supplied tenant or implicit administrative role.
- Scope every SQL query by trusted issuer, tenant, actor and (where applicable)
  server-assigned project ID. Parameterize all values. Return metadata only in
  lists; require the current revision for update and deletion to prevent stale
  writes. Digest the canonical JSON representation and verify it on read.
- Bound incoming request bytes to 3 MiB, validate shape and source locators,
  reject unexpected fields and duplicate digests/locators. Keep responses
  non-cacheable and avoid echoing institutional data or database exceptions.
- Use SQLite only for explicit local operator configuration and tests, and
  PostgreSQL for hosted persistence. No automatic database creation or migration
  on request; no SQLite fallback on Vercel. Require verified TLS for PostgreSQL.
- Dedicated Neon Free preview database; isolate production configuration.
  No Git integration, production promotion, or client data upload authorized
  by this increment.

## Alternatives and limitations

Local project downloads remain usable without server identity. Browser storage
is not a substitute for a tenant boundary; serverless ephemeral files are not
durable. A shared database with application-level scoping is not equivalent
to database-enforced row-level security. Before real customer data is used:
review the authenticated identity provider and membership source; add database
least-privilege roles, independent isolation controls, quota and abuse limits,
retention/deletion and backup/restore policy, audit/observability, and secret
rotation procedures. Database delete is not physical erasure of backups.
Snapshot digest is not a signature or independent provenance verification.
No original PDFs, shared project access, version history, institutional-memory
approval, or conversion governance are introduced.

Cloud UI integration and authenticated deployment are subsequent gates. The
current hosted preview still serves the static UI. Do not enable existing
conversion routes for customer data on the strength of this change.

AI-Model: GPT-6.2
AI-Provider: OpenAI
AI-Role: Drafted
