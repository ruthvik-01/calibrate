"""Tests for multi-source ingestion features (CALIBRATE-009)."""

from app.services.url_utils import strip_utm


async def test_strip_utm_removes_tracking_params():
    """UTM parameters should be stripped for deduplication."""
    url = "https://jobs.example.com/123?utm_source=stapply&utm_medium=email&ref=abc"
    canonical = strip_utm(url)
    assert "utm_source" not in canonical
    assert "utm_medium" not in canonical
    assert "ref=abc" in canonical


async def test_strip_utm_preserves_non_utm_params():
    """Non-UTM parameters should be preserved."""
    url = "https://jobs.example.com/123?ref=abc&page=2"
    canonical = strip_utm(url)
    assert canonical == url