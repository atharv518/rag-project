# NovaKnowledge

NovaKnowledge is a multi-tenant knowledge assistant in development. Phase 1 provides a FastAPI service, a React scaffold, database migrations, provider policy checks and a repeatable local audit. Authentication, workspace authorization, document ingestion and chat are still planned.

- [Implementation and audit plan, revision 3](sources/NovaKnowledge_Implementation_Audit_Plan_v3.docx)
- [Phase 1 verification record](sources/Phase_1_Audit.md)

## Start from a clean checkout

Use Docker Desktop with Linux containers or Docker Engine with Compose v2 or newer. The development profile needs port 8000 on localhost. It has its own PostgreSQL volume and needs no cloud credentials. From the repository root run

```sh
docker compose --profile dev up --build -d --wait
```

Compose waits for PostgreSQL, runs Alembic to head, then starts FastAPI. It uses PostgreSQL 16 with pgvector 1.0.0 and a Python 3.12 image. The Compose credentials are exclusively for local containers. The database has no published host port. The backend build excludes local environment files.

- [Health](http://127.0.0.1:8000/api/v1/health) returns HTTP 200 when the database and expected vector column are ready. Network failures, missing tables or incompatible dimensions yield 503.
- [Swagger](http://127.0.0.1:8000/docs) and [OpenAPI](http://127.0.0.1:8000/openapi.json) are available with debug enabled. Each response carries an X-Request-ID.
- Check startup failures with `docker compose --profile dev logs backend db`.

For the UI install Node.js 22 or 24 with npm. From the project root in a second terminal run

```sh
cd frontend
npm ci
npm run typecheck
npm run build
npm run dev
```

Open [localhost:5173](http://localhost:5173). The screen displays NovaKnowledge and a workspace description. [Proxied health](http://localhost:5173/api/v1/health) should match the API. The default client base is `/api/v1`. Set VITE_API_URL only for a different backend. VITE variables are public.

Stop services from the root with `docker compose --profile dev down`. This retains development rows. Avoid volume removal unless you intend to discard them.

## Verify the backend

From the repository root in PowerShell, use Python 3.12 or newer. The tests ignore backend/.env. Run the full audit with the separate test profile.

```powershell
docker compose --profile test up -d --wait
Set-Location backend
python -m venv .venv
.venv/Scripts/python.exe -m pip install -r requirements.txt ruff
.venv/Scripts/ruff.exe check app alembic tests scripts
.venv/Scripts/python.exe -m compileall -q app alembic tests scripts
$env:NOVA_LIVE_TESTS = '1'
.venv/Scripts/python.exe -m pytest -v
Remove-Item Env:NOVA_LIVE_TESTS
Set-Location ..
docker compose --profile test stop test-db
```

On Linux or macOS use `.venv/bin/python` and `.venv/bin/ruff`. Run `NOVA_LIVE_TESTS=1 .venv/bin/python -m pytest -v` from backend. Omitting the flag skips the live round trip. GitHub Actions provisions its own pgvector service and enables the test.

The test service binds only to 127.0.0.1 on port 55432. It uses temporary memory-backed storage. The test never accepts an arbitrary TEST_DATABASE_URL. It verifies the dedicated nova_test account and database, creates a randomly named database from template0 and removes only that database after a successful create. Never point a port forward at this port. Migration rollbacks belong exclusively in a disposable database.

To check outage recovery, run the dev profile first. Stop only its database with `docker compose --profile dev stop db`. Request health and expect 503. Restore it with `docker compose --profile dev up -d --wait db` and expect 200.

## Data contract and migrations

FastAPI routes live under backend/app/api. Configuration, logging, error handling and provider decisions live under app/core. SQLAlchemy models and async sessions live under app/db. Typed responses live under app/schemas.

- Users have distinct memberships per organization. A deferred database check prevents deleting or demoting the last admin. Promote the successor in the same transaction. Creation of the first membership belongs to Phase 3.
- Public documents have no owner or tenant, personal documents have one user owner, and organization documents have one tenant. The uploader is separate. Derive every chunk’s visibility and owner by joining its parent. Never authorize through metadata. Row consistency alone does not authorize access.
- Deleting a user removes their personal document rows, associated chunks and usage rows. Deleting an organization removes its documents, chunks and usage. Before enabling real account deletion, define retention and object cleanup. Usage requires a user or a nonblank guest identifier. Only users can have organization usage.
- The initial migration fixes the embedding shape at 768. Revision 0002 rejects conflicting ownership and incompatible legacy vectors before dropping redundant chunk fields. Revision 0003 protects admin succession and usage identity. Review invalid legacy rows with their owner before rerunning a blocked migration.
- Deploy schema changes with a backup and a reviewed forward migration. Changing embedding spaces requires rebuilding embeddings and indexes. Recycle long-lived connections after replacing PostgreSQL types.

## Optional managed-service audit

Use a separate development project. Copy backend/.env.example to backend/.env only if no local file exists. Supply the matching Supabase URL and async PostgreSQL URL with a URL-encoded password, a Gemini API key and the private ragproject-documents bucket name. Set APP_ENV to development. Use the direct host or session pooler on port 5432. Supabase connections require SSL. Never commit .env or use backend secrets in the UI.

From backend run `.venv/Scripts/python.exe -m scripts.audit_services`. This opt-in check uses a read-only database transaction for pgvector and bucket metadata, probes storage without authorization and checks both Gemini model metadata endpoints. It does not run migrations, upload a file, or send a prompt. It does not require a service-role key. The app itself requires an applied schema before health will pass on any other database.

## Provider boundaries

Default models are `gemini-3.6-flash` for generation and `gemini-embedding-001` for embeddings. Select a 768-value output explicitly at ingestion. Keep EXTERNAL_AI_DATA_TIER=free and ALLOW_ORG_DATA_ON_FREE_TIER=false for normal development. A billing tier is never sensitive-data approval.

The privacy gate evaluates the model, purpose and all input classifications for each attempt. A free organization demo requires development or testing mode, explicit configuration and a test marker with only synthetic or non-confidential test inputs. Unknown inputs and unpaid fallback are denied. Sensitive data requires a paid policy, recorded approval and exact model, purpose and classification grants. No real-data grants are configured.

Future embedding and generation adapters must check every attempt before dispatch, including retries, retrieved context, history and structured results. Complete contract, retention and disclosure reviews before handling real private data. Use synthetic fixtures until then.
