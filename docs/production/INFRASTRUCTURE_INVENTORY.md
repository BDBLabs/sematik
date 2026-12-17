# Infrastructure inventory

AI-Model: Big Pickle (big-pickle) | AI-Provider: opencode | AI-Tool: OpenCode | AI-Role: Author

| Item | Identifier / configuration | Scope | Notes |
|---|---|---|---|
| GitHub repository | `BDBLabs/sematik` (private) | Source of record | PR #74 draft from `chatgpt/corpus-integration` to `main`. |
| Related repository | `BDBLabs/ah-corpus` | Independent reference | Not modified; integration contract proposed in ADR-0020. |
| Vercel team | `bagel-tech` | Hosting | Deployment Protection (`vercel_authentication`) enabled on previews. |
| Vercel project | `sematik`, ID `prj_yMXfTbaScXyW2pg1RP0uIVRwo2rn` | Hosting | One-time CLI deployment; no new Git integration authorized. |
| Verified isolated preview | `sematik-c5402metw-bagel-tech.vercel.app` | Build verification | UI, assets and API health verified via authorized `vercel curl`. |
| Historical functional preview | `sematik-43olxbrih-bagel-tech.vercel.app` | Baseline | Protected; health verified via authorized CLI. |
| Production domain | `sematik.bageltech.net` | Intended production | Currently serves an older deployment; not release evidence. |
| Neon preview database | `sematik-preview-db` | Development/synthetic only | Environment variables are preview-scoped. No production database provisioned. |
| Object storage | Local private dev backend; S3-compatible backend interface | Pluggable | No approved production bucket or credentials. |
| Identity | OIDC client interface; none enrolled | Pluggable | No production issuer/client credentials. |
| Automation bypass | None created by this work | N/A | Existing Vercel protection not disabled; no bypass secret generated or used. |

No secrets, connection strings, bucket names or client identifiers beyond non-sensitive project/domain identifiers are recorded here.
