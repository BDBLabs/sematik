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

## Work in progress

Implementation agents are adding OIDC/session/CSRF/revocation, private document storage/extraction, and a user-facing UI restructure on non-overlapping file sets. Lead is preparing migrations, integration, evidence and independent review.

## Next actionable work

Integrate the new routers, add controlled migrations with tenant RLS, run targeted and full regressions, obtain cross-model review of the exact commit, deploy an isolated preview, and record observed results.
