# Decisions and governance dispositions

AI-Model: Big Pickle (big-pickle) | AI-Provider: opencode | AI-Tool: OpenCode | AI-Role: Author
Exact model version unavailable in this runtime.

| ID | Decision / finding | Disposition | Reference |
|---|---|---|---|
| D-01 | Canonical development branch is `chatgpt/corpus-integration` (PR #74, base `main`). Current `main` already contains merged PR #70 trusted-identity work; the dev branch descends from that `main`. No force-overwrite or unrelated merge. | Accepted for this delivery | `STATUS.md`, git merge-base evidence |
| D-02 | Two identity implementations coexist: merged trusted `IdentityProvider` boundary (PR #70) and ADR-0015 preview owner key. Keep both with distinct scopes. Preview key is not an identity provider and never grants production tenant membership. | Accepted with scope restriction | ADR-0016 |
| D-03 | Production identity uses provider-agnostic OIDC authorization code + PKCE with maintained `PyJWT`/`httpx`, JWKS signature verification, server-controlled tenant membership and roles, server-side session revocation and CSRF tokens. No paid IdP selected without owner approval. | Proposed — owner enrollment required | ADR-0016 |
| D-04 | Vercel serves the React build from `public/` (outputDirectory) while FastAPI remains the single API function. Deployment readiness is not accepted without behavior checks. | Verified on isolated preview | ADR-0017, `VERIFICATION.md` |
| D-05 | Original document bytes live in private object storage; extracted passages and metadata are tenant-scoped in PostgreSQL/SQLite. No public object URLs. Provider is pluggable; no bucket is provisioned without authorization. | Proposed — credential dependent | ADR-0018 |
| D-06 | Migrations are explicit operator-run scripts with a version ledger; RLS policies are applied for PostgreSQL. Migrations never run on request paths. | Proposed | ADR-0019 |
| D-07 | `vercel curl` with the authenticated Vercel CLI account is the authorized mechanism for testing protected previews. No Deployment Protection bypass credential was created or used, and protection remains enabled. | Accepted | `VERIFICATION.md`, ADR-0021 |
| D-08 | Governance failure: prior PR evidence shows AI-drafted work pending cross-model review. No claim of independent review will be made until a genuinely different model reviews the exact head SHA. | Open gate | `AGENT_ROSTER.md`, PR #74 |
