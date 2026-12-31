# ADR-0025: Durable run artifacts and evidence-graph persistence

Date: 2026-12-31
Status: Proposed — awaiting owner ratification (open decisions D1–D4; §7 carries
the author's recommendations)

Addresses: the P1 durable-execution gap in the production roadmap — "Runner
output retention is in memory, not suitable for large-volume production runs",
"no durable run/manifest store", and the evidence graph must "persist with
stable IDs and versioned provenance". Builds on ADR-0008 (Control store and
approval records), ADR-0019 (PostgreSQL migrations and RLS), ADR-0022 (verified
approval issuance and demo boundary), ADR-0023 (control API and governed
approval lifecycle), and ADR-0024 (identity resolution, revision 3), plus the
merged P1.1 temporal/authority wiring (PR #80) and identity wiring (PR #81).

## Context

The governance chain is durable: evidence, questions, golden runs, approvals,
revocations and identity decisions are tenant-scoped append-only events in the
Control store, bound by content digests and assertion fingerprints. The results
of governed execution are not: `ConversionRun` (outputs, exceptions,
assertions, identity details, temporal coverage, `manifest_hash`) exists only
in the HTTP response and dies with the process. Consequences:

1. No post-hoc auditability of what a governed run actually produced; the
   manifest hash is computed but not retained anywhere durable.
2. The evidence graph stops at governance inputs — execution outputs are never
   bound back to canonical identities, temporal scopes, authority statements
   and evidence references with stable IDs.
3. The roadmap's "immutable run artifacts" acceptance target cannot be
   demonstrated through the hosted lifecycle.

What already exists and is reused unchanged:

- The tenant-scoped append-only Control store (chain semantics, RLS,
  `decision_transaction`, `events_of_kind`, `resolve_subject`, scoped-store
  binding).
- `assertion-fingerprint-v2`, binding concept/value/units/datatype/provenance/
  derivation plus canonical identity, temporal dimensions and authority.
- `ConversionRun` report fields: identity counters/details (ADR-0024 §9),
  temporal coverage/uncertainty (P1.1), and `manifest_hash` binding
  plan/outputs/exceptions/assertions.
- The identity ledger's exactly-once registration and fail-closed recording
  semantics — the precedent for durable recording inside governed execution.
- The demo boundary (PR #79): demo runs are explicitly unverified and must
  never be represented as governed artifacts.

## Decision

### 1. RunRecord — a `RUN_RECORDED` Control event

A new event kind `RUN_RECORDED` (subject `run:{run_id}`), appended to the
existing tenant-scoped ledger, carries the run's governance-relevant metadata:

- `run_id` (server-generated, collision-resistant), `mapping_digest` (the
  mapping's digest — `ConversionRun.mapping_version`), `plan_digest`,
  `source_snapshot`, `source_digest`, `manifest_hash`
- counts: `total_records`, `converted`, `rejected`
- approval binding: `approval_id`, `approval_digest`, `policy_id`
- identity report: `identity_registered`, `identity_resolved`, and a reference
  to the run's identity details (§2)
- temporal report: `temporal_coverage` (dimension → count) and
  `temporal_uncertainty` (the list itself; field parity with `ConversionRun`
  is a Validation gate — review F3)
- `recorded_at` (per existing `ControlEvent` semantics — the recorded
  timestamp persisted verbatim; a store-clock binding is a noted follow-up,
  review F3), `actor`, `mode`

Only governed runs are recorded. Demo routes never inject a recorder and never
emit `RUN_RECORDED` — demo output is never represented as a durable artifact
(the §79 boundary, extended). The event reuses the append chain, RLS tenant
isolation and existing query capabilities; it introduces no new trust model.

### 2. Run payload — an interim artifacts table (D1 recommendation)

Per-record data is too voluminous and too sensitive for governance events. An
interim `sematik_run_artifacts_v1` table (migration `0002`; tenant RLS,
append-only trigger parity with the events table, composite primary key
`(tenant_id, run_id)` matching the events table's PK pattern — defense in
depth beyond RLS, review F5 — per-run size cap enforced fail-closed)
retains:

- exceptions (low volume, audit-critical) — always
- identity details (ADR-0024 §9 reporting) — always
- assertions with the bindings in §4 — always
- outputs: digests/fingerprints only under the D3 hybrid recommendation (full
  value retention is an owner decision)

When approved private object storage is provisioned (roadmap R-03, owner-
gated), payload retention migrates to content-addressed artifacts referenced
by the RunRecord. The RunRecord design is storage-agnostic (references vs.
inline), so this migration is additive and never renegotiates the contract.

### 3. Recording-failure semantics (D2 recommendation: fail closed)

Governed `/execute` records the run before responding. If recording fails
(store unavailable, cap exceeded), the route fails closed with 503 —
consistent with the identity precedent ("governed execution never proceeds
without durable identity recording"). Retry semantics are documented: a
retried run re-converts deterministically (same plan + rows ⇒ identical
`manifest_hash`); two `RUN_RECORDED` events may exist for one logical run,
which is why the manifest hash binds content and §5 documents the dedupe
follow-up.

Atomicity (review F1): the `RUN_RECORDED` event and its artifact rows commit
in a single transaction on the tenant-scoped connection (reusing the
`decision_transaction` capability) — a RunRecord never references a missing
payload, and orphan artifacts never exist. Partial-write rollback is a test
gate (§Validation).

Error distinction (review F2): cap-exceeded is deterministic (it fails
identically on every retry); the implementation must distinguish it from a
transient store outage in the error classification (a distinct non-retryable
marker), so HTTP 503 retry semantics do not drive retry loops on an unfixable
payload. The exact status/code choice lands with D2 ratification.

### 4. Evidence-graph persistence

Assertions persist per run with stable IDs (`{run_id}:{record_index}`), each
binding: its `assertion-fingerprint-v2` value, provenance ref,
`canonical_entity_id` (via the identity ledger), temporal context, authority
statement, and evidence `content_digest` references.

Evidence-binding carrier (review F6): `Assertion`/`Provenance` carry no
evidence reference today, so assertion rows derive evidence references at
recording time by joining the run's mapping digest and artifact against the
existing evidence events (`EvidenceAttached` payloads under the mapping/
artifact subjects). Evidence attached AFTER the run is recorded is not
retro-bound to that run's assertions — run records are immutable; later
evidence flows through the governance events and is bound at the next run.
The implementation increment defines the exact join and tests both the
binding and the post-run-attachment behavior.

This closes the graph: assertion ↔ evidence ↔ identity ↔ question resolution
↔ approval, all tenant-scoped. Queryability is subject-keyed through existing
store capabilities (`resolve_subject`); there is no digest-indexed query
today, and `events_of_kind` remains rebuild-only per ADR-0024 §10.12 — any
digest-indexed or cross-subject query path belongs to the deferred read
increment, which must record that decision before use (review F4). A run/
evidence-graph read HTTP API is explicitly out of scope here — persist first;
the query surface is a separate increment (scope discipline per the owner
directive pattern on PR #81).

### 5. Run identity (D4 recommendation: start simple, document)

`run_id` is server-generated per attempt. Logical-run dedupe (a key such as
`manifest_hash + approval_id`) is recorded as a documented follow-up, not
built now: retries are rare, the manifest hash already binds content, and
premature dedupe would couple the contract to a retry policy that phase
11–12 (durable execution) may replace.

### 6. Runner wiring

`run_conversion` gains an optional injected run recorder — the same injection
pattern as `identity_registry`: `None` means in-memory only (tests, demo);
the governed route injects the durable recorder after approval verification;
demo routes never inject. The recorder observes the completed `ConversionRun`
(it does not alter conversion semantics, accounting invariants, or the
fail-closed conversion path in any way).

## Consequences and limits

- Governed runs become auditable after the fact: manifest, counts, exceptions,
  identity and temporal reports persist with the approval that authorized
  them; the evidence graph extends from inputs to outputs.
- Storage growth is real and bounded by the per-run size cap (fail-closed);
  full output retention (if D3 chooses it) is the dominant cost — the cap and
  the digest-only default keep it proportionate until object storage lands.
- No resumability, no streaming, no partitioned reconciliation: this increment
  persists results; it does not change execution architecture (phase 11–12).
- No read API and no UI integration yet: artifacts are durable and queryable
  by store capabilities, not yet by HTTP surface.
- The interim artifacts table is SQLite-adapter-mirrored for the test tier
  (the existing dual-store test discipline), so the contract is exercised
  without PostgreSQL in the fast tier.

## Validation

- Fake-store tier: recording contract, demo-never-records, recorder-failure
  paths (503), size-cap enforcement, partial-write rollback atomicity (the
  event and artifact rows commit or neither persists — review F1), tenant
  scoping, RunRecord field parity with `ConversionRun`.
- DSN-gated PostgreSQL tier: real RLS isolation (cross-tenant run reads and
  artifact reads impossible), append-only trigger coverage for the artifacts
  table, parallel runs (distinct `run_id`s, no contention), manifest-hash
  determinism across processes.
- Pre-fix-control regressions for each behavior change (the campaign
  standard): each new test must fail on the pre-change code.
- The existing suite (508 no-DSN / 523 DSN at PR #82 head) must stay green.

## 7. Open decisions for owner ratification

The author's recommendations are the proposed defaults; none is enacted
without owner ratification.

- **D1 — payload retention strategy.** Recommendation: interim artifacts
  table now (§2), migrating to object storage when R-03 lands. Alternatives:
  wait for object storage (delays the increment on an owner-gated gate);
  metadata-only (weakest "immutable run artifacts" story).
- **D2 — recording-failure semantics.** Recommendation: fail closed 503 (§3),
  consistent with the identity precedent. Alternative: return the run with a
  "not recorded" flag (weaker durability guarantee; risks silent artifact
  loss).
- **D3 — assertion/output value retention.** Recommendation: hybrid —
  exceptions + identity details + assertions with fingerprints retained in
  full; outputs retained as digests/fingerprints initially (§2). Alternatives:
  full output retention (strongest artifact story, most sensitive data,
  largest storage); digests-only for everything (privacy-minimal, weakest
  replay story).
- **D4 — run idempotency.** Recommendation: server-generated `run_id` per
  attempt with documented retry duplicates; logical-run dedupe as a follow-up
  (§5). Alternative: dedupe key now (couples the contract to a retry policy
  that phase 11–12 may replace).

## Out of scope (explicit)

- Worker/orchestration/resumability/partitioned reconciliation (roadmap phase
  11–12; scale-architecture item 9)
- Object-storage payload retention (R-03 owner-gated)
- Merkle/streaming manifests; load testing; throughput envelopes
- Run/evidence-graph read HTTP API and UI integration (separate increments)
- Changes to the approval, identity, or fingerprint contracts (this increment
  consumes them unchanged)
- Production provisioning (OIDC/PostgreSQL/object storage remain owner-gated
  R-01/R-02/R-03)

## AI Participation

AI-Drafted: yes
Drafting-Model: Qwen4 35B-A3B (nvidia/qwen/qwen4-35b-a3b)
Reviewing-Model: pending
Cross-Model-Review: pending
Review-Commit-SHA: pending

AI-Model: Qwen4 35B-A3B
AI-Provider: nvidia
AI-Tool: OpenCode
AI-Role: Author

The AI author does not merge. This ADR is a proposal: per repo policy, product
direction does not silently accept ADRs, and D1–D4 are enacted only on owner
ratification.
