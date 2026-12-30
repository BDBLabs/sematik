# ADR-0016: Production OIDC identity and server-controlled authorization

Status: Proposed. Owner enrollment of an approved issuer/client is required.

## Context

PR #70 (merged to `main`) established a fail-closed `IdentityProvider` boundary, explicit role actions and tenant resource checks. ADR-0015 added a restricted, expiring preview owner key on the development branch. Vercel Deployment Protection controls access to preview deployments but does not establish a Sematik user, tenant membership or role. The preview key is not a multi-user production identity system and cannot satisfy revocation, federation or audit requirements.

## Decision

1. Production identity uses provider-agnostic OIDC authorization code + PKCE with maintained `PyJWT` and `httpx` libraries. Discovery/JWKS is used by default; explicit issuer endpoints are supported for controlled environments. Required configuration arrives only as environment variables: issuer, client ID, audience, optional redirect URI, scopes and explicit endpoint overrides. No secret is stored in the repository or frontend bundle.
2. Tokens are verified for signature (RS256/ES256), issuer, audience, expiry, not-before and nonce. `alg=none`, unknown algorithms and untrusted keys are denied. Errors are generic.
3. Tenant membership and roles are server-controlled in a durable membership table keyed by verified issuer and subject. Claims such as email, domain, tenant or role are never used as proof of authorization.
4. Sessions use a random 256-bit token; only its SHA-256 digest is stored. Sessions carry server-assigned tenant/roles, short expiry, `HttpOnly`/`Secure`/`SameSite=Lax` cookies and a CSRF token required on unsafe methods. Logout revokes the session server-side. Every request rechecks expiry and revocation.
5. Login attempts are rate limited per source and subject; authentication events are audited without credentials or raw tokens; all failures are generic.
6. Production access remains denied when identity configuration is absent, invalid or expired. The preview owner key remains gated to Vercel preview deployments with an explicit enable flag and short expiry; it is not available in production.

## Consequences

- A free or already-authorized OIDC issuer and client must be enrolled by the owner. No paid service is selected by this ADR.
- Vercel Authentication and Sematik application identity remain separate controls; one never substitutes for the other.
- Existing bearer-based tests continue through dependency override; they do not prove production configuration.
- Tenant isolation also requires database RLS (ADR-0019) and must be tested with actual database operations.

AI-Model: Big Pickle (big-pickle) | AI-Provider: opencode | AI-Tool: OpenCode | AI-Role: Drafted

Implementation note (2026-12-25, P0.2 hardening): login binds the OIDC `state` to an `HttpOnly` double-submit cookie scoped to `/api/v1/auth`; callback requires a constant-time cookie/query match before atomically consuming server-side state via the conditional `UPDATE` row count. State creation is done only after authorization-URL/discovery succeeds, and startup metadata failures return generic 503. Redirect/endpoint/issuer validation uses parsed URLs (HTTPS, or HTTP only for exact loopback hosts), rejecting userinfo, fragments, issuer query strings and hostname-prefix spoofs. ID tokens with multiple audiences require matching `azp`. Requested tenants must be active memberships; unknown tenants fail 403 instead of silently falling back. Logout and session lookup storage failures fail closed with 503 rather than claiming revocation; active-membership ordering is deterministic. These controls do not remove the owner dependency on OIDC enrollment (R-01).

Follow-up (2026-12-27, cross-model review fixes): issuer/endpoint validation rejects bare trailing `?`/`#` and endpoint query strings at the raw-string level; OIDC state consumption re-checks expiry against the database clock inside the conditional single-use UPDATE (SQLite truncates to seconds, expiring early and fail-closed); an explicitly empty `requested_tenant` is rejected with 400 and a stored empty hint fails closed at callback; the state cookie is cleared on every failed-callback path; logout returns 503 when server-side revocation cannot be confirmed and audits the no-session no-op; protected-route session-store lookup failures fail closed with 503 rather than 401.

AI-Model: DeepSeek V4.1 Flash 1214 Free (deepseek-v4.1-flash-free) | AI-Provider: opencode | AI-Tool: OpenCode | AI-Role: Author
