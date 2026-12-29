# NovaKnowledge

NovaKnowledge is a multi-tenant knowledge assistant in development. Phase 7 adds version history, approved source connectors and measured hybrid search. The demo uses local embeddings and returns a passage from an authorized document or asks for more detail.

The local planning folder `sources/` contains the v3 roadmap and the phase audit records. Git excludes these working documents.

## Start from a clean checkout

Use Docker Desktop with Linux containers or Docker Engine with Compose v2 or newer. The development profile needs port 8000 on localhost. It has its own PostgreSQL volume and needs no cloud credentials. From the repository root run

```sh
docker compose --profile dev up --build -d --wait
```

The first image build downloads about 31 MB of pinned model files and verifies their SHA-256 values. Compose waits for PostgreSQL, runs Alembic to head, seeds the public guide once, starts FastAPI on port `8000`, and starts the Vite frontend on port `5173`. It uses PostgreSQL 16 with pgvector 1.0.0 and a Python 3.12 image. The Compose credentials are exclusively for local containers. The database has no published host port. The backend build excludes local environment files.

- [Health](http://127.0.0.1:8000/api/v1/health) returns HTTP 200 when the database and expected vector column are ready. Network failures, missing tables or incompatible dimensions yield 503.
- [Swagger](http://127.0.0.1:8000/docs) and [OpenAPI](http://127.0.0.1:8000/openapi.json) are available with debug enabled. Each response carries an X-Request-ID.
- Check startup failures with `docker compose --profile dev logs backend db`.

For the UI install Node.js 22 or 24 with npm. From the project root in a second terminal run

```sh
cd frontend
npm ci
npm run lint
npm run typecheck
npm run build
npm run dev
```

Open [localhost:5173](http://localhost:5173). Create a test account with an email address and a password of 8–128 characters, then sign in. To try public chat without registering, select **Continue as guest**. [Proxied health](http://localhost:5173/api/v1/health) should match the API. Use the default `/api/v1` client base or a same-site VITE_API_URL. VITE variables are public.

### Start without Docker (local Python)

If you are running against a configured `backend/.env` (for example, your development Supabase database) instead of Docker Compose, use Python 3.12 or newer.

One-command startup from the repository root (PowerShell):

```powershell
.\start.ps1
```

Or run the backend and frontend manually in two terminals from `backend`:

```powershell
Set-Location backend
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\alembic.exe upgrade head
.\.venv\Scripts\python.exe -m app.services.public_guide
.\.venv\Scripts\uvicorn.exe app.main:app --reload --host 127.0.0.1 --port 8000
```

Then start the frontend in a second terminal with `npm run dev` from `frontend`.

## Cited chat

1. Ask “What is a citation?” in Public AI. Open the guide link to see the highlighted sentence. Public chat and the original preview endpoint share the guest session and quota.
2. In Personal, upload a Markdown file containing a heading and the sentence “The planning workshop starts at noon.” Once indexed, ask “When does the planning workshop start?” Open the source to check the section and version.
3. In two different companies upload different leave policies with the same filename. Ask “How many days of annual leave do I get?” in each. Use **History** to open a prior conversation. Each question should stand alone. History groups messages for reading and stays out of model prompts.
4. Replace or delete the source and reopen history. An unavailable exchange hides both messages and all links. Removed memberships lose company history. Switching workspaces aborts the current browser stream. History refreshes on return and every 15 seconds while visible.

The workspace prefixes under `/api/v1` are `/public`, `/personal` and `/org/{org_id}`. Initialize public access with POST `/public/session`. POST `/chat` under a prefix with a `question` of 1–1,500 characters, a UUID `request_id` and optionally a previous `conversation_id` from that workspace. Reuse the same request ID and body after interruption. Authenticated and guest POSTs use the browser headers below. Guest quota is reserved before retrieval.

The response uses server-sent events with JSON payloads. `start` includes any guest quota, `delta` carries verified answer text and `done` carries the saved turn and references. A terminal `error` distinguishes indexing, access and provider failures. GET `/conversations` returns the latest 100 turns. GET `/citations/{chunk_id}` rechecks current source access. The earlier `/history` endpoint lists citation opens. Migration `0008_chat` enables row-level security on chat turns. Downgrading it discards conversations.

## Phase 7 · Current sources and search quality

Open the [evaluation dashboard](http://127.0.0.1:5173/evaluation.html) in Vite or open [the offline copy](frontend/public/evaluation.html) beside its data file. The dashboard includes only synthetic case labels and measurements. Filter by identity, question type or held-out status.

### Versions

The upload form accepts an optional effective date (`X-Effective-Date`, YYYY-MM-DD, today or earlier in UTC). Blank dates default to publication day. This is descriptive metadata. An upload becomes active after validation. A pending or failed replacement leaves the previous version searchable. Retry a failed upload or supply another file. Re-indexing an uploaded document preserves its effective date.

GET `/documents/{doc_id}/versions` under the personal or company prefix returns publication times, effective dates and active status for authorized readers. The active version is derived from the parent document. Switching versions retires old passages, including citation targets, in the same transaction. Old content is not available for rollback. Historical metadata is removed on document deletion. Migration `0010_publications` records the current version of earlier documents with unknown dates. Downgrading discards the ledger and connector associations and leaves connected files as ordinary snapshots. Back up before downgrading.

### Approved public sources

The operator sets `CONNECTORS` as JSON in the backend environment or Compose shell and restarts the backend. Replace the sample key with the company UUID from its workspace URL. Use public content approved for the intended audience. No credentials or arbitrary browser-supplied destinations are accepted.

```json
{
  "00000000-0000-0000-0000-000000000001": {
    "example": {"kind":"website","url":"https://example.org/"},
    "guide": {"kind":"github","url":"https://github.com/github/gitignore/blob/main/README.md"}
  }
}
```

An admin selects **Connect**, waits for indexing and sets the audience. New connections default to admins only. **Sync source** refreshes one URL, preserving access. The equivalent routes under the company prefix are GET `/connectors` and POST `/connectors/{key}/sync`. A new adapter registers in `app/services/connectors.py` and supplies plain text or Markdown to the common ingestion path.

Sync is manual. Each entry imports one UTF-8 HTML page or one public GitHub Markdown or text file via the Contents API. Use a simple branch, tag or commit without slashes. No crawling, scripts, private repositories or redirects. Responses are capped at 2 MiB or the upload limit, whichever is smaller. Only public HTTPS addresses are accepted. URLs are visible to document readers. Avoid private information in paths.

At sync, an unavailable or forbidden source (401, 403, 404, 410 or 451) removes the snapshot and queues object cleanup. Recognized rate limits, transport failures and failed indexing preserve the last valid version. Upstream changes are invisible until sync. To revoke immediately, delete the connected document in the workspace. When retiring an approval, delete the snapshot too or use **Remove unapproved source** after restarting. Changing a URL requires removing its old snapshot first.

### Reproduce the comparison

With the separate test database running and the pinned model prepared, run from `backend` in PowerShell.

```powershell
$env:NOVA_LIVE_TESTS = '1'
$env:NOVA_COMPARE = '1'
.venv/Scripts/python.exe -m pytest -q tests/test_comparison.py
if ($LASTEXITCODE -eq 0) { .venv/Scripts/python.exe scripts/publish_evaluation.py }
Remove-Item Env:NOVA_COMPARE, Env:NOVA_LIVE_TESTS
```

The publisher reads local reports in `sources/phase7-results`. For a fresh directory, set `NOVA_RESULTS` and pass that same path to the publisher. Run `npm run test:e2e:evaluation` from frontend. Use `NOVA_CONNECTOR_SMOKE=1` with live tests for optional anonymous imports of the two public examples. The ordinary connector tests use deterministic upstream responses.

The 64-case comparison adds a long manual and 12 cases to the Phase 5 set. All variants use the same roles and evidence labels. The local Potion and extractive path combines a scoped cosine shortlist and PostgreSQL English full-text matches by weighted reciprocal rank (75% vector, 25% keyword, constant 60). Both lists come from the same materialized authorized passages. The vector threshold only applies to the vector branch. This recovered three answers, with a larger context budget. Alternative providers and mixed-model indexes retain vector search. Set `HYBRID_SEARCH=false` to restore the semantic baseline.

### Reproduce the Phase 5 evaluation

With the test database and Python environment below, run these commands from `backend`. The model preparation step needs network access once. The benchmark runs locally.

```powershell
.venv/Scripts/python.exe scripts/prepare_embeddings.py
$env:NOVA_LIVE_TESTS = '1'
$env:NOVA_BENCHMARK = '1'
.venv/Scripts/python.exe -m pytest -q -s tests/test_benchmark.py
Remove-Item Env:NOVA_BENCHMARK, Env:NOVA_LIVE_TESTS
```

The versioned fixtures define 52 questions and resolve expected chunks by workspace and section. Use NOVA_CALIBRATE=1 to exclude every fifth case during calibration. Latency measures the in-process HTTP path through retrieval, first answer event and completion. The target is at least 90% recall@5, zero forbidden results, and p95 under two seconds for first text and five seconds for completion.

The Playwright walkthrough uses the same local development setup as `frontend/tests/workspaces.cjs`. Run `node frontend/tests/chat.cjs` from the root. To save the switching demo, install the Playwright FFmpeg helper and set NOVA_RECORD=1. The recording goes to `sources/Phase_5_Demo.webm`. The walkthrough creates synthetic accounts, files and companies in the development volume.

## Document walkthrough

Sign in and upload a synthetic PDF with selectable text, DOCX, UTF-8 TXT or Markdown file in Personal. Watch the status change to indexed and check the passage count. Replace the file, check the version and delete it. Company admins can select or change the audience. Managers can upload according to their department and grants. Admins manage existing company files. Personal files belong to the signed-in user.

The API uses either `/api/v1/personal/documents` or `/api/v1/org/{org_id}/documents`. All POSTs require the browser headers described below. File requests use a raw body, matching Content-Type and percent-encoded UTF-8 `X-File-Name`. The default upload cap is 20 MiB. Other browser mutations retain their 16 KiB limit.

| Method and suffix | Result |
| --- | --- |
| GET collection | Lists authorized files, active versions, audiences, processing state, passage counts and any replacement state. |
| POST collection | Returns 202 with a document ID. Company uploads accept `X-Audience` values `admins` (default), `members`, `department:<slug>`, `role:manager`, `role:employee` or `grant:<user UUID>`. |
| POST `/{id}/audience` | Company admins can change the file audience with an `audience` string. The same restrictions apply to all chunks, history and citations immediately. |
| POST `/{id}/reindex` | Verifies the stored bytes and queues a fresh index through the replacement workflow. The version changes on publication. |
| POST `/{id}/replace` | Queues a new source with the same audience. A successful transaction replaces all passages, increments the version and retires old citation IDs. |
| POST `/{id}/retry` | Retries a failed source. Concurrent attempts return 409 while a job is active. A scan with no text needs a replacement with selectable text. |
| POST `/{id}/delete` | Removes the document and its vectors atomically. Private object cleanup runs in the background. |

Migration `0007_ingestion` adds a protected source table. Run Alembic to head before starting the API. Keep the database and private storage together when moving or backing up development data. The dev profile stores opaque objects in the `documents` volume. Standalone local storage defaults to `backend/.documents`. Legacy rows with unmanaged object keys require a verified storage mapping before replacement or deletion. Rollback requires an empty source table.

Validation quarantines each bounded upload in memory while a separate parser process checks it. Rejected inputs are discarded. The checks cover signatures, active content and archive limits. Use synthetic files only. PDF pages retain their numbers. DOCX, TXT and Markdown have no fixed pagination. Offsets count characters within normalized page text or the whole unpaginated text. Headings and page boundaries split passages before the approximate 512-token windows with 100-token overlap. Limits include 500 PDF pages, 8 million extracted characters and 2,048 passages per file.

Each API process runs up to MAX_INGESTION_CONCURRENCY workers (default 3) and accepts the same number of simultaneous uploads. Jobs are recorded in PostgreSQL. On restart, workers claim pending jobs and reclaim expired processing leases after INGESTION_TIMEOUT_SECONDS plus 10 seconds. The previous index stays available through failed replacements. Detached sources are removed asynchronously. Interrupted upload reservations expire after five minutes. Check detached `document_sources` rows for `CLEANUP_FAILED` if deletion is delayed. Restore access to the original bucket or volume and the worker retries every minute.

## Organization walkthrough

1. Sign in and choose **Create company**. Enter a name and unique slug such as `nova-tech`. You become the first admin. The UUID in the workspace URL selects the company.
2. Enter a teammate's email and role. Select **Create code** and share the code privately. It is visible once and valid for 48 hours. Revoke and reissue a lost code. Select **Also send by email** to request SMTP delivery.
3. In a different browser profile, register or sign in with the invited address and select **Join with code**. The recipient needs both the matching account and code. Use synthetic accounts until mailbox verification is available.
4. Try switching between Personal, Public AI and the joined company. Create another organization to compare independent roles. Admins manage members and may delegate employee invitations to managers. Every company must keep an active admin.
5. Remove the teammate, then revisit the saved URL in their session. Access must fail while their personal workspace remains available. Server checks run on each request. Open tabs refresh on return and every 30 seconds while visible.

The optional browser smoke test at `frontend/tests/workspaces.cjs` uses Playwright with Chrome and creates synthetic rows in the local development database. Start Vite with `npm run dev -- --host 127.0.0.1 --strictPort` and run `node frontend/tests/workspaces.cjs` from the root with Playwright available to Node.

## Phase 6 administration

In **Members**, expand **Access** to set one department per membership. Use a lowercase slug up to 48 characters. Reusing that slug within the company restores access to its department files. Clear the field to remove department access. These controls never apply to personal files.

| Capability | Admin | Manager | Employee |
| --- | --- | --- | --- |
| Ask questions | Permitted sources | Permitted sources | Permitted sources |
| Company files | Manage all | Upload to own department, company-wide by grant | Read permitted files |
| Invitations | All roles and revocation | Employees by grant | None |
| Membership, grants and company name | Manage | None | None |
| Report | Company and admin activity | Own department only | None |

Both manager grants default off and reset on role change. Revoking invite rights cancels pending invitations from that issuer. Individual file grants bind to the current membership. Rejoining does not restore them. Admins retain oversight of company files. Keep private employee records out of the shared library.

Under `/org/{org_id}`, GET `/access` for your permissions and tasks, POST `/members/{user_id}/access` to replace department and both flags (`can_invite`, `can_publish`), POST `/settings` with a name, and GET `/report` without filters. The server derives report scope. The dashboard refreshes every 30 seconds while visible and on demand.

Each chat workspace accepts POST `/feedback/{key}` with one rating on your own visible exchange. Ratings replace earlier selections. Reports exclude personal and public activity. They count company chat usage from the last 14 days, including a comparison of the last seven days with the preceding seven. The department is captured at question time. Earlier usage lacks department and refusal labels. Company totals may include those earlier questions. Feedback reflects the latest rating on retained turns.

Unanswered questions map to a fixed topic vocabulary. Only groups with three or more distinct askers appear. Small weekly splits stay hidden. No chat text is exposed. Review recurring feedback categories using invented examples for evaluation. Admins assign a topic to a member in **Knowledge gaps and feedback** via POST `/assignments` with `topic` and `user_id`. After indexing, the original asker can use **Recheck question** on the unanswered turn. Close the task with a null assignee. Rechecks are new queries and consume normal quota.

Email is opt-in. Configure `SMTP_HOST`, `SMTP_FROM`, `SMTP_PORT` (implicit TLS, default 465) and optional `SMTP_USER` and `SMTP_PASSWORD` in the backend environment or Compose shell. A delivery failure leaves the one-time code available for manual sharing. The local test mocks SMTP. Mailbox ownership verification remains a prerequisite for real company use.

Migration `0009_administration` adds scoped access fields, event outcomes, feedback and a protected assignment table. Downgrade loses these fields and leaves restricted files admin-only. Back up before rolling back. For a full local run enable both NOVA_LIVE_TESTS and NOVA_BENCHMARK after preparing the model. From frontend, run `npm run test:e2e:workspaces`, `npm run test:e2e:chat` and `npm run test:e2e:admin` against the development stack with Chrome installed.

### Workspace API

All paths use `/api/v1`. Mutations require the same browser headers as authentication. The optional `X-Nova-Account` header rejects stale tabs if it differs from the current session user. It never grants access.

| Path | Method and behavior |
| --- | --- |
| `/organizations` | GET joined companies and roles. POST a name and slug to create a company and admin atomically. |
| `/invitations/accept` | POST a private code. The server supplies the company and role from the invitation. |
| `/org/{org_id}` | GET current membership and workspace details. |
| `/org/{org_id}/team` | GET members and pending invitations as an admin. |
| `/org/{org_id}/invitations` | POST email and role, optionally with `deliver: true`. Granted managers may invite employees. POST to `/invitations/{invite_id}/revoke` under the same company to revoke. |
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
.venv/Scripts/python.exe -m pip install -r requirements-dev.txt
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

Compose uses EMBEDDING_PROVIDER=potion and CHAT_PROVIDER=extractive. Model2Vec encodes text with [Potion Base 8M](https://huggingface.co/minishlab/potion-base-8M/tree/bf8b056651a2c21b8d2565580b8569da283cab23). Zero padding preserves cosine distance in the 768-dimensional column. Exact search materializes authorized current rows first and retains up to five matches above CHAT_MIN_SIMILARITY (default 0.44). Existing Phase 4 token-hash rows use their own query vector and cutoff of 0.20. Replace older files to move them to the new model. The local answer selector quotes one matching sentence. Weak or ambiguous evidence can yield a refusal.

The Gemini adapter requests 768 values from `gemini-embedding-001`. Private uploads default to sensitive classifications. In development and testing only, the server can recognize approved synthetic fixtures by an exact file SHA-256 in SYNTHETIC_FILE_DIGESTS (a JSON array). Free organization tests also require ALLOW_ORG_DATA_ON_FREE_TIER=true. Keep that setting false for normal development. Supabase storage requires a private bucket, an HTTPS project URL and a server-only service role key. Storage and embedding settings are independent.

The privacy gate evaluates the model, purpose and all input classifications for each attempt. A free organization demo requires development or testing mode, explicit configuration and a test marker with only synthetic or non-confidential test inputs. Unknown inputs and unpaid fallback are denied. Sensitive data requires a paid policy, recorded approval and exact model, purpose and classification grants. No real-data grants are configured.

Optional CHAT_PROVIDER=gemini selects a source sentence with the approved generation model. Only keys from the supplied evidence are accepted. Both Gemini adapters require explicit synthetic question approval in SYNTHETIC_QUESTION_DIGESTS, a JSON array of SHA-256 hashes of trimmed UTF-8 questions. Private context requires separate file approval. Each external attempt checks the privacy gate. Complete contract, retention and disclosure reviews before handling real private data. Use synthetic fixtures until then.
