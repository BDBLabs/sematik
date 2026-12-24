# Save and resume a document project

Open the Document library in the local workbench. Give the project a name,
add documents, enter requirements and run a comparison. Click Save project
to download sematik-project.json. Move or rename the file as needed, using
an authorized storage location. Reopen it through Open project on a later
session; re-run the comparison to regenerate candidates without importing
the original documents. New project clears the active workspace after
confirmation. Export a candidate report separately if needed.

The snapshot contains extracted text, not the original binary files; keep
originals independently. It is unencrypted and unsigned. Restoring does not
verify the original bytes, so the UI and report label restored provenance
as unverified. The file includes no Corpus review notes, conversion session
or adjudicated findings. No automatic save or server persistence exists.

## Verification, 2026-12-13

Parent: 8e9e028a3ca63937b7a463289ccae1c3603901c5.
AH401 source checkout: 8a3ad2997e3ff088e813ed4c5ee840d6a8ad9b63.

- 15 Node tests passed (five new project checks), including structural
  round trip, duplicate identifiers, limit enforcement and rejection of
  invalid fields; unknown approval/assessment fields discarded.
- TypeScript and Vite production build passed, with the existing PDF.js
  chunk size warning.
- Actual AH401 PDF browser smoke: imported source, ran two requirements,
  downloaded project, reloaded, restored project name, source text and
  requirements, regenerated identical candidate records and downloaded
  report marked restored_snapshot_unverified.
- No original source content or project snapshot committed. No changes to
  AH Corpus. No new production deployment. Independent review and visual
  acceptance are outstanding.

Run the project browser smoke from repository root with the preview running:

    CORPUS_DIR=/path/to/ah-corpus node ui/tests/project-browser-smoke.mjs

Run Node tests from ui:

    node --experimental-strip-types --test tests/corpus.test.mjs tests/library.test.mjs tests/project.test.mjs

AI-Model: GPT-6.2
AI-Provider: OpenAI
AI-Role: Drafted

- Final Python regression: 234 passed, one existing dependency warning.
- Both preceding browser smoke tests passed again.
