# NovaKnowledge

NovaKnowledge is a multi-tenant knowledge assistant in development. Phase 3 adds organization workspaces, invitations, role management and scoped evidence access. Document ingestion and live AI chat are planned for later phases.

The local planning folder `sources/` contains the v3 roadmap and the phase audit records. Git excludes these working documents.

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

Open [localhost:5173](http://localhost:5173). Create a test account with an email address and a password of 8–128 characters, then sign in. Refresh the personal page and sign out. To try a public sample without registering, select **Continue as guest**. Examples are prewritten and never call an AI provider. [Proxied health](http://localhost:5173/api/v1/health) should match the API. Use the default `/api/v1` client base or a same-site VITE_API_URL. VITE variables are public.

## Organization walkthrough

1. Sign in and choose **Create company**. Enter a name and unique slug such as `nova-tech`. You become the first admin. The UUID in the workspace URL selects the company.
2. Enter a teammate's email and role. Select **Create code** and share the code privately. It is visible once and valid for 48 hours. Revoke and reissue a lost code. There is no automated email delivery.
3. In a different browser profile, register or sign in with the invited address and select **Join with code**. The recipient needs both the matching account and code. Use synthetic accounts until mailbox verification is available.
4. Try switching between Personal, Public AI and the joined company. Create another organization to compare independent roles. Only admins manage invitations and members. Every company must keep an active admin.
5. Remove the teammate, then revisit the saved URL in their session. Access must fail while their personal workspace remains available. Server checks run on each request. Open tabs refresh on return and every 30 seconds while visible.

The optional browser smoke test at `frontend/tests/workspaces.cjs` uses Playwright with Chrome and creates synthetic rows in the local development database. Start Vite with `npm run dev -- --host 127.0.0.1 --strictPort` and run `node frontend/tests/workspaces.cjs` from the root with Playwright available to Node.

### Workspace API

All paths use `/api/v1`. Mutations require the same browser headers as authentication. The optional `X-Nova-Account` header rejects stale tabs if it differs from the current session user. It never grants access.

| Path | Method and behavior |
| --- | --- |
| `/organizations` | GET joined companies and roles. POST a name and slug to create a company and admin atomically. |
| `/invitations/accept` | POST a private code. The server supplies the company and role from the invitation. |
| `/org/{org_id}` | GET current membership and workspace details. |
| `/org/{org_id}/team` | GET members and pending invitations as an admin. |
| `/org/{org_id}/invitations` | POST email and role as an admin. POST to `/invitations/{invite_id}/revoke` under the same company to revoke. |
| `/org/{org_id}/members/{user_id}/role` | POST the new role. POST to the sibling `remove` action to remove the membership. |
| `/personal` or `/org/{org_id}` with `/citations/{chunk_id}` or `/history` | GET a visible indexed passage or the last 20 visible citation opens by this user in this workspace. |

Migration `0005_workspaces` adds invitations, audit events and a restricted document audience. Resolve restricted documents before rollback. Migration `0006_workspace_rls` enables row-level security on all workspace tables. It preserves protection on rollback. Review pre-existing grants and policies before any managed rollout. The FastAPI table owner still needs explicit authorization checks on every query.

## Identity and guest access

FastAPI owns credentials and sessions. Local Compose writes to PostgreSQL in the development volume. Supabase can host the same schema without a second identity in Supabase Auth. Use only synthetic accounts until deployment settings and email verification are reviewed.

| Method and route under /api/v1 | Behavior |
| --- | --- |
| POST /auth/register | Send email, password and optionally full_name. A new address and a duplicate both receive 202. Registration never overwrites a password. |
| POST /auth/login | Send email and password. Successful login sets two HttpOnly cookies and returns the profile. |
| GET /users/me | Return the current active user or 401. No company ID is needed. |
| POST /auth/refresh | Rotate both cookies, retaining the original absolute deadline. Reuse of a spent refresh token revokes that login. |
| POST /auth/logout | Revoke the browser session and expire its cookies. |
| POST /public/session | Initialize or restore a guest and report limit, remaining count and UTC reset time. |
| POST /public/preview | Send topic (workspaces, sources or privacy) and a UUID request_id. Reuse the same ID on retry to avoid double charging. |

All identity and public POST requests require the exact browser Origin in APP_CORS_ORIGINS and the header `X-Nova-Client: web`. The client uses credentialed fetch. The 16 KiB request limit also covers streamed bodies. Use HTTPS in staging and production. For local development keep the browser and Vite proxy on the same hostname.

Passwords use Argon2id. Only digests of random access, refresh and guest tokens are stored server-side. The existing JWT-prefixed settings configure the access lifetime (30 minutes), absolute refresh lifetime (7 days) and network identifier secret. The cookies are opaque, with no JWT payload. Keep the secret stable across workers. Replace development defaults with a unique random secret before deployment.

Authentication is limited to 20 requests per minute per action and network address. Public routes share 60 per minute. Guest samples consume a daily allowance of 10 per session and network and a shared budget of 1,000. Counts reset at midnight UTC. Visitors behind the same address share a limit. Configure trusted proxy addresses before deploying behind a reverse proxy. Do not trust arbitrary forwarded IP headers. See [environment settings](backend/.env.example).

Migration 0004_identity adds a case-insensitive unique email index. Resolve duplicate addresses before upgrading existing databases. It enables row-level security on users, usage and the new identity tables. The API expects a server-side table owner. Browser-facing database roles must have no direct access to credentials. Review existing policies before a managed rollout. Rolling back the migration drops sessions and leaves RLS enabled on existing tables.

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

- Users have distinct memberships per organization. A deferred database check prevents deleting or demoting the last admin. Promote a successor before changing the last admin. Each company is created with its first membership in one transaction.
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
