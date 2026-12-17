# Sematik production delivery status

Status: ACTIVE IMPLEMENTATION — not a production release.

AI-Model: Big Pickle (big-pickle) | AI-Provider: opencode | AI-Tool: OpenCode | AI-Role: Author
Exact model version is not exposed by this runtime; `big-pickle` is the most specific available identifier.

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

## Next actionable work

1. **Await independent cross-model review** by Step 5 Preview (nvidia/stepfun-ai/step-5-preview) of commit `6921738`/`5831d7d` (reviewer to record model, version, provider, reviewed SHA, commands, findings in GitHub review or `AGENT_ROSTER.md`).
2. Remediate any blocking review findings.
3. Obtain re-review if material changes required.
4. Deploy isolated preview from reviewed SHA and verify with `vercel curl`.
5. Update acceptance matrix and release certificate.
6. Escalate remaining owner-gated items (R-01, R-02, R-03, release authorization).
