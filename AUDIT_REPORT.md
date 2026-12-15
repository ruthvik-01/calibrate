# Calibrate — Full Bug & Optimization Audit
Date: 2026-12-12 · Repo HEAD: 3306efe · Method: manual line-by-line read of core/, api/, services/, repositories/, models/, schemas/, adapters/, workers/, ml/ + frontend proxy/lib/component scan + runtime checks (pytest, npm audit, tsc, live alembic check, live smoke).
Coverage note: all 4 delegated audit subagents died on provider stalls and produced nothing; the entire audit was done manually instead and is now complete across backend + frontend + migrations (see §G).

## A. Verified bugs

### A1. `draft()` blocks harmless questions containing "age" — services/applications.py:470-472
`restricted = (..., "age", "health")` is substring-matched: `any(word in question for word in restricted)`.
Normalized labels like "message", "management", "language", "storage", "average" all contain "age" → false `UNSUPPORTED` for textarea questions that have nothing to do with age discrimination.
Fix: word-boundary match (`\bage\b`) or a longer phrase list.

### A2. Resume re-ingestion silently overwrites user-edited profile fields — services/resume_pipeline.py:127-128
`for name in _SCALAR_FIELDS: setattr(profile, name, getattr(parsed, name))` runs whenever a resume is (re)processed. Uploading a *new* resume after the user manually corrected their profile (phone, location, links via PATCH /profiles/me) wipes those corrections with parsed values. The module docstring says extraction only "seeds" the profile, but this path clobbers. Only triggered on new bytes or a PARSER_VERSION bump (line 34), but it's silent.
Fix: only seed fields the user never touched (track provenance, e.g. `source_resume_id` is already on entity rows but not on scalars), or skip fields where profile was user-modified.

### A3. Refresh-token rotation race — repositories/refresh_tokens.py:38-47 + services/auth.py refresh flow
`mark_rotated()` is a plain ORM attribute set + flush, not an atomic `UPDATE ... WHERE revoked_at IS NULL`. Two concurrent requests presenting the same refresh token both read `revoked_at=None`, both pass the checks, both create a replacement, both commit → two simultaneously-valid descendants of one login. The family-revocation-on-reuse logic never fires because neither sees the other as revoked.
Fix: conditional UPDATE with a row-count check (`UPDATE refresh_tokens SET revoked_at=:now WHERE token_hash=:h AND revoked_at IS NULL`), and treat 0-rows as reuse.

### A4. Concurrent identical resume uploads create duplicate rows — models/resume.py:30, repositories/resumes.py:19-37
No `UniqueConstraint(user_id, checksum)`. Two concurrent uploads of the same bytes both pass the `get_by_checksum` check (line 81 of resume_pipeline), both `INSERT`, producing two Resume rows pointing at the same storage_key. Later re-uploads pick `.first()` arbitrarily.
Fix: unique constraint + IntegrityError → re-read (the pattern already used in auth.register).

### A5. SBERT failure cause is swallowed — ml/encoder.py:16-18
`except (ImportError, OSError, ValueError) as exc: raise AppError("MODEL_UNAVAILABLE", ...)` — no logging of the underlying exception. On a fresh clone the real cause (`local_files_only=True` + empty `.model-cache`, or missing ML deps) is invisible in logs; users just get 503.
Fix: `logger.warning("model_load_failed", extra={"reason": str(exc)})` before raising.

### A6. Test suite aborts on fresh install without browser extras — tests/test_hosted_browser.py, tests/test_hosted_submission.py
Both import `playwright` at module level → pytest collection ERROR on a core-only install, which aborts the *entire* run (not just those files). Repo ships `requirements-browser.txt` marked optional, so this contradicts the install story.
Fix: `pytest.importorskip("playwright")` or `pytest.mark.skipif` at module level.

