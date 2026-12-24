# ADR-0011: Corpus local review workbench

Status: Proposed; owner authorized Sematik development and Corpus integration in
chat on 2026-12-13. Specific design requires independent review and acceptance.

## Context

ADR-0009 expands Sematik beyond conversion. The present UI exposes eight
conversion utilities and its protected API denies requests without an identity
provider. AH Corpus contains versioned, unadjudicated authority-to-requirement
findings that are currently useful even without a server deployment.

## Decision proposed

Provide a local, browser-only workbench as the first user-facing Corpus
capability. Explicitly import the source lock and provision JSONL, check schema,
unique identifiers and anchor digest/page/edition consistency, search and filter
the imported findings, verify selected source PDF bytes against the lock, open
the cited page, and export unapproved review notes or filtered findings.

The source files and review drafts are not uploaded, stored by a server, or
included in the build. Do not ship client corpora as bundled assets. Avoid
third-party font loading. Preserve existing conversion functionality and
authentication. Do not create an unauthenticated server endpoint or imply that
a health check proves authorization. The viewer does not grant authority,
adjudicate coverage, approve an investigation, modify SIR or execute conversion.

## Alternatives

- Wait for a full governed persistence service: delays useful review of an
  existing local corpus.
- Bundle real corpus data into the UI: creates publication and source-rights
  risks.
- Disable authentication to make the conversion tools usable: unacceptable
  violation of ADR-0008/0009 security boundaries.

## Limitations and follow-on

The first adapter supports AH Corpus schema 1.0 and one anchor per provision.
Lock consistency and optional local PDF hash verification do not establish
authenticity, quotation accuracy, currency, completeness or independent
adjudication. Import is user initiated; it does not execute reconciliation.
Browser memory is volatile; exports are unsigned drafts. No tenant persistence,
retention, cross-client reuse, legal verification, production identity provider
or approval service is added. Before introducing those, verify governance and
retention contracts and propose a reviewed generic interchange schema.

AI-Model: GPT-6.2
AI-Provider: OpenAI
AI-Role: Drafted
