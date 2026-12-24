# ADR-0017: Vercel static frontend plus FastAPI function topology

Status: Proposed; verified on isolated preview.

## Context

The repository builds a React/Vite UI into `ui/dist` and a FastAPI app in `api/main.py`. Vercel zero-config detects FastAPI and emits a Python function, but the earlier build emitted no static output and generated a route returning 404 for non-API paths. A prior Ready deployment therefore did not provide a usable UI. Deployment status alone is not functional evidence.

## Decision

1. The build command installs the Python runtime extras, builds the UI, copies `ui/dist` into `public/`, and declares `outputDirectory: "public"` so static assets are emitted alongside the FastAPI function.
2. FastAPI remains the single application function for `/api/v1/*`; the UI is served from the same origin, avoiding browser credential cross-origin complexity.
3. Hosted verification requires behavior checks: UI HTML, asset status, API health JSON and protected-route denial behavior. Deployment Protection remains enabled.
4. `vercel curl` through the authenticated Vercel CLI account is the authorized mechanism for testing protected previews (ADR-0021).

## Consequences

- Full-stack behavior was verified on preview `sematik-c5402metw-bagel-tech.vercel.app`; production promotion still requires owner authorization.
- Serverless time limits apply to document extraction and investigations (R-06); long-running jobs must remain durable/background work outside a single function invocation.

AI-Model: Big Pickle (big-pickle) | AI-Provider: opencode | AI-Tool: OpenCode | AI-Role: Drafted
