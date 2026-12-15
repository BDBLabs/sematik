# ADR-0021: Authorized verification of protected previews

Status: Accepted for this delivery cycle.

## Context

Vercel Authentication protects preview deployments by design. The production directive forbids bypassing that protection to make tests pass, while still requiring deployed behavior verification.

## Decision

1. Unauthenticated requests are used to record the true protection status (302). Protected behavior is verified with `vercel curl` using the authenticated Vercel CLI account, which is an authorized verification mechanism, not a permanent bypass credential.
2. No Vercel protection bypass secret is created, committed, transmitted in prompts or passed in command-line arguments. Existing protection is not disabled.
3. Evidence distinguishes public reachability from authenticated verification and records both observations.

## Consequences

- Automated third-party E2E tools cannot reach protected previews without an owner-provided authorized mechanism; those checks remain blocked for protected previews and must run against an authorized staging configuration or locally.
- Production-domain checks remain public only where the owner has configured them that way and are not treated as proof of application authorization.

AI-Model: Big Pickle (big-pickle) | AI-Provider: opencode | AI-Tool: OpenCode | AI-Role: Drafted
