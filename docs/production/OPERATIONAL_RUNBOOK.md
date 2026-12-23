# Operational runbook (initial production candidate)

Status: DRAFT — monitoring/alerting gates not yet passed.

AI-Model: Big Pickle (big-pickle) (original) | AI-Provider: opencode | AI-Tool: OpenCode | AI-Role: Author
AI-Model: DeepSeek V4.1 Flash 1214 Free (deepseek-v4.1-flash-free) (2026-12-23 update) | AI-Provider: opencode | AI-Tool: OpenCode | AI-Role: Author

## Service dependencies

| Dependency | Purpose | Configuration | Production status |
|---|---|---|---|
| Vercel project `sematik` (`prj_yMXfTbaScXyW2pg1RP0uIVRwo2rn`) | Static UI + Python API function | Existing preview Git builds on branch pushes and manual `vercel build`/`vercel deploy --prebuilt`; no production promotion authorized | Preview verified for static shell/health/fail-closed API; production promotion not authorized |
| Neon PostgreSQL | Projects, identity, audit, document metadata/passages | `SEMATIK_PROJECT_DATABASE_URL` (pooled, TLS verify-full); migration role separate | Preview only; production blocked |
| Private object storage | Original document bytes | `SEMATIK_OBJECT_STORE` (`local` or `s3`), optional `SEMATIK_OBJECT_DIR`, `SEMATIK_S3_BUCKET`, `SEMATIK_S3_PREFIX` | No approved production bucket |
| OIDC issuer | User identity | `SEMATIK_OIDC_*` environment variables | No enrolled client |

## Health and readiness

- `GET /api/v1/health` — public platform probe, returns status/version only.
- `GET /api/v1/ready` — authenticated, data-free dependency booleans for database and object storage; 503 when either is unavailable. It is intentionally inside the request boundary so a new route cannot bypass authorization.
- Middleware emits one JSON line per request with server-generated `request_id`, method, route template, status, duration, and authenticated actor/tenant when present. Bodies, URLs, headers, tokens and credentials are never logged. `X-Request-ID` is echoed to the caller.

## Error reporting and alerting

- Unhandled exceptions return a generic 500 with a request ID; only exception type is logged.
- No paid monitoring/alerting provider is enabled. Alerts remain an owner decision. Current practical signal: Vercel deployment status plus health/ready probes; this is not an enterprise availability claim.

## Deployment and rollback

1. Pin the reviewed commit SHA and confirm CI/test evidence.
2. Build with `vercel build -p sematik --scope bagel-tech -y`; verify `.vercel/output/static` and the FastAPI function exist.
3. Deploy an isolated preview with `vercel deploy --prebuilt --scope bagel-tech --project sematik`.
4. Verify UI, asset, health and protected-route behavior with `vercel curl` (ADR-0021).
5. Only after exact-SHA owner authorization, promote with `vercel deploy --prod --prebuilt --scope bagel-tech`.
6. Rollback: redeploy the last known-good deployment URL/commit with `vercel promote <deployment-url> --scope bagel-tech` after confirming its database schema compatibility. Database changes are forward-only; rollback does not undo migrations.

## Credential rotation

- OIDC client/key rotation occurs at the issuer; JWKS is refetched. No client secret is stored in the repository.
- Database and object-storage credentials rotate through Vercel environment variables; application roles are least-privilege and migration roles are separate.
- The restricted preview key is a random bearer value stored only as a server-side SHA-256 digest; rotate by retiring the preview deployment.

## Known operational limits

- No measured throughput, availability SLA or enterprise-scale claim.
- Large PDF extraction and governed investigations can exceed serverless function limits; use durable workers before claiming those capabilities.
- Backup retention and deletion behavior are documented in `BACKUP_RECOVERY.md`; row deletion is not backup erasure.
