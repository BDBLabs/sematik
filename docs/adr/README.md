# Architectural Design Requirements

Every major design decision gets a numbered ADR. ADRs are append-only;
supersede by adding a new one.

- ADR-0001: Four-plane separation and compiler model
- ADR-0002: SIR is the only semantic authority (schema is evidence, not authority)
- ADR-0003: Discovery proposes, Control approves, Execution is deterministic
- ADR-0004: Versioning and reproducibility contract
- ADR-0005: Embeddings are Discovery-plane evidence; NVIDIA is a pluggable provider
- ADR-0006: Evidence Retrieval and Semantic Investigation contract
- ADR-0007: Shadow portable CI (Dagger + Woodpecker) [Accepted by owner directive 2026-11-27]
- ADR-0008: Control store and approval records [Accepted by owner directive 2026-11-27]
- ADR-0009: Institutional understanding foundation [Accepted by owner directive 2026-11-27; owner product direction recorded separately]

- ADR-0011: Corpus local review workbench [Proposed; independent review required]

- ADR-0012: Local document discovery and requirements candidate search [Proposed]

- ADR-0013: Explicit local document project snapshots [Proposed]

- ADR-0014: Owner-scoped server project snapshots [Proposed]

- ADR-0015: Restricted preview project access [Proposed; preview-only, never a production identity system]
- ADR-0016: Production OIDC identity and server-controlled authorization [Proposed]
- ADR-0017: Vercel static frontend plus FastAPI function topology [Proposed; verified on isolated preview]
- ADR-0018: Private document and evidence storage [Proposed; bucket credential dependent]
- ADR-0019: Controlled PostgreSQL migrations and tenant isolation [Proposed]
- ADR-0020: Version-pinned AH Corpus integration contract [Proposed]
- ADR-0021: Authorized verification of protected previews [Accepted]
- ADR-0022: Verified approval issuance, SQL binding, and demo boundary [Accepted]
- ADR-0023: Control API and governed approval lifecycle [Proposed — implementation note]
- ADR-0024: Identity resolution contract [Proposed — revision 3; owner directive 2026-12-28 incorporated (ownership/isolation, length-prefixed digests, strict per-operation schemas, increment test gates, D8 resolved); implementation authorized for the §11 scope]
- ADR-0025: Durable run artifacts and evidence-graph persistence [Proposed — awaiting owner ratification of D1–D4; recommendations in §7]
