# ADR-0023: Control API and governed approval lifecycle

Date: 2026-12-25
Status: Proposed — implementation note

Addresses: P0 Control-plane blockers in the production roadmap. Builds on
ADR-0008 (Control store and approval records), ADR-0019 (PostgreSQL migrations
and RLS), and ADR-0022 (verified approval issuance and demo boundary).

## Context

The durable `PostgresControlStore` exists, but governed `/api/v1/compile`,
`/api/v1/compile-sql` and `/api/v1/execute` still have no API path for creating
the evidence, questions, golden runs, approvals and revocations they verify.
Operators and reviewers had no tenant-scoped HTTP lifecycle, and approval
records were previously only writable through direct Python store calls. That
made the governed path effectively unavailable and left body-supplied
approval-like fields as the only apparent input.

## Decision

### 1. Tenant-scoped Control API

Add authenticated `/api/v1/control` endpoints for:

- attaching `SUPPORTS` / `CONTRADICTS` evidence to a mapping digest and artifact;
- raising and resolving artifact questions with optional cited evidence IDs;
- recording server-computed golden runs;
- creating, reading and revoking approvals;
- reading individual Control events.

Requests use strict DTOs (`extra="forbid"`, bounded strings and SHA-256 hex
identifiers). Actor, tenant, issuer, approver, mapping digest, executable plan
digest, SQL source-table/dialect digest, golden set digest, golden result and
event timestamps are derived from the authenticated `Principal` or server-side
compilation and execution. Request bodies cannot supply an actor, approver,
golden `PASS` result or other governance authority. Caller-supplied Mapping
fields such as `approved_by` remain structural inputs only and never grant
authority.

### 2. Approval binding and verification

`api/control.py` compiles the submitted mapping and steps server-side before
creating a golden run or approval. SQL approvals bind the lowered step list via
`sql_plan_digest(mapping, steps, source_table, dialect)`. Golden runs execute
the compiled plan server-side over supplied synthetic records and record
`mapping_digest`, `plan_digest`, canonical `golden_set_digest`, checked count
and result in the immutable golden event.

Approval creation runs the same reference validator as `verify_approval` before
appending the event. It requires:

- `approver == event.actor` and nonblank approver/policy IDs;
- a passing golden run for the exact mapping digest and plan digest with a
  nonblank golden-set digest and at least one checked record;
- evidence events matching mapping, artifact and explicit stance;
- resolved question events for raised questions touching the artifact;
- every `CONTRADICTS` evidence event, including omitted ones, cited by a
  resolved question;
- no unresolved question for the artifact.

Revocation writes an `ApprovalRevoked` event for the authenticated actor;
`verify_approval` rejects revoked approvals for both governed compile and
execution.

### 3. Durable store and fail-closed resolution

Production Control resolution accepts only `PostgresControlStore` configured
from `SEMATIK_PROJECT_DATABASE_URL`. The store is bound per request with
`scoped(tenant_id=principal.tenant_id, issuer=principal.issuer,
actor_id=principal.actor_id)`. `ScopedControlStore.append` and
`PostgresControlStore.append` refuse events whose actor differs from the
authenticated actor. Missing store configuration or store exceptions return 503;
unknown or cross-tenant event IDs return 404. Control responses and governed
errors are `Cache-Control: no-store`.

SQLite adapters are test fakes injected through FastAPI dependency overrides
only. A real PostgreSQL/RLS integration for the Control API requires configured
test DSNs and is not claimed by unit tests alone.

### 4. Roles

`src/sematik/access.py` separates Control actions:

| Role | Control actions |
|---|---|
| `analyst` | `control:read`, `control:evidence`, `control:golden` |
| `reviewer` | `control:read`, `control:question:resolve`, `control:approve`, `control:revoke` |
| `conversion_operator` | `control:read` |
| `tenant_reader` | `control:read` |

Analysts gather evidence and run golden checks; reviewers resolve questions,
approve and revoke. Operators execute approved plans; readers can inspect
events. Route dependencies enforce these actions before store access.

### 5. Governed compile and execute

`/api/v1/compile`, `/api/v1/compile-sql` and `/api/v1/execute` require a
configured Control store and an `approval_id`. They bind the scoped store,
verify the approval against the server-derived mapping/plan/SQL digest and
artifact, and issue the existing process-local `VerifiedApproval` token before
compilation or execution. Request-shape validation (missing `approval_id`) is
still a 400 before store resolution; a configured-but-unavailable store fails
closed with 503.

**Implementation note (post-merge N3, 2026-12-30):** `approval_id` is
supplied in the request body: a `Body` field on `/api/v1/compile` and
`/api/v1/compile-sql`, and a field of the `ExecutionPayload` body on
`/api/v1/execute`. An earlier increment accepted it as a query parameter; it
moved to the body so the identifier travels with the bound payload it
verifies. Callers on the old query contract must migrate — a query-only
`approval_id` is rejected with 400.

## Consequences and limits

- Governed approval lifecycle is now observable and testable through the API
  with tenant and role separation; governed routes no longer depend on an
  unwired `_configured_control_store` helper.
- Golden-run evidence is server-computed and bound to exact mapping/plan and
  golden-set content.
- `VerifiedApproval` token issuance remains process-local; durable truth is the
  append-only tenant event log, and cross-process verification re-reads it.
- Binding an approval to a persisted source snapshot and durable run artifacts,
  real PostgreSQL/RLS Control integration, production identity/database/object
  storage, and authenticated browser acceptance remain open P0/P1 gates. This
  ADR is not a production-readiness claim.

## Validation

- `tests/test_control_api.py`: full tenant/role-separated lifecycle, store
  reconstruction (restart proxy), body-authority refusal, unresolved
  question/contradiction blocking, golden failure, SQL/Python plan-kind
  separation, revocation, cross-tenant denial, missing store 503 and store
  failure 503, cache-control no-store.
- `tests/test_control.py`: strengthened approver/policy/actor binding, golden
  mapping/golden-set/checked checks, evidence artifact binding.
- `tests/test_control_postgres.py`: scoped store actor binding before DB I/O.
- Full regression, Ruff and compile checks recorded in the PR evidence.

AI-Model: DeepSeek V4.1 Flash 1214 Free (deepseek-v4.1-flash-free)
AI-Provider: opencode
AI-Tool: OpenCode
AI-Role: Drafted
