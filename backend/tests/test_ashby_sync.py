"""Tests for live Ashby-only API ingestion and pruning of non-working ATS jobs."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy import select

from app.adapters.job_sources.ashby_api import AshbyAPIAdapter, load_ashby_orgs
from app.models.job import Job
from app.services import ashby_sync, job_ingestion
from support import auth_headers, job_row, write_jobs_csv


def test_load_ashby_orgs_preserves_encoded_slug_and_deduplicates(tmp_path):
    csv_file = tmp_path / "orgs.csv"
    csv_file.write_text(
        "name,slug,url\n"
        "A1 Garage,a1 garage,https://jobs.ashbyhq.com/A1%20Garage\n"
        "A1 Dup,a1 garage,https://jobs.ashbyhq.com/A1%20Garage\n"
        "Blitzy,blitzy,https://jobs.ashbyhq.com/blitzy\n",
        encoding="utf-8",
    )
    orgs = load_ashby_orgs(csv_file)
    assert orgs == [("A1%20Garage", "A1 Garage"), ("blitzy", "Blitzy")]


@pytest.mark.asyncio
async def test_ashby_api_adapter_filters_unlisted_and_external_apply_urls():
    payload = {
        "jobs": [
            {
                "id": "live-1",
                "title": "Software Engineer",
                "location": "Bengaluru, India",
                "isListed": True,
                "isRemote": False,
                "employmentType": "FullTime",
                "jobUrl": "https://jobs.ashbyhq.com/blitzy/live-1",
                "applyUrl": "https://jobs.ashbyhq.com/blitzy/live-1/application",
                "descriptionPlain": "Python and TypeScript.",
                "compensation": {"compensationTierSummary": "$150K - $180K"},
            },
            {
                "id": "unlisted-2",
                "title": "Secret Role",
                "isListed": False,
                "jobUrl": "https://jobs.ashbyhq.com/blitzy/unlisted-2",
                "applyUrl": "https://jobs.ashbyhq.com/blitzy/unlisted-2/application",
            },
            {
                "id": "external-3",
                "title": "External Apply Role",
                "isListed": True,
                "jobUrl": "https://jobs.ashbyhq.com/blitzy/external-3",
                "applyUrl": "https://company.example.com/apply",
            },
        ]
    }
    resp_ok = MagicMock(status_code=200)
    resp_ok.json.return_value = payload
    resp_404 = MagicMock(status_code=404)

    mock_client = AsyncMock()
    mock_client.get.side_effect = [resp_ok, resp_404]

    adapter = AshbyAPIAdapter(orgs=[("blitzy", "Blitzy"), ("dead-org", "Dead Org")], concurrency=1)
    assert await adapter.fetch_board(mock_client, "blitzy", "Blitzy") == (
        "ok",
        [
            {
                "ats_type": "ashby",
                "ats_id": "live-1",
                "title": "Software Engineer",
                "company": "Blitzy",
                "location": "Bengaluru, India",
                "url": "https://jobs.ashbyhq.com/blitzy/live-1",
                "apply_url": "https://jobs.ashbyhq.com/blitzy/live-1/application",
                "posted_at": None,
                "is_remote": False,
                "employment_type": "FullTime",
                "department": None,
                "team": None,
                "salary_summary": "$150K - $180K",
                "description": "Python and TypeScript.",
                "raw": payload["jobs"][0],
            }
        ],
    )
    assert await adapter.fetch_board(mock_client, "dead-org", "Dead Org") == ("404", [])


@pytest.mark.asyncio
async def test_sync_live_ashby_jobs_removes_dead_and_non_working_while_keeping_app_refs(client, session, tmp_path):
    # Seed: 1 live Ashby job, 1 dead Ashby job (no app), 1 dead Ashby job (with app),
    # and 1 Greenhouse + 1 CityHub job.
    await job_ingestion.ingest_dataset(
        session,
        path=str(
            write_jobs_csv(
                tmp_path / "seed.csv",
                [
                    job_row(
                        ats_id="live-1",
                        title="Live Engineer",
                        company="Blitzy",
                        url="https://jobs.ashbyhq.com/blitzy/live-1",
                        apply_url="https://jobs.ashbyhq.com/blitzy/live-1/application",
                    ),
                    job_row(
                        ats_id="dead-unreferenced",
                        title="Dead Engineer",
                        company="Turnkey",
                        url="https://jobs.ashbyhq.com/turnkey/dead-unreferenced",
                        apply_url="https://jobs.ashbyhq.com/turnkey/dead-unreferenced/application",
                    ),
                    job_row(
                        ats_id="dead-with-app",
                        title="Applied Dead Role",
                        company="OldCorp",
                        url="https://jobs.ashbyhq.com/oldcorp/dead-with-app",
                        apply_url="https://jobs.ashbyhq.com/oldcorp/dead-with-app/application",
                    ),
                ],
            )
        ),
    )
    await job_ingestion.ingest_records(
        session,
        source_name="greenhouse-boards",
        source_type="greenhouse",
        base_url="https://boards-api.greenhouse.io",
        records=[
            {
                "ats_id": "gitlab:1",
                "title": "GH Role",
                "company": "GitLab",
                "url": "https://job-boards.greenhouse.io/gitlab/jobs/1",
                "apply_url": "https://job-boards.greenhouse.io/gitlab/jobs/1",
            }
        ],
    )
    applied_dead = (
        await session.execute(select(Job).where(Job.external_id == "ashby:dead-with-app"))
    ).scalar_one()
    headers = await auth_headers(client)
    resp = await client.post(
        "/api/v1/applications",
        headers={**headers, "Idempotency-Key": "ashby-sync-ref"},
        json={"job_id": str(applied_dead.id)},
    )
    assert resp.status_code == 201

    fake_adapter = SimpleNamespace(
        name="stapply",
        source_type="dataset",
        base_url="https://api.ashbyhq.com/posting-api",
        last_stats={"orgs_total": 2, "orgs_ok": 2, "orgs_404": 0, "orgs_error": 0, "jobs_fetched": 2},
        fetch=AsyncMock(
            return_value=[
                {
                    "ats_type": "ashby",
                    "ats_id": "live-1",
                    "title": "Live Engineer",
                    "company": "Blitzy",
                    "url": "https://jobs.ashbyhq.com/blitzy/live-1",
                    "apply_url": "https://jobs.ashbyhq.com/blitzy/live-1/application",
                    "description": "Updated live role.",
                },
                {
                    "ats_type": "ashby",
                    "ats_id": "new-2",
                    "title": "New Ashby Role",
                    "company": "Cyberhaven",
                    "url": "https://jobs.ashbyhq.com/cyberhaven/new-2",
                    "apply_url": "https://jobs.ashbyhq.com/cyberhaven/new-2/application",
                    "description": "Brand new open role.",
                },
            ]
        ),
    )

    res = await ashby_sync.sync_live_ashby_jobs(session, adapter=fake_adapter)
    assert res.deleted_non_working == 1
    assert res.deleted_dead_ashby == 1
    assert res.closed_dead_ashby == 1

    remaining = (await session.execute(select(Job.external_id, Job.availability_status))).all()
    by_ext = dict(remaining)
    assert set(by_ext) == {"ashby:live-1", "ashby:new-2", "ashby:dead-with-app"}
    assert by_ext["ashby:live-1"] == ""
    assert by_ext["ashby:new-2"] == ""
    assert by_ext["ashby:dead-with-app"] == "closed"


@pytest.mark.asyncio
async def test_ashby_api_adapter_fetches_company_logo_when_enabled():
    from unittest.mock import AsyncMock, MagicMock
    from app.adapters.job_sources.ashby_api import AshbyAPIAdapter

    board_resp = MagicMock(status_code=200)
    board_resp.json.return_value = {
        "jobs": [{
            "id": "job-1",
            "title": "Engineer",
            "isListed": True,
            "jobUrl": "https://jobs.ashbyhq.com/0g/job-1",
            "applyUrl": "https://jobs.ashbyhq.com/0g/job-1/application",
        }]
    }
    html_resp = MagicMock(
        status_code=200,
        text='<script>window.__appData = {"organization":{"theme":{"logoSquareImageUrl":"https://cdn.example.com/0g.png"}}};</script>',
    )
    mock_client = AsyncMock()
    mock_client.get.side_effect = [board_resp, html_resp]

    adapter = AshbyAPIAdapter(orgs=[("0g", "0g Labs")], concurrency=1, fetch_logos=True)
    status, recs = await adapter.fetch_board(mock_client, "0g", "0g Labs")
    assert status == "ok" and len(recs) == 1
    assert recs[0]["company_logo_url"] == "https://cdn.example.com/0g.png"
