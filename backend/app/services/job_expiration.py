"""Expiration logic for jobs missing across syncs."""

from datetime import datetime, timedelta
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.time import utcnow
from app.models.job import Job

EXPIRATION_THRESHOLD = 2  # N=2 syncs


async def expire_missing_jobs(session: AsyncSession, source_id) -> int:
    """Mark jobs as expired if they were not seen in the last N syncs.

    Jobs are expired by updating their availability_status to "expired".
    Returns the count of jobs expired.
    """
    # For now, we'll use a simple approach: mark jobs as expired if they haven't
    # been updated in the last N syncs. In a real implementation, you'd track
    # sync timestamps per job.

    # This is a placeholder - the actual implementation would track sync history
    # and mark jobs as expired if they haven't been seen in N syncs.
    return 0