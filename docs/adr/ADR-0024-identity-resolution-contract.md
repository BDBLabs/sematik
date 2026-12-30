# ADR-0024: Identity resolution contract

Date: 2026-12-28
Revision: 3 — incorporates the owner directive of 2026-12-28: canonical
ownership and tenant/namespace isolation (incl. source-independent creation),
unambiguous length-prefixed identity digests, strict per-operation event
schemas with additional-property rejection, explicit increment/test gates for
the deferred merge/split producers, and the D8 namespace resolution rules.
Revision 2 had incorporated the seven earlier architectural corrections.
Status: Proposed — implementation is authorized by the owner directive of
2026-12-28 conditioned on this revision being incorporated; it is. Scope is
exactly §11 "This increment"; no silent expansion.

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
   `(tenant_id, source_namespace, source_system, source_key)` (§3.2). A tenant
   may operate multiple installations of the same source system with overlapping
   keys; the namespace disambiguates them. A source identity is a *registration
   fact*, not a resolution claim.
2. **Canonical entity identity** — Sematik's stable identity for the
   underlying entity, **owned by the tenant identity namespace** (§3.1). Minted
   once, recorded in the ledger, never reused, never mutated in place. A
   canonical entity exists independently of any source relationship (§6
   creation paths, including source-independent governed creation); it may
   acquire zero, one, or many source relationships, but only through governed
   decisions.
3. **Identity relationship** — the governed determination that a source record
   represents a particular canonical entity. The relationship belongs to a
   source identity and references a canonical **within the same tenant**
   (§3.1). It carries strategy, confidence with not-applicable semantics (§4.1),
   and is evidenced by the ledger event that recorded it (rationale and reason
   live in the event envelope, §5.1).

**Automatic registration boundary.** Automatic (first-encounter) registration
establishes a source identity and assigns an *initial* canonical entity in a
1:1 relationship. It must never be represented as having performed
cross-source entity resolution — including across source namespaces of the same
tenant: every automatic assignment event carries strategy `auto-initial`,
`cross_source_resolution: false`, and `confidence: null` (not applicable —
registration certainty, not a resolution claim; §4.1). Linking a source to a
canonical entity established from other sources — other keys, other
installations, or other tenants is never automatic; it is always a governed
decision (explicit association, reassignment, merge, or split) with a recorded
reason and actor.

**Source namespace scope.** The namespace is a run-level (installation-level)
property, not per-row: one conversion run executes against one installation.
The registry API requires a non-empty, control-character-free `source_namespace`
on every operation; the runner refuses identity registration when a registry is
configured but the namespace is empty (fail closed — never guess an
installation). API-layer namespace resolution and the configured-permitted-set
rules are normative in §9.1 (D8).

**Probabilistic matching stays in Discovery.** `probabilistic_match` remains
candidate evidence for investigation and questions. The registry never calls
it, and no probabilistic result independently establishes or changes identity;
a governed decision informed by Discovery evidence records its strategy, a
declared confidence, and cites the evidence in the envelope rationale.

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

## 3. Identifiers, encoding, and ownership

### 3.1 Ownership and isolation (normative)

- **Canonical entities are owned by a tenant.** They are created inside that
  tenant's ledger (RLS-scoped); their IDs are full UUIDs (globally unique by
  construction) but are *meaningful only within the owning tenant*. A
  canonical reference from another tenant is unknown, not merely forbidden:
  cross-tenant resolution returns `None`, and cross-tenant targets raise
  `UnknownCanonicalError` with zero ledger writes.
- **Source identities are owned by a (tenant, source_namespace) pair.** The
  same `(source_system, source_key)` in two namespaces (or tenants) is a
  different source identity with a different `sid_` digest and a different
  initial canonical.
- **Relationships belong to a source identity** and reference a canonical in
  the same tenant. Any event whose relationship or canonical references cross
  tenant or namespace boundaries is an invalid transition.
- **A canonical may be shared across source namespaces within one tenant —
  only through governed decisions.** Two installations' records for the same
  real-world entity converge via `associate_source_with_canonical` or
  `reassign` (each with reason + actor), never via automatic registration.
- **Source-independent creation ownership:** `create_canonical` is a
  tenant-level governed act (reason + actor required). The resulting canonical
  belongs to the caller's tenant with zero relationships; no installation or
  namespace is implied by a canonical's existence. Sources attach later only
  through governed decisions (§6).

### 3.2 Identifier formats (collision-resistant, unambiguous)

| Identifier | Format | Generation | Notes |
|---|---|---|---|
| Source identity | `sid_` + sha256 hex (full 64 chars) of the length-prefixed encoding below | deterministic (256-bit digest) | recomputable without the ledger; tenant- and namespace-scoped |
| Canonical entity | `cen_` + uuid4 32-hex (full 128-bit UUIDv4) | random at mint | full UUID value, never truncated; stable once recorded; never reused; terminal states irreversible |
| Identity relationship | `rel_` + uuid4 32-hex (full 128-bit UUIDv4) | random at mint | one per governing decision; superseded relationships retained as history |

