"""Job and job-source persistence."""

import re
from uuid import UUID, uuid4

from sqlalchemy import JSON, event, func, insert, literal, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import load_only

from app.core.time import utcnow
from app.ml.scoring import digest
from app.models.job import InventoryState, Job, JobSource

# Inventory fingerprint lives in the database (B3), not this process, so every
# worker sees the same value after a write. The version is bumped on each write
# so the cache row itself invalidates cleanly.
_version_cache: dict[int, str] = {}


@event.listens_for(Job, "after_insert")
@event.listens_for(Job, "after_update")
@event.listens_for(Job, "after_delete")
def _invalidate_on_job_write(*_args) -> None:
    pass  # version bump happens in the write functions below


def eligible():
    # Reads the generated column, not raw_payload: the latter is a 4 KB jsonb
    # column kept out of line, and detoasting it per row made this filter
    # dominate every inventory query.
    return (Job.application_deadline.is_(None) | (Job.application_deadline >= utcnow())) & (
        Job.availability_status.notin_(("closed", "expired")))


def available(job):
    status = (job.raw_payload or {}).get("_turio_availability", {}).get("status") if job is not None else None
    return job is not None and (job.application_deadline is None or job.application_deadline >= utcnow()) and (
        status not in {"closed", "expired"})


async def mark_unavailable(session, job_id, reason):
    job = await get_by_id(session, job_id)
    if job is not None:
        job.raw_payload = {**(job.raw_payload or {}), "_turio_availability": {
            "status": "closed", "reason": reason, "checked_at": utcnow().isoformat()}}
        await session.flush()
        await _bump_inventory(session)


async def mark_company_unavailable(session, company: str, reason: str, *, bump_inventory: bool = False) -> int:
    rows = (await session.execute(select(Job).where(Job.company == company, eligible()))).scalars().all()
    if not rows:
        return 0
    checked_at = utcnow().isoformat()
    for job in rows:
        job.raw_payload = {**(job.raw_payload or {}), "_turio_availability": {
            "status": "closed", "reason": reason, "checked_at": checked_at}}
    await session.flush()
    if bump_inventory:
        await _bump_inventory(session)
    return len(rows)


async def get_or_create_source(
    session: AsyncSession, *, name: str, source_type: str, base_url: str | None
) -> JobSource:
    result = await session.execute(select(JobSource).where(JobSource.name == name))
    source = result.scalar_one_or_none()
    if source is None:
        source = JobSource(name=name, source_type=source_type, base_url=base_url)
        session.add(source)
        await session.flush()
    return source


async def existing_hashes(
    session: AsyncSession, source_id: UUID
) -> dict[str, tuple[UUID, str]]:
    """`external_id -> (id, content_hash)` for everything already ingested.

    Fetched once per run so the decision to skip a row costs no query, which is
    what keeps a no-op re-ingest cheap on a large slice.
    """
    result = await session.execute(
        select(Job.external_id, Job.id, Job.content_hash).where(Job.source_id == source_id)
    )
    return {external_id: (job_id, digest) for external_id, job_id, digest in result.all()}


async def insert_many(
    session: AsyncSession, source_id: UUID, rows: list[dict]
) -> dict[str, tuple[UUID, str]]:
    if not rows:
        return {}
    values = [{"id": uuid4(), "source_id": source_id, **row} for row in rows]
    await session.execute(insert(Job), values)
    await _bump_inventory(session)
    return {row["external_id"]: (row["id"], row["content_hash"]) for row in values}


async def update_one(session: AsyncSession, job_id: UUID, values: dict) -> None:
    current = await session.scalar(select(Job.raw_payload).where(Job.id == job_id))
    closed = (current or {}).get("_turio_availability")
    if closed and closed.get("status") == "closed":
        # A static CSV edit is not evidence that an employer reopened a posting.
        values = {**values, "raw_payload": {**(values.get("raw_payload") or {}), "_turio_availability": closed}}
    await session.execute(update(Job).where(Job.id == job_id).values(**values))
    await _bump_inventory(session)


async def get_by_id(session: AsyncSession, job_id: UUID) -> Job | None:
    return await session.get(Job, job_id)


