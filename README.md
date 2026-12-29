<div align="center">

<img src="frontend/public/brand/calibrate-banner.svg" alt="Calibrate — AI Agent for Resume-Based Job Matching and Intelligent Job Application" width="100%" />

<br />

<p>
  <strong>AI Agent for Resume-Based Job Matching &amp; Intelligent Job Application</strong><br />
  <sub>A 4-2 final-year engineering project built with a local-first, explainable, and approval-gated architecture.</sub>
</p>

<p>
  <a href="https://nextjs.org/"><img src="https://img.shields.io/badge/Next.js-16-000000?style=for-the-badge&logo=nextdotjs&logoColor=white" alt="Next.js 16" /></a>
  <a href="https://react.dev/"><img src="https://img.shields.io/badge/React-19-149ECA?style=for-the-badge&logo=react&logoColor=white" alt="React 19" /></a>
  <a href="https://tailwindcss.com/"><img src="https://img.shields.io/badge/Tailwind_CSS-4-06B6D4?style=for-the-badge&logo=tailwindcss&logoColor=white" alt="Tailwind CSS 4" /></a>
  <a href="https://fastapi.tiangolo.com/"><img src="https://img.shields.io/badge/FastAPI-Python_3.13-009688?style=for-the-badge&logo=fastapi&logoColor=white" alt="FastAPI" /></a>
  <a href="https://www.postgresql.org/"><img src="https://img.shields.io/badge/PostgreSQL-Supabase-336791?style=for-the-badge&logo=postgresql&logoColor=white" alt="PostgreSQL" /></a>
  <a href="https://www.sbert.net/"><img src="https://img.shields.io/badge/SBERT-all--MiniLM--L6--v2-34D399?style=for-the-badge&logo=huggingface&logoColor=black" alt="SBERT" /></a>
  <a href="https://playwright.dev/"><img src="https://img.shields.io/badge/Playwright-Warm_Pool-2EAD33?style=for-the-badge&logo=playwright&logoColor=white" alt="Playwright" /></a>
</p>

<p>
  <a href="#-highlights">Highlights</a> &nbsp;·&nbsp;
  <a href="#-ui--design-system">UI &amp; Design System</a> &nbsp;·&nbsp;
  <a href="#-architecture">Architecture</a> &nbsp;·&nbsp;
  <a href="#-performance-benchmarks">Performance</a> &nbsp;·&nbsp;
  <a href="#-quick-start">Quick Start</a> &nbsp;·&nbsp;
  <a href="#-security--guardrails">Security</a> &nbsp;·&nbsp;
  <a href="#-development--tests">Testing</a>
</p>

</div>

---

> [!NOTE]
> Upload a PDF resume **once**, review the extracted structured profile, discover live Ashby opportunities, and compare explainable **SBERT + structured** recommendations. Prepare and track applications from your saved answers — browser assistance is opt-in and disabled by default, and **final submission always requires explicit approval**.

---

## ✨ Highlights

