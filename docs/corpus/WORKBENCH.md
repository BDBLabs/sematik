# Corpus review workbench

## Run locally

From Sematik's repository root, with Node 22 and npm:

    cd ui
    npm ci
    npm run build
    npm run preview -- --host 127.0.0.1 --port 5188 --strictPort

Open http://127.0.0.1:5188/ on the same computer. Corpus is the landing screen.
Choose the independent AH Corpus checkout's config/sources.lock.json and
data/provisions/AH401.jsonl. Click Open corpus. Filter candidate gaps or search
by requirement ID, select a finding, and inspect its cited page and rationale.
Choose the corresponding original PDF to verify its bytes and open its page.
Export filtered findings or write and export review notes. Export before
reloading or replacing the inputs. Do not upload private material to an
untrusted hosted instance of the UI; use a trusted local build.

## Delivery evidence, 2026-12-13

Base Sematik commit: 168df68baf8b795b0457112ed1394a941f6a4a74.
AH Corpus test input: 8a3ad2997e3ff088e813ed4c5ee840d6a8ad9b63.
No input files copied into Sematik, no changes to AH Corpus.

- Baseline Python tests: 234 passed, one Starlette/httpx deprecation warning.
- Real export import: 150 findings (99 candidate gaps, 47 partial, four
  claimed coverage); these counts describe imported assessments only.
- Chrome headless browser smoke: real input file selection, import, filtering,
  local PDF hash check, draft note, conversion navigation and retained Corpus
  state passed. Visual/a11y and actual export download not independently tested.
- Automated parser checks: duplicate keys/editions, malformed records, unknown
  schema/outcomes, invalid page, hash or family and non-locked source rejected.
- TypeScript and production build checked.
- Existing protected conversion routes require a configured identity provider.
  No authentication bypass introduced. No production deployment or independent
  model review performed.

## Next acceptance gates

Test export round trip, multi-anchor generic interchange, source authenticity,
review provenance, accessible keyboard workflows and responsive layouts.
Establish authenticated tenant-scoped durable storage, authorized investigation
and source withdrawal before server integration. Measure actual reconciliation
quality separately from displaying previously computed findings.

AI-Model: GPT-6.2
AI-Provider: OpenAI
AI-Role: Drafted
