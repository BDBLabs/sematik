# ADR-0012: Local document discovery and requirements candidate search

Status: Proposed; incremental implementation under the owner-authorized
Corpus/Sematik development work, independent review required.

## Decision proposed

Extend the local workbench (proposed ADR-0011) with a general document library.
A user explicitly selects text-bearing PDF, TXT, Markdown, CSV, JSON or JSONL
files. Hash original bytes with SHA-256. Retain extracted text and PDF page or
physical line locators in session memory. Use a locally bundled, pinned PDF.js
worker for extraction, with no external model calls and no PDF rendering or
execution of document JavaScript. Report extraction failures and empty pages.
Text inputs are UTF-8; structured formats are treated as text, not parsed tables.

Provide exact case-insensitive phrase search and deterministic, bounded lexical
candidate discovery for user-supplied requirements (one per line). Rank by
number of shared distinct terms, with digest/locator tie-breaks. Return up to
five candidates per requirement. Retain original requirement text, source
identity, digest, passage, shared terms and locator in an unsigned JSON report.
Every result is a review candidate, including an exact term match; missing
matches do not establish a gap. Removing a source or editing requirements
invalidates the current report.

## Rationale and limits

This gives users a real input-to-evidence workflow without bypassing existing
server authentication or exposing new server resources. It does not establish
semantic equivalence, authority, completeness, contradictions, applicability,
approval, tenant isolation or independent adjudication. Page text may be
misordered and scans require a separate OCR capability. No persistent browser
store or shared library is introduced. The caller must use a trusted local
build and retain originals. Data in memory and downloads remain sensitive.

Input limits: 20 documents, 25 MB each, 500 pages per PDF, 20,000 lines per
text file, 2 million indexed characters across the library, 200 requirements
of at most 2,000 characters each and at most 100,000 characters total.
These are initial usability limits, not verified hostile-input resource
isolation. PDF.js increases browser bundle size; review dependency security
and test representative scanned, malformed and large inputs before release.
Server-side persistence and model-assisted investigation remain separately
governed work under ADR-0009.

AI-Model: GPT-6.2
AI-Provider: OpenAI
AI-Role: Drafted
