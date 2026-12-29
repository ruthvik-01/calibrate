"""Tests for unsupported Ashby URL and faulty/test job filtering."""

from __future__ import annotations

import pytest
from sqlalchemy import select

from app.models.application import Application
from app.models.job import Job
from app.services import ashby_sync, job_ingestion
from support import auth_headers, job_row, write_jobs_csv


@pytest.mark.parametrize(
    "url,expected",
    [
        ("https://jobs.ashbyhq.com/blitzy/12345678-1234-1234-1234-1234567890ab", True),
        ("https://jobs.ashbyhq.com/blitzy/12345678-1234-1234-1234-1234567890ab/application", True),
        ("https://jobs.ashbyhq.com/my_org-1/job_id-2/application?source=test", True),
        ("https://jobs.ashbyhq.com/mem.ai/12345678-1234-1234-1234-1234567890ab/application", False),
        ("https://jobs.ashbyhq.com/Hippocratic%20AI/12345678-1234-1234-1234-1234567890ab/application", False),
        ("https://jobs.ashbyhq.com/blitzy", False),
        ("https://jobs.ashbyhq.com/blitzy/job-1/extra", False),
        ("http://jobs.ashbyhq.com/blitzy/job-1/application", False),
        ("https://boards.greenhouse.io/acme/jobs/12345", False),
        ("https://user:pass@jobs.ashbyhq.com/blitzy/job-1/application", False),
        ("https://jobs.ashbyhq.com:8443/blitzy/job-1/application", False),
        (None, False),
        ("", False),
    ],
)
def test_is_supported_ashby_url(url, expected):
    assert ashby_sync.is_supported_ashby_url(url) is expected


@pytest.mark.parametrize(
    "title,company,description,expected",
    [
        ("Software Engineer", "Blitzy", "Python and TypeScript.", False),
        (
            "Backend Engineer",
            "Acme Corp",
            "Build distributed backend services in Python, FastAPI, and PostgreSQL.",
            False,
        ),
        ("", "Acme", "Valid long description for a real engineering role.", True),
        ("Software Engineer", "  ", "Valid long description for a real engineering role.", True),
        ("Backend Engineer", "Reteam", "Valid long description for a real engineering role.", True),
        ("Backend Engineer", "test", "Valid long description for a real engineering role.", True),
        ("Backend Engineer", "Demo", "Valid long description for a real engineering role.", True),
        ("Backend Engineer", "Example", "Valid long description for a real engineering role.", True),
        ("Test Job Name", "Acme", "Valid long description for a real engineering role.", True),
        ("test job", "Acme", "Valid long description for a real engineering role.", True),
        ("Dummy Engineer", "Acme", "Valid long description for a real engineering role.", True),
        ("Placeholder Role", "Acme", "Valid long description for a real engineering role.", True),
        ("Do Not Apply Engineer", "Acme", "Valid long description for a real engineering role.", True),
        ("Software Engineer", "Acme", None, True),
        ("Software Engineer", "Acme", "cool stuff", True),
        ("Software Engineer", "Acme", "https://example.com/careers", True),
        ("Software Engineer", "Acme", "TEST BOARD\n\nSome real text here for testing.", True),
        ("Software Engineer", "Acme", "this is an example public job posting!", True),
        (
            "AI Trainer",
            "10x Team",
            "IMPORTANT: WE ARE NOT ACCEPTING ANY ADDITIONAL CANDIDATES AT THIS TIME.",
            True,
        ),
        ("Software Engineer", "Acme", "Sorry, we are no longer accepting applications.", True),
        ("Software Engineer", "Acme", "This position has been filled.", True),
        ("Software Engineer", "Acme", "Note: this role is closed.", True),
    ],
)
def test_is_faulty_job(title, company, description, expected):
    assert ashby_sync.is_faulty_job(title, company, description) is expected


@pytest.mark.asyncio
async def test_prune_non_working_jobs_deletes_unreferenced_and_closes_referenced(client, session, tmp_path):
    await job_ingestion.ingest_dataset(
        session,
        path=str(
            write_jobs_csv(
                tmp_path / "seed.csv",
                [
                    job_row(
                        ats_id="clean-1",
                        title="Backend Engineer",
                        company="Blitzy",
                        url="https://jobs.ashbyhq.com/blitzy/clean-1",
                        apply_url="https://jobs.ashbyhq.com/blitzy/clean-1/application",
                        description="Build distributed backend systems in Python and PostgreSQL.",
                    ),
                    job_row(
                        ats_id="bad-url-unref",
                        title="Software Engineer",
                        company="Mem",
                        url="https://jobs.ashbyhq.com/mem.ai/bad-url-unref",
                        apply_url="https://jobs.ashbyhq.com/mem.ai/bad-url-unref/application",
                        description="Build distributed backend systems in Python and PostgreSQL.",
                    ),
                    job_row(
                        ats_id="bad-url-ref",
                        title="Frontend Engineer",
                        company="Mem",
                        url="https://jobs.ashbyhq.com/mem.ai/bad-url-ref",
                        apply_url="https://jobs.ashbyhq.com/mem.ai/bad-url-ref/application",
                        description="Build modern web interfaces using React and TypeScript.",
                    ),
                    job_row(
                        ats_id="faulty-unref",
                        title="Test Job Name",
                        company="Acme",
                        url="https://jobs.ashbyhq.com/acme/faulty-unref",
                        apply_url="https://jobs.ashbyhq.com/acme/faulty-unref/application",
                        description="TEST BOARD\n\nplaceholder posting",
                    ),
                    job_row(
                        ats_id="faulty-ref",
                        title="Software Engineer",
                        company="Reteam",
                        url="https://jobs.ashbyhq.com/reteam/faulty-ref",
                        apply_url="https://jobs.ashbyhq.com/reteam/faulty-ref/application",
                        description="Build distributed backend systems in Python and PostgreSQL.",
                    ),
                ],
            )
        ),
    )
    await session.commit()

    bad_ref = (await session.execute(select(Job).where(Job.external_id == "ashby:bad-url-ref"))).scalar_one()
    faulty_ref = (await session.execute(select(Job).where(Job.external_id == "ashby:faulty-ref"))).scalar_one()

    from app.models.user import User

    headers = await auth_headers(client, "cleanup@example.com")
    assert headers
    user_id = (await session.execute(select(User.id).where(User.email == "cleanup@example.com"))).scalar_one()
    session.add(
        Application(
            user_id=user_id,
            job_id=bad_ref.id,
            status="created",
            application_url=bad_ref.application_url,
        )
    )
    session.add(
        Application(
            user_id=user_id,
            job_id=faulty_ref.id,
            status="created",
            application_url=faulty_ref.application_url,
        )
    )
    await session.commit()

    del_non, close_non, del_dead, close_dead = await ashby_sync.prune_non_working_jobs(session)
    await session.commit()

    assert (del_non, close_non, del_dead, close_dead) == (2, 2, 0, 0)

    remaining = {
        row.external_id: row
        for row in (await session.execute(select(Job))).scalars().all()
    }
    assert set(remaining) == {"ashby:clean-1", "ashby:bad-url-ref", "ashby:faulty-ref"}
    assert remaining["ashby:clean-1"].availability_status == ""
    assert remaining["ashby:bad-url-ref"].availability_status == "closed"
    assert remaining["ashby:bad-url-ref"].raw_payload["_turio_availability"]["reason"] == "unsupported_ashby_url"
    assert remaining["ashby:faulty-ref"].availability_status == "closed"
    assert remaining["ashby:faulty-ref"].raw_payload["_turio_availability"]["reason"] == "faulty_or_test_posting"
