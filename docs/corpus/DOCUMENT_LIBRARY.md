# Document library: first independent workflow

Open the local Sematik preview at http://127.0.0.1:5188/ and select
Document library from the left navigation.

1. Choose one or more documents, including a text-bearing PDF.
2. Read the extracted text by page or line, or search for an exact phrase.
3. Select Compare requirements and paste one requirement per line.
4. Find supporting candidates. Inspect the quoted text and shared terms.
5. Export candidate report as JSON for independent review.

Use an approved local copy. No documents are uploaded or bundled; memory
is lost on reload. PDF extraction is not OCR; check originals for tables,
footnotes, image-only content and reading order. The search is lexical and
does not decide whether a requirement is satisfied or missing.

## Verification, 2026-12-13

Parent implementation: f1487ac0efc527f0e32e2e792745a23ac957a59a.
Input source: independent AH Corpus checkout at
8a3ad2997e3ff088e813ed4c5ee840d6a8ad9b63 (AH401, 179 pages).
No AH Corpus modifications or source data added to Sematik.

- Ten Node tests (five existing Corpus, five new library): passed.
- TypeScript typecheck and Vite production build: passed.
- Chrome smoke: actual AH401 PDF selected and extracted, exact phrase search
  returned 30 displayed matches (limit), two requirements compared (one
  with candidates, one without), JSON report downloaded and parsed, removing
  the source invalidated the report. Reproducible with
  CORPUS_DIR=/path/to/ah-corpus node ui/tests/library-browser-smoke.mjs
  while the preview is running on port 5188.
- PDF.js 6.5.438 pinned; Vite warns of a >500 kB dynamically loaded chunk.
- Independent reviewer, accessibility, OCR, hostile PDF and large-input
  performance acceptance remain outstanding.

AI-Model: GPT-6.2
AI-Provider: OpenAI
AI-Role: Drafted

- Final Python suite: 234 passed, one existing deprecation warning.
- Production dependency npm audit: zero reported vulnerabilities at execution time; not a security certification.
- Existing Corpus browser smoke rerun: passed.
