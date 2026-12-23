# ADR-0018: Private document and evidence storage

Status: Proposed; bucket/credential enrollment required.

## Context

The existing local document library extracts text in the browser and saved only extracted text in project snapshots. Production requires durable original bytes, integrity verification, tenant ownership, authorized retrieval, deletion and retryable extraction.

## Decision

1. Original bytes are written to private object storage by the server. A local private filesystem backend supports development/tests and is never served by the web root. An S3-compatible backend uses a private bucket, server-side encryption, no public ACL and no public object URLs. Selection is environment-driven; no provider is provisioned without owner approval.
2. Metadata and page/line-addressable passages are stored separately in tenant-scoped tables. The original, extracted text, derived candidate findings and approved institutional knowledge remain distinct classifications; no AI output is promoted to authority.
3. Upload lifecycle: authenticated request → tenant authorization → type/size/byte validation → private object write → SHA-256 → metadata registration → extraction → passages → search. Duplicate SHA-256 within the same owner/tenant is detected before duplicate storage.
4. Failed validation or storage cleans up partial objects. Extraction status is persisted with retry support. Deletion removes the object and metadata under revision protection; deletion is not a claim of backup erasure.
5. All document endpoints are tenant/owner filtered, return generic errors and set `Cache-Control: no-store`. Download is authorized streaming with attachment disposition.

## Consequences

- An approved private bucket and credentials are required before production use (R-03).
- Upload size and extraction time must be measured against Vercel function limits; larger or governed jobs need background workers in a later increment.
- PDF parser input is untrusted; validation and resource caps are part of the security review. Implemented caps: 500 PDF pages, 2,000,000 extracted characters, 20,000 text passages; over-limit uploads fail closed (422) and clean up row/object (review note N3 / R-15).
- Implementation tradeoff (review note N1 / R-13): metadata/passage deletion is committed first and private-object removal is best-effort, so a failed object-store delete can leave an orphaned private object not reachable through tenant-scoped APIs. Retention/cleanup tooling for orphaned objects is required before production.

AI-Model: Big Pickle (big-pickle) | AI-Provider: opencode | AI-Tool: OpenCode | AI-Role: Drafted
AI-Model: DeepSeek V4.1 Flash 1214 Free (deepseek-v4.1-flash-free) (2026-12-23 implementation note) | AI-Provider: opencode | AI-Tool: OpenCode | AI-Role: Author