**Unambiguous digest encoding (normative).** The revision-1/2 NUL-delimited
tuple is prohibited: delimiter ambiguity is eliminated by length-prefixing,
which makes the mapping injective regardless of component content:

```
sid_input (UTF-8 bytes) =
    for each component c in (tenant_id, source_namespace, source_system, source_key):
        append  f"{len(c.encode('utf-8'))}:"  .encode('ascii')
        append  c.encode('utf-8')
sid = "sid_" + sha256(sid_input).hexdigest()
```

The golden-vector test pins this encoding byte-for-byte across processes.
Independently of digest correctness, every component is validated at the
registry boundary: non-empty, NUL-free, and free of ASCII control characters
(input hygiene; a violation is a fail-closed `InvalidTransitionError`/
`ValueError`, never a silent coercion). Truncated 48-bit identifier formats
are prohibited.

## 4. Registry interface (independent of the Control-store implementation)

```python
class IdentityRegistryError(Exception): ...
class IdentityConflictError(IdentityRegistryError):
    """Concurrent or competing governed decision; never silently resolved."""
class UnknownCanonicalError(IdentityRegistryError):
    """Target canonical is unknown to this tenant namespace or not active."""
class InvalidTransitionError(IdentityRegistryError):
    """Lifecycle, precondition, or namespace violation (§6); no event written."""

@dataclass(frozen=True)
class IdentityResolution:
    source_identity_id: str          # sid_…
    source_namespace: str
    source_system: str
    source_key: str
    canonical_entity_id: str         # cen_…
    relationship_id: str             # rel_…
    strategy: str                    # auto-initial | governed-association |
                                     # governed-manual
    confidence: float | None         # §4.1; None = not applicable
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
    # -- projection lifecycle --
    def rebuild(self) -> None: ...
    def close(self) -> None: ...
```

Reserved for the follow-up increment (§11) — **no producers, no registry
methods, and no tests of lifecycle effects in this increment**: `merge_entities`
and `split_entity`, with the contract fixed in §5.3/§6 so the follow-up cannot
reinterpret the semantics.

Implementations:

- **`DurableIdentityRegistry`** (governed execution): backed by the
  tenant-scoped Control ledger through the scoped-store protocol plus the two
  capabilities defined in §7.1/§7.3. Construction accepts the optional
  configured permitted-namespace set (§9.1) and validates every operation
  against it. Used by governed `/execute`; identity decisions are durable and
  explainable.
- **`InMemoryIdentityRegistry(*, label)`** (demo execution): same interface,
  no ledger, no durability. The label is mandatory and is surfaced in demo run
  responses (`identity_storage: "in-memory-non-durable"`). Demo execution may
  use it; demo output is never represented as governed identity. Namespace
  validation (§9.1 rules 1–3 at the registry layer) applies identically.

`resolve` is strictly read-only: it never auto-registers. `register_source` is
the resolve-or-assign operation used by the runner.

### 4.1 Confidence semantics

Two distinct notions, never conflated:

- **Registration certainty** — the fact that a source identity was registered
  and an initial canonical assigned. Certain when it happened: the ledger
  event exists, and every resolution carries `decision_event_id` and `created`
  as its evidence. Never expressed as a matching confidence.
- **Entity-resolution confidence** — confidence that two records represent the
  same underlying entity. This claim exists only when a decision relates a
  source to a canonical entity not established from that source alone.

Strategy/confidence matrix (enforced by the single envelope validator, §5):

| Strategy | confidence | cross_source_resolution | reason | rationale |
|---|---|---|---|---|
| `auto-initial` (automatic registration) | **must be `null` (not applicable)** — no resolution claim; 1.0 here would falsely imply a matched pair | `false` | must be empty | list, ≥0 items (convention: first-encounter note) |
| `governed-association` | actor-declared, finite, in [0,1] (may be 1.0 as human judgment) | `true` | required non-empty | ≥1 item |
| `governed-manual` (reassignment) | actor-declared, finite, in [0,1] | `true` | required non-empty | ≥1 item |
| Discovery-informed governed decisions (future) | actor-declared, < 1.0 in practice, Discovery evidence cited in rationale | `true` | required non-empty | ≥1 item |

`null` is the not-applicable value: "this decision makes no cross-record
identity claim", not "unknown confidence". The validator rejects a non-null
confidence on `auto-initial` and a null confidence on any resolution-claiming
strategy. The revision-1 default of `confidence=1.0` for automatic registration
is prohibited.

## 5. Event schemas (ledger, append-only)

Kinds: existing `IDENTITY_ASSIGNED`, `IDENTITY_REASSIGNED`; new in this
increment: `IDENTITY_CANONICAL_CREATED` (§6). Reserved for the follow-up:
`IDENTITY_ENTITY_MERGED`, `IDENTITY_ENTITY_SPLIT`. Adding kinds is additive;
existing events are unaffected.