<table>
  <tr>
    <td width="50%" valign="top">
      <h3>📄 Local-First PDF Resume Pipeline</h3>
      <p>Extracts text locally with <code>pypdf</code> + <code>pdfplumber</code> — PDF bytes never leave your server. Seeds skills, experience, education, and projects into an editable profile while preserving manual edits.</p>
    </td>
    <td width="50%" valign="top">
      <h3>🧠 Explainable SBERT + Structured Matching</h3>
      <p>Combines local <code>all-MiniLM-L6-v2</code> embeddings (cached in PostgreSQL by content hash) with structured skill, experience, education, location, and preference signals — with full reproducibility evidence.</p>
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <h3>⚡ High-Speed Application Engine</h3>
      <p>Reuses a warm headless Chromium pool with isolated <code>BrowserContext</code>s, inspects hosted Ashby forms via direct GraphQL (eliminating 2 of 3 browser launches/job), and runs bounded parallel bulk batches.</p>
    </td>
    <td width="50%" valign="top">
      <h3>🪟 Liquid-Glass Responsive UI</h3>
      <p>Custom editorial cream/green + dark-mode aesthetic built on Next.js 16 App Router, WebGL liquid-glass controls on desktop, crisp frosted surfaces on mobile, and a floating bottom-left mobile nav pill &amp; drawer.</p>
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <h3>🔒 Fail-Closed Approval Guardrails</h3>
      <p>Every automated browser run enforces a strict HTTPS allowlist, single-use cryptographic <code>SubmissionPermit</code> / <code>FinalPermit</code>, SHA-256 <code>FileProof</code> resume checks, 15-minute approval expiry, and zero auto-retries on uncertain submits.</p>
    </td>
    <td width="50%" valign="top">
      <h3>🧩 Pluggable AI Assistance Contract</h3>
      <p>Opt-in via <code>ASSISTANCE_ENABLED</code> with per-action consent and bounded-text contracts (<code>backend/app/adapters/assistance.py</code>). No external provider is configured by default, so requests cleanly fall back locally.</p>
    </td>
  </tr>
</table>

---

## 🎨 UI & Design System

Calibrate's frontend (`frontend/`) is designed for both **Desktop (`1440px+`)** and **Mobile (`360px–430px`)** in **Light** (warm editorial cream & sage) and **Dark** (deep obsidian & emerald) modes.

### Workspace Routes

| Route | Purpose | Key UI Components |
| :--- | :--- | :--- |
| `/` | Landing & interactive workflow showcase | Hero actions, animated workflow stages, theme switcher |
| `/home` | Workspace dashboard | Next-step checklist, top SBERT matches, expandable application insights & daily/status charts |
| `/jobs` | Job discovery & bulk preparation | `GlassSearch` marquee command bar, `CompanyFilter` & `LocationFilter` autocompletes, `For you` SBERT tab, `BulkApplications` runner |
| `/jobs/[jobId]` | Opportunity detail & match breakdown | Structured score explanation, matched skills, one-click `Prepare application` |
| `/applications` | Application queue & tracker | `Req fields` / `Pending` / `Submitted` `GlassTabs`, live `Agent activity` telemetry, outcome filtering |
| `/applications/[id]` | Per-application review & approval | Required-field editor, saved-answer reuse, 15-min review countdown, filled-form PNG snapshot, activity timeline |
| `/profile` & `/onboarding` | Resume upload & profile editor | Drag-and-drop PDF zone, structured Experience/Education/Projects editors, work authorization & sponsorship selects, saved answers manager |
| `/resources` | Architecture & workflow guide | Aligned 3-column guide cards |

### Liquid-Glass Component Kit (`frontend/components/liquid-glass/`)

| Component | Desktop Behavior | Mobile Behavior |
| :--- | :--- | :--- |
| `GlassSearch` | Multi-layer command search (`Roles`, `Companies`) with budding droplet filters | Full-width frosted search pill with smooth marquee placeholder |
| `GlassSelect` / `GlassPopup` | Spring-animated popup surface with high-contrast opaque/frosted options | Opaque dark/light frosted listbox (`97–98%` opacity) with zero background bleed-through |
| `GlassTabs` / `GlassLens` | Sliding liquid-glass pill lens beneath crisp `z-20` labels | Full-width touch-friendly segmented tabs |
| `Header` & Mobile Nav | Sticky top pill bar with animated nav indicator, avatar & Sign out | Symmetric header (theme left, centered wordmark, avatar right) + floating bottom-left nav pill & drawer |

---

## 🏗 Architecture

