# ADR-0024: Identity resolution contract

Date: 2026-12-28
Revision: 2 — incorporates the owner's architectural corrections of 2026-12-28
(identifier strength, source namespaces, cross-subject concurrency, confidence
semantics, envelope consistency, source-independent canonical creation,
explicit source association) and resolves open decisions D1–D7 per the
recommendations, subject to the owner's review of this revision.
Status: Proposed — contract first; implementation begins only after the owner
approves this revised contract.

Builds on ADR-0008 (Control store and approval records), ADR-0019 (PostgreSQL
migrations and RLS), ADR-0022 (verified approval issuance), ADR-0023 (Control
API), and spec §11 (identity resolution), §9 (temporal dimensions), §4
(assertions). Resolves the I-16 orphan finding for `IdentityRegistry` and the
roadmap P1.1 requirement that identity persist with stable IDs and versioned
provenance.

## 1. Concepts: three distinct layers

The contract separates three concepts that earlier drafts conflated:

1. **Source identity** — the identity assigned by the originating system.
   Namespaced by tenant *and installation*:
   `(tenant_id, source_namespace, source_system, source_key)`. A tenant may
   operate multiple installations of the same source system with overlapping
   keys; the namespace (installation/deployment identifier) disambiguates them.
   Example: `(tenant-a, "prod-warehouse-1", "legacy-parcel-db", "001-002")`.
   A source identity is a *registration fact*, not a resolution claim.
2. **Canonical entity identity** — Sematik's stable identity for the
   underlying entity. Minted once, recorded in the ledger, never reused, never
   mutated in place. A canonical entity exists independently of any source
   relationship (§6 defines all creation paths, including source-independent
   ones); it may acquire zero, one, or many source relationships, but only
   through governed decisions.
3. **Identity relationship** — the governed determination that a source record
   represents a particular canonical entity. The relationship is the unit of
   governance: it carries strategy, confidence (with not-applicable semantics,
   §4.1), rationale, and the ledger event that recorded it.

**Automatic registration boundary.** Automatic (first-encounter) registration
establishes a source identity and assigns an *initial* canonical entity in a
1:1 relationship. It must never be represented as having performed
cross-source entity resolution. Every automatic assignment event therefore
carries strategy `auto-initial`, `cross_source_resolution: false`, and
`confidence: null` (not applicable — registration certainty, not a resolution
claim; §4.1). Linking a source to a canonical entity established from other
sources is always a governed decision (explicit association, reassignment,
merge, or split) with a recorded reason and actor.

**Source namespace scope.** The namespace is a run-level (installation-level)
property, not per-row: one conversion run executes against one installation.
The registry API requires a non-empty `source_namespace` on every operation;
the runner refuses identity registration when a registry is configured but the
namespace is empty (fail closed — never guess an installation).

**Probabilistic matching stays in Discovery.** `probabilistic_match` remains
candidate evidence for investigation and questions. The registry never calls
it, and no probabilistic result independently establishes or changes identity;
a governed decision informed by Discovery evidence records its strategy and a
declared confidence with the evidence cited in the rationale.

## 2. Architecture: authoritative ledger vs operational projection

- **The Control event ledger is the authoritative record of identity
  decisions.** It is the existing tenant-scoped, append-only, RLS-protected,
  per-subject-chained events table (ADR-0008/0019; PR #76 guarantees:
  per-tenant advisory-locked seq allocation, `UNIQUE (tenant_id, seq)`,
  append-only trigger, actor binding). No new table is introduced.
- **A dedicated Identity Registry provides the operational resolution
  interface and maintains a rebuildable projection.** Resolution is an O(1)
  projection lookup. **Event replay on every resolution is explicitly not the
  query architecture**: the ledger is replayed only to (re)build the
  projection — at registry construction and on explicit `rebuild()`.
- The projection is derived state and may be stale between decisions.
  **Write-side validation never trusts the projection**: governed writes
  re-validate lifecycle state from the ledger inside their decision
  transaction (§7.2). If the projection is lost or the process restarts,
  `rebuild()` reconstructs it exactly from the ledger; a rebuilt projection is
  content-identical to the pre-restart one (demonstrated by tests, §10).

## 3. Identifier formats and namespaces

Collision-resistant identifiers appropriate for long-lived identity
infrastructure; no truncation anywhere:

