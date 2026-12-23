# Verification evidence

AI-Model: Big Pickle (big-pickle) (2026-12-15 to 2026-12-17 entries) | AI-Provider: opencode | AI-Tool: OpenCode | AI-Role: Author
AI-Model: DeepSeek V4.1 Flash 1214 Free (deepseek-v4.1-flash-free) (2026-12-23 entries) | AI-Provider: opencode | AI-Tool: OpenCode | AI-Role: Author
Exact model version beyond those identifiers unavailable in this runtime.

All commands were run from `~/sematik-chatgpt-corpus` unless stated otherwise. Evidence preserves failed attempts as well as passes.

| Date | Command / observation | Result |
|---|---|---|
| 2026-12-15 | `git status --short --branch`, `git rev-parse HEAD`, `git fetch --all --prune` | Clean checkout of `chatgpt/corpus-integration` at `adbe2c1`; remote current; merge base equals current `main`. |
| 2026-12-15 | `python3 -m pytest tests -q` | 252 passed, 1 pytest-asyncio configuration warning. |
| 2026-12-15 | `cd ui && node --test tests/*.test.mjs` | 15 passed. |
| 2026-12-15 | `node --test ui/tests/*.test.mjs` (from repo root) | FAILED: `Could not resolve "src/project.ts"`. Correct invocation is from `ui/`. No code defect; documented as a test-runner invocation constraint. |
| 2026-12-15 | `npm --prefix ui run typecheck` | Passed, no diagnostics. |
| 2026-12-15 | `npm --prefix ui run build` | Passed; existing >500 kB PDF chunk warning retained. |
| 2026-12-15 | `curl https://sematik-43olxbrih-bagel-tech.vercel.app/api/v1/health` | HTTP 302 to Vercel Authentication. Deployment Protection is enabled; not bypassed. |
| 2026-12-15 | `vercel curl https://sematik-43olxbrih-bagel-tech.vercel.app/api/v1/health --scope bagel-tech` | HTTP 200, `{"status":"ok","service":"sematik","version":"0.0.1"}`. Authorized CLI verification only. |
| 2026-12-15 | `curl https://sematik.bageltech.net/api/v1/health`, `/api/v1/projects` | 200 JSON for health; 404 for projects. Production domain reflects an older deployment, not the current branch. |
| 2026-12-15 | `vercel build -p sematik --scope bagel-tech -y` (before fix) | Build Ready, but emitted no static output and a route returning 404 for all non-API paths. Demonstrates that Ready status is insufficient acceptance evidence. |
| 2026-12-15 | `vercel build -p sematik --scope bagel-tech -y` (after `public/` output fix) | Build Ready; `.vercel/output/static/index.html` and assets emitted. |
| 2026-12-15 | `vercel deploy --prebuilt --scope bagel-tech --project sematik` | Isolated preview `sematik-c5402metw-bagel-tech.vercel.app` Ready with `deploymentProtection: vercel_authentication`. |
| 2026-12-15 | `vercel curl` against that preview: `/`, `/assets/index-CnHK0Kuf.js`, `/api/v1/health` | UI HTML served; asset 200; API 200 JSON. Application behavior, not just deployment status, verified. |
| 2026-12-15 | `python3 -m pytest tests/test_api.py tests/test_auth.py -q` after adding readiness | FAILED: `test_every_data_route_rejects_unauthenticated[/api/v1/ready]` — new route returned 503 rather than 401. Root cause: an unbearer-protected probe violated the repository's strict route inventory invariant. |
| 2026-12-15 | Same command after adding `Depends(require_action("tenant:read"))` to `/api/v1/ready` | 54 passed. Readiness remains data-free but is not an unauthenticated route; public platform health stays on `/api/v1/health`. |
| 2026-12-15 | `cd ui && node --test tests/*.test.mjs` after UI restructuring | Initially 24 passed; after Lead's contract fixes, 27 passed, 0 failed (independently re-run). |
| 2026-12-15 | `npm --prefix ui run typecheck` after Lead's CSRF/contract fixes | FAILED initially: `import.meta.env` undefined in `auth.test.mjs` bundle, TS narrowing errors in `documents.ts`, stale `"pending"` status in `Workspace.tsx`. Fixed by adding the esbuild define, narrowing via `wrapped`, and using backend status values. |
| 2026-12-15 | Same typecheck and full Node suite after fixes | Typecheck passed; 27 Node tests passed. Vite build passed with the existing >500 kB PDF chunk advisory. |
| 2026-12-15 | `python3 -m pytest tests/test_operations.py -q` after aligning readiness env name | 4 passed. Readiness now reads `SEMATIK_OBJECT_STORE`, matching the document store; wrong/unconfigured backend fails closed. |
| 2026-12-15 | `python3 -m pytest tests -q` (final full suite) | 284 passed, 1 warning. |
| 2026-12-15 | `cd ui && node --test tests/*.test.mjs` (final) | 27 passed, 0 failed. |
| 2026-12-15 | `npm --prefix ui run typecheck` and `npm --prefix ui run build` (final) | Both passed; existing >500 kB PDF chunk advisory remains. |
| 2026-12-15 | `python3 -m ruff check` on owned new/changed files | All checks passed. |
| 2026-12-15 | Commit `454d26bc6b58a885d88f6af6b44936d8a03d5d28` with AI attribution trailers; pushed to `chatgpt/corpus-integration`; PR #74 updated with review request | PR #74 ready for independent cross-model review. |
| 2026-12-17 | PR #74 updated: Reviewing-Model set to Step 5 Preview (nvidia/stepfun-ai/step-5-preview, NVIDIA); AGENT_ROSTER.md updated | Awaiting independent cross-model review of commit `6921738`/`5831d7d`. |
| 2026-12-23 | Independent review 1 by Flint v1.1 (`recursive/flint-v1.1`, provider `vercel`, OpenCode subagent session `ses_d5e86c173ffeK13Sa2Fdera4I6`) of exact commit `e4e3d32fa2b49bd3a1fc2b96a7140f96326f14dc` | Verdict **FINDING (BLOCKER)** plus HIGH/MEDIUM/LOW findings; read-only inspection (reviewer did not execute tests in review 1). Report: `docs/production/reviews/2026-12-23-e4e3d32-flint-v1.1.md`. Prior requested reviewer routes had failed/unavailable; no review was claimed for them. |
| 2026-12-23 | Remediation implemented and committed as `9f55cfd047382995d0e5d4044551c47c69cbaebc` with AI attribution trailers; pushed to `chatgpt/corpus-integration`; PR #74 body updated with review history and new head | Commit contains RLS/GUC wiring, FORCE RLS policies, real PostgreSQL RLS test, fail-closed rate limiter, required OIDC `kid`, explicit production redirect URI, CORS/`X-Request-ID`/LIKE/extraction/delete/duplicate fixes, `storage` extra, shared CA helper. |
| 2026-12-23 | `python3 -m pytest tests -q` | 294 passed, 4 skipped (PostgreSQL env-gated tests skipped), 1 warning. |
| 2026-12-23 | `SEMATIK_TEST_POSTGRES_DSN=… SEMATIK_TEST_POSTGRES_APP_DSN=… SEMATIK_TEST_POSTGRES_CA=… python3 -m pytest tests/test_postgres_rls.py -q` against disposable PostgreSQL 16 container (`sematik-pg-rls-test`, owner/app roles NOSUPERUSER NOBYPASSRLS, `sslmode=verify-full` with private CA; credentials not recorded) | 4 passed. Verifies `relrowsecurity` and `relforcerowsecurity` true on 8 tables, narrow policy presence, fail-closed writes without context, two-tenant membership/session/OIDC/rate-limit/audit, two-tenant projects/documents/search/delete, direct table visibility, and FastAPI cookie-session/CSRF/download flow. |
| 2026-12-23 | `cd ui && node --test tests/*.test.mjs` | 27 passed, 0 failed. |
| 2026-12-23 | `npm --prefix ui run typecheck` and `npm --prefix ui run build` | Typecheck passed; build passed with existing >500 kB PDF chunk advisory. |
| 2026-12-23 | `python3 -m ruff check` on changed Python files | All checks passed. |
| 2026-12-23 | Vercel preview `dpl_EGFMtAW3cF2s2ExZ5VggkJZx9xxm` — `sematik-fwrqawy68-bagel-tech.vercel.app`, branch alias `sematik-git-chatgpt-corpus-integration-bagel-tech.vercel.app` — built after push of `9f55cfd` | Ready in 25s. Plain `curl /` → HTTP 302 to Vercel SSO (Deployment Protection enabled). Authorized `vercel curl --scope bagel-tech`: `/` HTML references `assets/index-DrwHb2vp.js`; asset HTTP 200; `/api/v1/health` HTTP 200 JSON; unauthenticated `/api/v1/projects` and `/api/v1/ready` → HTTP 503 `{"detail":"authentication unavailable"}` (fail-closed; no preview identity provider configured). No synthetic records uploaded. Preview evidence only; not production. |
| 2026-12-23 | Independent re-review by Flint v1.1 (`recursive/flint-v1.1`, provider `vercel`) of exact head `9f55cfd047382995d0e5d4044551c47c69cbaebc` | **PASS** — no unresolved BLOCKER or HIGH. Reviewer independently ran `python3 -m pytest tests -q` (294 passed, 4 skipped), PostgreSQL RLS test (4 passed), Ruff (all checks passed), and psycopg inspection of `pg_policies`/RLS behavior. Prior BLOCKER/HIGH and MEDIUM/LOW items verified resolved; new MEDIUM/LOW notes N1–N3 recorded (documented tradeoffs R-13–R-15). Report: `docs/production/reviews/2026-12-23-9f55cfd-flint-v1.1.md`. |
| 2026-12-23 | Governance/evidence docs updated in docs-only commit; final-head docs-only delta confirmation requested from Flint v1.1 and recorded in PR #74 | See PR #74 for final head SHA and confirmation. |

Evidence logs retained outside the repository: `/tmp/sematik_vercel_build*.log`, `/tmp/sematik_preview_deploy.log`, `/tmp/sematik_full_tests*.log`, `/tmp/sematik_final_tests*.log`. Repository-controlled evidence is this file, `docs/production/ACCEPTANCE_MATRIX.md`, and `docs/production/reviews/`.

No production database, storage bucket, OIDC client or production deployment test has been performed. No synthetic institutional record has been uploaded to any hosted environment. Preview checks were limited to static shell/assets, health, and unauthenticated fail-closed API responses.
