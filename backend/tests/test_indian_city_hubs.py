"""Unit and ingestion tests for IndianCityHubsAdapter."""

from __future__ import annotations

import json

import httpx
import pytest
from sqlalchemy import select

from app.adapters.job_sources.indian_city_hubs import CITY_HUBS, IndianCityHubsAdapter
from app.models.job import Job
from app.services.job_ingestion import ingest_adapter


def test_all_six_city_hubs_configured():
    domains = {h.domain for h in CITY_HUBS}
    assert domains == {
        "jobsinblr.in",
        "jobsindelhi.in",
        "jobsinbombay.in",
        "hydjobs.in",
        "jobsinchennai.in",
        "jobsingurugram.in",
    }


def _mock_transport(with_details: bool = False) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        host = request.url.host
        path = request.url.path
        page = int(request.url.params.get("page", "1"))

        if path.endswith("/public") and with_details:
            job_id = path.split("/")[-2]
            if job_id == "999":
                return httpx.Response(200, json={"job": {"id": "999", "softDeleted": True}})
            return httpx.Response(
                200,
                json={
                    "job": {
                        "id": job_id,
                        "title": "Backend Python Engineer",
                        "slug": "backend-python-engineer",
                        "description": "<p>Build FastAPI services with Postgres.</p>",
                        "workMode": "remote",
                        "employmentType": "fulltime",
                        "minExperience": 2,
                        "maxExperience": 5,
                        "metadataPostedAt": "2026-12-15T00:00:00.000Z",
                        "applyLinks": [
                            {
                                "link": "https://boards.example.com/apply/101?utm_source=jobsinblr&ref=hub",
                                "title": "company",
                            }
                        ],
                        "skillLabels": ["Postgres", "FastAPI"],
                        "locations": [{"city": "Bengaluru", "state": "Karnataka", "country": "India"}],
                        "company": {"name": "Acme Tech", "logo": "https://cdn.example.com/logo.png"},
                        "softDeleted": False,
                    }
                },
            )

        if host == "jobsindelhi.in" and path == "/api/v1/jobs/hubs/jobs-in-delhi-ncr/jobs":
            if page == 1:
                return httpx.Response(
                    200,
                    json={
                        "page": 1,
                        "pages": 2,
                        "jobs": [
                            {
                                "id": "101",
                                "title": "Backend Python Engineer",
                                "slug": "backend-python-engineer",
                                "company": "Acme Tech",
                                "location": "Delhi",
                                "postedAt": "2026-12-15T00:00:00.000Z",
                                "workMode": "hybrid",
                                "expMin": 2,
                                "expMax": 5,
                                "skills": ["Python", "Postgres"],
                                "snippet": "Build APIs",
                            },
                            {
                                "id": "999",
                                "title": "Deleted Role",
                                "slug": "deleted-role",
                                "company": "Gone Co",
                                "location": "Noida",
                            },
                        ],
                    },
                )
            if page == 2:
                return httpx.Response(
                    200,
                    json={
                        "page": 2,
                        "pages": 2,
                        "jobs": [
                            {
                                "id": "102",
                                "title": "Frontend React Developer",
                                "slug": "frontend-react-developer",
                                "company": "Beta Labs",
                                "location": "Noida",
                                "workMode": "onsite",
                                "skills": ["React", "TypeScript"],
                                "snippet": "Build UI",
                            }
                        ],
                    },
                )

        if host == "jobsingurugram.in" and path == "/api/v1/jobs/hubs/jobs-in-gurgaon/jobs":
            if page == 1:
                return httpx.Response(
                    200,
                    json={
                        "page": 1,
                        "pages": 1,
                        "jobs": [
                            # Duplicate of id=101 across hubs; must dedupe
                            {
                                "id": "101",
                                "title": "Backend Python Engineer",
                                "slug": "backend-python-engineer",
                                "company": "Acme Tech",
                                "location": "Gurugram",
                            },
                            {
                                "id": "201",
                                "title": "ML Engineer",
                                "slug": "ml-engineer",
                                "company": "Gamma AI",
                                "location": "Gurugram",
                                "workMode": "remote",
                                "expMin": 1,
                                "expMax": 3,
                                "skills": ["PyTorch"],
                                "snippet": "Train models",
                            },
                        ],
                    },
                )

        return httpx.Response(404, json={"error": "not found"})

    return httpx.MockTransport(handler)


@pytest.mark.asyncio
async def test_fetch_pagination_dedupe_and_details():
    adapter = IndianCityHubsAdapter(
        cities=["delhi-ncr", "gurgaon"],
        max_pages_per_hub=5,
        fetch_details=True,
        transport=_mock_transport(with_details=True),
    )
    records = await adapter.fetch()

    # 999 was softDeleted; 101 was deduped across delhi-ncr + gurgaon -> 101, 102, 201 remain.
    ids = [r["ats_id"] for r in records]
    assert ids == ["101", "102", "201"]

    first = records[0]
    assert first["url"] == "https://jobsindelhi.in/job/101/backend-python-engineer"
    assert first["apply_url"] == "https://boards.example.com/apply/101?ref=hub"
    assert first["is_remote"] is True
    assert first["experience_requirement"] == {"min_years": 2, "max_years": 5}
    assert first["raw"]["hubs_seen"] == ["delhi-ncr", "gurgaon"]


@pytest.mark.asyncio
async def test_ingest_adapter_is_idempotent(session):
    adapter = IndianCityHubsAdapter(
        cities=["delhi-ncr", "gurgaon"],
        max_pages_per_hub=5,
        fetch_details=False,
        transport=_mock_transport(with_details=False),
    )
    first = await ingest_adapter(session, adapter)
    assert first.inserted == 4
    assert first.updated == 0
    assert first.rejected == 0

    second = await ingest_adapter(session, adapter)
    assert second.inserted == 0
    assert second.updated == 0
    assert second.unchanged == 4

    rows = (await session.execute(select(Job).where(Job.ats == "cityhub"))).scalars().all()
    assert len(rows) == 4
    by_ext = {row.external_id: row for row in rows}
    assert "postgresql" in (by_ext["cityhub:101"].required_skills or [])
    assert by_ext["cityhub:101"].experience_requirement == {"min_years": 2, "max_years": 5}
    assert by_ext["cityhub:201"].job_url == "https://jobsingurugram.in/job/201/ml-engineer"
