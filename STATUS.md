# Sematik production delivery status

Status: ACTIVE IMPLEMENTATION — not a production release.

AI-Model: Big Pickle (big-pickle) (checkpoints 1–3) | AI-Provider: opencode | AI-Tool: OpenCode | AI-Role: Author
AI-Model: DeepSeek V4.1 Flash 1214 Free (deepseek-v4.1-flash-free) (checkpoint 4 update) | AI-Provider: opencode | AI-Tool: OpenCode | AI-Role: Author
Exact model version beyond the identifiers above is not exposed by this runtime; those are the most specific available identifiers.

## Checkpoint 1 — repository reconciliation and deployment topology (2026-12-15)

- Branch: `chatgpt/corpus-integration`; head at checkpoint start: `adbe2c15354cff22ac60b11a2c1d6e37f667f8fd`.
- `main`: `168df68baf8b795b0457112ed1394a941f6a4a74`; merge base is the current `main`, so the dev branch already contains merged PR #70 trusted-identity boundary. No overwrite of newer work occurred.
- PR #74 is OPEN draft, base `main`, no reviews recorded, `AI-Drafted: yes`, `Cross-Model-Review: pending`.
- Reconciliation finding: two identity mechanisms coexist. PR #70 merged a fail-closed `IdentityProvider` boundary and role matrix into `main`. The dev branch added ADR-0015's restricted preview owner key. Disposition: keep both; OIDC becomes the production path, the preview key stays preview-only and never establishes Sematik tenant membership in production. See ADR-0016.
- Baseline Python suite: `python3 -m pytest tests -q` → 252 passed, 1 pre-existing pytest-asyncio deprecation warning.
- Baseline frontend suite: from `ui/`, `node --test tests/*.test.mjs` → 15 passed. Running the same command from repo root fails with `Could not resolve "src/project.ts"`; the supported command is executed from `ui/`.
- TypeScript typecheck and Vite production build passed.
- Hosted preview `sematik-43olxbrih-bagel-tech.vercel.app`: unauthenticated `curl` receives Vercel Authentication 302; authorized `vercel curl` confirms `/api/v1/health` returns HTTP 200 JSON. Deployment Protection remains enabled and was not disabled.
- Production domain `sematik.bageltech.net` serves the older static UI and a working `/api/v1/health`, but does not serve the newer `/api/v1/projects` route (404). It is not evidence for the current branch.
- Vercel env inventory shows only preview-scoped Neon project/database variables. No production database, OIDC client, object-storage bucket or release credential is configured.
- Deployment topology defect found: previous Vercel build emitted no static `ui/dist` output and generated a route returning 404 for non-API paths. Corrected build now copies `ui/dist` into `public/`, sets `outputDirectory: "public"`, and was verified on isolated preview `sematik-c5402metw-bagel-tech.vercel.app`: UI root served, asset returned 200, `/api/v1/health` returned 200 JSON.
- Owner dependencies currently blocking production readiness: production Neon database plus least-privilege credentials; OIDC provider/client enrollment; private object-storage bucket/credentials; release authorization for an exact reviewed commit. No credential is requested, printed or stored in the repository.

## Checkpoint 2 — production implementation complete, PR updated, independent review requested (2026-12-15)

- Branch: `chatgpt/corpus-integration`; HEAD now `5831d7d` (includes roster update).
- Implementation complete: OIDC auth, session/CSRF/revocation, private document storage/extraction, UI restructure, migrations/RLS, Vercel topology, readiness probe alignment.
- PR #74 updated with AI Participation fields, test evidence, known limitations, and review request for commit `6921738` (implementation) / `5831d7d` (current head).
- Independent cross-model review requested from **Step 5 Preview (nvidia/stepfun-ai/step-5-preview, NVIDIA)**; previously requested from `claude-sonnet-5-5` (Anthropic) and `gpt-6` (OpenAI); see `requests/2026-12-15-production-readiness-review.md`.
- All tests pass: Python 284 passed; UI 27 passed; TypeScript and Vite build pass; Ruff clean on owned files.
- No secrets printed, committed, or exposed. No production deployment performed. No owner release authorization obtained.
- Owner-gated dependencies remain: R-01 OIDC provider/client, R-02 production Neon DB/credentials, R-03 production private object storage.

## Checkpoint 3 — awaiting independent cross-model review (2026-12-17)

- PR #74 OPEN, awaiting review from Step 5 Preview model.
- Review-Commit-SHA: `6921738206009fd1fc2515e64bf1e3e5936f99ed` (implementation commit) / `5831d7d` (current head).
- AI author stops at review boundary; will not merge.

## Checkpoint 4 — independent review completed, findings remediated, re-review passed (2026-12-23 UTC)