Subjects: source-scoped decisions use `identity:source:{sid}`; canonical-scoped
decisions use `identity:canonical:{cid}`. The per-subject prev chain (PR #76)
makes each decision history tamper-evident.

### 5.1 The common envelope (normative; strict)

Every identity decision payload has **exactly** these top-level keys — the
validator rejects **unexpected additional properties at every level** of every
payload (top level and all nested objects):

```json
{
  "schema": "sematik-identity-decision-v1",
  "operation": "<§5.2 operation>",
  "reason": "<string>",
  "rationale": ["<string>", "..."],
  "source_identity": { ... } | null,
  "relationship": { ... } | null,
  "canonical": { ... },
  "previous": { ... } | null
}
```

**Where each required element lives (normative — revision 3 moves `rationale`
to the top level so placement is uniform across operations that do and do not
carry a relationship):**

- **actor** — *never in the payload*. It is `ControlEvent.actor`, the ledger
  column, bound to the authenticated decision actor and validated at append by
  the store (PR #76/#78). An `actor` key anywhere in a payload is rejected.
- **operation** — payload top level; in 1:1 correspondence with `kind`
  (validator-enforced bijection, §5.2).
- **reason** — payload top level: empty string for `source_auto_assigned`;
  required non-empty for every governed operation.
- **rationale** — payload top level: list of strings; item count per the §4.1
  matrix.
- **strategy / confidence / cross_source_resolution** — inside `relationship`
  (null exactly when the operation establishes no relationship).
- **previous** — top level; non-null iff `source_reassigned`.

### 5.2 Operations and kind correspondence

| Operation | Kind | Class | Subject | `source_identity` | `relationship` |
|---|---|---|---|---|---|
| `source_auto_assigned` | IDENTITY_ASSIGNED | source-scoped | `identity:source:{sid}` | required | required |
| `source_governed_associated` | IDENTITY_ASSIGNED | source-scoped | `identity:source:{sid}` | required | required |
| `source_reassigned` | IDENTITY_REASSIGNED | source-scoped | `identity:source:{sid}` | required | required |
| `canonical_created` | IDENTITY_CANONICAL_CREATED | canonical-scoped | `identity:canonical:{cid}` | **must be null** | **must be null** |
| `entity_merged` (reserved) | IDENTITY_ENTITY_MERGED | canonical-scoped | `identity:canonical:{surviving}` | must be null | must be null |
| `entity_split` (reserved) | IDENTITY_ENTITY_SPLIT | canonical-scoped | `identity:canonical:{split}` | must be null | must be null |

### 5.3 Strict per-operation schemas

Notation: every field listed as required **must** be present with the stated
type and nullability; any field not listed is **prohibited** (rejected);
identifier fields must carry their prefix and full length (§3.2 — `sid_` + 64
lowercase hex, `cen_`/`rel_` + 32 lowercase hex).

**`source_identity` object** (required non-null for the three source
operations; must be null otherwise): exactly `{id, source_namespace,
source_system, source_key}` — all required non-empty strings, `id` must equal
the subject's `sid_` and the §3.2 digest of the tuple.

**`relationship` object** (required non-null for `source_auto_assigned`,
`source_governed_associated`, `source_reassigned`; must be null otherwise):
exactly `{id, strategy, confidence, cross_source_resolution}` — `id` required
`rel_` + 32 hex; `strategy` required, one of the §4.1 matrix values;
`confidence` required, `float | None` per the §4.1 matrix (never absent, never
a string); `cross_source_resolution` required bool per the matrix.

**`canonical` object** — operation-specific, no additional keys:

| Operation | Required shape |
|---|---|
| `source_auto_assigned` | `{entity_id}` — the canonical minted by this decision |
| `source_governed_associated` | `{entity_id}` — the existing target (active; validated atomically, §7.2) |
| `source_reassigned` | `{from_entity_id, to_entity_id}` — both required; `from ≠ to` (same-target is a pre-event no-op, D3) |
| `canonical_created` | `{entity_id}` — minted by this decision |
| `entity_merged` (reserved) | `{retired_entity_id, surviving_entity_id, relationship_moves: [{relationship_id, from_canonical_id, to_canonical_id}]}` — moves non-empty |
| `entity_split` (reserved) | `{split_entity_id, relationship_moves}` (non-empty, covering every active relationship), `minted_entity_ids` |

**`previous` object** — required non-null iff `source_reassigned`; exactly
`{relationship_id, canonical_entity_id}` describing the superseded
relationship (retained as history, never deleted). Must be null for all other
operations.

**Worked example — `source_governed_associated`:**

```json
{
  "schema": "sematik-identity-decision-v1",
  "operation": "source_governed_associated",
  "reason": "Site-B export confirms this row is parcel 001-002 of the canonical entity",
  "rationale": ["manual comparison against assessor enrollment record RTC-110"],
  "source_identity": {"id": "sid_<64hex>", "source_namespace": "site-b-export",
                      "source_system": "county-exports", "source_key": "001-002"},
  "relationship": {"id": "rel_<32hex>", "strategy": "governed-association",
                   "confidence": 1.0, "cross_source_resolution": true},
  "canonical": {"entity_id": "cen_<32hex>"},
  "previous": null
}
```

**Envelope validation (single validator, both paths).** One
`validate_identity_event()` function is used identically at append time
(durable registry, defense in depth — the store additionally enforces actor
binding, subject chains, and seq uniqueness) and at replay time (`rebuild()`).
It checks: exact schema string; operation in the defined set; kind↔operation
bijection; subject routing; no unexpected additional properties at any level;
`source_identity`/`relationship`/`previous` presence and nullability per §5.2/
§5.3; identifier prefix/length formats; `sid_` digest recomputation equals the
declared id; strategy/confidence/`cross_source_resolution` matrix (§4.1);
`reason`/`rationale` rules; `actor` absent from the payload. Unknown schema
versions fail closed: `rebuild()` raises; a projection is never silently
mis-built from uninterpretable events.

## 6. Lifecycle transitions and canonical creation paths

Canonical creation paths (all recorded in the ledger; all start `active`;
ownership per §3.1):

1. **Auto-initial assignment** — minted inside a `source_auto_assigned`
   decision (1:1 with the first-encountered source; `cross_source_resolution:
   false`).
2. **Explicit governed creation** — `canonical_created` establishes a canonical
   entity with **zero source relationships**, owned by the acting tenant. This
   is how a canonical exists independently of sources: an entity known from
   governance or investigation before (or without) any source record. Sources
   attach later only through governed decisions (`source_governed_associated`,
   `source_reassigned` targeting it, or merge moves).
3. **Split minting** — (reserved, follow-up increment) targets minted inside an
   `entity_split` decision.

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
reassignment/association without reason or with an invalid confidence per
§4.1; actor mismatch (store-level rejection); namespace/component violations
(empty, NUL, control characters; cross-namespace or cross-tenant references);
self-merge; merge of/with a non-active canonical; split leaving any
relationship uncovered; split/merge of a terminal canonical *(merge/split rows
take effect when the producers land — §11 gates)*; append with `event.actor` ≠
bound actor.

## 7. Persistence and concurrency strategy

### 7.1 Persistence

Identity decisions persist as Control ledger events in the existing
tenant-scoped table — no new schema, no new RLS surface. The projection
(`sid → governing resolution`, canonical states, relationship states) is
rebuildable via ledger replay in seq order. Two new capabilities are proposed
on the durable store (read-only or transactional; append-only guarantees are
untouched):

- `events_of_kind(kind) -> list[ControlEvent]` — tenant-scoped, seq-ordered.
  The **only** ledger-scan path; used exclusively by `rebuild()`. Resolution
  never uses it.
- `decision_transaction(locked_canonicals: list[str])` — a store-provided
  transaction context (§7.2) exposing `.append(event)` and
  `.fresh_canonical_states(ids)` (in-transaction ledger reads).

### 7.2 Concurrency: two tiers

**Tier 1 — source-scoped automatic registration (high volume, no lifecycle
interaction).** First-encounter/duplicate `register_source` calls mint fresh
UUID canonicals (no contention).

> **Implementation note (2026-12-28, discovered by the §10.4 concurrency
> tests during implementation):** the mechanism originally described here —
> "the loser's prev validation fails (chain head moved)" — is **not** what
> the store does: `append` auto-fills `prev=None` from the current chain
> head, so concurrent first assignments all validate and append, forking
> the source's identity history (one event per thread, each with its own
> canonical). The exactly-once *guarantee* is unchanged; the mechanism is
> corrected to: registration runs inside a **decision transaction keyed on
> the source identity** (`decision_transaction([sid])`, the same §7.2 tier-2
> primitive), performing an **in-transaction fresh re-read** of the source's
> governing decision before appending. Any committed assignment wins and is
> adopted (`created=False`); only a genuinely unregistered source appends.
> The per-subject prev chain remains the backstop for generic appends and
> for concurrent reassignment/association chain races. Accepted tradeoff:
> registration transactions serialize per tenant for their (short) duration;
> registration throughput belongs to the P1.3 scale item. No new store
> capability beyond §7.1 is required.

**Tier 2 — canonical-touching governed writes (association, reassignment;
merge and split in the follow-up).** The per-source chain alone does **not**
protect operations whose correctness depends on canonical state other than the
source's own chain — e.g. reassignment validating that the target is active
while a concurrent operation retires it. Every canonical-touching write runs
inside a **decision transaction** that:

1. acquires store advisory transaction locks on **all affected canonical ids**
   (tenant-scoped lock keys; acquisition in sorted id order — deadlock-free);
2. **re-validates lifecycle state from the ledger inside the transaction**
   (`fresh_canonical_states`) — never from the possibly-stale projection;
   source-side preconditions (e.g. "source currently resolves to `from`",
   "source is unregistered" for association) are re-read from the source
   subject chain inside the same transaction;
3. appends the decision event with the correct subject prev chain.

The store implements the locks transactionally (PostgreSQL:
`pg_advisory_xact_lock` on tenant-scoped canonical keys, sorted; append and
validations share one transaction). SQLite test fakes emulate serialization
with a process-level lock and single-connection semantics; the DSN-gated
PostgreSQL tests exercise the real primitive.

Concurrent scenarios (contract normative; this increment tests the
association/reassignment rows, §10.5/§11 — merge/split rows are follow-up):

- *reassign(src→B) ∥ reassign(src→C)* — the source chain serializes; the loser
  reloads and raises `IdentityConflictError` (different target). Governed
  decisions never silently overwrite each other.
- *associate(new-src→B) ∥ reassign(src→B)* — both lock B; serialized; each
  validates B active in-transaction; both succeed when consistent (different
  sources), the loser of identical competing claims raises
  `IdentityConflictError`.
- *reassign(src→B) ∥ merge(A→B)* (follow-up) — both lock B; serialized. If the
  merge moved src's relationship (src resolved to A), the reassignment's
  in-transaction precondition fails → `InvalidTransitionError`; if the
  reassignment ran first, src is no longer an A relationship and the merge
  distributes only A's remaining relationships. Either interleaving is atomic
  and ledger-recorded.
- *merge(A→B) ∥ merge(A→C)* (follow-up) — both lock A; the loser's fresh read
  sees A terminal → `InvalidTransitionError`.
- *split(A→{B,C}) ∥ reassign(src→A)* (follow-up) — both lock A; split-first
  makes A terminal (reassignment invalid); reassign-first removes src's
  relationship from A (split covers the remainder).

Store-level guarantees are inherited unchanged: per-tenant advisory-locked seq
allocation, `UNIQUE (tenant_id, seq)`, append-only trigger, RLS, actor binding.

**Failure semantics in governed execution.** A registry infrastructure failure
(store down, schema-unparseable ledger, retry exhaustion, lock/transaction
failure, namespace violation) aborts the run: the route maps it to 503.
Governed execution never proceeds without durable identity recording and never
silently falls back to an in-memory registry. A per-record
`IdentityConflictError` after bounded retry rejects that record with phase
`"identity"`; `converted + rejected == total` accounting is preserved.

### 7.3 Rebuild cost

`DurableIdentityRegistry` construction replays the tenant's identity events
once (bounded, read-only, tenant-scoped). Per-resolution cost is O(1). A
process-level projection cache is deferred to the scale/durability increment
(P1.3, D5); per-resolution replay is prohibited in any form.

## 8. Assertion binding and versioned fingerprint semantics

**Decision (D1 resolved):** canonical identity is a material semantic
distinction — two assertions with equal concept/value but different canonical
entities are different claims about different things — and MUST contribute to
the semantic fingerprint. Leaving it outside fingerprint integrity is
prohibited. Per D1, fingerprint v2 folds in temporal and authority in the same
migration (one hash break, complete semantic binding).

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
  precedent). Pre-production; historical hashes are not migrated.
