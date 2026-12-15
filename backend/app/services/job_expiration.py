"""Expiration and removal logic for expired or closed jobs."""

from __future__ import annotations

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.time import utcnow
from app.models.application import Application
from app.models.job import Job
from app.repositories import jobs as job_repo

EXPIRATION_THRESHOLD = 2  # N=2 syncs


async def purge_expired_jobs(session: AsyncSession) -> int:
    """Delete jobs that are past deadline or marked closed/expired, unless
    referenced by an existing user application.

    Returns the number of deleted job rows.
    """
    now = utcnow()
    referenced_ids = select(Application.job_id).distinct()
    expired_filter = (
        (Job.application_deadline.is_not(None) & (Job.application_deadline < now))
        | Job.availability_status.in_(("closed", "expired"))
    ) & Job.id.notin_(referenced_ids)

    result = await session.execute(delete(Job).where(expired_filter))
    deleted = int(result.rowcount or 0)
    if deleted > 0:
        await job_repo.bump_inventory(session)
    return deleted


async def expire_missing_jobs(
    session: AsyncSession,
    source_id,
    seen_external_ids: set[str] | None = None,
    *,
    threshold: int = EXPIRATION_THRESHOLD,
) -> int:
    """Mark jobs as expired if they were not seen in the last N syncs, then purge.

    Updates `raw_payload["_turio_availability"]` (which drives the generated
    `availability_status` column) and purges unreferenced expired jobs.
    Returns the count of newly expired jobs.
    """
    if seen_external_ids is None:
        return 0

    rows = (
        await session.execute(select(Job).where(Job.source_id == source_id))
    ).scalars().all()

    newly_expired = 0
    now_iso = utcnow().isoformat()
    for job in rows:
        payload = dict(job.raw_payload or {})
        if job.external_id in seen_external_ids:
            if payload.get("_turio_missed_syncs"):
                payload.pop("_turio_missed_syncs", None)
                job.raw_payload = payload
            continue

        missed = int(payload.get("_turio_missed_syncs") or 0) + 1
        payload["_turio_missed_syncs"] = missed
        if missed >= threshold:
            avail = payload.get("_turio_availability") or {}
            if avail.get("status") not in {"closed", "expired"}:
                payload["_turio_availability"] = {
                    "status": "expired",
                    "reason": "missing_from_sync",
                    "checked_at": now_iso,
                }
                newly_expired += 1
        job.raw_payload = payload

    await session.flush()
    await purge_expired_jobs(session)
    return newly_expired
