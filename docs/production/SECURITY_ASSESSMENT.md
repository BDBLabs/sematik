# Security and privacy assessment

Status: DRAFT — independent review not yet performed. No production security acceptance claim is made.

AI-Model: Big Pickle (big-pickle) | AI-Provider: opencode | AI-Tool: OpenCode | AI-Role: Author

## Scope to review against the exact implementation commit

- Authentication bypass / authorization bypass / cross-tenant access / IDOR
- SQL injection, path traversal, SSRF, XSS, CSRF
- Malicious file uploads, PDF parser exposure, resource exhaustion
- Credential exposure in code, bundles, logs, URLs or command-line arguments
- Authentication event auditing, generic errors, login abuse protection, session revocation
- Prompt injection and untrusted document/model output handling; no unauthorized provider egress
- Unsafe deletion/retention claims, confidential logging
- Vercel Deployment Protection vs application identity separation

## Current design controls (to be verified, not accepted)

- Fail-closed identity boundary remains when no provider is configured; existing 54-test API/auth subset passes after the readiness change.
- Preview owner key is gated to Vercel preview, explicit enable flag, short expiry and SHA-256 digest verification; it is not enabled in production.
- OIDC design uses verified signatures, issuer/audience/expiry/nonce, server-controlled membership and roles, hashed server sessions, CSRF tokens and revocation (implementation under review).
- Document design uses private object storage, server-generated keys, type/size/byte validation, SHA-256, tenant/owner filters and `no-store` responses (implementation under review).
- PostgreSQL design uses parameterized queries and planned RLS with transaction-local tenant context (migration verification pending).
- Conversion outputs and corpus findings remain candidates; no automatic source-of-truth declaration, approval or governed investigation.

## Findings register

| ID | Severity | Finding | Owner disposition | Remediation / review |
|---|---|---|---|---|
| F-01 | Critical | No production identity provider enrolled; production authentication cannot be activated. | Owner action required (R-01) | Fail-closed until configured. |
| F-02 | Critical | No production database or least-privilege credentials. | Owner action required (R-02) | Fail-closed for production persistence. |
| F-03 | Critical | No approved private object storage. | Owner action required (R-03) | No production uploads. |
| F-04 | High | Prior Vercel automation bypass credential needs review and retirement if unnecessary. | Partial: `vercel env ls --project sematik --scope bagel-tech` shows no bypass/authentication/storage/OIDC variable names; project Deployment Protection remains enabled | No new bypass created or used; `vercel curl` CLI authorization is the only protected-preview mechanism. Full Vercel setting audit remains for independent reviewer. |
| F-05 | High | Caller-supplied approval fields in conversion routes are not governed Control-plane approvals. | Documented limitation (R-11) | Expose conversion as advanced workflow; no production authority claim. |

Independent reviewer, reviewed SHA and detailed results will be appended after cross-model review. Critical/high findings cannot be accepted for production without documented owner disposition.
