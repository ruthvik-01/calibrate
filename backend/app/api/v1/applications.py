"""Owner-scoped preparation, review, explicit approval and tracking routes."""

from typing import Annotated
from uuid import UUID
import asyncio
import hashlib

from fastapi import APIRouter, Depends, Header, Query, Response
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from app.adapters.ashby import AshbyAdapter
from app.adapters.greenhouse import GreenhouseAdapter, MultiATSAdapter
from app.api.deps import CurrentUserId, StorageDep
from app.core.db import get_session
from app.core.errors import AppError
from app.core.time import utcnow
from app.repositories import applications as repo
from app.repositories import jobs as job_repo
from app.models.application import Application
from app.models.job import Job
from app.models.profile import Profile
from app.ml.scoring import digest
from app.schemas.application import AnswersRequest, ApplicationCapability, ApplicationCreate, ApplicationData, ApplicationPage, ApplicationPatch, ApplicationStatus, ApprovalRequest, DraftRequest, Outcome, PreparationRequest
from app.schemas.envelope import Envelope, envelope
from app.services import applications as service
from app.services.agent_telemetry import get_stage

router = APIRouter(prefix="/applications", tags=["applications"])
SessionDep = Annotated[AsyncSession, Depends(get_session)]
RequestKey = Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=128)]


def get_adapter(application_id: UUID, user_id: CurrentUserId, session: SessionDep, storage: StorageDep):
    async def load_resume(resume_id):
        row = await repo.resume(session, user_id, UUID(resume_id))
        if row is None:
            raise AppError("NOT_FOUND", "The selected resume is no longer available.", 404)
        data = await storage.get(row.storage_key)
        if hashlib.sha256(data).hexdigest() != row.checksum:
            raise AppError("OBJECT_STORAGE_UNAVAILABLE", "The stored resume failed its integrity check.", 503)
        return row.original_filename, data
    auth_lock = asyncio.Lock()
    async def authorize(snapshot):
        # Query plain columns under an async lock so concurrent route callbacks
        # never trigger lazy attribute loads on an expired ORM instance.
        async with auth_lock:
            row = (await session.execute(
                select(
                    Application.status,
                    Application.review_token,
                    Application.profile_version,
                    Application.operation_token,
                    Application.operation_expires_at,
                    Application.job_id,
                ).where(Application.id == application_id, Application.user_id == user_id)
            )).one_or_none()
            if row is None:
                raise AppError("NOT_FOUND", "No application with that id.", 404)
            status, review_token, profile_version, op_token, op_expires_at, job_id = row
            version = await session.scalar(select(Profile.version).where(Profile.user_id == user_id))
            active_job = await session.scalar(select(Job.id).where(Job.id == job_id, job_repo.eligible()))
            if active_job is None:
                raise AppError("JOB_UNAVAILABLE", "This posting is no longer accepting applications.", 404)
            if (status != "submitting" or review_token != digest(snapshot) or profile_version != version
                or op_token != getattr(adapter, "operation_token", None)
                or not op_expires_at or op_expires_at <= utcnow()):
                raise AppError("SUBMISSION_NOT_APPROVED", "The approved application changed. Submission has been stopped.", 409)
    adapter = MultiATSAdapter(AshbyAdapter(load_resume, authorize, app_id=application_id), GreenhouseAdapter(load_resume, authorize))
    async def authorize_handoff(snapshot):
        async with auth_lock:
            row = (await session.execute(
                select(
                    Application.status,
                    Application.operation_kind,
                    Application.review_token,
                    Application.profile_version,
                    Application.operation_token,
                    Application.operation_expires_at,
                ).where(Application.id == application_id, Application.user_id == user_id)
            )).one_or_none()
            if row is None:
                raise AppError("NOT_FOUND", "No application with that id.", 404)
            status, operation_kind, review_token, profile_version, op_token, op_expires_at = row
            version = await session.scalar(select(Profile.version).where(Profile.user_id == user_id))
            if (status != "preparing" or operation_kind != "handoff" or review_token != digest(snapshot)
                or profile_version != version or op_token != adapter.operation_token
                or not op_expires_at or op_expires_at <= utcnow()):
                raise AppError("SUBMISSION_NOT_APPROVED", "The approved handoff changed. Browser filling has been stopped.", 409)
    adapter.authorize_handoff = authorize_handoff
    return adapter


AdapterDep = Annotated[MultiATSAdapter, Depends(get_adapter)]


@router.get("/{application_id}/capability", response_model=Envelope[ApplicationCapability])
async def capability(application_id: UUID, user_id: CurrentUserId, session: SessionDep, adapter: AdapterDep):
    """Report configuration/URL eligibility without launching a browser.

    Available means preparation can be attempted, not live-company validation.
    """
    app = await repo.owned(session, user_id, application_id)
    try:
        adapter.check_url(app.application_url)
    except AppError as exc:
        if exc.code != "UNSUPPORTED_APPLICATION":
            raise
        return envelope(ApplicationCapability(available=False, reason=exc.message))
    return envelope(ApplicationCapability(available=True))


