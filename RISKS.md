# Production delivery risks

AI-Model: Big Pickle (big-pickle) | AI-Provider: opencode | AI-Tool: OpenCode | AI-Role: Author
Exact model version unavailable in this runtime.

| ID | Risk | Severity | Status | Mitigation / owner dependency |
|---|---|---|---|---|
| R-01 | No production identity provider or client is enrolled. Generic OIDC implementation cannot be activated. | Critical | OPEN — owner dependency | Owner must authorize a free/approved OIDC issuer and enroll a client whose issuer, client ID and audience can be configured as Vercel environment variables. Until then production access remains fail-closed. |
| R-02 | No separately scoped production Neon database or least-privilege credentials. | Critical | OPEN — owner dependency | Owner must approve and provision a production Neon database with a migration role and a restricted application role. Preview database remains synthetic-only and is never promoted. |
| R-03 | No approved private object-storage bucket/credentials. | Critical | OPEN — owner dependency | Owner must approve a private S3-compatible bucket or equivalent and provision credentials through Vercel environment variables. No paid infrastructure enabled by this work. |
| R-04 | Restricted preview owner key (ADR-0015) could be mistaken for production identity. | High | OPEN — mitigated in code/docs | OIDC path is production-only; preview provider is gated on `VERCEL_ENV=preview` plus explicit enablement and expiry <= 7 days. ADR-0016 records disposition. |
| R-05 | Vercel Deployment Protection is not Sematik application authorization. | High | OPEN — controlled | Protection remains enabled. Authorized `vercel curl` is used only for verification; no bypass credential was created or disabled. Application authorization is enforced independently. |
| R-06 | Serverless function timeout during large PDF extraction or investigation jobs. | High | OPEN | Upload cap default 10 MiB, extraction status/retry persisted, and size/time limits to be measured. Long-running governed investigations remain out of initial production scope. |
| R-07 | RLS depends on transaction-local `app.tenant_id` being set by every request path. | High | IN PROGRESS | Migrations define RLS policies; stores set `set_config(..., true)` on PostgreSQL request connections. Tenant isolation must be proven with actual DB operations before PASS. |
| R-08 | Cross-model independent review not yet performed for the final commit. | High | OPEN | Reviewer model and reviewed SHA to be recorded in `AGENT_ROSTER.md` and PR #74. Self-review will not be represented as cross-model review. |
| R-09 | Owner release authorization for an exact reviewed commit is absent. | Critical | OPEN — owner dependency | No production promotion will occur without recorded owner authorization for the exact SHA. |
| R-10 | Backups and restores cannot be verified without a production database. | High | OPEN — owner dependency | Preview restore exercise can be performed; production backup/restore remains blocked until R-02 is resolved. Deleting rows does not erase backups or historical copies. |
| R-11 | Existing conversion routes accept caller-supplied approval fields; identity alone does not make them governed Control-plane approvals. | High | OPEN — documented | ADR-0008 control store enforcement remains a separate gate. Conversion is exposed as an advanced workflow and not represented as approved institutional determination. |
| R-12 | Node tests fail when invoked from repo root due to relative fixture paths. | Low | MITIGATED | Supported invocation is `cd ui && node --test tests/*.test.mjs`; recorded in `VERIFICATION.md`. |
