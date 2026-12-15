"""Indian city job hubs adapter (jobsinblr.in, jobsindelhi.in, etc.).

All six city boards share the same public JSON API:
- List:   GET https://{domain}/api/v1/jobs/hubs/{hub}/jobs?page={page}&limit={limit}
- Detail: GET https://{domain}/api/v1/jobs/{id}/public
- Page:   https://{domain}/job/{id}/{slug}
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from typing import Any, Sequence

import httpx

from app.services.url_utils import strip_utm

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class CityHub:
    key: str
    domain: str
    hub: str
    city_name: str


CITY_HUBS: tuple[CityHub, ...] = (
    CityHub(key="bangalore", domain="jobsinblr.in", hub="jobs-in-bangalore", city_name="Bengaluru"),
    CityHub(key="delhi-ncr", domain="jobsindelhi.in", hub="jobs-in-delhi-ncr", city_name="Delhi NCR"),
    CityHub(key="mumbai", domain="jobsinbombay.in", hub="jobs-in-mumbai", city_name="Mumbai"),
    CityHub(key="hyderabad", domain="hydjobs.in", hub="jobs-in-hyderabad", city_name="Hyderabad"),
    CityHub(key="chennai", domain="jobsinchennai.in", hub="jobs-in-chennai", city_name="Chennai"),
    CityHub(key="gurgaon", domain="jobsingurugram.in", hub="jobs-in-gurgaon", city_name="Gurugram"),
)

CITY_HUB_BY_KEY: dict[str, CityHub] = {hub.key: hub for hub in CITY_HUBS}

_DEFAULT_HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; CalibrateJobImporter/1.0)",
    "Accept": "application/json",
}


def _select_hubs(cities: Sequence[str] | None) -> list[CityHub]:
    if not cities:
        return list(CITY_HUBS)
    selected: list[CityHub] = []
    seen: set[str] = set()
    for raw_key in cities:
        key = raw_key.strip().lower()
        if not key:
            continue
        hub = CITY_HUB_BY_KEY.get(key)
        if hub is None:
            valid = ", ".join(CITY_HUB_BY_KEY)
            raise ValueError(f"Unknown city hub {raw_key!r}. Valid choices: {valid}")
        if hub.key not in seen:
            seen.add(hub.key)
            selected.append(hub)
    if not selected:
        raise ValueError("At least one city hub must be selected.")
    return selected


def _format_experience(exp_min: Any, exp_max: Any) -> dict[str, int | float] | None:
    req: dict[str, int | float] = {}
    for key, val in (("min_years", exp_min), ("max_years", exp_max)):
        if isinstance(val, (int, float)) and not isinstance(val, bool) and val >= 0:
            req[key] = int(val) if float(val).is_integer() else float(val)
    return req or None


def _format_locations(item: dict[str, Any], detail: dict[str, Any] | None) -> str | None:
    if detail and isinstance(detail.get("locations"), list):
        parts: list[str] = []
        for loc in detail["locations"]:
            if not isinstance(loc, dict):
                continue
            pieces = [str(loc[k]).strip() for k in ("city", "state", "country") if loc.get(k)]
            if pieces:
                parts.append(", ".join(pieces))
        if parts:
            return " | ".join(dict.fromkeys(parts))
    loc = item.get("location")
    return str(loc).strip() if loc else None


def _pick_apply_url(detail: dict[str, Any] | None) -> str | None:
    if not detail:
        return None
    links = detail.get("applyLinks")
    if not isinstance(links, list):
        return None
    for entry in links:
        if isinstance(entry, dict) and entry.get("link"):
            return strip_utm(str(entry["link"]).strip())
    return None


def _to_record(hub: CityHub, item: dict[str, Any], detail: dict[str, Any] | None, hubs_seen: list[str]) -> dict[str, Any]:
    job_id = str(item["id"]).strip()
    slug = str((detail or item).get("slug") or "job").strip("/") or "job"
    company_obj = detail.get("company") if isinstance(detail, dict) else None
    company = (
        (company_obj.get("name") if isinstance(company_obj, dict) else None)
        or item.get("company")
    )
    logo = (
        (company_obj.get("logo") if isinstance(company_obj, dict) else None)
        or item.get("companyLogo")
    )
    work_mode = (detail or item).get("workMode")
    skills = (
        (detail.get("skillLabels") if isinstance(detail, dict) and detail.get("skillLabels") else None)
        or item.get("skills")
        or []
    )
    exp_min = detail.get("minExperience") if detail and detail.get("minExperience") is not None else item.get("expMin")
    exp_max = detail.get("maxExperience") if detail and detail.get("maxExperience") is not None else item.get("expMax")
    description = (
        detail.get("description")
        if isinstance(detail, dict) and detail.get("description")
        else item.get("snippet")
    )
    posted_at = (
        detail.get("metadataPostedAt")
        if isinstance(detail, dict) and detail.get("metadataPostedAt")
        else item.get("postedAt")
    )

    raw_payload: dict[str, Any] = {
        **item,
        "source_domain": hub.domain,
        "source_hub": hub.hub,
        "hubs_seen": hubs_seen,
    }
    if detail is not None:
        raw_payload["detail"] = detail

    return {
        "ats_type": "cityhub",
        "ats_id": job_id,
        "title": item.get("title"),
        "company": company,
        "url": f"https://{hub.domain}/job/{job_id}/{slug}",
        "apply_url": _pick_apply_url(detail),
        "location": _format_locations(item, detail),
        "description": description,
        "company_logo_url": logo,
        "posted_at": posted_at,
        "is_remote": str(work_mode or "").strip().lower() == "remote",
        "employment_type": detail.get("employmentType") if isinstance(detail, dict) else None,
        "salary_min": (detail or item).get("salaryMin"),
        "salary_max": (detail or item).get("salaryMax"),
        "experience_requirement": _format_experience(exp_min, exp_max),
        "skills": list(skills) if isinstance(skills, list) else [],
        "raw": raw_payload,
    }


class IndianCityHubsAdapter:
    """Fetches jobs from the six Indian city job hubs."""

    name: str = "indian_city_hubs"
    source_type: str = "api"
    base_url: str | None = "https://jobsinblr.in"

    def __init__(
        self,
        *,
        cities: Sequence[str] | None = None,
        max_pages_per_hub: int = 5,
        page_size: int = 100,
        fetch_details: bool = False,
        detail_concurrency: int = 8,
        timeout: float = 20.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.hubs = _select_hubs(cities)
        self.max_pages_per_hub = max(0, int(max_pages_per_hub))
        self.page_size = max(1, min(100, int(page_size)))
        self.fetch_details = fetch_details
        self.detail_concurrency = max(1, int(detail_concurrency))
        self.timeout = timeout
        self.transport = transport

    async def _fetch_hub_pages(
        self,
        client: httpx.AsyncClient,
        hub: CityHub,
    ) -> list[dict[str, Any]]:
        collected: list[dict[str, Any]] = []
        page = 1
        while True:
            if self.max_pages_per_hub > 0 and page > self.max_pages_per_hub:
                break
            url = f"https://{hub.domain}/api/v1/jobs/hubs/{hub.hub}/jobs"
            resp = await client.get(url, params={"page": page, "limit": self.page_size})
            if resp.status_code == 404:
                break
            resp.raise_for_status()
            payload = resp.json()
            jobs = payload.get("jobs") or []
            if not jobs:
                break
            collected.extend(jobs)
            total_pages = int(payload.get("pages") or 0)
            if total_pages and page >= total_pages:
                break
            page += 1
        return collected

    async def _fetch_detail(
        self,
        client: httpx.AsyncClient,
        sem: asyncio.Semaphore,
        hub: CityHub,
        job_id: str,
    ) -> dict[str, Any] | None:
        url = f"https://{hub.domain}/api/v1/jobs/{job_id}/public"
        async with sem:
            resp = await client.get(url)
        if resp.status_code in (404, 410):
            return None
        resp.raise_for_status()
        data = resp.json()
        job = data.get("job", data) if isinstance(data, dict) else None
        return job if isinstance(job, dict) else None

    async def fetch(self) -> list[dict[str, Any]]:
        client_kwargs: dict[str, Any] = {
            "follow_redirects": True,
            "timeout": self.timeout,
            "headers": _DEFAULT_HEADERS,
        }
        if self.transport is not None:
            client_kwargs["transport"] = self.transport

        deduped: dict[str, tuple[CityHub, dict[str, Any], list[str]]] = {}
        async with httpx.AsyncClient(**client_kwargs) as client:
            for hub in self.hubs:
                items = await self._fetch_hub_pages(client, hub)
                for item in items:
                    job_id = str(item.get("id") or "").strip()
                    if not job_id:
                        continue
                    existing = deduped.get(job_id)
                    if existing is None:
                        deduped[job_id] = (hub, item, [hub.key])
                    elif hub.key not in existing[2]:
                        existing[2].append(hub.key)

            details: dict[str, dict[str, Any] | None] = {}
            if self.fetch_details and deduped:
                sem = asyncio.Semaphore(self.detail_concurrency)
                job_ids = list(deduped.keys())
                results = await asyncio.gather(
                    *(
                        self._fetch_detail(client, sem, deduped[jid][0], jid)
                        for jid in job_ids
                    )
                )
                details = dict(zip(job_ids, results))

        records: list[dict[str, Any]] = []
        for jid, (hub, item, hubs_seen) in deduped.items():
            detail = details.get(jid)
            if detail is not None and detail.get("softDeleted"):
                continue
            records.append(_to_record(hub, item, detail, hubs_seen))
        return records
