"""Tests for purging expired/closed jobs and expiring missing sync jobs."""

from __future__ import annotations

import json
from datetime import timedelta

import pytest
from sqlalchemy import select

from app.core.time import utcnow
from app.models.job import Job
from app.services.job_expiration import expire_missing_jobs, purge_expired_jobs
from app.services.job_ingestion import ingest_dataset
from support import auth_headers, job_row, write_jobs_csv


@pytest.mark.asyncio
async def test_purge_expired_jobs_deletes_unreferenced_only(client, session, tmp_path):
    headers = await auth_headers(client)
    now = utcnow()
    rows = [
        job_row(ats_id="past-unreferenced", raw=json.dumps({"validThrough": (now - timedelta(days=1)).isoformat()})),
        job_row(ats_id="past-referenced", raw=json.dumps({"validThrough": (now - timedelta(days=1)).isoformat()})),
        job_row(ats_id="closed-unreferenced", raw=json.dumps({"_turio_availability": {"status": "closed"}})),
        job_row(ats_id="expired-status-unreferenced", raw=json.dumps({"_turio_availability": {"status": "expired"}})),
        job_row(ats_id="active-open", raw=json.dumps({"validThrough": (now + timedelta(days=5)).isoformat()})),
    ]
    await ingest_dataset(session, path=str(write_jobs_csv(tmp_path / "exp.csv", rows)))

    # Mark closed/expired via raw_payload as mark_unavailable does
    closed_job = await session.scalar(select(Job).where(Job.external_id == "ashby:closed-unreferenced"))
    closed_job.raw_payload = {**(closed_job.raw_payload or {}), "_turio_availability": {"status": "closed"}}
    exp_job = await session.scalar(select(Job).where(Job.external_id == "ashby:expired-status-unreferenced"))
    exp_job.raw_payload = {**(exp_job.raw_payload or {}), "_turio_availability": {"status": "expired"}}

    # Reference past-referenced with an Application (via direct insert so even expired is referenced)
    from app.models.application import Application
    from app.models.user import User

    user = await session.scalar(select(User))
    ref_job = await session.scalar(select(Job).where(Job.external_id == "ashby:past-referenced"))
    session.add(Application(user_id=user.id, job_id=ref_job.id, application_url=ref_job.job_url, status="draft"))
    await session.commit()

    purged = await purge_expired_jobs(session)
    await session.commit()
    assert purged == 3

    remaining = {j.external_id for j in (await session.execute(select(Job))).scalars().all()}
    assert remaining == {"ashby:past-referenced", "ashby:active-open"}


@pytest.mark.asyncio
async def test_expire_missing_jobs_after_two_syncs(session, tmp_path):
    rows = [
        job_row(ats_id="kept"),
        job_row(ats_id="vanished"),
    ]
    await ingest_dataset(session, path=str(write_jobs_csv(tmp_path / "sync.csv", rows)))
    source_id = (await session.scalar(select(Job.source_id)))

    # Sync 1: vanished missed once -> not yet expired
    expired_1 = await expire_missing_jobs(session, source_id, {"ashby:kept"})
    await session.commit()
    assert expired_1 == 0
    assert await session.scalar(select(Job).where(Job.external_id == "ashby:vanished")) is not None

    # Sync 2: vanished missed twice -> marked expired & purged
    expired_2 = await expire_missing_jobs(session, source_id, {"ashby:kept"})
    await session.commit()
    assert expired_2 == 1
    assert await session.scalar(select(Job).where(Job.external_id == "ashby:vanished")) is None
    assert await session.scalar(select(Job).where(Job.external_id == "ashby:kept")) is not None


@pytest.mark.asyncio
async def test_worker_daily_purge_expired_once(database_engine, session, tmp_path):
    from sqlalchemy.ext.asyncio import async_sessionmaker
    from app.workers import main as worker

    now = utcnow()
    rows = [
        job_row(ats_id="expired-worker", raw=json.dumps({"validThrough": (now - timedelta(hours=1)).isoformat()})),
        job_row(ats_id="active-worker", raw=json.dumps({"validThrough": (now + timedelta(days=2)).isoformat()})),
    ]
    await ingest_dataset(session, path=str(write_jobs_csv(tmp_path / "worker-exp.csv", rows)))
    await session.commit()

    factory = async_sessionmaker(database_engine, expire_on_commit=False)
    purged = await worker.purge_expired_once(factory)
    assert purged == 1

    async with factory() as verify_session:
        remaining = {j.external_id for j in (await verify_session.execute(select(Job))).scalars().all()}
        assert remaining == {"ashby:active-worker"}


@pytest.mark.asyncio
async def test_captcha_blocked_company_preserved_across_reingest(session, tmp_path):
    from app.repositories import jobs as job_repo

    # Seed one job from BlockedCo and mark the company captcha_blocked.
    first_csv = write_jobs_csv(
        tmp_path / "blocked1.csv",
        [job_row(ats_id="b1", company="BlockedCo", title="Role 1")],
    )
    await ingest_dataset(session, path=str(first_csv))
    marked = await job_repo.mark_company_unavailable(session, "BlockedCo", "captcha_blocked", bump_inventory=True)
    await session.commit()
    assert marked == 1

    # Re-ingest with an updated b1 and a brand-new b2 from BlockedCo + an active role from GoodCo.
    second_csv = write_jobs_csv(
        tmp_path / "blocked2.csv",
        [
            job_row(ats_id="b1", company="BlockedCo", title="Role 1 Updated"),
            job_row(ats_id="b2", company="BlockedCo", title="Role 2 New"),
            job_row(ats_id="g1", company="GoodCo", title="Good Role"),
        ],
    )
    await ingest_dataset(session, path=str(second_csv))

    eligible_jobs, total = await job_repo.list_jobs(session)
    assert total == 1
    assert [j.external_id for j in eligible_jobs] == ["ashby:g1"]
    all_jobs = {j.external_id: j for j in (await session.execute(select(Job))).scalars().all()}
    assert (all_jobs["ashby:b1"].raw_payload or {}).get("_turio_availability", {}).get("reason") == "captcha_blocked"
    assert (all_jobs["ashby:b2"].raw_payload or {}).get("_turio_availability", {}).get("reason") == "captcha_blocked"
