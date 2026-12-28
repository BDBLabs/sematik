# ADR-0024: Identity resolution contract

Date: 2026-12-28
Status: Proposed — contract first; implementation follows owner approval of the open decisions below.

Builds on ADR-0008 (Control store and approval records), ADR-0019 (PostgreSQL
migrations and RLS), ADR-0022 (verified approval issuance), ADR-0023 (Control
API), and spec §11 (identity resolution), §9 (temporal dimensions), §4
(assertions). Resolves the I-16 orphan finding for `IdentityRegistry` and the
roadmap P1.1 requirement that identity persist with stable IDs and versioned
provenance.

## 1. Concepts: three distinct layers

The contract separates three concepts that earlier drafts conflated:

1. **Source identity** — the identity assigned by the originating system.
   Namespaced by tenant: `(tenant_id, source_system, source_key)`. Example:
   `(tenant-a, "legacy-parcel-db", "001-002")`. A source identity is a
   *registration fact*, not a resolution claim.
2. **Canonical entity identity** — Sematik's stable identity for the
   underlying entity. Minted once, recorded in the ledger, never reused, never
   mutated in place. A canonical entity exists independently of sources; it may
   later acquire zero, one, or many source relationships — but only through
   governed decisions.
3. **Identity relationship** — the governed determination that a source record
   represents a particular canonical entity. The relationship is the unit of
   governance: it carries strategy, confidence, rationale, actor, reason
   (where governance requires one), and the ledger event that recorded it.

**Automatic registration boundary.** Automatic (first-encounter) registration
establishes a source identity and assigns an *initial* canonical entity in a
1:1 relationship. It must never be represented as having performed
cross-source entity resolution. Every automatic `IDENTITY_ASSIGNED` event
therefore carries `"cross_source_resolution": false` and strategy
`auto-initial` with an explicit rationale. Linking two sources to one
canonical entity is always a governed decision (reassignment target, merge, or
explicit relationship assignment) with a recorded reason and actor.

**Probabilistic matching stays in Discovery.** `probabilistic_match` remains
candidate evidence for investigation and questions. It is never called by the
registry resolution path and never independently establishes or changes
identity.

## 2. Architecture: authoritative ledger vs operational projection

- **The Control event ledger is the authoritative record of identity
  decisions.** It is the existing tenant-scoped, append-only, RLS-protected,
  per-subject-chained events table (ADR-0008/0019, PR #76 guarantees:
  per-tenant advisory-locked seq allocation, `UNIQUE (tenant_id, seq)`,
  append-only trigger, actor binding). No new table is introduced.
- **A dedicated Identity Registry provides the operational resolution
  interface and maintains a rebuildable projection.** Resolution is an O(1)
  projection lookup. **Event replay on every resolution is explicitly not the
  query architecture**: the ledger is replayed only to (re)build the
  projection — at registry construction and on explicit `rebuild()`.
- The projection is derived state. If it is lost, corrupted, or the process
  restarts, `rebuild()` reconstructs it exactly from the ledger; a rebuilt
  projection must be byte-identical in content to the pre-restart one
  (demonstrated by tests, §10).

## 3. Identifier formats and namespaces

| Identifier | Format | Generation | Notes |
|---|---|---|---|
| Source identity | `sid_` + sha256(`tenant_id` \0 `source_system` \0 `source_key`)[:12] | deterministic | recomputable without the ledger; tenant included, so the same key in different tenants is a different source identity |
| Canonical entity | `cen_` + uuid4().hex[:12] | random at mint | stable once recorded in the ledger; never reused; terminal states are irreversible |
| Identity relationship | `rel_` + uuid4().hex[:12] | random at mint | one per governing decision; superseded relationships are retained as history |

Identity namespaces are tenant-scoped end to end: ledger rows are tenant-scoped
by RLS; `sid_` embeds the tenant; projections are per-registry-instance; a
canonical id from another tenant is unknown (not merely forbidden) in this
tenant's namespace. Cross-tenant `resolve` returns `None` — absent and
other-tenant are indistinguishable (no enumeration oracle).

## 4. Registry interface (independent of the Control-store implementation)

