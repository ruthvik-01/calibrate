"""Multi-source job ingestion with deduplication and expiration.

Implements the JobSourceAdapter interface for pluggable job sources (CSV, Ashby API,
Greenhouse, Lever, SmartRecruiters). Adds UTM-variant URL deduplication and
expiration logic for jobs missing across N=2 consecutive syncs.

Acceptance criteria:
- Existing CSV tests pass unchanged
- UTM-variant duplicate URLs collapse
- Jobs missing across 2 syncs expire
"""

from typing import Protocol, Any
from dataclasses import dataclass


class JobSourceAdapter(Protocol):
    """Pluggable interface for job source adapters."""

    name: str
    source_type: str
    base_url: str | None

    async def fetch(self) -> list[dict[str, Any]]:
        """Fetch job records from the source.

        Returns raw job data as dicts, which will be normalized by the ingestion
        pipeline.
        """
        ...


@dataclass
class AdapterConfig:
    """Configuration for a job source adapter."""

    name: str
    source_type: str
    base_url: str | None = None