| Identifier | Format | Generation | Notes |
|---|---|---|---|
| Source identity | `sid_` + sha256(`tenant_id` \0 `source_namespace` \0 `source_system` \0 `source_key`, UTF-8)[:full 64 hex] | deterministic (256-bit digest) | full SHA-256 hex digest, NUL-separated fields to prevent concatenation ambiguity; recomputable without the ledger; tenant- and namespace-scoped |
| Canonical entity | `cen_` + uuid4 32-hex (full 128-bit UUIDv4) | random at mint | full UUID value, never truncated; stable once recorded; never reused; terminal states irreversible |
| Identity relationship | `rel_` + uuid4 32-hex (full 128-bit UUIDv4) | random at mint | one per governing decision; superseded relationships retained as history |

The 128-bit UUIDv4 birthday bound (~2^64 draws for 50% collision) and the
256-bit digest are sufficient for long-lived infrastructure at any plausible
scale; truncated 48-bit formats (revision 1) are prohibited.

Identity namespaces are tenant-scoped end to end: ledger rows are tenant-scoped
by RLS; `sid_` digests embed tenant and namespace; projections are
per-registry-instance; a canonical id from another tenant or namespace is
unknown (not merely forbidden) in this namespace. Cross-tenant `resolve`
returns `None` — absent and other-tenant are indistinguishable (no enumeration
oracle). The same `(source_system, source_key)` in two namespaces yields two
distinct source identities and two distinct initial canonicals.

## 4. Registry interface (independent of the Control-store implementation)

```python
class IdentityRegistryError(Exception): ...
class IdentityConflictError(IdentityRegistryError):
    """Concurrent or competing governed decision; never silently resolved."""
class UnknownCanonicalError(IdentityRegistryError):
    """Target canonical is unknown to this tenant namespace or not active."""
class InvalidTransitionError(IdentityRegistryError):
    """Lifecycle or precondition violation (§6); no event is written."""

@dataclass(frozen=True)
class IdentityResolution:
    source_identity_id: str          # sid_…
    source_namespace: str
    source_system: str
    source_key: str
    canonical_entity_id: str         # cen_…
    relationship_id: str             # rel_…
    strategy: str                    # auto-initial | governed-association |
                                     # governed-manual | ...
    confidence: float | None         # §4.1 semantics; None = not applicable
    decision_event_id: str           # ledger event recording the decision
    created: bool                    # True only when this call appended a
                                     # new assignment event

class IdentityRegistry(Protocol):
    # -- operational resolution (projection-backed; no ledger replay) --
    def resolve(self, *, source_namespace: str, source_system: str,
                source_key: str) -> IdentityResolution | None: ...
    def relationships_of(self, *, canonical_entity_id: str) -> list[dict]: ...
    # -- governed writes (record a decision to the ledger; update projection) --
    def register_source(self, *, source_namespace: str, source_system: str,
                        source_key: str) -> IdentityResolution: ...
    def associate_source_with_canonical(
        self, *, source_namespace: str, source_system: str, source_key: str,
        target_canonical_id: str, reason: str, confidence: float,
    ) -> IdentityResolution: ...
    def reassign(self, *, source_namespace: str, source_system: str,
                 source_key: str, target_canonical_id: str, reason: str,
                 confidence: float) -> IdentityResolution: ...
    def create_canonical(self, *, reason: str,
                         rationale: list[str] | None = None) -> str: ...
    # reserved for the follow-up increment (contract in §5/§6):
    # def merge_entities(self, *, source_canonical_id, target_canonical_id,
    #                    reason) -> ...
    # def split_entity(self, *, canonical_id, moves, reason) -> ...
    # -- projection lifecycle --
    def rebuild(self) -> None: ...
    def close(self) -> None: ...
```

Implementations:

- **`DurableIdentityRegistry`** (governed execution): backed by the
  tenant-scoped Control ledger through the scoped-store protocol plus two
  read/transaction capabilities defined in §7.3. Used by governed
  `/execute`; identity decisions are durable and explainable.
- **`InMemoryIdentityRegistry(*, label)`** (demo execution): same interface,
  no ledger, no durability. The label is mandatory and is surfaced in demo run
  responses (`identity_storage: "in-memory-non-durable"`). Demo execution may
  use it; demo output is never represented as governed identity.

