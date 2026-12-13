# ADR-0013: Explicit local document project snapshots

Status: Proposed; implemented on the authorized development branch for review.
No accepted ADR is superseded.

## Decision

Introduce named, versioned document-library project files that users explicitly
download and reopen. Save extracted text, original source metadata, locators,
requirements, search query and selected workspace mode. Restore only validated
fields under the existing document limits and a 32 MiB file limit. Reject
unsupported versions, invalid or duplicate source identities and locators,
and oversized collections. Validate completely before replacing live state;
ask before clearing or replacing an occupied workspace.

Restored source metadata and text are unverified snapshot claims, not proof of
original bytes or authenticity. Recompute candidate reports instead of
restoring findings, and mark reports from a restored workspace accordingly.
Never restore approval, authority, identity or adjudication from a project
file. No backend changes, new server resources or authentication bypass.

## Tradeoffs

A user-managed portable file permits save/resume without hidden browser
persistence or a premature tenant storage implementation. The file is
unencrypted and contains potentially confidential extracted content, so
protect it and its copies under the same retention and handling policy as
original sources. Clearing the workspace does not delete saved files.
No original binary PDF, Corpus review draft, conversion session or signed
evidence is included. Download completion is not verified by the app.
A browser session has no automatic save. Shared projects, durable tenant
storage, encryption, retention enforcement and independent provenance
verification require later reviewed design. Do not represent this as
production institutional memory or authoritative evidence preservation.

AI-Model: GPT-6.2
AI-Provider: OpenAI
AI-Role: Drafted
