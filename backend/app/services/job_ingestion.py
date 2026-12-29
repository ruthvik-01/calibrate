"""Stapply dataset ingestion (DATA_PIPELINE.md section 2, DATASET.md section 5).

Streamed row by row, so a slice larger than memory still ingests, and batched,
so a 55k-row slice does not hold a transaction open for its whole duration.

Re-running over unchanged source data writes nothing at all: identity is
`(source, external_id)` and a row whose `content_hash` matches what is stored is
skipped without an UPDATE. That is what makes ingestion idempotent
(DATABASE.md section 6) and is why `fetched_at` records when a job's content
was last *observed to change* rather than when the file was last read.
"""

import csv
import asyncio
import logging
import sys
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.job_sources.base import JobSourceAdapter
from app.core.config import get_settings
from app.core.errors import AppError
from app.core.time import utcnow
from app.repositories import jobs as job_repo
from app.services.job_normalize import NormalizedJob, normalize_row

logger = logging.getLogger(__name__)

SOURCE_NAME = "stapply"
SOURCE_TYPE = "dataset"
SOURCE_BASE_URL = "https://data.stapply.ai/"

# Descriptions and the verbatim `raw` column exceed csv's default 128 kB field
# ceiling on some rows.
csv.field_size_limit(min(sys.maxsize, 2**31 - 1))

_PROGRESS_EVERY = 5000


@dataclass
class IngestSummary:
    rows_read: int = 0
    inserted: int = 0
    updated: int = 0
    unchanged: int = 0
    rejected: int = 0

    @property
    def stored(self) -> int:
        return self.inserted + self.updated


def _values(job: NormalizedJob) -> dict:
    return {
        "title": job.title,
        "company": job.company,
        "description": job.description,
        "location": job.location,
        "job_url": job.job_url,
        "application_url": job.application_url,
        "ats": job.ats,
        "application_deadline": job.application_deadline,
        "company_logo_url": job.company_logo_url,
        "required_skills": job.required_skills,
        "required_education": job.required_education,
        "experience_requirement": job.experience_requirement,
        "raw_payload": job.raw_payload,
        "content_hash": job.content_hash,
        "fetched_at": utcnow(),
    }


async def ingest_records(
    session: AsyncSession,
    *,
    source_name: str,
    source_type: str,
    base_url: str | None,
    records: Iterable[Mapping[str, object]],
    checkpoint=None,
    purge_expired: bool = False,
) -> IngestSummary:
    """Idempotently ingest an iterable of raw job dicts under a named source."""
    settings = get_settings()
    source = await job_repo.get_or_create_source(
        session, name=source_name, source_type=source_type, base_url=base_url
    )
    known = await job_repo.existing_hashes(session, source.id)
    blocked_companies = await job_repo.captcha_blocked_companies(session)
    summary = IngestSummary()
    pending: list[dict] = []
    queued: dict[str, int] = {}

    iterator = iter(records)
    while True:
        raw_chunk = [row for _, row in zip(range(500), iterator)]
        if not raw_chunk:
            break
        normalized_chunk = await asyncio.to_thread(lambda rows: [normalize_row(r) for r in rows], raw_chunk)
        for job in normalized_chunk:
            summary.rows_read += 1

            if job is None:
                summary.rejected += 1
                continue

            values = _values(job)

            queued_at = queued.get(job.external_id)
            if queued_at is not None:
                if pending[queued_at]["content_hash"] == job.content_hash:
                    summary.unchanged += 1
                    continue
                pending[queued_at] = {"external_id": job.external_id, **values}
                summary.updated += 1
                continue

            previous = known.get(job.external_id)
            if previous is not None and previous[1] == job.content_hash:
                summary.unchanged += 1
                continue

            if previous is None:
                if blocked_companies and job.company.casefold() in blocked_companies:
                    values = {
                        **values,
                        "raw_payload": {
                            **(values.get("raw_payload") or {}),
                            "_turio_availability": blocked_companies[job.company.casefold()],
                        },
                    }
                queued[job.external_id] = len(pending)
                pending.append({"external_id": job.external_id, **values})
                summary.inserted += 1
            else:
                await job_repo.update_one(session, previous[0], values)
                known[job.external_id] = (previous[0], job.content_hash)
                summary.updated += 1

            if len(pending) >= settings.job_ingest_batch_size:
                known.update(await job_repo.insert_many(session, source.id, pending))
                pending = []
                queued = {}
                if checkpoint:
                    await checkpoint()
                await session.commit()

            if summary.rows_read % _PROGRESS_EVERY == 0:
                logger.info(
                    "job_ingest_progress",
                    extra={
                        "extra_fields": {
                            "source": source_name,
                            "rows_read": summary.rows_read,
                            "inserted": summary.inserted,
                            "updated": summary.updated,
                            "unchanged": summary.unchanged,
                        }
                    },
                )

    await job_repo.insert_many(session, source.id, pending)
    if purge_expired:
        from app.services.job_expiration import purge_expired_jobs

        await purge_expired_jobs(session)
    if checkpoint:
        await checkpoint()
    await session.commit()

    logger.info(
        "job_ingest_complete",
        extra={
            "extra_fields": {
                "source": source_name,
                "rows_read": summary.rows_read,
                "inserted": summary.inserted,
                "updated": summary.updated,
                "unchanged": summary.unchanged,
                "rejected": summary.rejected,
            }
        },
    )
    return summary


async def ingest_adapter(
    session: AsyncSession,
    adapter: JobSourceAdapter,
    *,
    checkpoint=None,
) -> IngestSummary:
    """Fetch records from a JobSourceAdapter and ingest them idempotently."""
    records = await adapter.fetch()
    return await ingest_records(
        session,
        source_name=adapter.name,
        source_type=adapter.source_type,
        base_url=adapter.base_url,
        records=records,
        checkpoint=checkpoint,
    )


async def ingest_dataset(session: AsyncSession, *, path: str | None = None, checkpoint=None) -> IngestSummary:
    settings = get_settings()
    dataset_path = Path(path or settings.job_dataset_path)

    if not dataset_path.is_file():
        raise AppError(
            "JOB_SOURCE_UNAVAILABLE",
            f"Job dataset not found at {dataset_path}.",
            503,
        )

    with dataset_path.open("r", encoding="utf-8", newline="") as handle:
        return await ingest_records(
            session,
            source_name=SOURCE_NAME,
            source_type=SOURCE_TYPE,
            base_url=SOURCE_BASE_URL,
            records=csv.DictReader(handle),
            checkpoint=checkpoint,
        )