`resolve` is strictly read-only: it never auto-registers. `register_source` is
the resolve-or-assign operation used by the runner.

### 4.1 Confidence semantics

Two distinct notions, never conflated:

- **Registration certainty** — the fact that a source identity was registered
  and an initial canonical assigned. This is certain when it happened: the
  ledger event exists, and every resolution carries `decision_event_id` and
  `created` as its evidence. It is never expressed as a matching confidence.
- **Entity-resolution confidence** — confidence that two records represent the
  same underlying entity. This claim only exists when a decision relates a
  source to a canonical entity *not established from that source alone*.

Strategy/confidence matrix (enforced by the single envelope validator, §5):

| Strategy | confidence | cross_source_resolution | reason |
|---|---|---|---|
| `auto-initial` (automatic registration) | **must be `null` (not applicable)** — no resolution claim is made; assigning 1.0 here would falsely imply a matched pair | `false` | must be empty |
| `governed-association` (explicit association of a new source to an existing canonical) | actor-declared, finite, in [0,1] (may be 1.0 as human judgment) | `true` | required non-empty |
| `governed-manual` (reassignment) | actor-declared, finite, in [0,1] | `true` | required non-empty |
| Discovery-informed governed decisions (future) | actor-declared, < 1.0 in practice, with the Discovery evidence cited in `rationale` | `true` | required non-empty |

`null` is the not-applicable value: it means "this decision makes no
cross-record identity claim", not "unknown confidence". The validator rejects
a non-null confidence on `auto-initial` and a null confidence on any
resolution-claiming strategy. The revision-1 default of `confidence=1.0` for
automatic registration is prohibited.

## 5. Event schemas (ledger, append-only)

Kinds: existing `IDENTITY_ASSIGNED`, `IDENTITY_REASSIGNED`; new
`IDENTITY_CANONICAL_CREATED` (source-independent canonical creation, §6);
reserved for the follow-up increment: `IDENTITY_ENTITY_MERGED`,
`IDENTITY_ENTITY_SPLIT`. Adding kinds is additive; existing events are
unaffected.

