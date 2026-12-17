# Verification evidence

AI-Model: Big Pickle (big-pickle) | AI-Provider: opencode | AI-Tool: OpenCode | AI-Role: Author
Exact model version unavailable in this runtime.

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

Evidence logs retained outside the repository: `/tmp/sematik_vercel_build*.log`, `/tmp/sematik_preview_deploy.log`, `/tmp/sematik_full_tests*.log`, `/tmp/sematik_final_tests*.log`. Repository-controlled evidence is this file and `docs/production/ACCEPTANCE_MATRIX.md`.

No production database, storage bucket, OIDC client or production deployment test has been performed. No synthetic institutional record has been uploaded to any hosted environment.