async def count(session: AsyncSession) -> int:
    result = await session.execute(select(func.count()).select_from(Job))
    return int(result.scalar_one())


async def matching_jobs(session: AsyncSession) -> list[Job]:
    """Normalized inventory only; avoid fetching the large raw CSV payload."""
    result = await session.execute(select(Job).options(load_only(
        Job.id, Job.external_id, Job.title, Job.company, Job.description, Job.location,
        Job.job_url, Job.application_url, Job.ats, Job.required_skills, Job.required_education,
        Job.experience_requirement, Job.content_hash, Job.fetched_at,
        Job.application_deadline, Job.company_logo_url,
    )).where(eligible()).order_by(Job.id))
    return list(result.scalars().all())


async def missing_requirements(session: AsyncSession, limit: int) -> list[Job]:
    """Eligible postings that have neither a stored years nor education requirement."""
    # SQLAlchemy's JSON type stores a Python None as JSON 'null', not SQL NULL,
    # so `IS NULL` alone would never match a freshly ingested row.
    result = await session.execute(select(Job).options(load_only(
        Job.id, Job.title, Job.company, Job.description,
    )).where(eligible(),
        (Job.experience_requirement.is_(None)) | (Job.experience_requirement == JSON.NULL),
        (Job.required_education.is_(None)) | (Job.required_education == JSON.NULL),
    ).order_by(Job.id).limit(limit))
    return list(result.scalars().all())


async def inventory_fingerprint(session: AsyncSession) -> str:
    """DB-backed fingerprint (B3): the version is bumped on every write so all
    workers agree on what is stale. The value is recomputed per call (the DB
    version is the cross-process signal), not cached in-process."""
    row = await session.scalar(select(InventoryState).where(InventoryState.id == 1))
    if row is None:
        row = InventoryState(id=1, version=0)
        session.add(row)
        await session.flush()
    return await _compute_fingerprint(session)


async def bump_inventory(session: AsyncSession) -> None:
    await _bump_inventory(session)


async def _bump_inventory(session: AsyncSession) -> None:
    await session.execute(
        update(InventoryState)
        .where(InventoryState.id == 1)
        .values(version=InventoryState.version + 1, updated_at=utcnow())
    )


async def _compute_fingerprint(session: AsyncSession) -> str:
    from app.ml.scoring import digest

    if session.bind is not None and session.bind.dialect.name == "postgresql":
        from sqlalchemy import String, cast, literal_column

        subq = (
            select((cast(Job.id, String) + literal_column("':'") + Job.content_hash
                    + literal_column("':'") + cast(Job.application_deadline, String)).label("pair"))
            .where(eligible())
            .order_by(Job.id)
            .subquery()
        )
        agg = await session.scalar(select(func.md5(func.coalesce(func.string_agg(subq.c.pair, ","), ""))))
        return agg or digest([])
    rows = (await session.execute(select(Job.id, Job.content_hash, Job.application_deadline).where(eligible()).order_by(Job.id))).all()
    return digest([(str(row.id), row.content_hash, row.application_deadline.isoformat() if row.application_deadline else "") for row in rows])


async def captcha_blocked_companies(session: AsyncSession) -> dict[str, dict]:
    """Return `{company_lower: availability}` for companies with captcha_blocked jobs."""
    rows = (
        await session.execute(
            select(Job.company, Job.raw_payload).where(Job.availability_status == "closed")
        )
    ).all()
    blocked: dict[str, dict] = {}
    for company, raw_payload in rows:
        avail = (raw_payload or {}).get("_turio_availability")
        if company and isinstance(avail, dict) and avail.get("reason") == "captcha_blocked":
            blocked[company.casefold()] = avail
    return blocked


