"""Ashby CSV adapter for job ingestion.

Re-exports the existing ingest_dataset function for backward compatibility.
The Stapply dataset (data/ashby-jobs.csv) remains the primary source.
"""

from app.services.job_ingestion import ingest_dataset

__all__ = ["ingest_dataset"]