"""Live Ashby-only job sync and cleanup of dead or non-working ATS jobs."""

from __future__ import annotations

import logging
from dataclasses import dataclass

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.job_sources.ashby_api import (
    AshbyAPIAdapter,
    is_faulty_job,
    is_supported_ashby_url,
)
from app.core.config import get_settings
from app.core.time import utcnow
from app.models.application import Application
from app.models.job import Job
from app.repositories import jobs as job_repo
from app.services.job_expiration import purge_expired_jobs
from app.services.job_ingestion import IngestSummary, ingest_records

logger = logging.getLogger(__name__)

_DELETE_CHUNK = 2000


@dataclass
class AshbySyncResult:
    ingest: IngestSummary
    deleted_non_working: int
    closed_referenced: int
    deleted_dead_ashby: int
    closed_dead_ashby: int
    orgs_stats: dict[str, int]


def _chunked(items: list, size: int = _DELETE_CHUNK):
    for i in range(0, len(items), size):
        yield items[i : i + size]


def _mark_closed_payload(raw_payload: dict | None, reason: str, now_iso: str) -> dict:
    payload = dict(raw_payload or {})
    avail = payload.get("_turio_availability") or {}
    if avail.get("status") != "closed":
        payload["_turio_availability"] = {"status": "closed", "reason": reason, "checked_at": now_iso}
    return payload


async def prune_non_working_jobs(
    session: AsyncSession,
    *,
    live_ashby_external_ids: set[str] | None = None,
) -> tuple[int, int, int, int]:
    """Delete unreferenced non-Ashby / dead Ashby jobs; close referenced ones."""
    referenced = set((await session.execute(select(Application.job_id).distinct())).scalars().all())
    rows = (
        await session.execute(
            select(
                Job.id,
                Job.external_id,
                Job.ats,
                Job.application_url,
                Job.title,
                Job.company,
                Job.description,
                Job.raw_payload,
            )
        )
    ).all()

    now_iso = utcnow().isoformat()
    delete_non_ashby: list = []
    close_non_ashby = 0
    delete_dead_ashby: list = []
    close_dead_ashby = 0
    dirty_jobs: list[tuple[object, dict]] = []

    for job_id, ext_id, ats, app_url, title, company, description, raw_payload in rows:
        bad_reason: str | None = None
        if ats != "ashby":
            bad_reason = "unsupported_ats_removed"
        elif not is_supported_ashby_url(app_url):
            bad_reason = "unsupported_ashby_url"
        elif is_faulty_job(title, company, description):
            bad_reason = "faulty_or_test_posting"

        if bad_reason is not None:
            if job_id in referenced:
                updated = _mark_closed_payload(raw_payload, bad_reason, now_iso)
                if updated != (raw_payload or {}):
                    dirty_jobs.append((job_id, updated))
                    close_non_ashby += 1
            else:
                delete_non_ashby.append(job_id)
            continue

        if live_ashby_external_ids is not None and ext_id not in live_ashby_external_ids:
            if job_id in referenced:
                updated = _mark_closed_payload(raw_payload, "removed_from_ashby_board", now_iso)
                if updated != (raw_payload or {}):
                    dirty_jobs.append((job_id, updated))
                    close_dead_ashby += 1
            else:
                delete_dead_ashby.append(job_id)

    for chunk in _chunked(delete_non_ashby + delete_dead_ashby):
        await session.execute(delete(Job).where(Job.id.in_(chunk)))

    if dirty_jobs:
        by_id = {jid: payload for jid, payload in dirty_jobs}
        for chunk in _chunked(list(by_id)):
            db_jobs = (await session.execute(select(Job).where(Job.id.in_(chunk)))).scalars().all()
            for job in db_jobs:
                job.raw_payload = by_id[job.id]

    if delete_non_ashby or delete_dead_ashby or dirty_jobs:
        await session.flush()
        await job_repo.bump_inventory(session)

    await purge_expired_jobs(session)
    return len(delete_non_ashby), close_non_ashby, len(delete_dead_ashby), close_dead_ashby


async def sync_live_ashby_jobs(
    session: AsyncSession,
    *,
    adapter: AshbyAPIAdapter | None = None,
    checkpoint=None,
) -> AshbySyncResult:
    """Collect live hosted Ashby jobs and remove dead or non-working postings."""
    settings = get_settings()
    if adapter is None:
        adapter = AshbyAPIAdapter(companies_path=settings.ashby_companies_path, fetch_logos=True)

    records = await adapter.fetch()
    stats = dict(adapter.last_stats)
    orgs_total = max(1, stats.get("orgs_total", 0))
    orgs_ok = stats.get("orgs_ok", 0)
    # Require >=50% healthy org responses (or any ok when list is tiny) before pruning missing Ashby rows.
    healthy_coverage = orgs_ok > 0 and (stats.get("orgs_total", 0) <= 10 or (orgs_ok / orgs_total) >= 0.5)

    summary = IngestSummary()
    if records:
        summary = await ingest_records(
            session,
            source_name=adapter.name,
            source_type=adapter.source_type,
            base_url=adapter.base_url,
            records=records,
            checkpoint=checkpoint,
            purge_expired=False,
        )

    live_ids = {f"ashby:{rec['ats_id']}" for rec in records} if healthy_coverage else None
    if not healthy_coverage:
        logger.warning("ashby_sync_low_coverage_skip_dead_prune", extra={"extra_fields": stats})

    del_non, close_non, del_dead, close_dead = await prune_non_working_jobs(
        session,
        live_ashby_external_ids=live_ids,
    )
    if checkpoint:
        await checkpoint()
    await session.commit()

    return AshbySyncResult(
        ingest=summary,
        deleted_non_working=del_non,
        closed_referenced=close_non,
        deleted_dead_ashby=del_dead,
        closed_dead_ashby=close_dead,
        orgs_stats=stats,
    )