Subjects: source-scoped decisions use `identity:source:{sid}`; canonical-scoped
decisions use `identity:canonical:{cid}`. The per-subject prev chain (PR #76)
makes each decision history tamper-evident.

### 5.1 The common envelope (normative)

Every identity decision event payload has exactly this shape; field placement
is normative and validated by a single `validate_identity_event()` function
used identically at append time (durable registry, defense in depth) and at
replay time (rebuild) — the envelope is validated consistently on both paths:

```json
{
  "schema": "sematik-identity-decision-v1",     // required, exact string
  "operation": "<one of the six, §5.2>",        // required
  "source_identity": {                          // required non-null for source
    "id": "sid_…",                              //   operations; null for
    "source_namespace": "…",                    //   canonical_created
    "source_system": "…",
    "source_key": "…"
  },
  "relationship": {                             // required non-null for
    "id": "rel_…",                              //   source_assigned and
    "strategy": "…",                            //   source_governed_associated
    "confidence": <float | null>,               //   and for reassign; null
    "rationale": ["…"],                         //   for entity operations and
    "cross_source_resolution": <bool>           //   canonical_created
  },
  "canonical": { … },                           // operation-specific, §5.3
  "previous": { … } | null,                     // superseded state for
                                                // source_reassigned only
  "reason": "…"                                 // required non-empty for
                                                // governed operations; must be
                                                // empty for auto-initial
}
```

**Where each required element lives (normative):**

- **actor** — *never in the payload*. It is `ControlEvent.actor`, the ledger
  column, bound to the authenticated decision actor and validated at append by
  the store (PR #76/#78 actor binding). Payload duplication is prohibited
  (two actor fields could disagree).
- **operation** — payload top level; in 1:1 correspondence with `kind`
  (the validator enforces the bijection, §5.2).
- **strategy / confidence / rationale** — inside `relationship` (§4.1 matrix).
- **reason** — payload top level (governed operations require non-empty;
  `auto-initial` requires empty).
- **superseded state** — `previous` (§5.3), `source_reassigned` only.

Envelope validation rules (single validator, both paths): exact schema string;
operation in the defined set; kind↔operation bijection; subject routing
matches the operation class (source-scoped vs canonical-scoped); `sid_` in
payload equals the subject's `sid_` for source operations; relationship
presence and confidence/strategy matrix per §4.1; `reason` per governance
class; `previous` present iff `source_reassigned`; unknown schema versions
fail closed (rebuild raises; a projection is never silently mis-built from
uninterpretable events).

### 5.2 Operations and kind correspondence

| Operation | Kind | Class | Subject |
|---|---|---|---|
| `source_auto_assigned` | IDENTITY_ASSIGNED | source-scoped | `identity:source:{sid}` |
| `source_governed_associated` | IDENTITY_ASSIGNED | source-scoped | `identity:source:{sid}` |
| `source_reassigned` | IDENTITY_REASSIGNED | source-scoped | `identity:source:{sid}` |
| `canonical_created` | IDENTITY_CANONICAL_CREATED | canonical-scoped | `identity:canonical:{cid}` |
| `entity_merged` (reserved) | IDENTITY_ENTITY_MERGED | canonical-scoped | `identity:canonical:{surviving}` |
| `entity_split` (reserved) | IDENTITY_ENTITY_SPLIT | canonical-scoped | `identity:canonical:{split}` |

### 5.3 Operation-specific payloads

**`source_auto_assigned`** — `relationship`: strategy `auto-initial`,
confidence `null`, `cross_source_resolution: false`, rationale e.g.
`["first encounter; no cross-source resolution performed"]`; `canonical`:
`{"entity_id": "cen_…"}` (minted by this decision); `previous`: null;
`reason`: "".

**`source_governed_associated`** — a *new* source record already known (by a
governed actor) to represent an existing canonical entity. This removes the
revision-1 wart of minting an intermediate canonical and immediately
reassigning it. `relationship`: strategy `governed-association`,
confidence actor-declared, `cross_source_resolution: true`; `canonical`:
`{"entity_id": "cen_…"}` (the existing target — must be active, validated
atomically, §7.2); `previous`: null; `reason`: required. Precondition: the
source identity must be unregistered in this namespace; if it already resolves
somewhere, this is invalid — use `source_reassigned` (validator + §7.2 fresh
read enforce it).

**`source_reassigned`** — moves an *existing* source relationship to another
active canonical. `relationship`: strategy `governed-manual`, confidence
actor-declared, `cross_source_resolution: true`; `canonical`:
`{"from_entity_id": "cen_…", "to_entity_id": "cen_…"}`; `previous`:
`{"relationship_id": "rel_…", "canonical_entity_id": "cen_…"}` (the superseded
relationship — retained as history, never deleted); `reason`: required.
Same-target reassignment is a documented no-op: no event is written, the
current resolution is returned (§12, D3).

**`canonical_created`** — governed creation of a canonical entity *independent
of any source relationship* (§6). `source_identity`: null; `relationship`:
null; `canonical`: `{"entity_id": "cen_…"}` (minted by this decision);
`reason`: required; rationale carries the governance basis (e.g. expert
determination, investigation outcome).

**`entity_merged` / `entity_split` (reserved; producers next increment)** —
retire a canonical and move its relationships under one decision event with
reason + actor; merge folds A into B (`merged_into`); split retires A with
**every** active relationship explicitly distributed to targets (existing
active or minted by the same decision) — no silent remainder (§12, D2).

Reassignment, association, merge, and split are **distinct governance
operations** with distinct events, subjects, validations, and lifecycle
effects. They are never variations of one mapping update: reassignment moves
an existing source relationship; association establishes a new source
relationship to an existing canonical; merge folds one canonical into another;
split redistributes a canonical's relationships. A decision API must expose
them as separate operations.

## 6. Lifecycle transitions and canonical creation paths

Canonical creation paths (all recorded in the ledger; all start `active`):

1. **Auto-initial assignment** — minted inside a `source_auto_assigned`
   decision (1:1 with the first-encountered source).
2. **Explicit governed creation** — `canonical_created` establishes a
   canonical entity with **zero source relationships**. This is how a canonical
   exists independently of sources: an entity known from governance or
   investigation before (or without) any source record. Sources attach later
   only through governed decisions (`source_governed_associated`,
   `source_reassigned` targeting it, or merge moves).
3. **Split minting** — (reserved) targets minted inside a `entity_split`
   decision.

Canonical entity states:

```
   canonical_created ─┐
   auto-initial ──────┼──►  active ──────────────┐
   split mint ────────┘         │                │ entity_merged (into active B)
                                │ entity_split   │
                                ▼                ▼
                          split_into        merged_into      [terminal, irreversible]
```

- `active` is the only state that can participate in relationships, be an
  association/reassignment target, or be merged/split.
- Terminal states are irreversible. Correction of a bad merge/split uses new
  governed decisions against surviving entities (e.g. reassociate relationships
  to a newly created canonical), never resurrection.

Relationship states:

```
   active ──(reassign)──► superseded        [retained as history; lineage complete]
   active ──(merge/split move: canonical reference updated by the decision event;
           state remains active; move history derivable from the ledger)
```

Invalid transitions (each raises a typed error and writes **no** event):
association/reassignment to unknown, inactive, or terminal canonical;
association of an already-registered source (use reassignment); reassignment
where the source does not currently resolve to the stated `from` canonical;
reassignment/association without reason or with a null/invalid confidence;
actor mismatch (store-level rejection); self-merge; merge of/with a non-active
canonical; split leaving any relationship uncovered; split/merge of a terminal
canonical; any cross-tenant or cross-namespace canonical reference; append
with `event.actor` ≠ bound actor.

## 7. Persistence and concurrency strategy

### 7.1 Persistence

Identity decisions persist as Control ledger events in the existing
tenant-scoped table — no new schema, no new RLS surface. The projection
(`sid → governing resolution`, canonical states, relationship states) is
rebuildable via ledger replay in seq order. Two new **read/transaction**
capabilities are proposed on the durable store (read-only or transactional;
append-only guarantees are untouched):

- `events_of_kind(kind) -> list[ControlEvent]` — tenant-scoped, seq-ordered.
  The **only** ledger-scan path; used exclusively by `rebuild()`. Resolution
  never uses it.
- `decision_transaction(locked_canonicals: list[str])` — a store-provided
  transaction context (§7.2) exposing `.append(event)` and
  `.fresh_canonical_states(ids)` (in-transaction ledger reads).

### 7.2 Concurrency: two tiers

**Tier 1 — source-scoped automatic registration (high volume, no lifecycle
interaction).** First-encounter/duplicate `register_source` calls mint fresh
UUID canonicals (no contention) and are serialized by the existing per-subject
prev chain: two concurrent registrations for one source both see an empty
chain and propose `prev=None`; exactly one append succeeds; the loser's prev
validation fails (chain head moved), it reloads, adopts the winner's
assignment idempotently (`created=False`). Bounded retry (3), then fail
closed. Result: exactly one `source_auto_assigned` per source identity.

**Tier 2 — canonical-touching governed writes (reassignment, association,
merge, split).** The per-source chain alone does **not** protect operations
whose correctness depends on the state of canonical entities other than (or in
addition to) the source's own chain — e.g. reassignment validating that the
target is active while a concurrent merge retires it. Therefore every
canonical-touching write runs inside a **decision transaction** that:

1. acquires store advisory transaction locks on **all affected canonical ids**
   (tenant-scoped lock keys; acquisition in sorted id order — deadlock-free);
2. **re-validates lifecycle state from the ledger inside the transaction**
   (`fresh_canonical_states`) — never from the possibly-stale projection;
   source-side preconditions (e.g. "source currently resolves to `from`") are
   re-read from the source subject chain inside the same transaction;
3. appends the decision event with the correct subject prev chain.

The store implements the locks transactionally (PostgreSQL:
`pg_advisory_xact_lock` on tenant-scoped canonical keys, sorted; the append
and validations share one transaction). SQLite test fakes emulate serialization
with a process-level lock and single-connection semantics; the DSN-gated
PostgreSQL tests exercise the real primitive.

Concurrent scenarios (each demonstrated by tests, §10):

- *reassign(src→B) ∥ reassign(src→C)* — the source chain serializes; the loser
  reloads and raises `IdentityConflictError` (different target). Governed
  decisions never silently overwrite each other.
- *reassign(src→B) ∥ merge(A→B)* — both lock B; serialized. If the merge ran
  first and moved src's relationship (src resolved to A), the reassignment's
  in-transaction precondition ("src resolves to A") fails →
  `InvalidTransitionError`. If the reassignment ran first, the merge moves the
  now-B relationship like any other A relationship — wait: src resolved to A
  and is reassigned to B, so it is no longer an A relationship; the merge
  distributes only A's remaining relationships. Either interleaving is
  atomic, ledger-recorded, and consistent.
- *merge(A→B) ∥ merge(A→C)* — both lock A; the loser's fresh read sees A
  terminal → `InvalidTransitionError`.
- *split(A→{B,C}) ∥ reassign(src→A)* — both lock A; if the split ran first, A
  is terminal → reassignment invalid; if the reassignment ran first, src's
  relationship left A and the split covers only the remaining relationships.
- *associate(new-src→B) ∥ merge(A→B)* — associate locks and validates B
  active; independent of A.

Store-level guarantees are inherited unchanged: per-tenant advisory-locked seq
allocation, `UNIQUE (tenant_id, seq)`, append-only trigger, RLS, actor binding.

**Failure semantics in governed execution.** A registry infrastructure failure
(store down, schema-unparseable ledger, retry exhaustion, lock/transaction
failure) aborts the run: the route maps it to 503. Governed execution never
proceeds without durable identity recording and never silently falls back to
an in-memory registry. A per-record `IdentityConflictError` after bounded
retry rejects that record with phase `"identity"`;
`converted + rejected == total` accounting is preserved.

### 7.3 Rebuild cost

`DurableIdentityRegistry` construction replays the tenant's identity events
once (bounded, read-only, tenant-scoped). Per-resolution cost is O(1). A
process-level projection cache is deferred to the scale/durability increment
(P1.3, §12 D5); per-resolution replay is prohibited in any form.

## 8. Assertion binding and versioned fingerprint semantics

**Decision (owner directive; D1 resolved):** canonical identity is a material
semantic distinction — two assertions with equal concept/value but different
canonical entities are different claims about different things — and MUST
contribute to the semantic fingerprint. Leaving it outside fingerprint
integrity is prohibited. Per D1, fingerprint v2 folds in temporal and authority
in the same migration (one hash break, complete semantic binding; deferring
them would require a near-certain v3 shortly).

The assertion model therefore gains `canonical_identity: str = ""` (empty means
"no identity recorded" — itself a recorded, distinguishable state), and the
fingerprint becomes explicitly versioned:

```
assertion-fingerprint-v2 payload (keys sorted, canonical JSON) = {
  "version": "assertion-fingerprint-v2",
  "concept": …, "value": …, "units": …, "datatype": …,
  "provenance": <ref()>, "derivation": …,
  "canonical_identity": <field, always present, "" when none>,
  "temporal": {"effective_date": "ISO" | omitted, …, "period": …},  # known
                                                                     # dimensions
                                                                     # only,
                                                                     # canonical
                                                                     # ISO forms
  "authority": <field>,
}
```

- v2 is deterministic: identical inputs produce identical fingerprints and
  identical manifest hashes.
- Consequence (documented, not silent): manifest hashes computed under v1 are
  not comparable to v2. No stable cross-version hash contract exists (I-13
  precedent: the manifest digest was already redefined once). Pre-production;
  historical hashes are not migrated.
- The manifest digest binds assertion fingerprints, so identity (and temporal
  and authority) integrity flows into the manifest.

## 9. Runner and API integration

- `run_conversion(..., identity_registry: IdentityRegistry | None = None,
  source_namespace: str | None = None)`. Per-record order: provenance →
  **identity** → temporal → execute.
- Identity step: when a registry is configured, `source_namespace` must be
  non-empty (else the run refuses — fail closed, never guess an installation);
  `register_source(source_namespace=…, source_system=prov.source_system,
  source_key=prov.source_record)`; `created` tallies into `identity_registered`
  vs `identity_resolved`. The resulting `canonical_entity_id` is bound into the
  assertion (§8).
- Governed `/execute`: constructs `DurableIdentityRegistry` over the scoped
  Control store with the principal's actor; governed runs always use durable
  identity resolution (§7.2 failure semantics). `ExecutionPayload` gains
  `source_namespace: str = "default"` (the installation identifier; operators
  with multiple installations set it explicitly — §12 D8).
- Demo `/execute`: constructs `InMemoryIdentityRegistry(label=…)`; the demo
  response labels identity storage as non-durable. Demo identity assignment is
  explicitly not governed identity.
- Run report additions: `identity_registered`, `identity_resolved`, and
  `identity_details` (per converted record: namespace, source system/key,
  canonical id, relationship id, decision event id, created).
- The governed identity HTTP surface (association/reassignment/merge/split
  endpoints with a governed role action, e.g. `identity:govern` for reviewers)
  is a follow-up increment; this increment delivers the registry operations,
  ledger recording, and execution binding.

## 10. Test matrix

Required categories (owner-listed), each as executable tests:

1. **Tenant isolation** — tenant A's source resolves only in A; tenant B's
   registry resolves A's source to `None`; B associating/reassigning to A's
   canonical id raises `UnknownCanonicalError` with zero ledger writes;
   namespace isolation: same `(system, key)` in different namespaces yields
   distinct `sid_` digests and distinct canonicals; ledger events are
   tenant-partitioned (test fake + DSN-gated PostgreSQL).
2. **Restart recovery** — register + associate + reassign decisions; discard
   the projection; construct a fresh durable registry (rebuild); resolutions,
   canonical/relationship states, strategies, confidences, and decision event
   references are identical to pre-restart. Rebuild is deterministic across
   repeated replays.
3. **Duplicate registration** — sequential duplicate `register_source` yields
   one source identity, one canonical, `created=False` on the second call, and
   exactly one `source_auto_assigned` event.
4. **Concurrent assignment** — N threads register the same source: exactly one
   ledger event, one canonical id observed by all threads, no
   `UniqueViolation`/chain corruption; DSN-gated PostgreSQL variant mirrors the
   PR #76 concurrency test.
5. **Cross-subject concurrency (canonical lifecycle atomicity)** — threaded +
   DSN-gated variants of every §7.2 scenario: competing reassignments
   (`IdentityConflictError`), reassignment ∥ merge (precondition re-validation),
   competing merges (terminal re-validation), split ∥ reassignment, association
   ∥ merge; each interleaving yields exactly one winner where required, typed
   errors otherwise, and zero partial ledger writes.
6. **Invalid transitions** — every row of §6's invalid list raises the typed
   error and writes zero events (ledger count unchanged): unknown/terminal
   targets, association of an already-registered source, reassignment from a
   non-matching current canonical, missing reason, invalid/null confidence per
   strategy, actor mismatch, self-merge, inactive merge target, uncovered
   split, terminal split, cross-tenant/cross-namespace references.
7. **Identifier strength & determinism** — `sid_` is the full 64-hex SHA-256
   digest of the NUL-separated tuple (golden-vector test); `cen_`/`rel_` are
   full 32-hex UUIDv4 values (no truncation); digest stability across processes.
8. **Confidence semantics** — auto-initial events carry `confidence: null` and
   `cross_source_resolution: false`; the validator rejects non-null confidence
   on auto-initial and null confidence on governed strategies; governed
   decisions carry actor-declared confidence and required reasons.
9. **Envelope consistency** — the single validator's rejections are identical
   on the append path and the replay path (same fixture events rejected on
   both); kind↔operation bijection; actor absent from payloads and bound at
   append; unknown schema versions fail closed on rebuild.
10. **Source-independent canonicals** — `create_canonical` yields an active
    canonical with zero relationships (`relationships_of` empty; `resolve`
    unaffected); a later `associate_source_with_canonical` attaches a new
    source to it with exactly one assignment event, `cross_source_resolution:
    true`, and **no intermediate canonical minted** (ledger event-count and
    canonical-count assertions).
11. **Assertion binding & fingerprints** — converted assertions carry
    `canonical_identity`; v2 fingerprints differ when canonical identity (or
    temporal/authority) differs; manifest determinism holds; the manifest
    digest binds the v2 fingerprints.
12. **No per-resolution replay** — spy store: after warm-up, `resolve()` and
    `register_source()` on an already-resolved source issue zero store reads;
    `events_of_kind` is used only by `rebuild()`.
13. **Governed vs demo** — governed run uses the durable registry (store
    failure → 503, no silent in-memory fallback, accounting invariant holds on
    identity rejections, missing namespace refuses the run); demo run labels
    identity storage non-durable and writes no ledger events.
14. **Probabilistic non-authority** — `probabilistic_match` results never
    change a resolution; the registry never calls it (spy/guard test).

Existing `tests/test_identity.py` / `tests/test_identity_prob.py` migrate to
the new contract (the `confidence=1.0` default for registration is replaced by
the §4.1 matrix); the probabilistic suite keeps proving matching is candidate
evidence, not authority.

## 11. Phasing

**This increment (after owner approval of this revision):** contract modules,
errors, and the single envelope validator; ledger recording for
`source_auto_assigned`, `source_governed_associated`, `source_reassigned`,
`canonical_created`; registry operations `resolve`, `register_source`,
`associate_source_with_canonical`, `reassign`, `create_canonical` with the
§7.2 concurrency design; durable + labeled in-memory implementations; store
capabilities `events_of_kind` and `decision_transaction`; runner wiring with
source namespaces; assertion binding + `assertion-fingerprint-v2`
(identity + temporal + authority); governed/demo API integration; the §10 test
matrix for implemented operations.

**Follow-up increment:** `IDENTITY_ENTITY_MERGED`/`IDENTITY_ENTITY_SPLIT`
producers and lifecycle effects; governed identity HTTP surface (association/
reassignment/merge/split endpoints, role action `identity:govern`);
per-assertion decision-event citation (if the owner extends D6); process-level
projection cache (P1.3 scale item).

## 12. Decisions

Resolved per the owner's direction of 2026-12-28 ("use the recommendations
discussed"), with the seven architectural corrections incorporated into this
revision; they remain subject to the owner's review of this revision before
implementation begins:

- **D1 (resolved)** Fingerprint v2 folds in canonical identity **and**
  temporal **and** authority in one migration (§8).
- **D2 (resolved)** Split semantics: full explicit distribution with source
  retirement; no silent remainder (§5.3).
- **D3 (resolved)** Same-target reassignment: documented no-op, no ledger
  event, current resolution returned (§5.3).
- **D4 (resolved)** Merge/split: contract reserved now (§5.2/§5.3/§6),
  producers in the follow-up increment (§11).
- **D5 (resolved)** Per-request durable-registry rebuild accepted for this
  increment; process-level projection cache deferred to P1.3 (§7.3).
- **D6 (resolved)** Assertion citation: `canonical_identity` on the assertion;
  full decision provenance (relationship id, decision event id) in the run
  report; per-assertion decision-event fields deferred (§8/§9).
- **D7 (recorded)** Future governed identity endpoints use role action
  `identity:govern` (reviewer-equivalent), designed once in the follow-up
  increment.

New minor open point introduced by this revision:

- **D8** `source_namespace` default: the recommended policy is an optional
  `ExecutionPayload.source_namespace` defaulting to `"default"` for
  single-installation deployments, with multi-installation tenants required to
  set it explicitly (the registry itself always requires a non-empty namespace;
  the default is an API-layer convenience, documented as such). Alternative:
  require the field explicitly on governed payloads. Awaiting owner preference.

## Consequences

- Identity decisions become durable, tenant- and namespace-scoped,
  append-only, and explainable without new tables; the registry is a
  rebuildable projection, never a second source of truth.
- Automatic registration can never masquerade as cross-source entity
  resolution (positive event statement, `confidence: null` not-applicable
  semantics, explicit rationale).
- Canonical lifecycle constraints are enforced atomically across subjects via
  decision transactions with sorted canonical locks and in-transaction ledger
  re-validation — not by the per-source chain alone.
- Canonical entities can exist without sources (explicit governed creation),
  and new sources known to represent an existing canonical associate directly,
  without intermediate mints.
- Governed execution binds canonical identity into assertions and manifests;
  fingerprint semantics are explicit and versioned instead of implicit.
- Demo identity is explicitly non-durable; governed identity is never silently
  demo-degraded.
- Not a production-readiness claim: production database/RLS integration for
  the new store capabilities remains gated on owner-provisioned DSNs, and the
  merge/split producers land in the follow-up increment.

AI-Model: Qwen4 35B-A3B
AI-Provider: nvidia
AI-Tool: OpenCode
AI-Role: Drafted (revision 2)