- Prior review-request attempts (Step 5 Preview timeouts, `claude` CLI weekly limit, `codex` `gpt-6` rejection, GPT-6.3 Astra expired sign-in, Muse Ember free limit, OpenRouter `INTELLECT-4 (free)` provider error) produced no review claim; see `requests/2026-12-15-production-readiness-review.md`.
- Independent review 1 completed by **Flint v1.1** (`recursive/flint-v1.1`, provider `vercel`, tool OpenCode subagent, session `ses_d5e86c173ffeK13Sa2Fdera4I6`) of exact commit `e4e3d32fa2b49bd3a1fc2b96a7140f96326f14dc`: verdict **FINDING (BLOCKER)** plus HIGH/MEDIUM/LOW findings. Report recorded in `docs/production/reviews/2026-12-23-e4e3d32-flint-v1.1.md`.
  - BLOCKER / HIGH: RLS migration required `app.tenant_id` but auth/session/OIDC-state/rate-limit/audit and project paths never set it (PostgreSQL login/session/project flows broken); no real PostgreSQL RLS test.
  - MEDIUM/LOW: rate-limit fail-open; unescaped LIKE wildcards; unbounded PDF/text extraction; delete ordering risk; duplicate 409 leaked `existing_document_id`; missing `storage` extra in Vercel/Docker builds; CORS missing `X-CSRF-Token`; OIDC `kid` optional; production redirect URI Host-derived; 500 lacked `X-Request-ID`; acceptance-matrix test IDs/claims inaccurate; session roles frozen at login.
- Remediation commit `9f55cfd047382995d0e5d4044551c47c69cbaebc` pushed to `chatgpt/corpus-integration` (AI-Model: DeepSeek V4.1 Flash 1214 Free, provider `opencode`):
  - `AuthStore` and `ProjectStore` set transaction-local `app.*` GUCs on every PostgreSQL connection; membership role change/deactivation revokes tenant sessions; migration rewritten with FORCE RLS and narrow pre-auth policies keyed by server-set GUCs.
  - New `tests/test_postgres_rls.py` validated against disposable PostgreSQL 16 with NOSUPERUSER NOBYPASSRLS owner/app roles and `sslmode=verify-full` (4 passed); full Python suite 294 passed, 4 skipped; UI 27 passed; TypeScript/build/Ruff pass.
  - Fail-closed rate limiter (503), required `kid`, explicit production redirect URI, CORS `X-CSRF-Token`, `X-Request-ID` on 500, LIKE escaping, extraction caps, metadata-first delete, generic duplicate 409, `storage` extra, S3 readiness `boto3` check.
- Vercel preview for `9f55cfd`: `dpl_EGFMtAW3cF2s2ExZ5VggkJZx9xxm` (`sematik-fwrqawy68-bagel-tech.vercel.app`, branch alias `sematik-git-chatgpt-corpus-integration-bagel-tech.vercel.app`), Ready; plain curl 302 Deployment Protection; authorized `vercel curl` verified UI HTML/asset 200, `/api/v1/health` 200 JSON, unauthenticated protected routes 503 fail-closed; no synthetic records uploaded.
- Independent re-review by **Flint v1.1** of exact head `9f55cfd047382995d0e5d4044551c47c69cbaebc`: **PASS** — no unresolved BLOCKER/HIGH; reviewer independently ran Python suite (294 passed, 4 skipped), PostgreSQL RLS tests (4 passed), Ruff, and psycopg policy inspection. New MEDIUM/LOW notes recorded: N1 metadata-first delete may orphan object on object-store failure (documented tradeoff, R-13); N2 rewritten migration policy re-run caveat for any DB with prior checksum (R-14; no production DB exists); N3 extraction caps reject oversized uploads 422 with cleanup rather than partial extraction (R-15). Report recorded in `docs/production/reviews/2026-12-23-9f55cfd-flint-v1.1.md`.
- Governance/evidence docs updated in the follow-up docs-only commit: `ACCEPTANCE_MATRIX.md`, `STATUS.md`, `VERIFICATION.md`, `AGENT_ROSTER.md`, `RISKS.md`, `DECISIONS.md`, `SECURITY_ASSESSMENT.md`, `RELEASE_CERTIFICATE.md`, `DEPLOYMENT_RECORD.md`, `INFRASTRUCTURE_INVENTORY.md`, `OPERATIONAL_RUNBOOK.md`, ADR-0018/0019 notes, and the review request log. Final-head docs-only delta confirmation by Flint v1.1 is recorded in PR #74.
- PR #74 remains OPEN/draft. The AI author does not merge its own PR. Owner-gated dependencies remain: R-01 production OIDC enrollment, R-02 production PostgreSQL/credentials, R-03 production private object storage, R-09 release authorization, backup/restore verification, and production deployment. Production `sematik.bageltech.net` still serves an older deployment.

## Next actionable work

1. Owner/authorized maintainer merges PR #74 after confirming the exact final head SHA and the recorded review evidence; the AI author stops at the review boundary and cannot self-merge.
2. Owner decisions/credentials for R-01 (OIDC issuer/client), R-02 (production database/least-privilege roles), R-03 (private object storage), and R-09 (release authorization).
3. Apply migrations to the production database with the migration role, verify backup/restore, deploy staged/production, and verify with authorized checks.
4. Follow-up (non-blocking) items: browser E2E automation, monitoring/alerting (R-06/operational gate), orphan-object cleanup tooling (R-13), migration checksum/policy reconciliation procedure (R-14), UI Analysis persistence copy (R-16), and conversion approval governance (R-11).
