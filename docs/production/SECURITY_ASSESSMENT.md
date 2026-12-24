# Security and privacy assessment

Status: DRAFT — independent code review of `9f55cfd` completed with no unresolved BLOCKER/HIGH; review 1 findings remediated; production security acceptance is NOT granted. Critical owner dependencies (R-01, R-02, R-03) and owner release authorization remain open.

AI-Model: Big Pickle (big-pickle) (original draft) | AI-Provider: opencode | AI-Tool: OpenCode | AI-Role: Author
AI-Model: DeepSeek V4.1 Flash 1214 Free (deepseek-v4.1-flash-free) (2026-12-23 update) | AI-Provider: opencode | AI-Tool: OpenCode | AI-Role: Author

## Independent review record

- **Review 1** — Flint v1.1 (`recursive/flint-v1.1`, provider `vercel`, tool OpenCode subagent; genuinely different model from authors Big Pickle and DeepSeek V4.1 Flash), exact commit `e4e3d32fa2b49bd3a1fc2b96a7140f96326f14dc`: verdict FINDING (BLOCKER) + HIGH/MEDIUM/LOW findings. Report: `docs/production/reviews/2026-12-23-e4e3d32-flint-v1.1.md`.
- **Re-review** — Flint v1.1, exact commit `9f55cfd047382995d0e5d4044551c47c69cbaebc`: verdict **PASS**, no unresolved BLOCKER or HIGH. Reviewer independently ran `python3 -m pytest tests -q` (294 passed, 4 skipped), `tests/test_postgres_rls.py` (4 passed on disposable PostgreSQL 16), Ruff (all checks passed), and psycopg inspection of `pg_policies`/RLS behavior. Report: `docs/production/reviews/2026-12-23-9f55cfd-flint-v1.1.md`.
- **Docs-only delta** — governance/evidence update commit submitted for final-head confirmation; confirmation recorded in PR #74.

## Scope reviewed

- Authentication bypass / authorization bypass / cross-tenant access / IDOR
- SQL injection, path traversal, SSRF, XSS, CSRF
- Malicious file uploads, PDF parser exposure, resource exhaustion
- Credential exposure in code, bundles, logs, URLs or command-line arguments
- Authentication event auditing, generic errors, login abuse protection, session revocation
- Prompt injection and untrusted document/model output handling; no unauthorized provider egress
- Unsafe deletion/retention claims, confidential logging
- Vercel Deployment Protection vs application identity separation

## Current design controls (verified at 9f55cfd)

- Fail-closed identity boundary remains when no provider is configured; OIDC authorization-code + PKCE with strict JWKS signature/issuer/audience/expiry/nonce checks, required `kid`, generic errors, and explicit production redirect URI (Host-derived only in local/dev).
- Preview owner key is gated to Vercel preview, explicit enable flag, short expiry and SHA-256 digest verification; it is not enabled in production.
- Server-controlled membership and roles; role change/deactivation revokes existing sessions in that tenant; hashed server sessions; CSRF `X-CSRF-Token` required on unsafe methods; logout revokes server-side; rate-limit store failures return 503 (never allow).
- Document handling: private object storage (local/S3 with SSE and no public ACL), server-generated keys, type/size/magic-byte/UTF-8 validation, streaming upload cap, SHA-256 dedupe, extraction caps (`MAX_PDF_PAGES=500`, `MAX_EXTRACTED_CHARS=2_000_000`, `MAX_TEXT_PASSAGES=20_000`), escaped LIKE wildcards, generic duplicate 409 (no document ID), metadata-first deletion with best-effort object cleanup (documented orphan tradeoff R-13), `no-store` responses and generic errors throughout document APIs.
- PostgreSQL: parameterized queries; `ENABLE` + `FORCE ROW LEVEL SECURITY` on all 8 tables with narrow pre-auth policies keyed by server-set transaction-local GUCs; every store path sets context; unset/empty context fails closed; verified by real two-tenant PostgreSQL 16 tests with NOSUPERUSER NOBYPASSRLS roles and `sslmode=verify-full`. Production database verification blocked by R-02; migration rewrite caveat documented as R-14.
- Conversion outputs and corpus findings remain candidates; no automatic source-of-truth declaration, approval or governed investigation; caller-supplied approval fields remain ungoverned (F-05/R-11).
- Errors: generic 500 with `Cache-Control: no-store` and `X-Request-ID`; request-correlation middleware; structured JSON access logs contain no bodies, URLs, headers or credentials; readiness is authenticated, data-free and read-only.
- Vercel Deployment Protection remains enabled (plain `curl` to preview returns 302); authorized `vercel curl --scope bagel-tech` is the only protected-preview verification mechanism; application authorization is enforced independently.

## Findings register