```mermaid
flowchart LR
  subgraph Client["Frontend · Next.js 16 (App Router)"]
    UI["Liquid-Glass UI<br/>(Desktop + Mobile)"] --> Proxy["Same-Origin Proxy<br/>/api/[...path]<br/>HTTP-only Cookies + CSRF"]
  end

  subgraph Backend["Backend · FastAPI (Async)"]
    API["REST API /api/v1<br/>Auth · Resumes · Profiles<br/>Jobs · Matches · Applications · Runs"]
    Pool["Warm Chromium Pool<br/>+ Direct Ashby GraphQL<br/>+ Fail-Closed Permit Gate"]
    Worker["DB Lease Worker<br/>jobs_refresh · matches_refresh"]
    API --> Pool
  end

  subgraph Data["Persistence & Storage"]
    PG[("PostgreSQL / Supabase<br/>Alembic Migrations +<br/>Cached SBERT Vectors")]
    S3[("S3 Object Storage<br/>Supabase Storage / S3rver<br/>Original Resume PDFs")]
  end

  Proxy --> API
  API --> PG
  API --> S3
  Worker --> PG
```

### High-Speed Application Pipeline

```mermaid
flowchart LR
  Start["POST /start<br/>Direct Ashby GraphQL<br/>(~0.2 ms parse, no browser)"] --> Review["POST /review<br/>Direct GraphQL Schema Check<br/>(no browser)"]
  Review --> Submit["POST /approve-submit<br/>Warm Chromium Pool<br/>Fresh BrowserContext +<br/>Blocked Media/Fonts"]
  Submit --> Gate["Fail-Closed FinalPermit<br/>+ FileProof SHA-256<br/>+ reCAPTCHA Enterprise"]
  Gate --> Confirm["Verified Receipt<br/>+ Optional PNG Snapshot"]
```

---

## ⚡ Performance Benchmarks

Measured optimizations in the current Python + Chromium + Next.js stack (preserving all fail-closed security gates and reCAPTCHA Enterprise compatibility):

| Optimization | Before | After | Speedup |
| :--- | :--- | :--- | :--- |
| **Warm `BrowserPool`** (steady-state Chromium session) | `843.0 ms` cold launch | `129.8 ms` warm context | **6.49x faster** |
| **Direct Ashby GraphQL Inspect** (`POST /start` & `/review`) | 2 full browser launches | `0.197 ms` parse overhead | **Eliminates 2/3 launches** |
| **Parallel Bulk Prepare** (10-job multi-company batch) | Serial (`504.7 ms` fixture) | Concurrency `3` (`201.9 ms`) | **2.50x throughput** |
| **Parallel Bulk Submit** (10-job multi-company batch) | Serial (`504.7 ms` fixture) | Concurrency `2` (`252.2 ms`) | **2.00x throughput** |

> [!TIP]
> Bulk concurrency automatically **serializes requests per company** (`companyConcurrencyKey`) so different employers run in parallel without hammering a single company's Ashby board.

---

## 🚀 Quick Start

<details open>
<summary><strong>🐳 Docker Compose (Production-Style with Supabase)</strong></summary>

```bash
cp .env.docker.example .env.docker
# Fill in DATABASE_URL (Supabase Session Pooler port 5432), SECRET_KEY, and S3 credentials
docker compose --env-file .env.docker up -d --build
```

- **Frontend:** `http://localhost:3000`
- **Backend Health:** `http://localhost:8000/api/v1/health`

</details>

<details>
<summary><strong>🪟 Native Windows Setup (No Docker / WSL Required)</strong></summary>

Uses portable PostgreSQL, disk-backed S3rver storage, FastAPI, the database worker, and the production Next.js build:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/start-local-stack.ps1 -Check
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/start-local-stack.ps1 -SkipBuild
```

- **Frontend:** `http://127.0.0.1:13000`
- **API Health:** `http://127.0.0.1:18080/api/v1/health`
- **API Docs (dev only):** `http://127.0.0.1:18080/docs`

> **Fresh checkout note:** `.runtime/native/` is private, ignored local state, not a bundled installation. PostgreSQL, storage, credentials, and dependencies must be provisioned before running the launcher. Never commit `env.json`, database files, resumes, or provider credentials.

</details>

---

## 🛡 Security & Guardrails