```python
class IdentityRegistryError(Exception): ...
class IdentityConflictError(IdentityRegistryError):
    """Concurrent or competing governed decision; never silently resolved."""
class UnknownCanonicalError(IdentityRegistryError):
    """Target canonical is unknown to this tenant namespace or not active."""
class InvalidTransitionError(IdentityRegistryError):
    """Lifecycle violation (§6); no event is written."""

@dataclass(frozen=True)
class IdentityResolution:
    source_identity_id: str
    source_system: str
    source_key: str
    canonical_entity_id: str
    relationship_id: str
    strategy: str            # auto-initial | governed-manual | ...
    confidence: float
    decision_event_id: str   # ledger event that recorded the governing decision
    created: bool            # True only when this call appended a new assignment

class IdentityRegistry(Protocol):
    # -- operational resolution (projection-backed; no ledger replay) --
    def resolve(self, *, source_system: str, source_key: str) -> IdentityResolution | None: ...
    def relationships_of(self, *, canonical_entity_id: str) -> list[dict]: ...
    # -- governed writes (record a decision to the ledger; update projection) --
    def register_source(self, *, source_system: str, source_key: str) -> IdentityResolution: ...
    def reassign(self, *, source_system: str, source_key: str,
                 target_canonical_id: str, reason: str) -> IdentityResolution: ...
    # reserved for the follow-up increment (contract in §5/§6):
    # def merge_entities(self, *, source_canonical_id, target_canonical_id, reason) -> ...
    # def split_entity(self, *, canonical_id, moves, reason) -> ...
    # -- projection lifecycle --
    def rebuild(self) -> None: ...
    def close(self) -> None: ...
```

Implementations:

