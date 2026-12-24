# Backup and recovery runbook

Status: DRAFT — production backup/restore gate blocked on production database provisioning.

AI-Model: Big Pickle (big-pickle) | AI-Provider: opencode | AI-Tool: OpenCode | AI-Role: Author

## Actual behavior

- The existing Neon `sematik-preview-db` is a dedicated preview resource used only with synthetic data. It is not a production database and must never be promoted without explicit migration and owner approval.
- Neon provides point-in-time recovery according to the plan in effect for each project. No other backup system is enabled by this repository.
- Deleting a database row, document object or project removes live application data only. It does not immediately erase provider backups, snapshots, historical copies or audit records held elsewhere. Do not claim immediate erasure.

## Planned production procedure (unverified)

1. Record the production project ID, database ID, retention period and PITR window in the infrastructure inventory before release.
2. Before a migration, capture a restore point and record its timestamp and operator.
3. After a migration, verify row counts, schema migration ledger, and a synthetic write/read round trip.
4. Restore test: create a separate temporary Neon branch/database from the recorded point, run read-only integrity queries against it, and destroy the temporary resource. Never restore over production without owner authorization.
5. Document observed restore time and any data loss window; do not claim zero-loss recovery without evidence.

## Current evidence

No production restore has been performed. Preview restore exercise remains outstanding. This gate is reported as BLOCKED in `docs/production/ACCEPTANCE_MATRIX.md`.
