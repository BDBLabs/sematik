# Sematik Production Assurance Certificate

Status: NOT ISSUED — production release not authorized or verified.

AI-Model: Big Pickle (big-pickle) (original) | AI-Provider: opencode | AI-Tool: OpenCode | AI-Role: Drafted
AI-Model: DeepSeek V4.1 Flash 1214 Free (deepseek-v4.1-flash-free) (2026-12-23 update) | AI-Provider: opencode | AI-Tool: OpenCode | AI-Role: Drafted
Exact model version beyond those identifiers unavailable in this runtime.

1. **Executive release disposition:** NOT A PRODUCTION RELEASE. Owner-gated infrastructure, release authorization, backup/restore and production deployment gates remain BLOCKED or NOT STARTED. No owner release authorization has been obtained.
2. **Production URL:** `sematik.bageltech.net` is the intended domain; it currently serves an older deployment and is not release evidence.
3. **Exact deployed commit:** None promoted for this release. Production serves an older deployment.
4. **Repository / PR disposition:** `BDBLabs/sematik`, development branch `chatgpt/corpus-integration`, PR #74 draft/open. Independent code review of `9f55cfd047382995d0e5d4044551c47c69cbaebc` by Flint v1.1 (`recursive/flint-v1.1`, provider `vercel`) returned PASS with no unresolved BLOCKER/HIGH; docs-only update follows and final-head confirmation is recorded in PR #74. AI author does not merge its own PR; owner/authorized maintainer merge and release authorization remain outstanding.
5. **Production infrastructure inventory:** See `INFRASTRUCTURE_INVENTORY.md`. Preview Vercel + preview-scoped Neon variables only; no production database, storage bucket or OIDC client.
6. **Authentication architecture:** ADR-0016; OIDC auth-code + PKCE, required `kid`, explicit production redirect URI, hashed server sessions, CSRF, revocation, fail-closed rate limiting (503) and audit implemented and tested; fail-closed when unconfigured. Production provider enrollment absent (R-01). Vercel Deployment Protection is separate and remains enabled.
7. **Database / storage architecture:** ADR-0018/ADR-0019; migration runner with ledger/checksum and FORCE RLS verified on a disposable PostgreSQL 16 instance with non-superuser owner/app roles and `sslmode=verify-full` (`tests/test_postgres_rls.py`, 4 passed); metadata-first deletion tradeoff recorded (R-13); pre-release migration rewrite caveat recorded (R-14); no production credentials or bucket (R-02/R-03).
8. **Functional capability inventory:** Existing conversion engine, local corpus/library/project workflows and preview snapshots; server-backed private documents and authenticated UI restructure implemented and unit-tested; no production activation.
9. **Complete acceptance matrix:** `docs/production/ACCEPTANCE_MATRIX.md`.
10. **Test results and evidence:** `VERIFICATION.md`, `docs/production/DEPLOYMENT_RECORD.md`, and `docs/production/reviews/`. Python 294 passed / 4 skipped; PostgreSQL RLS 4 passed; UI 27 passed; typecheck/build/Ruff passed. Vercel preview `dpl_EGFMtAW3cF2s2ExZ5VggkJZx9xxm` for `9f55cfd` verified for static shell, health and fail-closed API (not authenticated workflow, not production).
11. **Independent review results:** Completed by Flint v1.1 (`recursive/flint-v1.1`, provider `vercel`, OpenCode subagent), a different model from authors Big Pickle and DeepSeek V4.1 Flash. Review 1 of `e4e3d32` returned BLOCKER + HIGH/MEDIUM/LOW findings; remediation `9f55cfd` re-reviewed PASS with no unresolved BLOCKER/HIGH. Reports in `docs/production/reviews/2026-12-23-e4e3d32-flint-v1.1.md` and `docs/production/reviews/2026-12-23-9f55cfd-flint-v1.1.md`.
12. **Security assessment:** Draft in `SECURITY_ASSESSMENT.md`; code-review BLOCKER/HIGH findings resolved; critical owner dependencies (R-01 OIDC enrollment, R-02 production database/credentials, R-03 private object storage) and release authorization remain open.
13. **Known limitations:** No production identity, database or private object storage; extraction bounded by fixed caps and over-limit uploads fail closed (422, cleanup), no production load test; metadata-first deletion may leave orphaned private objects on object-store failure (R-13); pre-release migration policy replacement required for any DB with the old checksum (R-14); conversion approval fields are not governed Control-plane approvals (R-11); Analysis question UI state is not persisted (R-16); no enterprise availability or antivirus scanning claim.
14. **Outstanding non-blocking risks:** See `RISKS.md`; owner-gated risks R-01/R-02/R-03/R-09 and backup/restore R-10 remain blocking and are not reclassified as non-blocking.
15. **Backup and restoration evidence:** None for production; see `BACKUP_RECOVERY.md` (BLOCKED, R-02).
16. **Rollback instructions:** `docs/production/OPERATIONAL_RUNBOOK.md`; not exercised on a staged production-like deployment (IN PROGRESS).
17. **Owner authorization record:** NONE. No simulated or inferred authorization. Merge of PR #74 requires owner/authorized maintainer action after exact final head confirmation.
18. **Final production verification:** Not performed.

This certificate becomes `PRODUCTION RELEASE VERIFIED` only after every mandatory gate is PASS/OBTAINED/VERIFIED and the production application has been independently verified.
