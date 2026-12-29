"""Profile reads and user-confirmed updates (API_SPEC.md section 3)."""

import logging
from uuid import UUID

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.application import SavedAnswer
from app.models.profile import Profile
from app.core.errors import AppError
from app.repositories import applications as app_repo
from app.repositories import profiles as profile_repo
from app.repositories.profiles import ProfileEntities
from app.services import form_mapping as mapping
from app.schemas.profile import (
    EducationData,
    ExperienceData,
    ProfileUpdateRequest,
    ProfileWithEntities,
    ProjectData,
    SkillData,
)
from app.services.resume_parser import ParsedEducation, ParsedExperience, ParsedProject

logger = logging.getLogger(__name__)

_ENTITY_FIELDS = frozenset({"skills", "experiences", "educations", "projects"})


def _split_full_name(full_name: str | None) -> tuple[str | None, str | None]:
    parts = (full_name or "").strip().split()
    if not parts:
        return None, None
    return parts[0], (" ".join(parts[1:]) if len(parts) >= 2 else None)


def to_profile_data(profile: Profile, entities: ProfileEntities) -> ProfileWithEntities:
    derived_first, derived_last = _split_full_name(profile.full_name)
    first_name = profile.first_name if profile.first_name is not None else derived_first
    last_name = profile.last_name if profile.last_name is not None else derived_last
    return ProfileWithEntities(
        id=profile.id,
        version=profile.version,
        full_name=profile.full_name,
        first_name=first_name,
        last_name=last_name,
        contact_email=profile.contact_email,
        summary=profile.summary,
        certifications=profile.certifications,
        achievements=profile.achievements,
        phone=profile.phone,
        location=profile.location,
        preferred_roles=profile.preferred_roles,
        linkedin_url=profile.linkedin_url,
        github_url=profile.github_url,
        portfolio_url=profile.portfolio_url,
        work_authorization_status=profile.work_authorization_status,
        sponsorship_required=profile.sponsorship_required,
        updated_at=profile.updated_at,
        skills=[
            SkillData(name=item.name, normalized_name=item.normalized_name)
            for item in entities.skills
        ],
        experiences=[
            ExperienceData(
                company=item.company,
                title=item.title,
                start_date=item.start_date,
                end_date=item.end_date,
                description=item.description,
            )
            for item in entities.experiences
        ],
        educations=[
            EducationData(
                institution=item.institution,
                degree=item.degree,
                field=item.field,
                start_date=item.start_date,
                end_date=item.end_date,
            )
            for item in entities.educations
        ],
        projects=[
            ProjectData(
                name=item.name,
                description=item.description,
                technologies=item.technologies or [],
            )
            for item in entities.projects
        ],
    )


async def get_profile(session: AsyncSession, *, user_id) -> ProfileWithEntities:
    profile = await profile_repo.get_or_create(session, user_id)
    entities = await profile_repo.load_entities(session, user_id)
    return to_profile_data(profile, entities)


_ESSENTIAL_INTENTS = frozenset({
    "full_name", "first_name", "last_name", "email", "phone", "location",
    "linkedin_url", "github_url", "portfolio_url", "resume",
})


def _format_answer_display(field, raw_value) -> str:
    if isinstance(raw_value, bool):
        return "Yes" if raw_value else "No"
    if isinstance(raw_value, str):
        low = raw_value.strip().lower()
        if low == "true":
            return "Yes"
        if low == "false":
            return "No"
    options_map = {str(opt.get("value")): str(opt.get("label") or opt.get("value")) for opt in (field.options or []) if isinstance(opt, dict)}
    if isinstance(raw_value, list):
        return ", ".join(options_map.get(str(v), str(v)) for v in raw_value)
    if raw_value is None:
        return ""
    return options_map.get(str(raw_value), str(raw_value))


async def list_saved_answers(session: AsyncSession, *, user_id: UUID) -> list[dict]:
    saved_rows = {
        row.question_key: row
        for row in (await session.execute(select(SavedAnswer).where(SavedAnswer.user_id == user_id))).scalars()
    }
    pairs = await app_repo.authored_answers(session, user_id, limit=500)
    items: list[dict] = []
    seen_keys: set[str] = set()
    for field, answer in pairs:
        if field.input_type == "file" or field.normalized_intent in _ESSENTIAL_INTENTS:
            continue
        qkey = mapping.question_key(field)
        if qkey in seen_keys:
            continue
        seen_keys.add(qkey)
        saved_row = saved_rows.get(qkey) or saved_rows.get(mapping.legacy_question_key(field))
        effective_key = saved_row.question_key if saved_row is not None else qkey
        val = saved_row.value if saved_row is not None else answer.value
        if not mapping.has_value(val):
            continue
        items.append({
            "question_key": effective_key,
            "label": field.label,
            "input_type": field.input_type,
            "value": val,
            "display_value": _format_answer_display(field, val),
            "saved_for_reuse": saved_row is not None,
        })
    return items


async def delete_saved_answer(session: AsyncSession, *, user_id: UUID, question_key: str) -> None:
    await session.execute(
        delete(SavedAnswer).where(SavedAnswer.user_id == user_id, SavedAnswer.question_key == question_key)
    )
    await session.commit()


async def get_profile_version(session: AsyncSession, *, user_id) -> int:
    """Just the version, for callers that only compare it.

    `get_profile` loads four entity sets and commits; ranking and match
    staleness checks need the version alone and were paying for all of it.
    """
    profile = await profile_repo.get_or_create(session, user_id)
    return profile.version


