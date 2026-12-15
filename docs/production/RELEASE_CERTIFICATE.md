# Sematik Production Assurance Certificate

Status: NOT ISSUED — production release not authorized or verified.

AI-Model: Big Pickle (big-pickle) | AI-Provider: opencode | AI-Tool: OpenCode | AI-Role: Drafted
Exact model version unavailable in this runtime.

1. **Executive release disposition:** NOT A PRODUCTION RELEASE. Mandatory gates remain IN PROGRESS, BLOCKED or NOT STARTED. No owner release authorization has been obtained.
2. **Production URL:** `sematik.bageltech.net` is the intended domain; it currently serves an older deployment and is not release evidence.
3. **Exact deployed commit:** None promoted for this release.
4. **Repository / PR disposition:** `BDBLabs/sematik`, development branch `chatgpt/corpus-integration`, PR #74 draft/open; independent cross-model review pending.
5. **Production infrastructure inventory:** See `INFRASTRUCTURE_INVENTORY.md`. Preview Vercel + preview Neon only; no production database, storage bucket or OIDC client.
6. **Authentication architecture:** Design recorded in ADR-0016; implementation under verification; fail-closed when unconfigured. Vercel Deployment Protection is separate and remains enabled.
7. **Database / storage architecture:** ADR-0018/ADR-0019; migrations and RLS pending verification; no production credentials.
8. **Functional capability inventory:** Existing conversion engine, local corpus/library/project workflows and preview snapshots; server-backed documents/UI in progress.
9. **Complete acceptance matrix:** `docs/production/ACCEPTANCE_MATRIX.md`.
10. **Test results and evidence:** `VERIFICATION.md` and `docs/production/DEPLOYMENT_RECORD.md`.
11. **Independent review results:** Not yet performed; no review claim made.
12. **Security assessment:** Draft in `SECURITY_ASSESSMENT.md`; critical owner dependencies open.
13. **Known limitations:** No production identity, database or private object storage; serverless extraction limits; conversion approval fields are not governed Control-plane approvals; no enterprise availability claim.
14. **Outstanding non-blocking risks:** See `RISKS.md`; several are currently blocking and are not reclassified as non-blocking.
15. **Backup and restoration evidence:** None for production; see `BACKUP_RECOVERY.md`.
16. **Rollback instructions:** `docs/production/OPERATIONAL_RUNBOOK.md`; unverified until a staged deployment exists.
17. **Owner authorization record:** NONE. No simulated or inferred authorization.
18. **Final production verification:** Not performed.

This certificate becomes `PRODUCTION RELEASE VERIFIED` only after every mandatory gate is PASS/OBTAINED/VERIFIED and the production application has been independently verified.