- The manifest digest binds assertion fingerprints, so identity (and temporal
  and authority) integrity flows into the manifest.

## 9. Runner and API integration

- `run_conversion(..., identity_registry: IdentityRegistry | None = None,
  source_namespace: str | None = None)`. Per-record order: provenance →
  **identity** → temporal → execute.
- Identity step: when a registry is configured, `source_namespace` must be
  non-empty (else the run refuses — fail closed);
  `register_source(source_namespace=…, source_system=prov.source_system,
  source_key=prov.source_record)`; `created` tallies into `identity_registered`
  vs `identity_resolved`. The resulting `canonical_entity_id` is bound into the
  assertion (§8).
- Governed `/execute`: constructs `DurableIdentityRegistry` over the scoped
  Control store with the principal's actor and the configured permitted-namespace
  set (§9.1); governed runs always use durable identity resolution (§7.2
  failure semantics).
- Demo `/execute`: constructs `InMemoryIdentityRegistry(label=…)` with the same
  namespace rules; the demo response labels identity storage as non-durable.
  Demo identity assignment is explicitly not governed identity.
- Run report additions: `identity_registered`, `identity_resolved`, and
  `identity_details` (per converted record: namespace, source system/key,
  canonical id, relationship id, decision event id, created).
- The governed identity HTTP surface (association/reassignment/merge/split
  endpoints with role action `identity:govern`, D7) is a follow-up increment.

