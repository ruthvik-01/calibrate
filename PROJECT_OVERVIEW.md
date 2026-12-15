# Calibrate — Project Overview

> **AI Agent for Resume-Based Job Matching and Intelligent Job Application**
> A 4-2 final-year project. Upload a PDF resume once, review the extracted profile, discover jobs, and compare explainable keyword / TF-IDF / SBERT recommendations. Prepare and track applications using saved profile information.

---

## 1. What It Does

Calibrate is a full-stack job-hunting assistant built around one flow:

1. **Resume ingestion** — upload a PDF; text is extracted locally, parsed, and used to seed a structured profile (skills, experience, education, projects). The user can review and edit everything via the profile editor.
2. **Job discovery** — a job inventory is built from the **Stapply dataset** (CSV), streamed and ingested idempotently into PostgreSQL with deduplication by `(source, external_id)` and content-hash change detection.
3. **Matching** — the profile is compared against the inventory using three explainable methods: **keyword**, **TF-IDF**, and **SBERT** (semantic embeddings, optional local model). Results are labeled, reproducible recommendations with invalidation evidence.
4. **Application tracking** — applications are prepared from saved profile answers, with per-job field review, events, and status tracking.
5. **AI assistance (experimental)** — a pluggable provider slot (`backend/app/adapters/assistance.py`) for resume interpretation and form-filling help. **Currently no provider is configured** — the River integration was removed, so requests resolve to a local fallback and the UI reports `unavailable`. The consent model (`ASSISTANCE_ENABLED`) and bounded-text contract are kept for a future provider.

**Explicit guardrails:** browser automation is experimental and disabled by default; final submission always requires explicit approval; automatic-mode approvals expire after 15 minutes; uncertain submissions never retry.

---

## 2. Tech Stack

| Layer | Technology |
|---|---|
| Backend | Python + **FastAPI** (async), SQLAlchemy 2.x, Alembic migrations |
| Database | **PostgreSQL** (Supabase in production; portable local Postgres for native dev) |
| Object storage | S3-compatible (Supabase Storage in prod; disk-backed **S3rver** locally) for resume PDFs |
| ML | Optional **SBERT** checkpoint (pinned in `backend/app/ml/ranking.json`), NumPy scoring; keyword/TF-IDF baselines work without it |
| Frontend | **Next.js 16** (App Router) + **React 19** + **Tailwind CSS 4** + TypeScript; custom "liquid glass" UI components |
| Deployment | Docker Compose (API + worker + frontend containers; DB and storage are managed Supabase) or native Windows launcher scripts |
| Testing | pytest (48 test files, SQLite fixtures by default), separate PostgreSQL integration suite, frontend typecheck |

---

## 3. Architecture

```
┌─────────────┐     ┌──────────────────────────────────────────┐
│  Next.js    │────▶│  FastAPI  /api/v1                        │
│  frontend   │proxy│  ├─ auth (JWT access/refresh, httpOnly)  │
└─────────────┘     │  ├─ resumes (PDF upload → storage)       │
                    │  ├─ profiles (CRUD, AI interpretation)   │
                    │  ├─ jobs (inventory, refresh, filters)   │
                    │  ├─ matches (keyword/TF-IDF/SBERT)       │
                    │  ├─ applications (prepare, track)        │
                    │  ├─ runs (durable background work)       │
                    │  └─ health                               │
                    └───────┬──────────────────┬───────────────┘
                            │                  │
                     ┌──────▼──────┐   ┌───────▼────────┐
                     │ PostgreSQL  │   │ S3 storage     │
                     │ (Alembic   │   │ (resume PDFs)  │
                     │  migrations)│   └────────────────┘
                     └──────▲──────┘
                            │ lease-based claims
                     ┌──────┴──────┐
                     │ DB worker   │  jobs_refresh, matches_refresh
                     │ (app.workers)│  interrupted work is NEVER auto-replayed
                     └─────────────┘
```

### Backend layering (`backend/app/`)

- **`api/v1/`** — route modules; everything except health + public auth is behind a `require_user` dependency by default.
- **`services/`** — business logic: resume pipeline, job ingestion/normalization, matching, applications, form mapping, rate limits, skills.
- **`repositories/`** — data access per aggregate (jobs, profiles, resumes, matching, runs, users, …).
- **`models/`** — SQLAlchemy models (see §4).
- **`adapters/`** — external integrations: Ashby job source (public/hosted/handoff variants), submission transports (native/hosted), and the assistance provider slot.
- **`ml/`** — encoder, scoring, benchmark/evaluation tooling.
- **`core/`** — config, DB engine, security (JWT), storage client, middleware (request IDs, body limits, CORS), error handlers.
- **`workers/main.py`** — claims durable runs from the DB with leases; supports only `jobs_refresh` and `matches_refresh`. No dynamic dispatch, no browser/submission execution in the worker.

### Frontend (`frontend/`)

- App Router pages: `home`, `jobs` (+ detail), `applications` (+ per-application review), `profile`, `interviews`, `onboarding`, `login`, `signup`, `resources`.
- `app/api/[...path]` proxies to the backend via `INTERNAL_API_BASE_URL`; access/refresh tokens stay in HTTP-only cookies.
- Components: dashboard, jobs list, bulk-applications flow, profile editor, filters, workflow guide, and a `liquid-glass` component library.
- Design: approved cream/green palette, top navigation (per README; `MATTER.MD` contains a minimalist-design guide proposing refinements, not yet applied).

