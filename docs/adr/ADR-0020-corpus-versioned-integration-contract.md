# ADR-0020: Version-pinned AH Corpus integration contract

Status: Proposed; analysis integration remains a subsequent release.

## Context

AH Corpus is independently maintained. Sematik must consume approved outputs without depending on its directory structure, branch state or implementation internals, and must not treat corpus assessments as automatically authoritative for a Sematik tenant.

## Decision

1. The integration artifact is a versioned, immutable package manifest: `contract_version`, `corpus_release`, `source_digest`, `approved_by`, `approved_at`, and a list of citable passage records with stable IDs.
2. Sematik imports an approved export through an explicit reader interface. It does not clone, scan or execute AH Corpus repositories at runtime.
3. Imported findings remain evidence and candidate interpretations. Sematik does not declare an institutional source of truth, infer legal authority, treat similarity as equivalence, or treat missing evidence as absence.
4. Human review is required before promotion into canonical knowledge or any governed investigation. Future Aether/ECHO integrations use explicit interfaces rather than speculative dependencies.

## Consequences

- The local Corpus workbench may continue to read an operator-selected JSONL export for review; production automated ingestion remains out of the initial release unless separately reviewed.
- Version and digest pinning are required for reproducible acceptance cases.

AI-Model: Big Pickle (big-pickle) | AI-Provider: opencode | AI-Tool: OpenCode | AI-Role: Drafted
