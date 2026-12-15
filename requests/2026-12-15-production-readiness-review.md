# Independent cross-model review request — production readiness increment (2026-12-15)

AI-Model: Big Pickle (big-pickle) | AI-Provider: opencode | AI-Tool: OpenCode | AI-Role: Drafted
Exact model version is not exposed by this runtime.

**Drafting model:** Big Pickle (`big-pickle`, provider `opencode`).
**Required reviewer:** a genuinely different model, via `claude` or `codex` CLI, or an owner-provided reviewer.
**Review-Commit-SHA:** record the exact head SHA you inspect in your response and in `AGENT_ROSTER.md`.
**Disposition:** NOT a release authorization. Do not merge; the AI author stops at the review boundary.

## Context

This increment aims to make `BDBLabs/sematik` usable as a real multi-user product: browser authentication, tenant-scoped private documents, persistent projects, a user-facing UI, and reproducible Vercel deployment. `main` already contains merged PR #70 trusted-identity boundary. The development branch is `chatgpt/corpus-integration` (PR #74 draft). No production database, OIDC client, private bucket, or owner release authorization exists yet.

## Review scope

1. Governance and reconciliation: `STATUS.md`, `VERIFICATION.md`, `RISKS.md`, `DECISIONS.md`, `AGENT_ROSTER.md`, `docs/production/ACCEPTANCE_MATRIX.md`.
2. ADR-0016 through ADR-0021 in `docs/adr/`, read against `docs/PRODUCT_VISION.md`, `docs/ARCHITECTURE.md`, `docs/SPEC.md`, and existing ADRs 0001–0015.
3. Authentication boundary and OIDC flow: `api/auth.py`, `api/oidc.py`, `api/auth_routes.py`, `src/sematik/auth_store.py`, `tests/test_oidc.py`.
4. Private document lifecycle: `api/documents.py`, `src/sematik/document_store.py`, `tests/test_documents.py`.
5. Integration and operations: `api/main.py`, `vercel.json`, `scripts/migrate.py`, `migrations/0001_rls_postgres.sql`, `tests/test_operations.py`, `docs/production/*.md`.
6. UI: `ui/src/App.tsx`, `ui/src/auth.ts`, `ui/src/documents.ts`, `ui/src/components/{Workspace,SignIn,DocumentLibrary,Analysis}.tsx`, `ui/tests/*.test.mjs`.

## Questions for the reviewer

Answer each with a disposition (PASS / FINDING with severity BLOCKER / HIGH / MEDIUM / LOW / NOTE), and cite file:line where possible.

1. **Trust boundary:** Can any caller-supplied claim, query parameter, cookie, forwarded header, or project field choose tenant, role, actor, document owner, approval, or source-of-truth status? Is the ADR-0015 preview key correctly confined to preview and unable to establish production identity?
2. **OIDC correctness:** Are PKCE, state/nonce, redirect URI, signature/issuer/audience/expiry/nbf checks fail-closed? Are algorithm confusion, `alg=none`, JWKS poisoning, token echoing in errors/logs, and open-redirect paths handled? Is the requested-tenant behavior safe?
3. **Session security:** Are session tokens random, stored only hashed, expired/revoked on every request, and protected against CSRF on unsafe methods? Does logout actually revoke server-side? Are cookies `HttpOnly`, `Secure` outside local dev, `SameSite=Lax`, and scoped correctly?
4. **Tenant isolation / IDOR:** Can a principal read, search, download, retry, delete, or enumerate another tenant's or another actor's documents/projects/sessions? Is PostgreSQL RLS correctly set via transaction-local `app.tenant_id` on all request paths? Are membership lookups and audit events safe without tenant context?
5. **Document handling:** Are type/size/magic-byte validation, upload streaming cap, SHA-256 dedupe, private object keys, cleanup on failure, PDF parser exposure, retry, and revision checks sound? Are storage paths, bucket names, keys, SQL, and stack details absent from responses and logs?
6. **Migration safety:** Does `scripts/migrate.py` avoid per-request schema creation, support separate migration credentials, record checksums, and fail safely on drift? Do RLS policies fail closed if tenant context is unset?
7. **UI honesty and accessibility:** Are empty/loading/error states real rather than fabricated? Are candidates clearly unreviewed/non-authoritative? Is any control inert or misleading? Are auth tokens kept out of URL/localStorage?
8. **Deployment/ops:** Is Vercel static+API routing reproducible? Does the readiness probe disclose data or create per-request DB writes? Are generic errors and correlation IDs implemented without logging bodies, URLs, headers, or credentials? Does Deployment Protection remain a separate control and not an authorization claim?
9. **Gate honesty:** Are any gates in `docs/production/ACCEPTANCE_MATRIX.md` marked PASS without evidence? Are owner dependencies and release authorization correctly described as outstanding?
10. **Single highest-leverage next step:** Name one change that most improves production safety before owner-gated credentials are provisioned.

## Decision:

(Reviewer writes the disposition here. Include exact model/version/provider, exact reviewed commit SHA, commands run, and any evidence of failures. Do not mark production release authorized.)