---

## 4. Data Model (key tables)

- **Auth/users:** `users`, `refresh_tokens`, `rate_limit_buckets`
- **Resume/profile:** `resumes`, `profiles`, `skills`, `experiences`, `educations`, `projects`
- **Jobs:** `jobs`, `job_sources`, `embeddings` (cached SBERT vectors), `job_matches`
- **Applications:** `applications`, `application_fields`, `application_answers`, `saved_answers` (answer reuse), `application_events`, `idempotency_records`
- **Ops:** `agent_runs` (durable background runs), `evaluation_annotations` (benchmarking)

Schema evolves through ~10 Alembic migrations (`alembic/versions/`), including Supabase-specific hardening (FK lockdown).

---

## 5. Key Pipelines

### Resume pipeline (`services/resume_pipeline.py`)
`validate → checksum → store → extract text → parse → persist`. PDF reading is **local only** — bytes never leave the server. Extraction *seeds* the profile; `PATCH /profiles/me` is the only way user values can differ from parsed ones, and those edited values are what later phases read.

### Job ingestion (`services/job_ingestion.py`)
Streams the Stapply CSV row by row (memory-safe for large slices), batches writes, and is **idempotent**: identity is `(source, external_id)`; rows whose `content_hash` is unchanged are skipped without an UPDATE. `fetched_at` records when content was last *observed to change*.

### Matching (`services/matching.py`)
- Builds candidate/job text, computes scores per method, stores results as `job_matches` with reproducibility evidence.
- SBERT vectors are **cached in the DB** by content-hash keys; only missing vectors are encoded (batched, threaded).
- Config identity includes the current month (because "Present" experience intervals are month-dependent), so results invalidate predictably.

### Application flow
Jobs expose eligibility checks; applications are prepared with filled fields from saved answers, each with an individual review link. Automatic mode requires separate approval of the displayed eligible set; review holds, missing/unconfirmed facts, changed/expired snapshots, and hosted/manual forms are skipped. Hosted Ashby final submission/CAPTCHA remain manual.

---

## 6. Security & Privacy Boundaries

- JWT auth with refresh tokens in HTTP-only cookies; HTTPS required outside localhost.
- Request-ID middleware, request body size limits, CORS allow-list, rate-limit buckets.
- Resume PDFs and raw payloads stay server-side; env files, runtime data, credentials, and datasets are git-ignored and never committed.
- Assistance contract (when a provider is eventually added): only **bounded resume excerpts and employer field labels** may leave the server — never PDF bytes, never stored profile values.
- Telemetry is anonymized and off by default (`ANONYMIZED_TELEMETRY=false`).
- Docs are disabled in production (`/docs` only in development).

---

## 7. Running It

### Native (Windows, primary dev path — no Docker/WSL)
```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/start-local-stack.ps1 -Check
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/start-local-stack.ps1 -SkipBuild
```
- Frontend: `http://127.0.0.1:13000` · API health: `http://127.0.0.1:18080/api/v1/health`
- Uses portable PostgreSQL + disk-backed S3rver + production Next.js build. Requires prior provisioning of services/credentials; fails fast when prerequisites are absent.

### Docker (production-style)
```bash
cp .env.docker.example .env.docker   # fill in real values
docker compose --env-file .env.docker up -d --build
```
Containers: API, worker, frontend. Database = managed Supabase Postgres (session pooler only — transaction pooling breaks Alembic/psycopg prepared statements); resume binaries = Supabase Storage via its S3 endpoint.

### Tests
```powershell
python -m venv backend/.venv
backend/.venv/Scripts/python -m pip install -r backend/requirements.txt
cd backend && ./.venv/Scripts/python -m pytest     # isolated SQLite fixtures, no Postgres needed
cd frontend && npm ci && npm run typecheck && npm run build
```
Optional extras: ML model download (`scripts/download_model.py`, `CALIBRATE_ML_SMOKE=1`), browser-automation fixtures (`CALIBRATE_BROWSER_TESTS=1` + `requirements-browser.txt` + Chromium).

---

## 8. Repository Layout

```
backend/       FastAPI app: routes, services, repositories, models, adapters, ML, worker
frontend/      Next.js App Router app (pages, components, lib, liquid-glass UI)
alembic/       PostgreSQL migrations
scripts/       Startup launchers, dataset imports, evaluation & verification tooling
experiments/   Research tooling and local inputs
data/          Job datasets (e.g. Stapply CSV)
docs/          Images only (historical doc set was removed; README is the doc)
MATTER.MD      Minimalist UI design guide (proposals, not yet applied)
.runtime/      Ignored local state: services, logs, persistent data (not in checkout)
```

---

## 9. Status & Caveats

- **Active development** — 24 commits; recent work: River provider removal, assistance fallback, match/profile read-path performance, statement-timeout fix for ranking runs.
- Assistance is **unavailable** until a provider is wired in; UI reports this honestly.
- Browser automation is synthetic-test-only — **not** evidence of live employer-site support or human matching effectiveness.
- No CI workflow (removed intentionally); verification is via pytest + the `scripts/verify_*.py` / `check_*.cjs` tooling.
- Historical `D:/Projects/Sessions/` links in docs refer to local dev history, not files in the GitHub checkout.