### 9.1 Namespace resolution (D8, resolved)

Deployment configuration: `SEMATIK_IDENTITY_NAMESPACES` — optional
comma-separated list of namespaces configured/permitted for this deployment's
identity registry. Resolution rules (enforced at the API layer **and**
re-enforced by the registry construction/permitted-set; fail closed on every
violation):

1. **Supplied namespace**: must be non-empty, NUL-free, control-character-free;
   if a configured set exists, it must be a member of the set — otherwise fail
   closed ("inconsistent with the configured installation"). If no set is
   configured, a supplied namespace is accepted as-is (governance named it
   explicitly).
2. **Omitted namespace**: fails closed **unless** the deployment is explicitly
   configured single-namespace (configured set has exactly one entry), in which
   case the effective namespace is the configured entry. Deployments using the
   standard name configure `SEMATIK_IDENTITY_NAMESPACES=default`, so the
   effective default is `"default"`; a deployment configured with any other
   single name resolves to that name (defaulting to `"default"` would be
   inconsistent with the configuration and fails closed).
3. **No silent fallback** to `"default"` (or any other value) where multiple
   namespaces are configured or the deployment is unconfigured. An unconfigured
   deployment therefore requires an explicit namespace on every governed
   operation.

The registry itself validates: missing, empty, malformed, or (when a permitted
set is configured) inconsistent namespaces raise before any ledger interaction.

