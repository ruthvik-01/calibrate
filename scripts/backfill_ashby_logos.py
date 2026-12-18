"""Backfill real company_logo_url values for hosted Ashby jobs in PostgreSQL."""

from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path
from urllib.parse import urlparse

import httpx
import sqlalchemy as sa

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))

from app.adapters.job_sources.ashby_api import extract_ashby_logo  # noqa: E402


def _load_database_url() -> str:
    if os.environ.get("DATABASE_URL"):
        return os.environ["DATABASE_URL"]
    env_file = ROOT / ".runtime" / "native" / "env.json"
    if env_file.is_file():
        data = json.loads(env_file.read_text(encoding="utf-8"))
        if data.get("DATABASE_URL"):
            return str(data["DATABASE_URL"])
    raise RuntimeError("DATABASE_URL not found in environment or .runtime/native/env.json")


async def _fetch_logos(slugs: list[str], concurrency: int = 80) -> tuple[dict[str, str], dict[int, int]]:
    sem = asyncio.Semaphore(concurrency)
    logos: dict[str, str] = {}
    status_counts: dict[int, int] = {}

    async with httpx.AsyncClient(
        timeout=10.0,
        follow_redirects=True,
        limits=httpx.Limits(max_connections=concurrency + 20, max_keepalive_connections=40),
        headers={"User-Agent": "Calibrate-LogoBackfill/1.0"},
    ) as client:
        async def fetch_one(slug: str) -> None:
            async with sem:
                try:
                    resp = await client.get(f"https://jobs.ashbyhq.com/{slug}")
                except httpx.HTTPError:
                    status_counts[-1] = status_counts.get(-1, 0) + 1
                    return
                status_counts[resp.status_code] = status_counts.get(resp.status_code, 0) + 1
                if resp.status_code == 200:
                    logo = extract_ashby_logo(resp.text)
                    if logo:
                        logos[slug] = logo

        await asyncio.gather(*(fetch_one(s) for s in slugs))

    return logos, status_counts


def main() -> None:
    db_url = _load_database_url()
    eng = sa.create_engine(db_url)
    with eng.connect() as conn:
        rows = conn.execute(
            sa.text(
                "SELECT DISTINCT company, job_url FROM jobs "
                "WHERE company_logo_url IS NULL AND job_url LIKE 'https://jobs.ashbyhq.com/%'"
            )
        ).fetchall()

    company_by_slug: dict[str, set[str]] = {}
    for company, job_url in rows:
        parts = urlparse(job_url).path.strip("/").split("/")
        if parts and parts[0]:
            company_by_slug.setdefault(parts[0], set()).add(company)

    slugs = sorted(company_by_slug)
    print(f"slugs_total={len(slugs)}")
    logos, status_counts = asyncio.run(_fetch_logos(slugs))
    print(f"logos_found={len(logos)} status_counts={status_counts}")

    updates: list[dict[str, str]] = []
    for slug, logo in logos.items():
        for company in company_by_slug.get(slug, ()):
            updates.append({"company": company, "logo": logo})

    jobs_updated = 0
    with eng.begin() as conn:
        for i in range(0, len(updates), 200):
            batch = updates[i : i + 200]
            res = conn.execute(
                sa.text("UPDATE jobs SET company_logo_url = :logo WHERE company = :company AND company_logo_url IS NULL"),
                batch,
            )
            if res.rowcount and res.rowcount > 0:
                jobs_updated += res.rowcount

    with eng.connect() as conn:
        stats = conn.execute(
            sa.text(
                "SELECT count(*), count(company_logo_url), count(DISTINCT company), "
                "count(DISTINCT CASE WHEN company_logo_url IS NOT NULL THEN company END) FROM jobs"
            )
        ).fetchone()
    print(f"jobs_updated={jobs_updated} final_stats={stats}")


if __name__ == "__main__":
    main()