def _word_boundary_match(column, term: str, dialect_name: str):
    """Match `term` on whole-word boundaries across PostgreSQL and SQLite."""
    cleaned = term.strip()
    if not cleaned:
        return literal(True)
    if dialect_name == "postgresql":
        prefix = r"\m" if cleaned[0].isalnum() or cleaned[0] == "_" else ""
        suffix = r"\M" if cleaned[-1].isalnum() or cleaned[-1] == "_" else ""
        return column.op("~*")(f"{prefix}{re.escape(cleaned)}{suffix}")
    lowered = cleaned.casefold()
    # Non-alphanumeric terms like "C++" or ".NET" keep substring matching.
    if not all(ch.isalnum() or ch.isspace() or ch == "_" for ch in lowered):
        return func.lower(column).like(f"%{lowered}%")
    normalized = func.lower(column)
    for ch in (",", ";", ":", "/", "\\", "-", "_", "(", ")", "[", "]", "{", "}", ".", "!", "?", "|", "&", "'", '"'):
        normalized = func.replace(normalized, ch, " ")
    padded = literal(" ") + normalized + literal(" ")
    return padded.like(f"% {lowered} %")


async def list_jobs(
    session: AsyncSession,
    *,
    query: str | None = None,
    company: str | None = None,
    location: str | None = None,
    ats: str | None = None,
    limit: int = 20,
    offset: int = 0,
) -> tuple[list[Job], int]:
    """Filtered page of jobs plus the total matching count.

    The total comes from a window function on the same query rather than a
    second `count(*)`: the database is remote, so two round trips cost twice
    the latency of one regardless of how cheap the count is.
    """
    statement = select(Job).add_columns(func.count().over().label("total_count"))

    dialect = session.bind.dialect.name if session.bind is not None else ""
    filters = [eligible()]
    if query:
        filters.append(
            _word_boundary_match(Job.title, query, dialect)
            | _word_boundary_match(Job.company, query, dialect)
        )
    if company:
        filters.append(func.lower(Job.company) == company.lower())
    if location:
        filters.append(_word_boundary_match(Job.location, location, dialect))
    if ats:
        filters.append(func.lower(Job.ats) == ats.lower())

    for condition in filters:
        statement = statement.where(condition)

    statement = statement.order_by(Job.company, Job.title, Job.id).limit(limit).offset(offset)

    result = (await session.execute(statement)).all()
    if not result:
        # An empty page carries no window value, but the caller still needs the
        # count for its pagination and empty state.
        total = int((await session.execute(
            select(func.count()).select_from(Job).where(*filters))).scalar_one())
        return [], total
    return [row[0] for row in result], int(result[0][1])


async def list_locations(
    session: AsyncSession,
    *,
    query: str = "",
    limit: int = 20,
) -> tuple[list[tuple[str, int]], int]:
    """Distinct job locations matching `query`, ordered by role count."""
    filters = [
        eligible(),
        Job.location.is_not(None),
        func.trim(Job.location) != "",
    ]
    term = query.strip()
    if term:
        dialect = session.bind.dialect.name if session.bind is not None else ""
        filters.append(_word_boundary_match(Job.location, term, dialect))

    rows_stmt = (
        select(Job.location, func.count(Job.id).label("role_count"))
        .where(*filters)
        .group_by(Job.location)
        .order_by(func.count(Job.id).desc(), Job.location.asc())
        .limit(limit)
    )
    total_stmt = select(func.count(func.distinct(Job.location))).where(*filters)

    rows = [(str(loc), int(cnt)) for loc, cnt in (await session.execute(rows_stmt)).all() if loc]
    total = int((await session.execute(total_stmt)).scalar_one() or 0)
    return rows, total


async def list_companies(
    session: AsyncSession,
    *,
    query: str = "",
    limit: int = 20,
) -> tuple[list[str], int]:
    """Distinct eligible job companies matching `query`, prefix matches first."""
    filters = [
        eligible(),
        Job.company.is_not(None),
        func.trim(Job.company) != "",
    ]
    term = query.strip()
    if term:
        escaped = term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        filters.append(Job.company.ilike(f"%{escaped}%", escape="\\"))

    distinct_rows = (
        await session.execute(select(Job.company).where(*filters).distinct())
    ).scalars().all()
    lowered = term.casefold()
    companies = [str(name) for name in distinct_rows if name]
    companies.sort(key=lambda name: (not name.casefold().startswith(lowered), name.casefold()))
    return companies[:limit], len(companies)