## 10. Test matrix

Categories 1–5, 6 (partial), 7–14 below are **this-increment gates** (§11);
rows marked *(follow-up)* become gates when the merge/split producers land.

1. **Tenant & namespace isolation** — tenant A's source resolves only in A;
   tenant B resolves A's source to `None`; B associating/reassigning to A's
   canonical id raises `UnknownCanonicalError` with zero ledger writes; same
   `(system, key)` in different namespaces yields distinct `sid_` digests and
   distinct initial canonicals; a canonical created in tenant A is unknown in
   tenant B; ledger events tenant-partitioned (fake + DSN-gated PostgreSQL).
2. **Restart recovery** — register + associate + reassign decisions; discard
   the projection; fresh durable registry (rebuild) reproduces resolutions,
   canonical/relationship states, strategies, confidences, and decision event
   references identically; rebuild deterministic across repeated replays.
3. **Duplicate registration** — sequential duplicates yield one source
   identity, one canonical, `created=False` on the second call, exactly one
   `source_auto_assigned` event.
4. **Concurrent assignment** — N threads register the same source: exactly one
   ledger event, one canonical observed by all, no `UniqueViolation`/chain
   corruption; DSN-gated PostgreSQL variant.
5. **Cross-subject concurrency** — *this increment:* competing reassignments
   (`IdentityConflictError`), associate ∥ reassign on one target (lock
   serialization), reassign ∥ reassign (different targets) — threaded +
   DSN-gated; *(follow-up:)* merge ∥ merge, merge ∥ reassign, split ∥
   reassign scenarios of §7.2.
6. **Invalid transitions** — *this increment:* unknown/terminal targets,
   association of an already-registered source, reassignment from a
   non-matching current canonical, missing reason, invalid/null confidence per
   strategy, actor mismatch, namespace violations (empty/NUL/control chars,
   cross-namespace reference), same-target pre-check — each raises the typed
   error with zero ledger writes; *(follow-up:)* self-merge, inactive merge
   target, uncovered split, terminal split.
7. **Identifier strength & determinism** — `sid_` golden vector pins the
   length-prefixed encoding byte-for-byte across processes; `cen_`/`rel_` are
   full 32-hex UUIDv4 values (no truncation); digest stability.
8. **Confidence semantics** — auto-initial events carry `confidence: null` and
   `cross_source_resolution: false`; validator rejects non-null confidence on
   auto-initial and null confidence on governed strategies; governed decisions
   carry actor-declared confidence and required reasons/rationale.
9. **Envelope consistency & strictness** — the single validator's rejections
   are identical on append and replay paths; kind↔operation bijection;
   unexpected additional properties rejected at top level and inside every
   nested object; `actor` in payload rejected; nullability rules per operation;
   unknown schema versions fail closed on rebuild.
10. **Source-independent canonicals & association** — `create_canonical` yields
    an active canonical with zero relationships (`relationships_of` empty;
    `resolve` unaffected); a later `associate_source_with_canonical` attaches a
    new source with exactly one assignment event, `cross_source_resolution:
    true`, and **no intermediate canonical minted** (event- and
    canonical-count assertions); association of an existing source is invalid.
11. **Assertion binding & fingerprints** — converted assertions carry
    `canonical_identity`; v2 fingerprints differ when canonical identity,
    temporal, or authority differ; manifest determinism holds; the manifest
    digest binds v2 fingerprints.
12. **No per-resolution replay** — spy store: after warm-up, `resolve()` on an
    already-resolved source issues zero store reads; `register_source()` on an
    already-resolved source issues only bounded chain reads and never a full
    replay — `events_of_kind` is used exclusively by `rebuild()`. Amended by
    clarification C1 (review F1): the projection is never trusted for write
    decisions.
13. **Governed vs demo & namespace config** — governed run uses the durable
    registry (store failure → 503, no silent in-memory fallback, accounting
    invariant on identity rejections, missing namespace refuses the run);
    demo run labels identity storage non-durable and writes no ledger events;
    §9.1 rules 1–3 each demonstrated (supplied-valid, supplied-inconsistent →
    fail closed, omitted-single-configured → configured entry,
    omitted-unconfigured/multi → fail closed).
14. **Probabilistic non-authority** — `probabilistic_match` results never
    change a resolution; the registry never calls it (spy/guard test).

