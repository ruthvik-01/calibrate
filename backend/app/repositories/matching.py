"""Persistence for caches and user-scoped recommendations."""

from uuid import UUID

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.application import Application
from app.models.matching import Embedding, JobMatch
from app.models.user import User
from app.models.job import Job
from app.repositories.jobs import eligible


async def lock_user(session: AsyncSession, user_id: UUID) -> None:
    # Serialize user-scoped work without blocking child-row FK KEY SHARE checks.
    await session.execute(select(User.id).where(User.id == user_id).with_for_update(key_share=True))


async def cached_vectors(session: AsyncSession, keys: list[str]) -> dict:
    found = {}
    for offset in range(0, len(keys), 500):
        rows = (await session.execute(select(Embedding).where(Embedding.cache_key.in_(keys[offset:offset + 500])))).scalars()
        found.update({row.cache_key: row.vector for row in rows})
    return found


async def store_vectors(session: AsyncSession, values: list[dict]) -> None:
    # Concurrent users may encode the same newly added job. The first identical
    # content-addressed result wins, without aborting either recommendation run.
    if not values:
        return
    if session.bind.dialect.name == "postgresql":
        from sqlalchemy.dialects.postgresql import insert
    else:
        from sqlalchemy.dialects.sqlite import insert
    for offset in range(0, len(values), 100):
        await session.execute(insert(Embedding).values(values[offset:offset + 100]).on_conflict_do_nothing(index_elements=["cache_key"]))


async def replace_matches(session: AsyncSession, user_id: UUID, method: str, rows: list[JobMatch]) -> None:
    await session.execute(delete(JobMatch).where(JobMatch.user_id == user_id, JobMatch.method == method))
    session.add_all(rows)
    await session.flush()


async def user_matches(session: AsyncSession, user_id: UUID, method: str) -> list[JobMatch]:
    # Only the three staleness columns are read by the caller. Selecting whole
    # rows would drag every `explanation_payload` JSONB across the network.
    rows = await session.execute(select(
        JobMatch.profile_version, JobMatch.inventory_hash, JobMatch.ranking_config_version,
    ).join(Job, Job.id == JobMatch.job_id).where(
        eligible(), JobMatch.user_id == user_id, JobMatch.method == method))
    return list(rows.all())


async def match_page(
    session,
    user_id,
    method,
    profile_version,
    inventory_hash,
    signature,
    limit,
    offset,
    exclude_applied: bool = False,
    min_score: float | None = None,
):
    conditions = [eligible(), JobMatch.user_id == user_id, JobMatch.method == method]
    fresh_version = [
        JobMatch.profile_version == profile_version,
        JobMatch.inventory_hash == inventory_hash,
        JobMatch.ranking_config_version == signature,
    ]
    filter_conditions = []
    if min_score is not None:
        filter_conditions.append(JobMatch.final_score >= min_score)
    if exclude_applied:
        applied_exists = (
            select(Application.id)
            .where(
                Application.user_id == user_id,
                Application.job_id == JobMatch.job_id,
                Application.status != "cancelled",
            )
            .exists()
        )
        filter_conditions.append(~applied_exists)

    # One scan answers both staleness counts. They used to be two separate full
    # scans of the user's matches, and this endpoint runs on every page view.
    counts = select(
        func.count(),
        func.count().filter(*fresh_version),
    ).select_from(JobMatch).join(Job, Job.id == JobMatch.job_id).where(*conditions)
    total_all, fresh_all = (await session.execute(counts)).one()
    fresh_conditions = conditions + fresh_version + filter_conditions
    if filter_conditions:
        # Keep subqueries out of aggregate FILTER(...) for PostgreSQL compatibility.
        total = (await session.execute(
            select(func.count()).select_from(JobMatch).join(Job, Job.id == JobMatch.job_id).where(*fresh_conditions)
        )).scalar_one()
    else:
        total = fresh_all
    rows = (await session.execute(select(JobMatch, Job).join(Job, Job.id == JobMatch.job_id)
        .where(*fresh_conditions).order_by(JobMatch.final_score.desc(), JobMatch.job_id).limit(limit).offset(offset))).all()
    return rows, total, fresh_all != total_all


async def owned_match(session: AsyncSession, user_id: UUID, match_id: UUID) -> JobMatch | None:
    return (await session.execute(select(JobMatch).join(Job, Job.id == JobMatch.job_id).where(eligible(), JobMatch.id == match_id, JobMatch.user_id == user_id))).scalar_one_or_none()
