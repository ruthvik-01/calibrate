"""Job routes (API_SPEC.md section 4)."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import CurrentUserId
from app.core.db import get_session
from app.schemas.envelope import Envelope, envelope
from app.schemas.job import CompanySuggestions, JobData, JobPage, LocationSuggestions, RequirementExtractionResult
from app.schemas.run import RunCreate, RunData
from app.services import job_requirements
from app.services import jobs as job_service
from app.services import rate_limits
from app.services import runs as runs_service

router = APIRouter(prefix="/jobs", tags=["jobs"])

SessionDep = Annotated[AsyncSession, Depends(get_session)]
RequestKey = Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=128)]


@router.get(
    "",
    response_model=Envelope[JobPage],
    summary="Search and filter the job inventory",
)
async def list_jobs(
    user_id: CurrentUserId,
    session: SessionDep,
    q: Annotated[str | None, Query(description="Matches job title or company")] = None,
    company: Annotated[str | None, Query(description="Exact company name")] = None,
    location: Annotated[str | None, Query()] = None,
    ats: Annotated[str | None, Query(description="Source platform, e.g. ashby")] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> Envelope[JobPage]:
    page = await job_service.list_jobs(
        session,
        query=q,
        company=company,
        location=location,
        ats=ats,
        limit=limit,
        offset=offset,
    )
    return envelope(page)


@router.get("/companies", response_model=Envelope[CompanySuggestions], summary="Search the company discovery catalog")
async def company_suggestions(
    user_id: CurrentUserId,
    session: SessionDep,
    q: Annotated[str, Query(max_length=255)] = "",
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
) -> Envelope[CompanySuggestions]:
    return envelope(await job_service.company_suggestions(session, q, limit))


@router.get("/locations", response_model=Envelope[LocationSuggestions], summary="Search available job locations")
async def location_suggestions(
    user_id: CurrentUserId,
    session: SessionDep,
    q: Annotated[str, Query(max_length=255)] = "",
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
) -> Envelope[LocationSuggestions]:
    return envelope(await job_service.location_suggestions(session, q, limit))


@router.get(
    "/{job_id}",
    response_model=Envelope[JobData],
    summary="A single job",
    responses={404: {"description": "No job with that id"}},
)
async def get_job(
    job_id: UUID, user_id: CurrentUserId, session: SessionDep
) -> Envelope[JobData]:
    return envelope(await job_service.get_job(session, job_id=job_id))


@router.post(
    "/refresh",
    response_model=Envelope[RunData],
    status_code=202,
    summary="Enqueue a background job inventory refresh",
)
async def refresh_jobs(
    user_id: CurrentUserId,
    session: SessionDep,
    idempotency_key: Annotated[str, Header(alias="Idempotency-Key", min_length=8, max_length=128)],
) -> Envelope[RunData]:
    """Enqueue `jobs_refresh` on the worker daemon (B7).

    The ingestion itself no longer blocks the HTTP request: it takes minutes on
    a full 55k-row slice, and the worker queue already supports it. The client
    polls the run by id; re-enqueueing is idempotent via the key.
    """
    await rate_limits.work(session, user_id)
    run = await runs_service.create(session, user_id, RunCreate(kind="jobs_refresh"), idempotency_key)
    return envelope(run)


@router.post(
    "/requirements",
    response_model=Envelope[RequirementExtractionResult],
    summary="Extract stated experience and education requirements",
)
async def extract_requirements(
    user_id: CurrentUserId,
    session: SessionDep,
    limit: Annotated[int, Query(ge=1, le=200, description="Postings to examine in this pass")] = 50,
) -> Envelope[RequirementExtractionResult]:
    """Opt-in pass over postings that have no stored requirement yet.

    Only job-side text is sent: title, company and a description excerpt. No
    profile data is involved, so the existing per-action consent model is
    unchanged. A posting the model does not answer keeps its null columns rather
    than receiving a guessed requirement.
    """
    await rate_limits.work(session, user_id)
    jobs = await job_service.jobs_missing_requirements(session, limit)
    years, education, metadata = await job_requirements.extract(session, user_id, jobs)
    for job in jobs:
        if job.id in years:
            job.experience_requirement = years[job.id]
        if job.id in education:
            job.required_education = education[job.id]
    await session.commit()
    return envelope(RequirementExtractionResult(examined=len(jobs), years_written=len(years),
        education_written=len(education), unresolved=metadata["unresolved"],
        status=metadata["status"], provider=metadata["provider"], model=metadata["model"]))
