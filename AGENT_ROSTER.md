# Agent roster and actual participation

AI-Model: Big Pickle (big-pickle) | AI-Provider: opencode | AI-Tool: OpenCode | AI-Role: Author
Exact model version is not exposed by this runtime; `big-pickle` is the most specific identifier available.

| Role | Responsibility | Actual participant | Status |
|---|---|---|---|
| Lead Implementation Agent | Orchestration, integration, migrations, evidence | Big Pickle (big-pickle), provider `opencode`, tool OpenCode | Active |
| Principal Systems Architect | Independent architecture/code review of exact commit | Requested: Step 5 Preview (nvidia/stepfun-ai/step-5-preview, NVIDIA) via available CLI; previously: claude-sonnet-5-5 (Anthropic) via `claude` CLI; gpt-6 (OpenAI) via `codex` CLI | REQUESTED; commit 6921738 |
| Security Reviewer | AuthN/AuthZ, data handling, upload and deployment security | Requested: Step 5 Preview (nvidia/stepfun-ai/step-5-preview, NVIDIA) via available CLI; previously: claude-sonnet-5-5 (Anthropic) via `claude` CLI; gpt-6 (OpenAI) via `codex` CLI | REQUESTED; commit 6921738 |
| QA and Verification Agent | Functional, regression, end-to-end acceptance | Node/pytest suites executed by Lead; independent QA model not yet appointed | IN PROGRESS |
| UX Reviewer | Usability, accessibility, workflow verification | UI implementation agent (same underlying model as Lead, therefore not independent) | IN PROGRESS |
| Documentation Steward | ADRs, evidence, risks, decisions, release records | Big Pickle (big-pickle), provider `opencode` | Active |
| Owner | Final institutional and production release authority | Repository owner (human) | AUTHORIZATION NOT OBTAINED |

Orchestrated implementation subagents in this cycle run on the same available model as the Lead and are used for parallel implementation only. They are not represented as independent review. Independent review must be performed by a genuinely different model CLI where available; the model name, provider and reviewed commit SHA will be recorded here before any review claim is made. No simulated owner approval is permitted.