@router.post("", response_model=Envelope[ApplicationData], status_code=201)
async def create(payload: ApplicationCreate, user_id: CurrentUserId, session: SessionDep, idempotency_key: RequestKey):
    return envelope(await service.create(session, user_id, payload, idempotency_key))


@router.get("", response_model=Envelope[ApplicationPage])
async def list_applications(user_id: CurrentUserId, session: SessionDep, status: ApplicationStatus | None = None,
                            outcome: Outcome | None = None, limit: Annotated[int, Query(ge=1, le=100)] = 20,
                            offset: Annotated[int, Query(ge=0)] = 0):
    return envelope(await service.list_applications(session, user_id, status, outcome, limit, offset))


@router.get("/summary")
async def summary(user_id: CurrentUserId, session: SessionDep):
    return envelope(await repo.summary(session, user_id))


@router.get("/{application_id}", response_model=Envelope[ApplicationData])
async def detail(application_id: UUID, user_id: CurrentUserId, session: SessionDep):
    return envelope(await service.detail(session, user_id, application_id))


@router.get("/{application_id}/agent-status")
async def agent_status(application_id: UUID, user_id: CurrentUserId, session: SessionDep):
    """Non-PII live stage reported by the active browser agent."""
    app = await repo.owned(session, user_id, application_id)
    return envelope({"application_id": str(app.id), "status": app.status, "live": get_stage(app.id)})


@router.get("/{application_id}/screenshot")
async def screenshot(application_id: UUID, user_id: CurrentUserId, session: SessionDep, storage: StorageDep):
    data = await service.screenshot(session, storage, user_id, application_id)
    return Response(content=data, media_type="image/png", headers={"Cache-Control": "private, max-age=300"})


@router.get("/{application_id}/fields")
async def fields(application_id: UUID, user_id: CurrentUserId, session: SessionDep):
    return envelope((await service.detail(session, user_id, application_id)).fields)


@router.post("/{application_id}/start", response_model=Envelope[ApplicationData])
async def start(application_id: UUID, user_id: CurrentUserId, session: SessionDep, adapter: AdapterDep, payload: PreparationRequest | None = None):
    return envelope(await service.start(session, user_id, application_id, adapter, ai_assist=bool(payload and payload.ai_assist)))


@router.post("/{application_id}/answers", response_model=Envelope[ApplicationData])
async def answers(application_id: UUID, payload: AnswersRequest, user_id: CurrentUserId, session: SessionDep, idempotency_key: RequestKey):
    return envelope(await service.answers(session, user_id, application_id, payload, idempotency_key))


@router.post("/{application_id}/review", response_model=Envelope[ApplicationData])
async def review(application_id: UUID, user_id: CurrentUserId, session: SessionDep, adapter: AdapterDep):
    return envelope(await service.review(session, user_id, application_id, adapter))


@router.post("/{application_id}/fields/{field_id}/draft", response_model=Envelope[ApplicationData])
async def draft(application_id: UUID, field_id: UUID, user_id: CurrentUserId, session: SessionDep,
                payload: DraftRequest | None = None):
    return envelope(await service.draft(session, user_id, application_id, field_id,
        ai_draft=bool(payload and payload.ai_draft)))


@router.post("/{application_id}/approve-submit", response_model=Envelope[ApplicationData])
async def approve(application_id: UUID, payload: ApprovalRequest, user_id: CurrentUserId, session: SessionDep,
                  idempotency_key: RequestKey, adapter: AdapterDep, storage: StorageDep):
    return envelope(await service.approve(session, user_id, application_id, payload, idempotency_key, adapter, storage=storage))


@router.post("/{application_id}/handoff", response_model=Envelope[ApplicationData])
async def handoff(application_id: UUID, payload: ApprovalRequest, user_id: CurrentUserId, session: SessionDep,
                  idempotency_key: RequestKey, adapter: AdapterDep):
    return envelope(await service.handoff(session, user_id, application_id, payload, idempotency_key, adapter))


@router.patch("/{application_id}", response_model=Envelope[ApplicationData])
async def patch(application_id: UUID, payload: ApplicationPatch, user_id: CurrentUserId, session: SessionDep):
    return envelope(await service.patch(session, user_id, application_id, payload))


@router.post("/{application_id}/recover", response_model=Envelope[ApplicationData])
async def recover(application_id: UUID, user_id: CurrentUserId, session: SessionDep):
    await service.recover_expired_operations(session, user_id, application_id)
    return envelope(await service.detail(session, user_id, application_id))