Existing `tests/test_identity.py` / `tests/test_identity_prob.py` migrate to
the new contract (the `confidence=1.0` registration default is replaced by the
§4.1 matrix); the probabilistic suite keeps proving matching is candidate
evidence, not authority.

## 11. Phasing and per-increment test gates

**This increment (authorized scope):**

- Contract modules: errors, `IdentityResolution`, strategies, the §3.2 digest
  encoding, the single strict envelope validator (§5).
- Ledger recording for `source_auto_assigned`, `source_governed_associated`,
  `source_reassigned`, `canonical_created`; `IDENTITY_CANONICAL_CREATED` kind.
- Registry operations `resolve`, `register_source`,
  `associate_source_with_canonical`, `reassign`, `create_canonical` with the
  §7.2 concurrency design (Tier 1 chain barrier; Tier 2 decision transactions
  for association/reassignment).
- `DurableIdentityRegistry` + `InMemoryIdentityRegistry` (mandatory label);
  store capabilities `events_of_kind` and `decision_transaction` (PostgreSQL +
  SQLite fakes).
- Runner wiring with source namespaces; assertion binding +
  `assertion-fingerprint-v2` (identity + temporal + authority); governed/demo
  API integration incl. §9.1 namespace rules.
- **Required to pass:** test matrix categories 1–4, 5 (non-merge rows), 6
  (non-merge rows), 7–14, and the migrated legacy identity tests.

**Follow-up increment (contract fixed here; no producers now):**

- `entity_merged` / `entity_split` producers, kinds, and lifecycle effects;
  merge/split registry methods; HTTP identity surface (association,
  reassignment, merge, split endpoints; role action `identity:govern`).
- **Required to pass, in addition:** §10 rows marked *(follow-up)* — merge/split
  invalid transitions, cross-subject merge/split concurrency scenarios, HTTP
  surface tests — plus regression of every this-increment gate.
- Optional thereafter (separate decisions): per-assertion decision-event
  citation (extending D6); process-level projection cache (P1.3, D5).

Reserved operations have **no** registry methods, **no** producers, and **no**
lifecycle tests in this increment; their schemas (§5.2/§5.3) are normative for
the follow-up so semantics cannot be reinterpreted later.

## 12. Decisions

- **D1 (resolved)** Fingerprint v2 folds in canonical identity **and**
  temporal **and** authority in one migration (§8).
- **D2 (resolved)** Split semantics: full explicit distribution with source
  retirement; no silent remainder (§5.3).
- **D3 (resolved)** Same-target reassignment: documented no-op, no ledger
  event, current resolution returned (§5.3).
- **D4 (resolved)** Merge/split: contract reserved now; producers, lifecycle
  effects, and their test gates in the follow-up increment (§11).
- **D5 (resolved)** Per-request durable-registry rebuild accepted for this
  increment; process-level projection cache deferred to P1.3 (§7.3).
- **D6 (resolved)** Assertion citation: `canonical_identity` on the assertion;
  full decision provenance (relationship id, decision event id) in the run
  report (§9).
- **D7 (recorded)** Future governed identity endpoints use role action
  `identity:govern` (reviewer-equivalent), designed once in the follow-up.
- **D8 (resolved — owner directive 2026-12-28)** Namespace policy per §9.1:
  `"default"` (or any configured single name) applies **only** where the
  deployment is explicitly configured single-namespace; multi-namespace or
  unconfigured deployments must supply the namespace on every governed
  operation; the registry fails closed on missing, empty, or configuration-
  inconsistent namespaces; no silent fallback.

## 13. Implementation-review clarifications (2026-12-28)

The first independent cross-model review of the implementation (Flint 1.1 Free,
head `08d3a35`, verdict FINDING — no BLOCKER) surfaced the following boundary
conditions. Per the owner directive ("resolve these boundary conditions now"),
each is resolved in code and recorded here; the remediation head requires
re-review.

- **C1 (review F1, HIGH) — the projection is never trusted for write
  decisions.** A stale projection must never return a superseded resolution,
  silently no-op a reassignment, or falsely reject a registered source.
  `register_source` on an already-committed source adopts through a bounded,
  validated ledger chain read (append-only stability makes the latest event
  stable); `reassign` preconditions are ledger-fresh inside the decision
  transaction. The projection supplies only the caller's *premise*
  (`expected_from`) for conflict detection — an unknown premise cannot
  conflict, and a premise contradicted by the ledger raises
  `IdentityConflictError` (never a silent re-decision). `resolve()` remains
  the projection-based eventually-consistent *read* interface (§7.3); the
  §10.12 gate is amended accordingly.
- **C2 (review F2) — fingerprint temporal canonicalization fails closed.**
  `assertion-fingerprint-v2` raises on a temporal dimension whose value type
  does not match the declared dimension type (date / datetime / string per
  `TemporalContext`); a malformed value can never silently hash as its
  canonical ISO form.
- **C3 (review F3) — threaded tier-2 test gates.** Competing reassignments
  (exactly one winner, loser conflicts; fake + DSN-gated PostgreSQL) and
  concurrent same-target reassignment (one creates, one adopts idempotently)
  are now executed with real threads.
