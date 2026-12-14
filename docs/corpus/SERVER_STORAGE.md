# Server and storage foundation

## Preview environment

Owner requested a new one-time Vercel preview and server/storage progress on
2026-12-13. Frontend build from commit
5b69d1c26637cca8a1f3f488b32a7ddfff47bb48:
https://sematik-b408ol3e8-bagel-tech.vercel.app
Deployment dpl_7Vy6wEH16NBATrHZGG6VBb5KUaUq was Ready on inspection.
Static build only; existing production domains and Vercel Authentication remain
unchanged. No repository connection or source corpus uploaded.

A dedicated Neon Free resource, sematik-preview-db (store_8cWEshtG5qnQkzVd),
was provisioned under the existing BagelTech Neon integration in pdx1
(US West). Built-in Neon Auth and Realtime were disabled. Connected to Sematik
Preview only using the SEMATIK_PROJECT prefix. Production had no environment
variables at verification. No paid plan selected. No client records written.

## API contract

All endpoints require a verified principal with project:manage (project_owner).
No production identity provider is configured. Authentication must fail closed.

| Method | Path | Behavior |
| --- | --- | --- |
| GET | /api/v1/projects | Owner-only metadata, 100 rows per offset page |
| POST | /api/v1/projects | Create validated snapshot, revision 1 |
| GET | /api/v1/projects/{project_id} | Owner-only snapshot and verified digest |
| PUT | /api/v1/projects/{project_id}?revision=N | Atomic compare-and-replace |
| DELETE | /api/v1/projects/{project_id}?revision=N | Atomic compare-and-delete |

The API stores an untrusted project snapshot, not original PDFs or an
adjudicated evidence graph. HTTP upload cap 3 MiB; larger local project
files may need chunked/object storage later. No authorization fields accepted.

## Configuration and explicit migration

Install the postgres extra for hosted storage. Set exactly one of
SEMATIK_PROJECT_DATABASE_URL or SEMATIK_PROJECT_SQLITE_PATH in the authorized
runtime. Never copy connection strings into source, logs or browser code.
For local use, choose an authorized private directory for the SQLite path.
Run the following against the intended dedicated database:

    PYTHONPATH=src python scripts/init_project_store.py

The migration is idempotent and initializes the v1 table. Vercel must use
PostgreSQL, not SQLite. The opt-in live smoke is:

    PYTHONPATH=src python scripts/project_postgres_smoke.py

Use only an authorized test database. It creates and deletes one synthetic
project. Production deployments should use separately scoped application and
migration credentials rather than the provisioned owner credential.

## Verification and remaining gates

- Actual Neon connection: initial system CA lookup failed on the Mac;
  certifi CA bundle resolved it, retaining sslmode=verify-full.
- Explicit schema migration succeeded against the new preview database.
- Live PostgreSQL synthetic CRUD, digest, owner/tenant isolation, revision
  conflict and cleanup passed using separate connections.
- SQLite and HTTP tests exercise authentication, role denial, tenant/actor/
  issuer scope, validation, limits, revision conflict, missing configuration,
  corruption and restart/reopen persistence.
- Runtime dependency and Docker build configuration updated; Docker/Vercel
  backend deployment not exercised in this increment.
- No real source documents or project contents uploaded. No authentication
  bypass or production data changes. Existing frontend still has no hosted
  project save/load integration.
- Next gates: production-grade verified identity and server-owned tenant
  membership, narrow DB roles, independent security/architecture review,
  cloud UI wiring, backend preview build and authenticated end-to-end smoke
  with synthetic data; only then consider production promotion.

AI-Model: GPT-6.2
AI-Provider: OpenAI
AI-Role: Drafted
