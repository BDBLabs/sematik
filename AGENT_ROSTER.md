# Agent roster and actual participation

AI-Model: Big Pickle (big-pickle) (initial implementation, provider `opencode`, tool OpenCode) | AI-Role: Author
AI-Model: DeepSeek V4.1 Flash 1214 Free (deepseek-v4.1-flash-free) (remediation and evidence update, provider `opencode`, tool OpenCode) | AI-Role: Author
AI-Model: Flint v1.1 (`recursive/flint-v1.1`) (independent cross-model reviewer, provider `vercel`, tool OpenCode subagent) | AI-Role: Reviewed
Exact model versions beyond the identifiers above are not exposed by the runtime; those are the most specific available identifiers.

| Role | Responsibility | Actual participant | Status |
|---|---|---|---|
| Lead Implementation Agent | Initial implementation, integration, migrations, evidence (`454d26b`…`e4e3d32`) | Big Pickle (`big-pickle`), provider `opencode`, tool OpenCode | Completed for implementation scope |
| Remediation Author | Independent-review remediation, PostgreSQL RLS verification, evidence updates (`9f55cfd` and docs commit) | DeepSeek V4.1 Flash 1214 Free (`deepseek-v4.1-flash-free`), provider `opencode`, tool OpenCode | Completed |
| Principal Systems Architect | Independent architecture/code review of exact commits | Flint v1.1 (`recursive/flint-v1.1`), provider `vercel`, tool OpenCode subagent (`ses_d5e86c173ffeK13Sa2Fdera4I6`) | COMPLETED — review 1 of `e4e3d32`: BLOCKER + findings; re-review of `9f55cfd`: PASS, no unresolved BLOCKER/HIGH |
| Security Reviewer | AuthN/AuthZ, RLS/tenant isolation, data handling, upload and deployment security | Flint v1.1 (`recursive/flint-v1.1`), provider `vercel`, tool OpenCode subagent (same independent reviewer) | COMPLETED for code head `9f55cfd`; reports in `docs/production/reviews/`; docs-only delta confirmation recorded in PR #74 |
| QA and Verification Agent | Functional, regression, PostgreSQL integration, preview verification | Python/PostgreSQL/UI/typecheck/build/Ruff suites executed by the implementing models; Flint v1.1 independently re-ran Python, PostgreSQL RLS, Ruff and policy inspection; independent QA model not appointed | IN PROGRESS (browser E2E and production checks outstanding) |
| UX Reviewer | Usability, accessibility, workflow verification | UI implementation models (not independent); Node tests 27 passed | IN PROGRESS (browser acceptance pending) |
| Documentation Steward | ADRs, evidence, risks, decisions, release records | Big Pickle (`big-pickle`); updated by DeepSeek V4.1 Flash 1214 Free (`deepseek-v4.1-flash-free`) | Completed for this update |
| Owner | Final institutional, release and merge authority | Repository owner (human) | AUTHORIZATION NOT OBTAINED |

## Independent reviewer identity and coverage

- Reviewer: Flint v1.1, model id `recursive/flint-v1.1`, provider `vercel` (runtime configuration), tool OpenCode subagent. This is a genuinely different model from the drafting model Big Pickle (`big-pickle`, provider `opencode`) and the remediation model DeepSeek V4.1 Flash 1214 Free (`deepseek-v4.1-flash-free`, provider `opencode`).
- Review 1: exact commit `e4e3d32fa2b49bd3a1fc2b96a7140f96326f14dc`; verdict FINDING (BLOCKER) + HIGH/MEDIUM/LOW; report `docs/production/reviews/2026-12-23-e4e3d32-flint-v1.1.md`.
- Re-review: exact commit `9f55cfd047382995d0e5d4044551c47c69cbaebc`; verdict PASS, no unresolved BLOCKER/HIGH; new MEDIUM/LOW notes N1–N3 documented in `RISKS.md` (R-13–R-15); report `docs/production/reviews/2026-12-23-9f55cfd-flint-v1.1.md`.
- Docs-only delta: a follow-up commit updates governance/evidence documents only; Flint v1.1 was asked to confirm the exact final head contains no code changes beyond `9f55cfd`. Confirmation is recorded in PR #74 (reviewer had no GitHub write tool, so the AI author records its returned confirmation verbatim; no fabrication).

## Review attempts that did not produce a review

The following reviewer routes were attempted before Flint v1.1 and failed or were unavailable; no review claim is made for any of them: Step 5 Preview (`nvidia/stepfun-ai/step-5-preview`) via available CLI — timed out twice; `claude-sonnet-5-5` (Anthropic) via `claude` CLI — weekly limit; `gpt-6` (OpenAI) via `codex` CLI — rejected/not available; GPT-6.3 Astra — expired sign-in; Muse Ember — free-tier limit; OpenRouter `INTELLECT-4 (free)` — provider error. Details are logged in `requests/2026-12-15-production-readiness-review.md`.

Orchestrated implementation subagents in the earlier cycle ran on the same available model as the Lead and are not represented as independent review. No simulated owner approval is permitted or claimed.