### A7. Fresh-clone default-match path 503s — app/core/config.py:45-46 + app/schemas/matching.py:15
Default method is `sbert`; `model_local_files_only=True` and `model_cache_path=backend/.model-cache` don't exist on a fresh clone → `POST /matches` returns 503 until `scripts/download_model.py` is run. Three tests failed this way (now pass after the download; full suite was 356 passed / 37 skipped before that).
Fix options: default method to a baseline (`tfidf`/`keyword`), or auto-skip sbert with a clear 503 message pointing at the download script (currently the message doesn't mention it), or document the step in README onboarding.

### A8. Production secret validation only fires on `APP_ENV == "production"` — app/core/config.py:62-63
A deployment that sets `APP_ENV=prod` (or leaves it default) skips the weak/missing `SECRET_KEY` and rate-limit checks entirely.
Fix: validate whenever the app is not explicitly dev/test, or invert the check (require an explicit `allow_insecure_dev` flag).

### A9. User-entered skills bypass alias normalization — repositories/profiles.py:127 vs services/skills.py:120-124
`replace_skills` stores `normalized_name = name.strip().lower()`; the canonical `normalize_skill()` (which maps "postgres"→"postgresql", "js"→"javascript", "k8s"→"kubernetes", …) is only applied on the job side at ingestion. A profile skill typed as "Postgres" stays "postgres" and never meets job-side "postgresql" in keyword matching (scoring.py `candidate_text` uses `normalized_name`). Parser-extracted skills are fine (they come from `extract_skills`); only user-entered ones miss out.
Fix: run names through `normalize_skill()` in `replace_skills`.

### A10. Rate limiter commits the caller's request session — services/rate_limits.py:36
`await session.commit()` inside `enforce()` (to persist the count, including rejected attempts) commits *any* pending changes the caller's session holds. Every current caller happens to invoke it before staging work, so nothing breaks today — but it's a loaded gun: any future route that mutates then rate-limits (or calls enforce mid-transaction) will silently commit partial state. Same pattern in `profile.get_profile_version` (services/profile.py:92).
Fix: use a dedicated session for bucket accounting, or only commit when no other work is pending.

### A11. Runtime/environment findings (verified by execution)
- npm audit (frontend): `next@16.3.5` has a **critical** RGHSA-673q-mjm6-r5xr plus 6 more advisories; `sharp` and `source-map-js` highs are transitive. Fix needs `next@16.5.1`, outside the current pin — decide whether to bump the pin.
- Dataset checksum pin is stale: `data/ashby-jobs.csv` sha256 `12f629e6...` ≠ pinned `2e57b5ba...` (upstream republished). Update the pin or re-verify intended content.
- `tsc --noEmit` clean; pytest otherwise green (27/27 in test_matching + test_runs after model download).

## B. Optimization issues

### B1. Matching loads the entire eligible inventory into RAM per request — repositories/jobs.py:112-120, services/matching.py:67-84, api/v1/matches.py:21-23
`matching_jobs()` materializes ~55k ORM Job objects (full descriptions, minus raw_payload) per call; `POST /matches` then computes inline. With sbert on a cold cache that's tens of thousands of encodes inside one HTTP request — minutes of wall time and hundreds of MB, with gateway timeout risk. The background `matches_refresh` run type exists, but the synchronous endpoint is the default path users hit.
Fix: make `POST /matches` enqueue a run (or cap inline computation to a limit), and/or stream jobs in chunks instead of `list()`.

### B2. Job search filters can't use any index — repositories/jobs.py (list_jobs) + models/job.py
`func.lower(Job.company) == ...` and `ILIKE '%q%'` on title defeat the plain btree indexes (case-sensitive btree on `company` isn't used by `lower(company)`; leading-wildcard LIKE never uses btree). Every search is a sequential scan over 55k rows — tolerable now, but it's the main list endpoint.
Fix: `pg_trgm` GIN index for LIKE, and functional `lower()` indexes (or citext) for equality filters.

### B3. Inventory fingerprint cache is per-process — repositories/jobs.py (`_fingerprint`, `_FINGERPRINT_TTL_SECONDS = 900`)
Invalidation events only fire in the process that wrote. With `uvicorn --workers N`, the worker daemon, or any multi-process deployment, other processes serve a stale fingerprint/inventory for up to 15 minutes → matching can compare against a stale `inventory_hash` (surfaces as CONFLICT or stale results right after a refresh).
Fix: short TTL is the mitigation; for correctness use a DB-backed version counter (bump a row on ingest, read it cheaply) instead of a process global.

### B4. N+1 query patterns in application reads — services/applications.py:205,225; repositories/applications.py:38-43,81-83
- `to_data()` runs `fields()` + `events()` per application; a 100-row list page = 200+ queries.
- `start()` calls `repo.saved_answer()` once per new field, twice across the flow.
Fix: batch-fetch fields/events for all applications in the page (`WHERE application_id = ANY(...)`), and one `saved_answers` query for all question keys.

### B5. CPU-bound PDF work blocks the event loop — services/resume_pipeline.py:100-101
`extract_text()` + `parse_resume()` run synchronously inside the async upload handler. pypdf/pdfplumber on a 5 MB PDF can take seconds, freezing every other request on that worker. (Object storage is correctly offloaded via `asyncio.to_thread` — core/storage.py:100,121 — this is the one place that isn't.)
Fix: `await asyncio.to_thread(...)` around extraction+parsing.

### B6. Embeddings table grows without bound; vectors stored as JSONB — models/matching.py:14-20
Every content-hash×identity combination adds a 384-float JSONB row; nothing ever prunes them, and similarity search is Python-side anyway. Over months this becomes a large table of dead rows.
Fix: periodic prune of cache_keys not referenced by current jobs/config identity; consider pgvector if semantic search ever needs to scale past cache-lookups.

### B7. `POST /jobs/refresh` is synchronous — api/v1/jobs.py
Full 55k-row ingestion slice runs inside the HTTP request (minutes). The run/worker machinery already supports `jobs_refresh`; the endpoint should enqueue instead (DEPLOYMENT.md itself calls for this).

### B8. Minor
- `extract_skills()` runs ~200 regexes per row during ingestion (55k rows) — measurable but acceptable; could precompile a single alternation regex.
- `authored_answers()` (repositories/applications.py:115-121) loads every confirmed answer across all of a user's applications, unbounded over time.
- `list_locations()` runs two queries (rows + distinct total) even though `list_jobs` was optimized to avoid a second round trip.
- `update_one()` in repositories/jobs.py does read+write per changed row during re-ingestion; batch it.
- When browser automation is enabled, `start()`/`review()` run browser operations inside API requests (up to `browser_timeout_seconds`); consider moving to runs.

## C. Things that are correct (checked, no action)
- Idempotency keys are hashed before storage (`digest([user_id, kind, request_key])`, applications.py:107) — the String(64) column is safe despite the 128-char header limit.
- Availability: `eligible()` (generated column) and `available()` (raw_payload) are consistent; `mark_unavailable` keeps both in sync.
- Worker lease/heartbeat: heartbeat give-up cancels the work task and records `interrupt`; `execute()` re-asserts the lease with `FOR UPDATE` before checkpoints — no double-claim path found.
- `BodyLimitMiddleware`: Content-Length pre-check + guarded receive + `sent`-flagged reject; exception propagates to the middleware boundary which emits the 413. Ordering (CORS outermost → RequestId → BodyLimit innermost) is correct.
- Router security model: everything except health + auth public routes sits behind `require_user` by default.
- `UTCDateTime` TypeDecorator rejects naive datetimes on bind and re-tags on SQLite reads — good.
- boto3 fully offloaded to threads; `get()` closes the response body; path-style addressing + checksum-when-required handling for Supabase/MinIO.
- Ashby adapter: strict URL allowlist (https, jobs.ashbyhq.com only, port/username/path-segment checks), fail-closed network gate, single-click submit with triple verification (confirmation text + 2xx response + consumed permit), no auto-retry of submissions, uncertain submissions go to `verification_failed` and are never retried automatically.
- `claim()` uses the documented `UPDATE ... WHERE id = (SELECT ... FOR UPDATE SKIP LOCKED LIMIT 1)` pattern; partial unique index prevents duplicate active runs per resource.
- Auth: bcrypt with 72-byte guard, timing-equalized login (dummy hash on unknown user), SHA-256 refresh tokens, family revocation on reuse (modulo A3).

## D. Frontend audit (manual, this pass)

### D1. CSRF protection trusts `X-Forwarded-Host`/`X-Forwarded-Proto` — frontend/app/api/[...path]/route.ts:22-36
`publicOrigin()` builds the "expected" origin from client-supplied `x-forwarded-host`/`x-forwarded-proto` headers, and `isSameOriginMutation()` compares the request's `Origin` against it. If the frontend is exposed directly (or behind a proxy that doesn't overwrite these headers), an attacker can set `X-Forwarded-Host: evil.com` + `X-Forwarded-Proto: https` to make the check pass for a cross-site request, bypassing CSRF protection while the victim's httpOnly cookies ride along.
Fix: derive the expected origin from a configured public base URL (env var), or only trust XFF headers when behind a known-trusted proxy.

### D2. Proxy drops client IP → per-IP rate limits become global — route.ts upstream() + backend/services/rate_limits.py
The proxy forwards only content-type/idempotency-key/authorization — no `X-Forwarded-For`, and uvicorn doesn't parse XFF anyway. Behind this proxy, every user's auth attempts share one IP bucket (`auth_ip_limit=200/min`): legitimate users get locked out during traffic spikes, and one attacker can exhaust the quota for everyone.
Fix: forward `X-Forwarded-For` and configure uvicorn `--proxy-headers` / `--forwarded-allow-ips`, or key the IP limiter on something proxy-aware.

### D3. What's correct here (checked)
- Tokens never enter client JS: httpOnly + sameSite=lax cookies set server-side; login token stripped from the proxied response before it reaches the browser (route.ts:97).
- Path allowlist (`auth/health/profiles/resumes/jobs/matches/applications/runs`) + traversal checks + fixed env base URL → no SSRF via the proxy.
- 6 MB body cap mirrors the backend limit; 401 → single refresh-retry; refresh dedupe map keyed by sha256(token) with TTL.
- `lib/api.ts` STALE_REVISION retry re-verifies the edited fields' baseline before retrying — good.
- `safeExternalUrl()` restricts links to http/https (blocks `javascript:`).
- Only localStorage use is the theme (lib/theme.ts). No token storage client-side.
- `next.config.ts` is minimal; no obvious header/security misconfig (no CSP configured — minor).

## E. Migration/model schema drift — `alembic check` output (verified live against DB)
`alembic check` (autogenerate diff, DB vs models) reports drift — the migrations and the current models disagree:
1. **6 indexes exist in the DB but are NOT declared in the models** (autogenerate wants to drop them): `ix_applications_resume_id` (created by f720ce0143a9:40), `ix_{educations,experiences,projects,skills}_source_resume_id`, `ix_refresh_tokens_replaced_by_token_id`. Either add `index=True` back to the model columns (profile_entities.py:32,54,71,86; refresh_token.py) or write a migration dropping them. As-is, any future `alembic revision --autogenerate` will propose dropping live indexes.
2. **`jobs.availability_status` nullability/type mismatch**: model declares `Mapped[str]` (String(32), nullable=False) but the DB column is nullable TEXT with a persisted computed default (a231026001). A fresh autogenerate would try to ALTER it. Align the model with the migration (or vice versa).
Impact: no runtime bug today (the DB works), but the two sources of truth have diverged — new environments built from models vs migrations will differ, and the next autogenerated migration will carry these diffs silently.

## F. Final-pass findings (parsers, adapters, schemas, remaining frontend)

### F1. `useEffect` fetch has no cleanup → stale-response race — frontend/components/applications.tsx:150
`useEffect(() => { if (user) api<Application>(prefix).then(populate).catch(...) }, [user, prefix])` fires a fetch with no `AbortController`/mounted-flag. If `user`/`prefix` change or the component unmounts before the response lands, `populate()` still runs on a stale result (setState-after-unmount / wrong-prefix data). The job/company search inputs (components/jobs.tsx:90,107) DO pass `signal`, so this is an inconsistency, not a systemic gap.
Fix: add an `AbortController` (or a cancelled flag) and abort/ignore on cleanup, matching the jobs.tsx pattern.

### F2. pdfplumber layout extraction is synchronous CPU work in the request path — services/resume_text.py:63-66
`positioned.crop(...).extract_text(layout=True, x_tolerance=1)` is CPU-bound and runs inline during resume upload (same class as the existing B5 "sync PDF parsing blocks the event loop" note). It's bounded (per-page ≤4000×4000, total ≤200 KB, ≤30 pages) so it's a latency concern, not a DoS. Worth offloading to a thread/run if upload latency matters.

### F3. What's genuinely correct in this pass (checked, no action)
- **resume_parser.py** — all regexes are module-level precompiled (no per-call recompilation, unlike the skills.py alias list); parsing is deterministic and bounded. No new bugs.
- **adapters/assistance.py:135-160** — advisory-lock lifecycle is robust: `pg_try_advisory_lock` → on `BaseException` the connection is `invalidate()`d (never returned to pool while holding the lock) → release is `asyncio.shield`ed and awaited even on cancellation. Correct.
- **adapters/native_submission.py** — single-use `SubmissionPermit`; rejects ambiguous/unknown encodings, duplicate fields, non-UTF-8, and any payload that differs from the reviewed bytes. Fail-closed.
- **adapters/ashby.py:322** — `except BaseException: process.kill(); ...; raise` is proper subprocess cleanup, not error swallowing. The gate path (ashby.py:195-203) rejects the permit when authorization throws — fail-closed.
- **adapters/ashby_handoff.py** — visible-browser handoff requires explicit stdin `fill\n` approval, re-checks the form digest before releasing data, and clears the payload from memory after handoff. The broad `except Exception` (line 66) is intentional fail-closed with a generic code.
- **schemas/auth.py:15-20** — password length is validated in BYTES (not characters) to respect bcrypt's 72-byte truncation. Correct.
- **services/job_requirements.py / ai_mapping.py** — AI answers are gated by `supported()` + an explicit `unclear` bucket + a `SENSITIVE`-regex exclusion (ai_mapping.py:19,34) so legal/consent/salary fields are never auto-filled. Conservative and correct.
- **repositories/company_catalog.py:12-15** — `@lru_cache` keyed on `(path, mtime_ns, size)` gives correct cache invalidation on file change.
- **Frontend components** — lists use stable `key`s; job/company search uses `AbortController`; API errors are surfaced via `Notice`/`setError`. No `window.open`/`location.href` sinks; the only `dangerouslySetInnerHTML` (app/layout.tsx:28) renders a static theme-bootstrap constant, not user data.

## G. Coverage & method
- **Manual pass only.** All 4 originally-delegated subagents died on provider stalls (594-686 s each, "Provider has been unresponsive ... 5 consecutive stale attempts") and never produced results; the 2 re-dispatched children were assumed lost and not relied on. Every finding above is from direct file reads + live verification (`alembic check`, `pytest`, `npm audit`, `tsc`).
- **Backend:** `app/core/**`, `app/api/**`, `app/main.py`, `app/services/**` (all 15+ services incl. resume_parser/resume_text/resume_suggestions/job_metadata/job_requirements/ai_mapping), `app/adapters/**` (all 6), `app/repositories/**` (all), `app/models/**`, `app/schemas/**`, `app/ml/**`, `app/workers/**` — read.
- **Frontend:** proxy route, `lib/api.ts`, `lib/theme.ts`, `next.config.ts`, and a pattern scan of all 56 `.tsx` components (dangerous sinks, window.open, useEffect/fetch, keys, AbortController).
- **Migrations:** all 14 `alembic/versions/*.py` located; drift confirmed via live `alembic check`.
- **Not line-audited:** `backend/tests/**` internals (the suite was RUN: 356 pass / 37 skip after model download; 2 modules uncollectable without playwright), and per-component React internals beyond the pattern scan. These are lower-risk; flagged for a follow-up if desired.