- **C4 (review F4) — identity reporting is per converted record.** Details
  and counters commit only when the record converts; a record rejected after
  the identity step keeps its ledger decision in the authoritative log but
  does not inflate the run report (§9 wording honored).
- **C5 (review F5) — typed namespace errors.** Registry namespace validation
  raises the §6 taxonomy (`InvalidTransitionError`) for missing, empty,
  blank, or malformed namespaces, not a raw `ValueError`.
- **C6 (review F6) — `relationships_of` on unknown canonicals.** Raises
  `UnknownCanonicalError`: a canonical unknown to this tenant/projection is
  unknown, not merely forbidden (§3.1). A known canonical with zero
  relationships returns `[]`. Reads are projection-based (§7.3).
- **C7 (review F7) — reassignment lock scope.** `reassign` locks the target
  canonical and, when the premise is known, its canonical. When merge/split
  producers land, reassignment must additionally lock the *from* canonical
  discovered by the fresh read (requires mid-transaction lock acquisition or
  a two-phase design) — recorded as a follow-up gate, since retirement is
  impossible until then.
- **C8 (review F8) — failure-layer clarification.** §9.1 client-input
  violations (supplied-but-inconsistent/empty/malformed payload namespaces)
  are HTTP 400 client errors raised before store access; §7.2 registry /
  server-side violations during governed execution are 503-class. The runner
  ordering "provenance → identity → temporal → execute" includes the temporal
  step delivered by PR #80 (a separate, unmerged increment); on this stack
  the ordering is provenance → identity → execute.
- **C9 (review F9) — `canonical_created` rationale.** The operation requires
  a reason and at least one rationale item (validator-enforced); the §4.1
  matrix covers relationship strategies only.
- **C10 (found during F1 remediation) — target-validation trust classes.**
  Canonical validation inside the decision transaction distinguishes three
  trust classes: (i) *lifecycle/retirement* — ledger-fresh via
  `canonical_states`; a recorded retirement always rejects. (ii) *existence* —
  a ledger creation record (canonical-subject event) **or** projection
  knowledge; projection canonicals are a subset of ledger truth (built from
  every event at rebuild plus own commits), so staleness can only cause a
  safe false rejection (retry after rebuild), never a false acceptance — this
  is what makes auto-minted canonicals (which carry no canonical-subject
  events) valid targets. (iii) *source resolution* — always ledger-fresh,
  never projection. The D3 same-target no-op path performs no re-validation:
  the committed decision referencing the target is itself the authority.

  **Author note (review NEW-3):** the D3 no-op carve-out means a same-target
  reassignment whose target has a *recorded retirement* would return the
  current resolution rather than reject. Until retirement producers land
  (merge/split follow-up), a retired target cannot exist, so the carve-out is
  unreachable today; when they land, this carve-out must be revisited — either
  the no-op path re-validates retirement, or this ADR explicitly decides that
  a source already pointing at a retired target is a ledger inconsistency to
  surface, not silently adopt. Unrecognized lifecycle states (outside
  `active|retired|unknown`) fail closed as `IdentityRegistryError` (NEW-2).

  The same no-op path also bypasses the NEW-2 unrecognized-state fail-closed
  (final confirmation review, NOTE-1): the target's lifecycle state is not
  read at all on the no-op branch. This is a documented residual under the
  same revisit gate — a stale projection cannot reliably resolve the target
  either, so validating there would trade a safe false acceptance (the
  committed decision is the authority) for false rejections. The revisit
  decision covers both aspects together.

## Consequences

- Identity decisions become durable, tenant- and namespace-scoped,
  append-only, and explainable without new tables; the registry is a
  rebuildable projection, never a second source of truth.
- Ownership is unambiguous: canonicals belong to tenants; source identities to
  (tenant, namespace); relationships bind within a tenant; sourceless
  canonicals exist through explicit governed creation.
- Digests are injective by construction (length-prefixed), identifier formats
  are collision-resistant and untruncated.
- Automatic registration can never masquerade as cross-source entity
  resolution (positive event statement, `confidence: null`, explicit rationale).
- Canonical lifecycle constraints are enforced atomically across subjects via
  decision transactions with sorted canonical locks and in-transaction ledger
  re-validation — not by the per-source chain alone.
- Event envelopes are strict and uniformly validated on both write and replay
  paths; unexpected properties are rejected, never ignored.
- Governed execution binds canonical identity into assertions and manifests;
  fingerprint semantics are explicit and versioned.
- Demo identity is explicitly non-durable; governed identity is never silently
  demo-degraded; namespace handling fails closed everywhere.
- Not a production-readiness claim: production database/RLS integration for the
  new store capabilities remains gated on owner-provisioned DSNs; merge/split
  producers land in the follow-up increment; no merge or deployment without
  verification and owner approval.

AI-Model: Qwen4 35B-A3B
AI-Provider: nvidia
AI-Tool: OpenCode
AI-Role: Drafted (revision 3)