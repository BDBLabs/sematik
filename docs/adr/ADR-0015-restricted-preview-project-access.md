# ADR-0015: Restricted preview project access

Status: Proposed; owner authorized continued hosted storage development.
A single expiring, randomly generated 256-bit bearer credential can be
explicitly configured for a Vercel preview only. Server stores its SHA-256
digest, compares in constant time, checks expiry and grants only project:manage
to a fixed server-assigned preview owner. No production or conversion access.
This is a restricted pilot credential, not a multi-user identity provider.
Keep the credential outside the repository, in browser memory only during use.
Use only synthetic or approved test data. No credential in a URL, local storage,
logging or exported snapshot. Vercel deployment protection remains enabled.
Independent security review, per-user verified OIDC, DB least privilege, quotas
and retention are required before customer use.

Cloud project controls explicitly save, open, update and delete validated
snapshots over same-origin HTTPS. Revision checks prevent stale updates.
Local save/open remain independent; changing the active local project breaks
association with the selected cloud revision. No automatic upload. Original
PDFs are not stored, and restored text remains unverified.

Credential provisioning is outstanding; do not activate until configured
through an approved secret-management workflow. No early server-side
revocation mechanism is implemented beyond retiring the deployment.

AI-Model: GPT-6.2
AI-Provider: OpenAI
AI-Role: Drafted
