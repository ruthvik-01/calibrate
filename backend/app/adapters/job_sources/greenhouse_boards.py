"""Greenhouse public Job Board API job source adapter."""

from __future__ import annotations

import asyncio
import html
import re
from typing import Any

import httpx

# Only boards whose postings render the Greenhouse-hosted form at job-boards.greenhouse.io.
# Stripe, Coinbase, Databricks and MongoDB redirect to their own sites and are unsupported.
DEFAULT_GREENHOUSE_BOARDS: tuple[tuple[str, str], ...] = (
    ("discord", "Discord"),
    ("figma", "Figma"),
    ("cloudflare", "Cloudflare"),
    ("gitlab", "GitLab"),
    ("anthropic", "Anthropic"),
)

_TAG_RE = re.compile(r"<[^>]+>")
_SPACE_RE = re.compile(r"\s+")


def _strip_html(raw: str | None) -> str:
    if not raw:
        return ""
    unescaped = html.unescape(raw)
    text = _TAG_RE.sub(" ", unescaped)
    return _SPACE_RE.sub(" ", text).strip()


class GreenhouseBoardsAdapter:
    """Fetch active jobs from Greenhouse's public Job Board API."""

    def __init__(
        self,
        boards: list[tuple[str, str]] | None = None,
        *,
        max_per_board: int = 50,
        timeout: float = 20.0,
    ) -> None:
        self.boards = boards if boards is not None else list(DEFAULT_GREENHOUSE_BOARDS)
        self.max_per_board = max(1, int(max_per_board))
        self.timeout = timeout

    async def fetch_board(self, client: httpx.AsyncClient, token: str, company_name: str) -> list[dict[str, Any]]:
        url = f"https://boards-api.greenhouse.io/v1/boards/{token}/jobs"
        resp = await client.get(url, params={"content": "true"})
        if resp.status_code != 200:
            return []
        payload = resp.json()
        raw_jobs = payload.get("jobs") or []
        records: list[dict[str, Any]] = []
        for item in raw_jobs[: self.max_per_board]:
            job_id = item.get("id")
            title = (item.get("title") or "").strip()
            if not job_id or not title:
                continue
            loc = (item.get("location") or {}).get("name") or ""
            canonical_apply = f"https://job-boards.greenhouse.io/{token}/jobs/{job_id}"
            job_url = (item.get("absolute_url") or canonical_apply).strip()
            description = _strip_html(item.get("content"))
            records.append(
                {
                    "ats_id": f"{token}:{job_id}",
                    "title": title,
                    "company": company_name,
                    "location": loc.strip() or None,
                    "url": job_url,
                    "apply_url": canonical_apply,
                    "posted_at": item.get("updated_at") or item.get("first_published"),
                    "is_remote": "remote" in loc.lower(),
                    "description": description or f"{title} at {company_name}",
                }
            )
        return records

    async def fetch_all(self) -> list[dict[str, Any]]:
        async with httpx.AsyncClient(
            timeout=self.timeout,
            follow_redirects=True,
            headers={"User-Agent": "Calibrate-GreenhouseImporter/1.0"},
        ) as client:
            tasks = [self.fetch_board(client, token, name) for token, name in self.boards]
            results = await asyncio.gather(*tasks, return_exceptions=True)
        merged: list[dict[str, Any]] = []
        seen: set[str] = set()
        for res in results:
            if isinstance(res, Exception):
                continue
            for rec in res:
                key = rec["ats_id"]
                if key not in seen:
                    seen.add(key)
                    merged.append(rec)
        return merged