async def update_profile(
    session: AsyncSession, *, user_id, payload: ProfileUpdateRequest
) -> ProfileWithEntities:
    """Apply a user's corrections.

    These values are what later phases read: extraction only ever seeds them.
    """
    profile = await profile_repo.get_or_create(session, user_id, lock=True)
    if payload.expected_profile_version is not None and payload.expected_profile_version != profile.version:
        await session.rollback()
        raise AppError("CONFLICT", "Your profile changed. Reload it before saving these suggestions.", 409)
    changes = payload.model_dump(exclude_unset=True)
    changes.pop("expected_profile_version", None)

    for name, value in changes.items():
        if name not in _ENTITY_FIELDS:
            setattr(profile, name, value)
            edited = set(profile.user_edited_fields or [])
            edited.add(name)
            profile.user_edited_fields = sorted(edited)

    # Keep first_name, last_name, and full_name synchronized without clobbering
    # explicit multi-word first or last names when both are provided.
    edited = set(profile.user_edited_fields or [])
    has_first = "first_name" in changes
    has_last = "last_name" in changes
    has_full = "full_name" in changes
    if has_full and not (has_first and has_last):
        derived_first, derived_last = _split_full_name(profile.full_name)
        if not has_first:
            profile.first_name = derived_first
            edited.add("first_name")
        if not has_last:
            profile.last_name = derived_last
            edited.add("last_name")
    elif (has_first or has_last) and not has_full:
        derived_first, derived_last = _split_full_name(profile.full_name)
        eff_first = profile.first_name if (has_first or profile.first_name is not None) else derived_first
        eff_last = profile.last_name if (has_last or profile.last_name is not None) else derived_last
        if not has_first and profile.first_name is None:
            profile.first_name = eff_first
        if not has_last and profile.last_name is None:
            profile.last_name = eff_last
        joined = " ".join(p.strip() for p in (eff_first, eff_last) if p and p.strip())
        profile.full_name = joined or None
        edited.add("full_name")
    profile.user_edited_fields = sorted(edited)

    # Rows the user submits are authored by the user, so they carry no resume
    # provenance. Extraction is the only source that sets source_resume_id.
    if "skills" in changes:
        await profile_repo.replace_skills(
            session, user_id=user_id, names=changes["skills"], source_resume_id=None
        )
    if "experiences" in changes:
        await profile_repo.replace_experiences(
            session,
            user_id=user_id,
            experiences=[
                ParsedExperience(**item.model_dump()) for item in payload.experiences or []
            ],
            source_resume_id=None,
        )
    if "educations" in changes:
        await profile_repo.replace_educations(
            session,
            user_id=user_id,
            educations=[ParsedEducation(**item.model_dump()) for item in payload.educations or []],
            source_resume_id=None,
        )
    if "projects" in changes:
        await profile_repo.replace_projects(
            session,
            user_id=user_id,
            projects=[
                ParsedProject(
                    name=item.name,
                    description=item.description,
                    technologies=item.technologies,
                )
                for item in payload.projects or []
            ],
            source_resume_id=None,
        )

    # Cached matching and mapping key off this, so it must change whenever the
    # profile does (ADR-019).
    profile.version += 1
    await session.flush()

    entities = await profile_repo.load_entities(session, user_id)
    await session.commit()

    logger.info(
        "profile_updated",
        extra={
            "extra_fields": {
                "user_id": str(user_id),
                "profile_version": profile.version,
                "fields": sorted(changes),
            }
        },
    )
    return to_profile_data(profile, entities)


_ESSENTIAL_INTENTS = frozenset({
    "full_name", "first_name", "last_name", "email", "phone", "location",
    "linkedin_url", "github_url", "portfolio_url", "resume",
})


def _format_answer_display(field, raw_value) -> str:
    if isinstance(raw_value, bool):
        return "Yes" if raw_value else "No"
    if isinstance(raw_value, str):
        low = raw_value.strip().lower()
        if low == "true":
            return "Yes"
        if low == "false":
            return "No"
    options_map = {str(opt.get("value")): str(opt.get("label") or opt.get("value")) for opt in (field.options or []) if isinstance(opt, dict)}
    if isinstance(raw_value, list):
        return ", ".join(options_map.get(str(v), str(v)) for v in raw_value)
    if raw_value is None:
        return ""
    return options_map.get(str(raw_value), str(raw_value))


async def list_saved_answers(session: AsyncSession, *, user_id: UUID) -> list[dict]:
    saved_rows = {
        row.question_key: row
        for row in (await session.execute(select(SavedAnswer).where(SavedAnswer.user_id == user_id))).scalars()
    }
    pairs = await app_repo.authored_answers(session, user_id, limit=500)
    items: list[dict] = []
    seen_keys: set[str] = set()
    for field, answer in pairs:
        if field.input_type == "file" or field.normalized_intent in _ESSENTIAL_INTENTS:
            continue
        qkey = mapping.question_key(field)
        if qkey in seen_keys:
            continue
        seen_keys.add(qkey)
        saved_row = saved_rows.get(qkey) or saved_rows.get(mapping.legacy_question_key(field))
        effective_key = saved_row.question_key if saved_row is not None else qkey
        val = saved_row.value if saved_row is not None else answer.value
        if not mapping.has_value(val):
            continue
        items.append({
            "question_key": effective_key,
            "label": field.label,
            "input_type": field.input_type,
            "value": val,
            "display_value": _format_answer_display(field, val),
            "saved_for_reuse": saved_row is not None,
        })
    return items


async def delete_saved_answer(session: AsyncSession, *, user_id: UUID, question_key: str) -> None:
    await session.execute(
        delete(SavedAnswer).where(SavedAnswer.user_id == user_id, SavedAnswer.question_key == question_key)
    )
    await session.commit()
