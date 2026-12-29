"""Ashby Posting API adapter for live, hosted Ashby job ingestion."""

from __future__ import annotations

import asyncio
import csv
import html
import json
import re
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx

from app.adapters.job_sources.base import JobSourceAdapter

_ASHBY_HOST = "jobs.ashbyhq.com"
_ASHBY_SEGMENT_RE = re.compile(r"^[a-zA-Z0-9_-]+$")
_TEST_COMPANIES = frozenset({"reteam", "test", "demo", "example"})
_FAULTY_TITLE_RE = re.compile(
    r"(^|\s)(test job|test role|dummy|placeholder|do not apply)(\s|$)",
    re.IGNORECASE,
)
_BARE_URL_RE = re.compile(r"^https?://\S+$", re.IGNORECASE)
_FAULTY_DESC_RE = re.compile(
    r"TEST BOARD|example public job posting|WE ARE NOT ACCEPTING ANY ADDITIONAL CANDIDATES|"
    r"no longer accepting applications|position has been filled|this role is closed",
    re.IGNORECASE,
)
_TAG_RE = re.compile(r"<[^>]+>")
_SPACE_RE = re.compile(r"\s+")
_APP_DATA_RE = re.compile(r"window\.__appData\s*=\s*(\{.*?\});", re.DOTALL)


def is_supported_ashby_url(url: str | None) -> bool:
    """Match AshbyAdapter.check_url exactly (HTTPS jobs.ashbyhq.com/<org>/<job_id>[/application])."""
    if not url or not isinstance(url, str):
        return False
    try:
        parts = urlparse(url)
        port = parts.port
    except ValueError:
        return False
    if parts.scheme != "https" or parts.hostname != _ASHBY_HOST or port not in {None, 443}:
        return False
    if parts.username or parts.password:
        return False
    path = parts.path.strip("/").split("/")
    if len(path) not in {2, 3}:
        return False
    if any(not _ASHBY_SEGMENT_RE.fullmatch(part) for part in path):
        return False
    if len(path) == 3 and path[-1] != "application":
        return False
    return True


def is_faulty_job(title: str | None, company: str | None, description: str | None) -> bool:
    """Return True for test, placeholder, empty, bare-URL, or closed-in-text postings."""
    if not title or not title.strip() or not company or not company.strip():
        return True
    if company.strip().casefold() in _TEST_COMPANIES:
        return True
    if _FAULTY_TITLE_RE.search(title):
        return True
    if not description:
        return True
    desc = description.strip()
    if len(desc) < 15:
        return True
    if _BARE_URL_RE.fullmatch(desc):
        return True
    if _FAULTY_DESC_RE.search(desc):
        return True
    return False


def extract_ashby_logo(html_text: str) -> str | None:
    """Extract a company logo URL from a hosted Ashby job board page."""
    match = _APP_DATA_RE.search(html_text)
    if not match:
        return None
    try:
        data = json.loads(match.group(1))
    except (ValueError, TypeError):
        return None
    org = data.get("organization") or {}
    theme = org.get("theme") or {}
    for key in ("logoSquareImageUrl", "logoWordmarkImageUrl"):
        candidate = theme.get(key)
        if isinstance(candidate, str) and candidate.strip().startswith("https://"):
            return candidate.strip()
    website = org.get("publicWebsite")
    if isinstance(website, str) and website.strip():
        parsed = urlparse(website.strip())
        if parsed.scheme in {"http", "https"} and parsed.hostname:
            return f"https://www.google.com/s2/favicons?domain={parsed.hostname}&sz=128"
    return None


def _strip_html(raw: str | None) -> str:
    if not raw:
        return ""
    text = _TAG_RE.sub(" ", html.unescape(raw))
    return _SPACE_RE.sub(" ", text).strip()