| ID | Severity | Finding | Owner disposition | Remediation / review |
|---|---|---|---|---|
| F-01 | Critical | No production identity provider enrolled; production authentication cannot be activated. | Owner action required (R-01) | Fail-closed until configured. |
| F-02 | Critical | No production database or least-privilege credentials. | Owner action required (R-02) | Fail-closed for production persistence. |
| F-03 | Critical | No approved private object storage. | Owner action required (R-03) | No production uploads. |
| F-04 | High | Prior Vercel automation bypass credential needs review and retirement if unnecessary. | Partial: `vercel env ls` shows no bypass/authentication/storage/OIDC variable names; project Deployment Protection remains enabled (plain curl 302 observed) | No new bypass created or used; `vercel curl` CLI authorization is the only protected-preview mechanism. Full Vercel setting audit remains for owner/reviewer with Vercel access. |
| F-05 | High | Caller-supplied approval fields in conversion routes are not governed Control-plane approvals. | Documented limitation (R-11) | Expose conversion as advanced workflow; no production authority claim. |
| F-06 | BLOCKER | RLS migration required `app.tenant_id` on every query, but auth membership/session/OIDC-state/rate-limit/audit paths and ProjectStore never set it (or lacked tenant support), breaking PostgreSQL login, session auth and project queries; no real PostgreSQL RLS test existed. | Remediated in `9f55cfd` | Transaction-local `app.*` GUC wiring in `AuthStore`/`ProjectStore`; FORCE RLS + narrow pre-auth policies; `tests/test_postgres_rls.py` (4 passed on PostgreSQL 16 with non-superuser roles); re-review RESOLVED. |
| F-07 | HIGH | RLS policies unusable on auth/project paths, so tenant-isolation/migration claims were not backed by real PostgreSQL execution (review Q6; same root cause as F-06). | Remediated in `9f55cfd` | Same remediation and real PostgreSQL verification; acceptance matrix corrected. Re-review RESOLVED. |
| F-08 | MEDIUM | Rate-limiter store errors failed open (`return True`). | Remediated in `9f55cfd` | `_rate_limited` raises 503 `authentication unavailable`; test `test_rate_limit_store_failure_denies_with_503`. Re-review RESOLVED. |
| F-09 | MEDIUM | Unbounded PDF/text extraction allowed resource exhaustion. | Remediated in `9f55cfd` | Caps on pages/chars/passages fail closed with cleanup; tests added; residual scale/load risk R-06; rejection semantics R-15 (review note N3). |
| F-10 | MEDIUM | Delete flow coupled metadata and object removal, risking rolled-back metadata after partial object deletion. | Remediated as metadata-first tradeoff in `9f55cfd` | Metadata/passages commit first; object removal best-effort (swallows errors after commit); scope/revision guard prevents stale/cross-tenant object deletion; test added. Residual orphan-object risk R-13 (review note N1). |
| F-11 | MEDIUM | `storage` (boto3) extra missing from Vercel/Docker build; S3 backend and readiness could fail. | Remediated in `9f55cfd` | `.[api,postgres,storage]` installed; preview build Ready; readiness imports boto3 and fails closed if missing. Re-review RESOLVED. |
| F-12 | MEDIUM | CORS `allow_headers` omitted `X-CSRF-Token`, breaking cross-origin dev unsafe calls. | Remediated in `9f55cfd` | Header added; `test_cors_is_explicit` asserts preflight allows it. Re-review RESOLVED. |
| F-13 | MEDIUM | Acceptance matrix cited non-existent test IDs, overstated RLS verification and marked monitoring PASS while alerting pending. | Remediated in docs commit | Matrix rewritten with real test names/evidence; monitoring IN PROGRESS; review reports recorded. |
| F-14 | LOW | OIDC `kid` was optional and could select any JWKS key. | Remediated in `9f55cfd` | Non-empty `kid` required; test `test_missing_kid_is_denied`. Re-review RESOLVED. |
| F-15 | LOW | Production redirect URI could be derived from caller-controlled Host header. | Remediated in `9f55cfd` | Explicit `SEMATIK_OIDC_REDIRECT_URI` required outside dev/local/test; test `test_production_requires_explicit_redirect_uri`. Re-review RESOLVED. |
| F-16 | LOW | Duplicate-upload 409 disclosed `existing_document_id`. | Remediated in `9f55cfd` | Response is only `{"detail": "duplicate document"}`; test updated. Re-review RESOLVED. |
| F-17 | LOW | 500 responses lacked `X-Request-ID` header. | Remediated in `9f55cfd` | Header added on middleware exception path and exception handler; test `test_unhandled_exception_returns_correlated_generic_error`. Re-review RESOLVED. |
| F-18 | LOW | Unescaped `LIKE` wildcards in document search over-matched. | Remediated in `9f55cfd` | `_like_contains` escapes `\`, `%`, `_` with `ESCAPE '\'`; SQLite and PostgreSQL tests. Re-review RESOLVED. |
| F-19 | LOW | Session roles/tenant were frozen at login; role change/deactivation did not revoke existing sessions. | Remediated in `9f55cfd` | Membership role change/deactivation revokes tenant sessions; tests in `tests/test_oidc.py` and PostgreSQL test. Re-review RESOLVED. |
| F-20 | MEDIUM/LOW | Rewritten pre-release migration guarded policy creation; a DB with the earlier checksum keeps old policies and drift check refuses re-apply (review note N2). | Documented constraint (R-14) | No production DB exists; preview synthetic and not promoted; fresh apply or manual policy replacement documented in ADR-0019. Non-blocking. |
| F-21 | LOW/MEDIUM | Extraction caps are hard-coded and over-limit uploads are rejected 422 with row/object cleanup rather than partial extraction (review note N3). | Documented behavior (R-15) | Fail-closed cleanup tested; limits configurable only by code change. Non-blocking. |
| F-22 | LOW/NOTE | Accepted review notes: CSRF cookie JS-readable by design (needed for header echo); logout without cookie returns 204 no-op; Analysis question is React state only despite browser-persistence copy (R-16); download uses plain same-origin `<a>`. | Accepted notes / UI follow-up R-16 | Recorded; no blocking severity. |

Critical/high findings in this register cannot be accepted for production without documented owner disposition. The code-review BLOCKER/HIGH findings F-06/F-07 were remediated and verified by re-review; owner-dependent findings F-01–F-03, F-04 residual and F-05 remain open and production security acceptance is not granted.
