"""Ashby API adapter for job ingestion."""

import httpx
from typing import Any
from app.adapters.job_sources.base import JobSourceAdapter


class AshbyAPIAdapter(JobSourceAdapter):
    """Ashby Posting API adapter."""

    name = "ashby_api"
    source_type = "ats_api"
    base_url = "https://api.ashbyhq.com/posting-api"

    async def fetch(self) -> list[dict[str, Any]]:
        """Fetch jobs from Ashby API."""
        # Placeholder implementation
        return []