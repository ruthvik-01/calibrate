"""Lever API adapter for job ingestion."""

import httpx
from typing import Any
from app.adapters.job_sources.base import JobSourceAdapter


class LeverAPIAdapter(JobSourceAdapter):
    """Lever Postings API adapter."""

    name = "lever_api"
    source_type = "ats_api"
    base_url = "https://api.lever.co/v0/postings"

    async def fetch(self) -> list[dict[str, Any]]:
        """Fetch jobs from Lever API."""
        # Placeholder implementation
        return []