# RAG Project

A scalable multi-tenant AI/RAG knowledge platform supporting **public/guest**, **authenticated personal**, and **organization** workspaces with isolated private knowledge.

> **Current Milestone:** Phase 1 — Project Scaffold & Database Foundation

---

## Architecture Overview

```text
User
 ├── Public AI / Guest       (no login, limited quota, public/non-confidential knowledge)
 ├── Personal AI             (authenticated, personal workspace, no organization required)
 └── Organization AI         (tenant-scoped, RBAC-aware, enterprise data governance)
```

### Stack & Separation of Responsibilities
- **Backend (`backend/`):** FastAPI (Python 3.11+), SQLAlchemy 2.0 (async), Alembic, Pydantic v2, `structlog`
  - `app/api/` — HTTP routes and FastAPI dependency injection (no business logic)
  - `app/core/` — Pydantic settings, structured logging with secret redaction, centralized error handlers, Critical Privacy Gate
  - `app/db/` — Async engine/session management, `Base`, and ORM models (`users`, `organizations`, `memberships`, `documents`, `document_chunks`, `usage_records`)
  - `app/schemas/` — Request/response Pydantic schemas separated from ORM models
  - `alembic/` — Version-controlled database migrations
  - `tests/` — Isolated pytest suite (`APP_ENV=testing`, `RAG_IGNORE_DOTENV=1`)
- **Frontend (`frontend/`):** Vite + React 18 + TypeScript + Tailwind CSS
  - `src/services/api.ts` — Environment-driven API client (`VITE_API_URL`, defaults to `/api/v1`)
  - `src/types/` — Shared TypeScript interfaces
- **Database & Vector Store:** Supabase managed PostgreSQL + `pgvector` (`768`-dimension embeddings via `gemini-embedding-001` MRL, HNSW cosine index)
- **Initial AI & Storage Choices:** Google Gemini (`gemini-2.0-flash`, `gemini-embedding-001`), Supabase Storage (private buckets), FastAPI `BackgroundTasks` for MVP ingestion (with durable queue migration path)

---

## Privacy & Data-Handling Restrictions

> [!CAUTION]
> **Critical Privacy Gate (Mandatory Policy):**
> - **Gemini API Free Tier:** Permitted **only** with synthetic, public, or explicitly approved non-confidential test data.
> - **Confidential / Sensitive Data:** Real confidential organizational documents, personal sensitive data, PII, employee records, customer data, and financial records are **strictly blocked** from unpaid/free external AI providers.
> - **No Override / No Silent Fallback:** `is_test_data=True` and `ALLOW_ORG_DATA_ON_FREE_TIER=true` never override sensitive/confidential data classifications, and silent fallback from a paid tier to an unpaid tier is blocked (`app/core/privacy_gate.py`).
> - **Mandatory Release Gate:** Before enabling real organization uploads/queries, you must complete: (1) provider & data-use review, (2) approved data classification policy, (3) verified backend enforcement, (4) user-facing disclosures and contracts, and (5) explicit release sign-off.

---

## Prerequisites

- **Python:** 3.11+
- **Node.js:** 20+ (and `npm`)
- **Supabase Project:** PostgreSQL with `pgvector` enabled and a private storage bucket (`ragproject-documents`)
- **Google AI Studio API Key:** Free-tier key for development/synthetic testing only
- *(Optional for local disposable DB testing)* Docker or local PostgreSQL 15+ with `pgvector`

---

## Environment Variable Setup

### Backend (`backend/.env`)
Copy `backend/.env.example` to `backend/.env` (never commit `.env`):

```bash
cp backend/.env.example backend/.env
```

Key variables to configure manually:
- `DATABASE_URL` — Supabase PostgreSQL connection string (`postgresql+asyncpg://...`, URL-encode special password characters)
- `SUPABASE_URL`, `SUPABASE_SERVICE_ROLE_KEY`, `SUPABASE_ANON_KEY`
- `GEMINI_API_KEY` — Kept strictly backend-only
- `JWT_SECRET_KEY` — Strong random secret (>= 32 chars; e.g., `openssl rand -hex 32`)
- `EXTERNAL_AI_DATA_TIER` — `free` (dev/synthetic only) or `paid` (contractual non-training SLA)
- `ALLOW_ORG_DATA_ON_FREE_TIER` — Keep `false` (must be `false` in production)
- `APP_ENV` — `development`, `testing`, `staging`, or `production` (staging/production reject debug mode, default JWT secrets, localhost DB URLs, and wildcard CORS)

### Frontend (`frontend/.env.local`)
Copy `frontend/.env.example` to `frontend/.env.local` if overriding the API base URL:

```bash
cp frontend/.env.example frontend/.env.local
```

Never place backend keys, service-role keys, or AI provider API keys in `VITE_*` variables.

---

## Database & Alembic Migration Setup

### 1. Enable `pgvector` (One-Time Dashboard Step)
In the Supabase SQL Editor, run:
```sql
CREATE EXTENSION IF NOT EXISTS vector;
```

### 2. Connection Types
- **Local Dev (IPv4 networks) — Session Pooler (port `5432`):** Use `aws-*-<region>.pooler.supabase.com:5432`.
- **Serverless / Production — Transaction Pooler (port `6543`):** Uses `NullPool` and automatically disables asyncpg prepared statement caching (`statement_cache_size=0`) with `ssl=require`.

### 3. Safe Alembic Migration Procedure
> [!WARNING]
> Never run destructive downgrades or untested migrations directly against a production database. Always verify `upgrade` and `downgrade` against a **disposable test database** first.

```bash
cd backend

# Check current applied revision
alembic current

# Preview SQL without executing against the database
alembic upgrade head --sql
alembic downgrade 0001_initial_schema:base --sql

# Apply migrations to target database
alembic upgrade head

# Roll back one revision (disposable/dev DB only)
alembic downgrade -1
```

---

## Backend Setup & Local Development

```bash
cd backend
python -m venv .venv

# Windows PowerShell:
.venv\Scripts\Activate.ps1
# Linux/macOS:
# source .venv/bin/activate

pip install -r requirements.txt
uvicorn app.main:app --reload --port 8000
```

Verify health endpoint:
```bash
curl http://localhost:8000/api/v1/health
```

Run backend automated tests:
```bash
cd backend
pytest -v
```

*(Optional)* Run static checks if `ruff` is installed:
```bash
ruff check app alembic tests
python -m compileall -q app alembic tests
```

---

## Frontend Setup & Production Build

```bash
cd frontend
npm install

# Start local dev server (http://localhost:5173, proxies /api -> http://localhost:8000)
npm run dev

# Run TypeScript check
npm run typecheck

# Run production build
npm run build
```

---

## Known Limitations & Outstanding Manual Tasks

1. **No Local Disposable PostgreSQL / Docker in Current Environment:** Live Alembic `upgrade` → `downgrade` → `re-upgrade` execution against a disposable local `pgvector` container requires Docker or a dedicated disposable test database URL (`TEST_DATABASE_URL`). Offline DDL generation (`--sql`) is verified in `tests/test_models.py`.
2. **Free-Tier Data Privacy:** Real organization confidential data is blocked by `PrivacyGateEnforcer` while `EXTERNAL_AI_DATA_TIER=free`.
3. **Manual External Steps:** Creating the private `ragproject-documents` bucket in Supabase Storage, enabling `pgvector`, and reviewing Gemini API Terms of Service remain manual dashboard/account responsibilities.
4. **MVP Background Execution:** Phase 4 will initially use FastAPI `BackgroundTasks` (in-process, non-durable on restarts) before migrating to a durable queue (Celery + Redis) when production load requires it.
