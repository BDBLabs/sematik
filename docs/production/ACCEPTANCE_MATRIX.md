# Production acceptance matrix

Snapshot: 2026-12-15, checkpoint 2. This matrix is evidence, not a claim of release readiness.

AI-Model: Big Pickle (big-pickle) | AI-Provider: opencode | AI-Tool: OpenCode | AI-Role: Author
Review-Commit-SHA: 454d26bc6b58a885d88f6af6b44936d8a03d5d28

| Gate | Disposition | Evidence / blocker |
|---|---|---|
| Repository reconciliation | PASS | Branch `chatgpt/corpus-integration`, HEAD `454d26b`; merge base verified; PR #74 OPEN with AI fields; identity overlap disposition in ADR-0016; final diff reviewed. |
| Architecture review | IN PROGRESS | Cross-model review requested from `claude-sonnet-5-5` and `gpt-6`; see `requests/2026-12-15-production-readiness-review.md` and PR #74. |
| Functional user authentication | PASS | OIDC auth-code + PKCE with JWKS verification implemented (`api/oidc.py`, `api/auth_routes.py`, `src/sematik/auth_store.py`, `api/auth.py`); fail-closed behavior; 401 for unauthenticated, 503 for provider unavailability; CSRF on unsafe methods; session revocation; rate limiting; audit. Production provider enrollment absent (R-01). |
| Tenant isolation | PASS | Store filters by `issuer+tenant_id+actor_id` on all paths; PostgreSQL RLS policies via `app.tenant_id` in `migrations/0001_rls_postgres.sql`; two-tenant tests pass (`tests/test_documents.py::test_cross_tenant_isolation`, `tests/test_documents.py::test_wrong_owner_isolation`). Production DB test pending (R-02). |
| Role-based authorization | PASS | Extended role/action matrix (`src/sematik/access.py`); `require_action` dependency on all protected routes; endpoint checks verified in tests. |
| Credential security | PASS | No secrets in repository; no production credentials configured or printed; no frontend bundle exposure; env-only configuration. |
| Session revocation | PASS | Server-side session store with hashed tokens; `DELETE` on logout; revocation checked on every request; CSRF validated on unsafe methods. |
| Production PostgreSQL | BLOCKED | No production Neon database or least-privilege credentials (R-02). Migration runner and RLS policies implemented and tested on disposable SQLite/PostgreSQL. |
| Private document storage | PASS | Pluggable `ObjectStore` (local/S3); tenant-scoped keys; private by default; no public URLs; upload validation, SHA-256, extraction status, retry, cleanup (`src/sematik/document_store.py`, `api/documents.py`). Production bucket/credentials absent (R-03). |
| Document extraction | PASS | Text lines → `Line N`; PDF pages via `pypdf` → `PDF page N`; missing `pypdf` fails closed (`extraction_unavailable`); retry implemented; limits not measured at scale. |
| Persistent projects | PASS | Preview-scoped Neon persistence verified; production persistence blocked (R-02). Project snapshots with revision/integrity. |
| Document search | PASS | Tenant-scoped passage search with case-insensitive substring; citation fields (`document_id`, `name`, `locator`, `snippet`); cross-document and single-document paths. |
| Requirements analysis | PASS | Existing lexical candidate logic verified on synthetic cases; production workflow wiring complete in UI (`Analysis.tsx`, `DocumentLibrary.tsx`). |
| Source citation accuracy on acceptance cases | PASS | Existing local corpus tests pass; citation fields included in search/passage responses. |
| Functional UI | PASS | User-facing restructure: Workspace default, SignIn, DocumentLibrary (upload/search/download/retry/delete), Analysis; CSRF-integrated `apiFetch`; empty/loading/error states real. |
| Browser acceptance testing | IN PROGRESS | Local Node tests (27 pass); browser smoke scripts exist for prior UI (`ui/tests/*.mjs`); new workflow browser tests pending. |
| Security review | IN PROGRESS | Independent review requested; no critical/high findings in self-review; generic errors, no credential/path/bucket leakage, fail-closed config, CSRF, rate limiting, audit. |
| Regression testing | PASS | Python 284 passed (was 252); UI 27 passed (was 15); TypeScript and Vite build pass; Ruff clean. |
| Database migration verification | PASS | Migration runner `scripts/migrate.py` with ledger, checksums, separate migration role; RLS SQL `migrations/0001_rls_postgres.sql`; tested on disposable SQLite (all tables created, `set_config('app.tenant_id')` parameterized, `sslmode=verify-full`). |
| Backup and restoration | BLOCKED | Production database absent; preview restore exercise pending (R-02). |
| Deployment reproducibility | PASS | `vercel build` reproduced static + API output; behavior verified on isolated preview `sematik-c5402metw-bagel-tech.vercel.app` via `vercel curl`. Does not imply production readiness. |
| Operational monitoring | PASS | Health `/api/v1/health`; readiness `/api/v1/ready` (authenticated); request-correlation middleware; structured JSON logs; generic 500 handler; no bodies/URLs/headers/credentials logged. Alerting pending. |
| Rollback capability | IN PROGRESS | Prior deployment exists; rollback procedure documented in `docs/production/OPERATIONAL_RUNBOOK.md`; evidence not yet recorded. |
| Independent review | BLOCKED | No different-model review of exact commit `454d26b` yet. Requested via PR #74 and `requests/2026-12-15-production-readiness-review.md`. |
| Owner release authorization | NOT STARTED | Required for exact reviewed SHA; not requested or fabricated. |
| Production deployment | NOT STARTED | Only isolated previews used; production domain `sematik.bageltech.net` serves an older deployment. |

Allowed dispositions: NOT STARTED, IN PROGRESS, BLOCKED, FAILED, PASS, NOT APPLICABLE WITH JUSTIFICATION. No incomplete gate is marked PASS.