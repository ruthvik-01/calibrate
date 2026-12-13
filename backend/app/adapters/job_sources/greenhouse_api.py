"""Greenhouse API adapter for job ingestion."""

import httpx
from typing import Any
from app.adapters.job_sources.base import JobSourceAdapter


class GreenhouseAPIAdapter(JobSourceAdapter):
    """Greenhouse Boards API adapter."""

    name = "greenhouse_api"
    source_type = "ats_api"
    base_url = "https://boards-api.greenhouse.io/v1/boards"

    async def fetch(self) -> list[dict[str, Any]]:
        """Fetch jobs from Greenhouse API."""
        # Placeholder implementation
        return []