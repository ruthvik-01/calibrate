#!/usr/bin/env python
"""Recollect live jobs from Ashby's public Posting API and remove expired postings.

Processes company boards in batches (fetch -> upsert -> expire -> commit) so
memory stays small, progress is visible and a failure never loses finished work.

  - HTTP 200: upserts listed postings; expires DB postings absent from the board.
  - HTTP 404: board gone; expires that company's DB postings.
  - Transient error (timeout / 429 / 5xx): skips expiration for that company.

Unreferenced expired jobs are deleted (cascading to `job_matches` and
`evaluation_annotations`). Expired jobs referenced by `applications` are marked
closed through `raw_payload._turio_availability`, which `availability_status`
reads, so they disappear from search but keep the user's history.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

import httpx
import psycopg
from psycopg.types.json import Jsonb

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))

from app.services.skills import extract_skills  # noqa: E402

CONCURRENCY = 24
BATCH_BOARDS = 150
ASHBY_BOARD_URL = "https://api.ashbyhq.com/posting-api/job-board/{slug}"


def load_dsn() -> str:
    env_file = ROOT / ".runtime" / "native" / "env.json"
    raw_url = ""
    if env_file.is_file():
        raw_url = json.loads(env_file.read_text(encoding="utf-8")).get("DATABASE_URL", "")
    if not raw_url:
        raw_url = os.environ.get("DATABASE_URL", "")
    if not raw_url:
        raise RuntimeError("DATABASE_URL not found in .runtime/native/env.json or environment")
    return raw_url.replace("postgresql+psycopg://", "postgresql://").replace("postgresql+asyncpg://", "postgresql://")


def extract_slug(job_url: str | None) -> str | None:
    if not job_url:
        return None
    parts = [p for p in urlparse(job_url).path.split("/") if p]
    return parts[0].strip() if parts else None


def content_hash(*parts: object) -> str:
    encoded = json.dumps(parts, separators=(",", ":"), default=str).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


async def fetch_board(client: httpx.AsyncClient, sem: asyncio.Semaphore, slug: str) -> tuple[str, int, list[dict]]:
    url = ASHBY_BOARD_URL.format(slug=slug)
    async with sem:
        for attempt in range(2):
            try:
                resp = await client.get(url)
                if resp.status_code == 200:
                    return slug, 200, resp.json().get("jobs") or []
                if resp.status_code == 404:
                    return slug, 404, []
                if resp.status_code in {429, 500, 502, 503, 504} and attempt == 0:
                    await asyncio.sleep(1.0)
                    continue
                return slug, resp.status_code, []
            except (httpx.HTTPError, ValueError):
                if attempt == 0:
                    await asyncio.sleep(0.8)
                    continue
                return slug, 0, []
    return slug, 0, []


async def fetch_batch(client: httpx.AsyncClient, slugs: list[str]) -> dict[str, tuple[int, list[dict]]]:
    sem = asyncio.Semaphore(CONCURRENCY)
    results = await asyncio.gather(*(fetch_board(client, sem, s) for s in slugs))
    return {slug: (status, jobs) for slug, status, jobs in results}


async def run(dsn: str) -> dict:
    inventory_path = ROOT / "data" / "stapply-company-inventory.json"
    inventory: list[dict] = []
    inv_by_slug: dict[str, dict] = {}
    if inventory_path.is_file():
        inventory = json.loads(inventory_path.read_text(encoding="utf-8"))
        inv_by_slug = {row["slug"]: row for row in inventory if row.get("slug")}

    conn = psycopg.connect(dsn)
    cur = conn.cursor()
    cur.execute("SELECT id FROM job_sources WHERE name = 'stapply' LIMIT 1")
    src = cur.fetchone()
    if src is None:
        source_id = uuid.uuid4()
        cur.execute(
            "INSERT INTO job_sources (id, name, source_type, base_url) VALUES (%s, %s, %s, %s)",
            (source_id, "stapply", "dataset", "https://data.stapply.ai/"),
        )
        conn.commit()
    else:
        source_id = src[0]

    cur.execute("SELECT DISTINCT job_id FROM applications")
    referenced = {r[0] for r in cur.fetchall()}

    cur.execute(
        "SELECT id, external_id, company, company_logo_url, job_url, title, location, application_url, availability_status FROM jobs"
    )
    db_by_slug: dict[str, dict[str, dict]] = {}
    company_meta: dict[str, tuple[str, str | None]] = {
        slug: (row.get("company") or slug, None) for slug, row in inv_by_slug.items()
    }
    for jid, ext_id, company, logo, job_url, title, loc, apply_url, avail in cur.fetchall():
        slug = extract_slug(job_url)
        if not slug:
            continue
        db_by_slug.setdefault(slug, {})[ext_id] = {
            "id": jid, "title": title, "location": loc, "application_url": apply_url, "availability_status": avail,
        }
        prev_name, prev_logo = company_meta.get(slug, (company, None))
        company_meta[slug] = (prev_name or company, prev_logo or logo)

    all_slugs = sorted(set(inv_by_slug) | set(db_by_slug))
    print(f"Syncing {len(all_slugs)} Ashby boards in batches of {BATCH_BOARDS}...", flush=True)

    totals = dict(boards_ok=0, boards_404=0, boards_errored=0, inserted=0, updated=0, unchanged=0,
                  deleted_expired=0, closed_with_apps=0)
    live_counts: dict[str, int] = {}
    started = time.time()
    now = datetime.now(timezone.utc)
    closed_marker = Jsonb({"status": "closed", "reason": "Expired or removed from live Ashby job board.",
                           "checked_at": now.isoformat()})

    limits = httpx.Limits(max_connections=CONCURRENCY + 8, max_keepalive_connections=CONCURRENCY)
    async with httpx.AsyncClient(timeout=15.0, limits=limits, follow_redirects=True,
                                 headers={"User-Agent": "Calibrate-LiveSync/1.0"}) as client:
        for start in range(0, len(all_slugs), BATCH_BOARDS):
            batch = all_slugs[start:start + BATCH_BOARDS]
            results = await fetch_batch(client, batch)
            to_delete: list[uuid.UUID] = []
            to_close: list[uuid.UUID] = []

            for slug in batch:
                status, raw_jobs = results[slug]
                if status == 200:
                    totals["boards_ok"] += 1
                elif status == 404:
                    totals["boards_404"] += 1
                else:
                    totals["boards_errored"] += 1
                    continue

                company_name, logo_url = company_meta.get(slug, (slug, None))
                existing_rows = db_by_slug.get(slug, {})
                live_ids: set[str] = set()

                for item in raw_jobs:
                    if item.get("isListed") is False:
                        continue
                    raw_id = str(item.get("id") or "").strip()
                    title = str(item.get("title") or "").strip()[:512]
                    if not raw_id or not title:
                        continue
                    ext_id = f"ashby:{raw_id}"
                    live_ids.add(ext_id)
                    loc = str(item.get("location") or "").strip()[:512] or None
                    job_url = str(item.get("jobUrl") or f"https://jobs.ashbyhq.com/{slug}/{raw_id}")[:1024]
                    apply_url = str(item.get("applyUrl") or f"https://jobs.ashbyhq.com/{slug}/{raw_id}/application")[:1024]

                    known = existing_rows.get(ext_id)
                    if known is not None:
                        same = (known["title"] == title and known["location"] == loc
                                and known["application_url"] == apply_url
                                and known["availability_status"] != "closed")
                        if same:
                            totals["unchanged"] += 1
                            continue

                    desc = str(item.get("descriptionPlain") or item.get("descriptionHtml") or "").strip() or None
                    skills = extract_skills(f"{title}\n{desc or ''}")
                    digest = content_hash(title, company_name, loc, job_url, apply_url, len(desc or ""), skills)
                    if known is None:
                        cur.execute(
                            """
                            INSERT INTO jobs (id, source_id, external_id, title, company, description, location,
                                job_url, application_url, ats, application_deadline, company_logo_url,
                                required_skills, required_education, experience_requirement,
                                raw_payload, content_hash, fetched_at)
                            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,'ashby',NULL,%s,%s,%s,NULL,%s,%s,%s)
                            ON CONFLICT (source_id, external_id) DO UPDATE SET
                                title=EXCLUDED.title, company=EXCLUDED.company, description=EXCLUDED.description,
                                location=EXCLUDED.location, job_url=EXCLUDED.job_url,
                                application_url=EXCLUDED.application_url,
                                company_logo_url=COALESCE(EXCLUDED.company_logo_url, jobs.company_logo_url),
                                required_skills=EXCLUDED.required_skills, raw_payload=EXCLUDED.raw_payload,
                                content_hash=EXCLUDED.content_hash, fetched_at=EXCLUDED.fetched_at
                            """,
                            (uuid.uuid4(), source_id, ext_id, title, company_name[:255], desc, loc, job_url,
                             apply_url, logo_url, Jsonb(skills), Jsonb([]), Jsonb(item), digest, now),
                        )
                        totals["inserted"] += 1
                    else:
                        cur.execute(
                            """
                            UPDATE jobs SET title=%s, company=%s, description=%s, location=%s, job_url=%s,
                                application_url=%s, required_skills=%s, raw_payload=%s, content_hash=%s, fetched_at=%s
                            WHERE id=%s
                            """,
                            (title, company_name[:255], desc, loc, job_url, apply_url, Jsonb(skills),
                             Jsonb(item), digest, now, known["id"]),
                        )
                        totals["updated"] += 1

                live_counts[slug] = len(live_ids)
                for ext_id, rec in existing_rows.items():
                    if ext_id in live_ids:
                        continue
                    if rec["id"] in referenced:
                        if rec["availability_status"] != "closed":
                            to_close.append(rec["id"])
                    else:
                        to_delete.append(rec["id"])

            if to_delete:
                cur.execute("DELETE FROM jobs WHERE id = ANY(%s)", (to_delete,))
                totals["deleted_expired"] += cur.rowcount
            if to_close:
                cur.execute(
                    "UPDATE jobs SET raw_payload = jsonb_set(COALESCE(raw_payload,'{}'::jsonb), '{_turio_availability}', %s, true) WHERE id = ANY(%s)",
                    (closed_marker, to_close),
                )
                totals["closed_with_apps"] += cur.rowcount
            conn.commit()
            done = min(start + BATCH_BOARDS, len(all_slugs))
            print(f"[{done}/{len(all_slugs)}] {time.time() - started:.0f}s "
                  f"ins={totals['inserted']} upd={totals['updated']} same={totals['unchanged']} "
                  f"del={totals['deleted_expired']} closed={totals['closed_with_apps']} err={totals['boards_errored']}",
                  flush=True)

    # Past-deadline rows (if any remain).
    cur.execute("SELECT id FROM jobs WHERE application_deadline IS NOT NULL AND application_deadline < now()")
    late = [r[0] for r in cur.fetchall()]
    late_delete = [i for i in late if i not in referenced]
    late_close = [i for i in late if i in referenced]
    if late_delete:
        cur.execute("DELETE FROM jobs WHERE id = ANY(%s)", (late_delete,))
        totals["deleted_expired"] += cur.rowcount
    if late_close:
        cur.execute(
            "UPDATE jobs SET raw_payload = jsonb_set(COALESCE(raw_payload,'{}'::jsonb), '{_turio_availability}', %s, true) WHERE id = ANY(%s)",
            (closed_marker, late_close),
        )
        totals["closed_with_apps"] += cur.rowcount
    conn.commit()

    cur.execute(
        """
        SELECT count(*), count(*) FILTER (WHERE availability_status <> 'closed'),
               count(*) FILTER (WHERE availability_status = 'closed'),
               count(*) FILTER (WHERE application_deadline IS NOT NULL AND application_deadline < now())
        FROM jobs
        """
    )
    total, active, closed, expired_deadline = cur.fetchone()
    conn.close()

    if inventory:
        for row in inventory:
            if row.get("slug") in live_counts:
                row["job_count"] = live_counts[row["slug"]]
        inventory.sort(key=lambda r: (not r.get("trial", False), not bool(r.get("job_count", 0)),
                                      str(r.get("company", "")).casefold()))
        inventory_path.write_text(json.dumps(inventory, indent=2), encoding="utf-8")

    return {"boards_checked": len(all_slugs), **totals, "final_total_jobs": total, "final_active_jobs": active,
            "final_closed_jobs": closed, "final_expired_deadline": expired_deadline}


if __name__ == "__main__":
    print(json.dumps(asyncio.run(run(load_dsn())), indent=2))