- **`DurableIdentityRegistry`** (governed execution): backed by the
  tenant-scoped Control ledger through the *unscoped read/append protocol*
  (`get` / `resolve_subject` / `append` on a scoped store, PR #78 binding) plus
  one new read capability, `events_of_kind(kind)` (§7). Used by governed
  `/execute`; identity decisions are durable and explainable.
- **`InMemoryIdentityRegistry(*, label)`** (demo execution): same interface, no
  ledger, no durability. The label is mandatory and is surfaced in demo run
  responses (`identity_storage: "in-memory-non-durable"`). Demo execution may
  use it; demo output is never represented as governed identity.

`resolve` is strictly read-only: it never auto-registers. `register_source` is
the resolve-or-assign operation used by the runner.

## 5. Event schemas (ledger, append-only)

Kinds: existing `IDENTITY_ASSIGNED`, `IDENTITY_REASSIGNED`; new (reserved in
this increment, producers in the follow-up): `IDENTITY_ENTITY_MERGED`,
`IDENTITY_ENTITY_SPLIT`.

Subjects: source-scoped decisions use `identity:source:{sid}`; canonical-topology
decisions use `identity:canonical:{cid}`. The per-subject prev chain (PR #76)
makes each decision history tamper-evident.

Every identity event payload carries the schema tag
`"schema": "sematik-identity-decision-v1"` and the common provenance fields
`operation`, `actor` (must equal `event.actor`; validated on append),
`strategy`, `confidence`, `rationale`. Replay validation rejects unknown schema
versions fail-closed — a projection is never silently mis-built from
uninterpretable events.

**IDENTITY_ASSIGNED** (operation `source_assigned`; subject `identity:source:{sid}`):

```json
{
  "schema": "sematik-identity-decision-v1",
  "operation": "source_assigned",
  "source_identity": {"id": "sid_…", "source_system": "…", "source_key": "…"},
  "canonical_entity_id": "cen_…",
  "relationship": {"id": "rel_…", "strategy": "auto-initial", "confidence": 1.0,
                   "rationale": ["first encounter; no cross-source resolution performed"]},
  "cross_source_resolution": false,
  "reason": ""
}
```

`cross_source_resolution: false` is a positive statement on the event itself:
automatic registration did not resolve entities across sources. Governed
assignment paths that do link sources must set it `true` and carry the
governing reason.

**IDENTITY_REASSIGNED** (operation `source_reassigned`; subject
`identity:source:{sid}`):

```json
{
  "schema": "sematik-identity-decision-v1",
  "operation": "source_reassigned",
  "source_identity": {"id": "sid_…", "source_system": "…", "source_key": "…"},
  "from_canonical_id": "cen_…",
  "to_canonical_id": "cen_…",
  "relationship": {"id": "rel_…", "strategy": "governed-manual", "confidence": 1.0,
                   "rationale": ["…"]},
  "superseded_relationship_id": "rel_…",
  "reason": "required, non-empty",
  "cross_source_resolution": true
}
```

Validation before append: reason non-empty; `to_canonical_id` exists in this
tenant's projection and is `active`; actor is the authenticated decision
actor. The superseded relationship is retained (never deleted); lineage remains
complete.

**IDENTITY_ENTITY_MERGED / IDENTITY_ENTITY_SPLIT** (contract reserved):

- Merge retires canonical A (`merged_into` → B, terminal) and moves all of A's
  active relationships to B under one decision event (subject
  `identity:canonical:{B}`), with reason + actor. Idempotency: merging an
  already-merged/split canonical is an invalid transition.
- Split retires canonical A (`split_into`, terminal); **every** active
  relationship of A must be explicitly distributed to target canonicals —
  existing active ones or ones minted by the same decision. No silent remainder
  (§10 test: uncovered split is invalid). Subject `identity:canonical:{A}`.

Reassignment, merge, and split are **distinct governance operations** with
distinct events, subjects, validations, and lifecycle effects. They are never
variations of one mapping update: reassignment moves a source relationship
between canonicals; merge folds one canonical into another; split redistributes
a canonical's relationships. A decision API must expose them as separate
operations.

## 6. Lifecycle transitions

Canonical entity states:

```
            (mint: auto-initial assignment or split)
                        │
                        ▼
                    active ──────────────┐
                        │                │ entity_merged (into active B)
          entity_split  │                │
                        ▼                ▼
                  split_into        merged_into      [terminal, irreversible]
```

- `active` is the only state that can participate in relationships, be a
  reassignment target, or be merged/split.
- Terminal states (`merged_into`, `split_into`) are irreversible. Correction of
  a bad merge/split is done with new governed decisions against surviving
  entities (e.g. reassign relationships to a newly minted canonical), never by
  resurrecting a terminal entity.

Relationship states:

```
   active ──(reassign)──► superseded        [retained as history]
   active ──(merge/split move: canonical reference updated by the decision event;
           state remains active; move history derivable from the ledger)
```

Invalid transitions (each raises a typed error and writes **no** event):
reassign to unknown/inactive/terminal canonical; reassign without reason;
reassign where actor ≠ authenticated actor; self-merge; merge of/split with a
non-active canonical or target; split leaving any relationship uncovered;
split/merge of a terminal canonical; any cross-tenant canonical reference;
append with `event.actor` ≠ bound actor (store-level rejection, PR #76).

## 7. Persistence and concurrency strategy

**Persistence.** Identity decisions persist as Control ledger events in the
existing tenant-scoped table — no new schema, no new RLS surface. The projection
(`sid → governing resolution`, canonical states, relationship states) is
rebuildable via `events_of_kind` replay in seq order. One new read capability
is proposed on the store protocol: `events_of_kind(kind) -> list[ControlEvent]`
(tenant-scoped, seq-ordered, read-only), implemented for PostgreSQL and the
test fakes. This is the only ledger-scan path; resolution never uses it.

**Conflict prevention (transactional, without new locks).** The per-subject
prev chain already provides the serialization point:

- *Duplicate registration*: two concurrent `register_source` calls for the same
  source both see an empty chain and propose `prev=None`. Exactly one append
  succeeds (prev validation passes); the loser's append fails prev-chain
  validation because the chain head moved. The loser reloads the subject chain,
  adopts the winner's assignment, and returns it idempotently (`created=False`).
  Bounded retry (3 attempts), then fail closed. Result: exactly one
  `IDENTITY_ASSIGNED` per source identity; all callers observe the same
  canonical entity.
- *Competing reassignments*: same mechanism. On reload, if the winner's decision
  moved the source to the requested target, the call returns idempotently; if
  it moved elsewhere (or another operation intervened), the call raises
  `IdentityConflictError`. Governed decisions never silently overwrite each
  other.
- Store-level guarantees are inherited unchanged: per-tenant advisory-locked
  seq allocation, `UNIQUE (tenant_id, seq)`, append-only trigger, RLS, actor
  binding.

**Rebuild cost.** `DurableIdentityRegistry` construction replays the tenant's
identity events once (bounded, read-only, tenant-scoped). Per-resolution cost
is O(1). A process-level projection cache is deferred to the scale/durability
increment (P1.3); this ADR does not introduce per-resolution replay in any
form.

**Failure semantics in governed execution.** A registry infrastructure failure
(store down, schema-unparseable ledger, retry exhaustion) aborts the run: the
route maps it to 503. Governed execution never proceeds without durable
identity recording, and never silently falls back to an in-memory registry. A
per-record `IdentityConflictError` after bounded retry rejects that record with
phase `"identity"`; `converted + rejected == total` accounting is preserved.

## 8. Assertion binding and versioned fingerprint semantics

**Decision (owner directive):** canonical identity is a material semantic
distinction — two assertions with equal concept/value but different canonical
entities are different claims about different things — and MUST contribute to
the semantic fingerprint. Leaving it outside fingerprint integrity is
prohibited.

The assertion model therefore gains `canonical_identity: str = ""` (empty means
"no identity recorded" — itself a recorded, distinguishable state), and the
fingerprint becomes explicitly versioned:

```
assertion-fingerprint-v2 payload = {
  "version": "assertion-fingerprint-v2",
  "concept", "value", "units", "datatype",
  "provenance": ref(), "derivation",
  "canonical_identity": <field>,
  "temporal": <known dimensions + values, canonical form>,   # open decision D1
  "authority": <field>,                                       # open decision D1
}
```

- v2 is deterministic: identical inputs produce identical fingerprints and
  identical manifest hashes.
- Consequence (documented, not silent): manifest hashes computed under v1 are
  not comparable to v2. No stable cross-version hash contract exists (I-13
  precedent: the manifest digest was already redefined once). Pre-production;
  no migration of historical hashes is attempted.
- **Open decision D1:** whether v2 folds in `temporal` and `authority` in the
  same migration (recommended — one fingerprint break, complete semantic
  binding) or identity-only (minimal, but a near-certain v3 shortly). The owner
  directive mandates identity; temporal/authority binding was deferred by
  PR #80 pending exactly this decision.
- **Open decision D6:** assertion citation depth. Recommended: the assertion
  carries `canonical_identity`; the run report carries per-record decision
  provenance (source key → canonical, relationship id, decision event id).
  Per-assertion `decision_event_id` fields can follow if the owner wants the
  assertion itself to cite the decision event.

## 9. Runner and API integration

- `run_conversion(..., identity_registry: IdentityRegistry | None = None)`.
  Per-record order: provenance → **identity** → temporal → execute.
- Identity step: `register_source(source_system=prov.source_system,
  source_key=prov.source_record)`; `created` tallies into
  `identity_registered` vs `identity_resolved` on the run. The resulting
  `canonical_entity_id` is bound into the assertion.
- Governed `/execute`: constructs `DurableIdentityRegistry` over the scoped
  Control store with the principal's actor; governed runs always use durable
  identity resolution (§7 failure semantics).
- Demo `/execute`: constructs `InMemoryIdentityRegistry(label=...)`; the demo
  response labels identity storage as non-durable. Demo identity assignment is
  explicitly not governed identity.
- Run report additions: `identity_registered`, `identity_resolved`, and
  `identity_details` (per converted record: source system/key, canonical id,
  relationship id, decision event id, created).
- The governed identity HTTP surface (reassignment endpoint with a governed
  role action, e.g. `identity:govern` for reviewers) is a follow-up increment;
  this increment delivers the registry, ledger recording, and execution binding.

## 10. Test matrix (demonstrates the contract, before and with implementation)

Required categories (owner-listed), each as executable tests:

1. **Tenant isolation** — tenant A's source resolves only in A; tenant B's
   registry resolves A's source to `None`; B reassigning to A's canonical id
   raises `UnknownCanonicalError` with zero ledger writes; ledger events are
   tenant-partitioned (test fake + DSN-gated PostgreSQL).
2. **Restart recovery** — register + reassign decisions; discard the
   projection; construct a fresh durable registry (rebuild); resolutions,
   relationship states, strategy/confidence, and decision event references are
   identical to pre-restart. Rebuild is deterministic across repeated replays.
3. **Duplicate registration** — sequential duplicate `register_source` yields
   one source identity, one canonical, `created=False` on the second call, and
   exactly one `IDENTITY_ASSIGNED` event in the ledger.
4. **Concurrent assignment** — N threads register the same source: exactly one
   ledger event, one canonical id observed by all threads, no
   `UniqueViolation`/chain corruption; DSN-gated PostgreSQL variant mirrors the
   PR #76 concurrency test.
5. **Invalid transitions** — every row of §6's invalid list raises the typed
   error and writes zero events (ledger count unchanged): unknown/terminal
   reassignment target, missing reason, actor mismatch, self-merge, inactive
   merge target, uncovered split, terminal split, cross-tenant reference.
6. **Assertion binding & fingerprints** — converted assertions carry
   `canonical_identity`; v2 fingerprints differ when canonical identity differs
   (and per D1, temporal/authority); manifest determinism holds; the manifest
   digest binds assertion fingerprints including identity.
7. **No per-resolution replay** — spy store: after warm-up, `resolve()` and
   `register_source()` on an already-resolved source issue zero store reads;
   `rebuild()` is the only scan path.
8. **Governed vs demo** — governed run uses the durable registry (store failure
   → 503, no silent in-memory fallback, accounting invariant holds on identity
   rejections); demo run labels identity storage non-durable and writes no
   ledger events.
9. **Probabilistic non-authority** — `probabilistic_match` results never
   change a resolution; the registry never calls it (spy/guard test).

Existing `tests/test_identity.py` / `tests/test_identity_prob.py` migrate to
the new contract; the probabilistic suite keeps proving matching is candidate
evidence, not authority.

## 11. Phasing

**This increment (after owner approval of §12):** contract modules and errors;
`IDENTITY_ASSIGNED`/`IDENTITY_REASSIGNED` recording; `register_source`,
`resolve`, `reassign` with conflict semantics; durable + labeled in-memory
registries; `events_of_kind` store capability; runner wiring; assertion
binding + fingerprint v2; governed/demo API integration; the §10 test matrix
for implemented operations.

**Follow-up increment:** `IDENTITY_ENTITY_MERGED`/`IDENTITY_ENTITY_SPLIT`
producers and lifecycle effects; governed identity HTTP surface with role
action; per-assertion decision-event citation (if D6 says so); process-level
projection cache (P1.3 scale item).

## 12. Open decisions for owner approval

- **D1** Fingerprint v2 scope: identity + temporal + authority (recommended)
  vs identity-only.
- **D2** Split semantics: full distribution with source retirement
  (recommended, unambiguous) vs remainder model.
- **D3** Same-target reassignment: documented no-op without a ledger event
  (recommended) vs error.
- **D4** Merge/split phasing: contract reserved now, producers next increment
  (recommended).
- **D5** Per-request durable-registry rebuild accepted for this increment
  (process cache deferred to P1.3) — recommended yes.
- **D6** Assertion citation depth: canonical id on assertion + decision
  provenance in the run report (recommended) vs per-assertion decision event id.
- **D7** Future governed identity endpoints' role action (`identity:govern`,
  reviewer-equivalent) — recorded here so the surface is designed once.

## Consequences

- Identity decisions become durable, tenant-scoped, append-only, and
  explainable without new tables; the registry is a rebuildable projection,
  never a second source of truth.
- Automatic registration can never masquerade as cross-source entity
  resolution (positive event statement + strategy + rationale).
- Governed execution binds canonical identity into assertions and manifests;
  fingerprint semantics become explicit and versioned instead of implicit.
- Demo identity is explicitly non-durable; governed identity is never
  silently demo-degraded.
- Not a production-readiness claim: production database/RLS integration for
  the new scan capability remains gated on owner-provisioned DSNs, and the
  merge/split producers land in the follow-up increment.

AI-Model: Qwen4 35B-A3B
AI-Provider: nvidia
AI-Tool: OpenCode
AI-Role: Drafted