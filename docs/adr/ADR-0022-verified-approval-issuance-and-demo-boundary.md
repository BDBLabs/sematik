# ADR-0022: Verified approval issuance, SQL binding, and demo boundary

Date: 2026-12-23
Status: Accepted

Addresses: I-11, I-12, I-16 (builds on ADR-0008). Resolves the strictness of
contradicting evidence from the open questions in ADR-0008 §8.

## Context

ADR-0008 defines `control.verify_approval()` as the authority boundary that
produces an immutable `VerifiedApproval` token. Execution modules must not
accept caller-authored fields or the Control store itself as proof of approval.
The initial implementation exposed two gaps:

- Python objects could be constructed or copied with matching fields and
  treated as proof of verification.
- SQL lowering was governed only by mapping and plan digests, not by SQL
  source-table and dialect inputs.
- Artifact/question and contradictory-evidence completeness was not explicit.
- Demo and governed routes needed a visible, fail-closed separation.

## Decision

### 1. Verified token issuance

`VerifiedApproval` is an immutable execution artifact. It must be issued only
by a successful `control.verify_approval()` call.

A token contains an issuance nonce recorded by the verification path. Execution
modules accept only the exact token object registered by successful verification;
copying fields or copying a nonce onto another object is not sufficient. Registration
is restricted to the Control verifier and is process-local.
The nonce is process-local and is not a reusable proof outside the process that
performed verification. Persistent or distributed deployments must use a
signed or durable issuance record instead of relying on this local mechanism.

The token class rejects normal public construction and exposes no caller-facing
`issue` operation. Compiler, runner, and SQL lowering compare the exact token,
its mapping digest, and its behavior digest. Arbitrary dictionaries or
objects with matching fields are refused.

### 2. Artifact and question completeness

`verify_approval()` requires a nonempty source-artifact identifier. Without it,
verification fails.

For the supplied artifact:

- every `QuestionRaised` event touching the artifact must have a resolution for
the same question identity;
- a resolution must carry a nonempty `resolution` payload;
- resolution events must bind to the same mapping or contain no conflicting
mapping binding;
- unresolved questions block approval.

Question resolution is matched by stable `question_id` payload identity, not
by comparing raised and resolved event IDs.

### 3. Contradicting evidence completeness

The strict rule is adopted: verification discovers `EvidenceAttached` events
for the artifact/mapping whose stance is `CONTRADICTS` and requires every such
item to be cited by a referenced, resolved question.

An approval that omits a stored contradictory evidence event is not sufficient.
Evidence references and contradiction-citation references must be in the same
control store and bind to the verified mapping or artifact scope.

### 4. SQL binding

Python and SQL lowering both operate from the same verified mapping/plan pair.
SQL lowering additionally binds:

- source table name;
- SQL dialect;
- lowered step list;
- mapping digest.

The approval plan digest must cover these SQL inputs. Governed SQL compilation
requires a verified token and refuses a token bound to another plan/table/dialect.
Demo SQL compilation is explicitly opt-in and labeled `demo-unverified`.

### 5. Demo boundary

Only `/api/v1/demo/*` endpoints may use demo approval or synthetic data. Demo
responses must return `approval: demo-unverified`. Demo endpoints must not
receive real customer data and must not be presented as governed conversion.

Governed `/api/v1/compile`, `/api/v1/compile-sql`, and `/api/v1/execute`
require an `approval_id`. Caller-provided `approved_by`, `approval_ref`,
`golden_plan_digest`, or other Mapping fields never establish authority.
When a durable Control store is unavailable, governed routes fail closed.

## Consequences

- A forged Python object cannot satisfy execution without successful
  `control.verify_approval()` in the same process.
- Cross-process or distributed issuance requires a signed/store-backed token
  mechanism before those deployments are considered governed.
- Contradictory evidence is strictly blocking until cited and resolved.
- SQL lowering is bound to its source table and dialect, avoiding reuse of an
  approval for an unintended SQL execution target.
- Demo routes remain available for synthetic/test use without weakening
  governed production behavior.

## Validation

Required tests:

- direct constructor and fake-object refusal;
- missing or spoofed issuance nonce refusal;
- empty mapping/plan digest refusal;
- missing artifact or resolution refusal;
- raised/resolved question identity match;
- contradictory evidence discovery and citation;
- SQL source-table/dialect/step mismatch refusal;
- demo routes returning `demo-unverified`;
- compiler and runner not importing the Control store.

AI-Model: mai-code-2-flash
AI-Provider: github-copilot
AI-Tool: OpenCode
AI-Role: Drafted
