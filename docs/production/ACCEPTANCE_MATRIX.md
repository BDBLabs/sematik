# Production acceptance matrix

Snapshot: 2026-12-15, checkpoint 1. This matrix is evidence, not a claim of release readiness.

AI-Model: Big Pickle (big-pickle) | AI-Provider: opencode | AI-Tool: OpenCode | AI-Role: Author

| Gate | Disposition | Evidence / blocker |
|---|---|---|
| Repository reconciliation | IN PROGRESS | Branch/PR/ADR baseline recorded in `STATUS.md`; merge base verified; identity overlap disposition in ADR-0016. Pending final diff review. |
| Architecture review | IN PROGRESS | Cross-model review not yet performed. |
| Functional user authentication | IN PROGRESS | OIDC implementation in progress; production provider enrollment absent (R-01). Fail-closed behavior preserved. |
| Tenant isolation | IN PROGRESS | Store filters and planned PostgreSQL RLS; actual two-tenant DB test pending. |
| Role-based authorization | IN PROGRESS | Explicit `require_action` and role matrix extended; endpoint checks pending verification. |
| Credential security | IN PROGRESS | No secrets in repository; no production credentials configured or printed. |
| Session revocation | IN PROGRESS | Server-side session store in progress; test pending. |
| Production PostgreSQL | BLOCKED | No production Neon database or least-privilege credentials (R-02). |
| Private document storage | IN PROGRESS | Pluggable private store in progress; no approved bucket/credentials (R-03). |
| Document extraction | IN PROGRESS | Text/PDF passage extraction in progress; limits not yet measured. |
| Persistent projects | IN PROGRESS | Preview-scoped Neon persistence exists; production persistence blocked. |
| Document search | IN PROGRESS | Tenant-scoped passage search in progress. |
| Requirements analysis | IN PROGRESS | Existing lexical candidate logic verified on synthetic cases; production workflow wiring pending. |
| Source citation accuracy on acceptance cases | IN PROGRESS | Existing local corpus tests pass; deployed acceptance cases pending. |
| Functional UI | IN PROGRESS | User-facing restructure in progress. |
| Browser acceptance testing | IN PROGRESS | Existing local smoke scripts pass for prior UI; new workflows pending. |
| Security review | NOT STARTED | Independent review not yet performed. |
| Regression testing | IN PROGRESS | Baseline 252 Python + 15 Node tests passed; suites must be re-run after integration. |
| Database migration verification | NOT STARTED | Migration runner and RLS policies not yet applied/tested. |
| Backup and restoration | BLOCKED | Production database absent; preview restore exercise pending. |
| Deployment reproducibility | PASS | `vercel build` reproduced static + API output; behavior verified on isolated preview `sematik-c5402metw-bagel-tech.vercel.app`. Does not imply production readiness. |
| Operational monitoring | NOT STARTED | Health exists; readiness, correlation IDs, structured logs and alerting pending. |
| Rollback capability | NOT STARTED | Prior deployment exists but rollback procedure/evidence not yet recorded. |
| Independent review | BLOCKED | No different-model review of exact commit yet. |
| Owner release authorization | NOT STARTED | Required for exact reviewed SHA; not requested or fabricated. |
| Production deployment | NOT STARTED | Only isolated previews used; production domain serves an older deployment. |

Allowed dispositions: NOT STARTED, IN PROGRESS, BLOCKED, FAILED, PASS, NOT APPLICABLE WITH JUSTIFICATION. No incomplete gate is marked PASS.
