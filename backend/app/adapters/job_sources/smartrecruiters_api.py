"""SmartRecruiters API adapter for job ingestion."""

import httpx
from typing import Any
from app.adapters.job_sources.base import JobSourceAdapter


class SmartRecruitersAPIAdapter(JobSourceAdapter):
    """SmartRecruiters Jobs API adapter."""

    name = "smartrecruiters_api"
    source_type = "ats_api"
    base_url = "https://api.smartrecruiters.com/v1/companies"

    async def fetch(self) -> list[dict[str, Any]]:
        """Fetch jobs from SmartRecruiters API."""
        # Placeholder implementation
        return []