def load_ashby_orgs(path: str | Path) -> list[tuple[str, str]]:
    """Load unique (encoded_org_slug, company_name) pairs from the Stapply CSV."""
    csv_path = Path(path)
    if not csv_path.is_file():
        return []
    orgs: list[tuple[str, str]] = []
    seen: set[str] = set()
    with csv_path.open("r", encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            url = (row.get("url") or "").strip()
            slug = urlparse(url).path.strip("/") if url else (row.get("slug") or "").strip()
            if not slug:
                continue
            key = slug.casefold()
            if key in seen:
                continue
            seen.add(key)
            name = (row.get("name") or "").strip() or slug.replace("-", " ").title()
            orgs.append((slug, name))
    return orgs


class AshbyAPIAdapter(JobSourceAdapter):
    """Fetch currently open, hosted Ashby jobs via Ashby's public Posting API."""

    name = "stapply"
    source_type = "dataset"
    base_url = "https://api.ashbyhq.com/posting-api"

    def __init__(
        self,
        orgs: list[tuple[str, str]] | None = None,
        *,
        companies_path: str | Path = "data/stapply-ashby-companies-2026-09-15.csv",
        concurrency: int = 60,
        timeout: float = 12.0,
        fetch_logos: bool = False,
    ) -> None:
        self.orgs = orgs if orgs is not None else load_ashby_orgs(companies_path)
        self.concurrency = max(1, int(concurrency))
        self.timeout = timeout
        self.fetch_logos = fetch_logos
        self.last_stats: dict[str, int] = {
            "orgs_total": len(self.orgs),
            "orgs_ok": 0,
            "orgs_404": 0,
            "orgs_error": 0,
            "jobs_fetched": 0,
        }

    def _to_record(
        self,
        company: str,
        job: dict[str, Any],
        logo_url: str | None = None,
    ) -> dict[str, Any] | None:
        if job.get("isListed") is False:
            return None
        job_id = str(job.get("id") or "").strip()
        title = (job.get("title") or "").strip()
        apply_url = (job.get("applyUrl") or "").strip()
        job_url = (job.get("jobUrl") or "").strip()
        if not job_id or not title or not job_url:
            return None
        # Only collect postings whose apply URL matches our hosted Ashby adapter.
        if not is_supported_ashby_url(apply_url):
            return None
        comp = job.get("compensation") or {}
        salary_summary = comp.get("compensationTierSummary") or comp.get("scrapeableCompensationSalarySummary")
        description = (job.get("descriptionPlain") or "").strip() or _strip_html(job.get("descriptionHtml"))
        final_description = description or f"{title} at {company}"
        if is_faulty_job(title, company, final_description):
            return None
        record: dict[str, Any] = {
            "ats_type": "ashby",
            "ats_id": job_id,
            "title": title,
            "company": company,
            "location": (job.get("location") or "").strip() or None,
            "url": job_url,
            "apply_url": apply_url,
            "posted_at": job.get("publishedAt"),
            "is_remote": job.get("isRemote"),
            "employment_type": job.get("employmentType"),
            "department": job.get("department"),
            "team": job.get("team"),
            "salary_summary": salary_summary,
            "description": final_description,
            "raw": job,
        }
        if logo_url:
            record["company_logo_url"] = logo_url
        return record

    async def fetch_board_logo(self, client: httpx.AsyncClient, slug: str) -> str | None:
        try:
            resp = await client.get(f"https://{_ASHBY_HOST}/{slug}")
        except httpx.HTTPError:
            return None
        if resp.status_code != 200:
            return None
        return extract_ashby_logo(resp.text)

    async def fetch_board(self, client: httpx.AsyncClient, slug: str, company: str) -> tuple[str, list[dict[str, Any]]]:
        url = f"{self.base_url}/job-board/{slug}"
        try:
            resp = await client.get(url, params={"includeCompensation": "true"})
        except httpx.HTTPError:
            return ("error", [])
        if resp.status_code == 404:
            return ("404", [])
        if resp.status_code != 200:
            return ("error", [])
        try:
            payload = resp.json()
        except ValueError:
            return ("error", [])
        raw_jobs = [item for item in (payload.get("jobs") or []) if isinstance(item, dict)]
        records = [rec for item in raw_jobs if (rec := self._to_record(company, item)) is not None]
        if records and self.fetch_logos:
            logo_url = await self.fetch_board_logo(client, slug)
            if logo_url:
                for rec in records:
                    rec["company_logo_url"] = logo_url
        return ("ok", records)

    async def fetch(self) -> list[dict[str, Any]]:
        stats = {
            "orgs_total": len(self.orgs),
            "orgs_ok": 0,
            "orgs_404": 0,
            "orgs_error": 0,
            "jobs_fetched": 0,
        }
        if not self.orgs:
            self.last_stats = stats
            return []

        sem = asyncio.Semaphore(self.concurrency)
        async with httpx.AsyncClient(
            timeout=self.timeout,
            follow_redirects=True,
            limits=httpx.Limits(max_connections=self.concurrency + 20, max_keepalive_connections=min(40, self.concurrency)),
            headers={"User-Agent": "Calibrate-AshbySync/1.0"},
        ) as client:
            async def run_one(slug: str, company: str) -> tuple[str, list[dict[str, Any]]]:
                async with sem:
                    return await self.fetch_board(client, slug, company)

            results = await asyncio.gather(*(run_one(slug, company) for slug, company in self.orgs))

        merged: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        for status, recs in results:
            if status == "ok":
                stats["orgs_ok"] += 1
            elif status == "404":
                stats["orgs_404"] += 1
            else:
                stats["orgs_error"] += 1
            for rec in recs:
                key = rec["ats_id"]
                if key not in seen_ids:
                    seen_ids.add(key)
                    merged.append(rec)
        stats["jobs_fetched"] = len(merged)
        self.last_stats = stats
        return merged
