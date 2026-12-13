"""Greenhouse job application adapter (TURIO-016)."""

async def apply_to_job(job_url: str, resume_url: str) -> str:
    return "manual_handoff"


async def check_form_fields(job_url: str) -> dict:
    return {}