> [!IMPORTANT]
> - **Explicit Approval Only:** Automatic mode requires separate approval of the displayed eligible set; review holds, missing/unconfirmed facts, changed/expired snapshots, and manual forms are skipped. Approvals expire after **15 minutes** and uncertain submissions **never auto-retry**.
> - **HTTP-Only Cookie Auth:** The Next.js server proxies all requests through `INTERNAL_API_BASE_URL` with same-origin CSRF checks (`APP_PUBLIC_ORIGIN`) and `x-forwarded-proto` HTTPS enforcement outside localhost. Tokens never enter client JavaScript.
> - **Bounded AI Assistance:** Disabled by default (`ASSISTANCE_ENABLED=false`). If a provider is configured in `backend/app/adapters/assistance.py`, only bounded resume excerpts and employer field labels leave the server — never PDF bytes and never stored profile values.
> - **Publication Boundaries:** Environment files, `.runtime/`, resumes, datasets, caches, raw QA screenshots, and compiled DOCX documents stay local. Public evidence is limited to reviewed synthetic and operational reports.

---

## 🧪 Development & Tests

<details>
<summary><strong>Backend Setup & Pytest Suite</strong></summary>

```bash
python -m venv backend/.venv
backend/.venv/bin/pip install -r backend/requirements.txt   # or Scripts/pip on Windows
```

From `backend/`:

```bash
./.venv/bin/python -m pytest
```

Default tests use isolated SQLite/in-memory storage fixtures and require neither PostgreSQL nor Docker. Dedicated PostgreSQL integration tests use a separate `calibrate_test_` database.

</details>

<details>
<summary><strong>Frontend Setup, Typecheck, Build & Policy Checks</strong></summary>

From `frontend/`:

```bash
npm ci
npm run typecheck
npm run build
```

From the repository root, run the contract verification scripts:

```bash
node scripts/check_answer_revisions.cjs
node scripts/check_api_timeouts.cjs
node scripts/check_bulk_policy.cjs
node scripts/check_theme.cjs
```

</details>

<details>
<summary><strong>Optional ML (SBERT) & Browser Capabilities</strong></summary>

Local SBERT matching (pinned in `backend/app/ml/ranking.json`; inference defaults to local files):

```bash
backend/.venv/bin/pip install -r backend/requirements.txt -r backend/requirements-ml.txt
backend/.venv/bin/python scripts/download_model.py
```

- `CALIBRATE_ML_SMOKE=1` enables downloaded-model functional tests.
- `CALIBRATE_BROWSER_TESTS=1` enables intercepted native-browser fixtures after installing `backend/requirements-browser.txt` and Chromium.
- Background jobs (`jobs_refresh`, `matches_refresh`) run via `python -m app.workers.main` (or in-process via `EMBEDDED_WORKER_ENABLED=true`). Application submission is never a queue operation.

</details>

<details>
<summary><strong>📁 Repository Layout</strong></summary>

```text
calibrate/
├── backend/         FastAPI routes, schemas, services, repositories, models, adapters & worker
│   ├── app/adapters/   Warm Chromium pool, Ashby GraphQL/hosted submission, fail-closed permits
│   ├── app/ml/         Pinned SBERT encoder, structured scoring & ranking config
│   └── tests/          Pytest suite + disposable UI fixture server (ui_server.py)
├── frontend/        Next.js 16 App Router app (React 19, Tailwind CSS 4, TypeScript)
│   ├── app/api/        Same-origin proxy with HTTP-only cookies & CSRF guard
│   └── components/     Liquid-Glass kit, dashboard, jobs, bulk runner, applications & profile
├── alembic/         PostgreSQL schema migrations
├── scripts/         Native launchers, job imports, model download & verification checks
├── experiments/     Benchmarking schemas & research tooling
└── docker-compose.yml  Production-style container stack (API + worker + frontend)
```

</details>

---

<div align="center">
  <sub>Built with precision · Review every application before submitting.</sub>
</div>
