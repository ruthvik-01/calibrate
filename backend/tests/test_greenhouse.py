"""Unit tests for Greenhouse ATS adapter and MultiATSAdapter routing."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.adapters.ashby import AshbyAdapter
from app.adapters.greenhouse import GreenhouseAdapter, MultiATSAdapter, parse_greenhouse_url
from app.core.errors import AppError


def test_parse_greenhouse_url():
    assert parse_greenhouse_url("https://job-boards.greenhouse.io/discord/jobs/8945798002") == ("discord", "8945798002")
    assert parse_greenhouse_url("https://boards.greenhouse.io/figma/jobs/6280374004?gh_jid=6280374004") == ("figma", "6280374004")
    assert parse_greenhouse_url("https://jobs.ashbyhq.com/0g/f215ac30-02c2-4145-a7aa-17ed3f87ce1b/application") is None
    assert parse_greenhouse_url("http://boards.greenhouse.io/discord/jobs/123") is None


@pytest.mark.asyncio
async def test_greenhouse_inspect_maps_fields_and_skips_resume_text():
    fake_payload = {
        "id": 8945798002,
        "title": "Software Engineer",
        "questions": [
            {"label": "First Name", "required": True, "fields": [{"name": "first_name", "type": "input_text"}]},
            {"label": "Email", "required": True, "fields": [{"name": "email", "type": "input_text"}]},
            {
                "label": "Resume/CV",
                "required": True,
                "fields": [
                    {"name": "resume", "type": "input_file"},
                    {"name": "resume_text", "type": "textarea"},
                ],
            },
            {
                "label": "Authorized to work?",
                "required": True,
                "fields": [
                    {
                        "name": "question_123",
                        "type": "multi_value_single_select",
                        "values": [{"value": 1, "label": "Yes"}, {"value": 0, "label": "No"}],
                    }
                ],
            },
        ],
    }
    mock_resp = MagicMock(status_code=200)
    mock_resp.json.return_value = fake_payload

    mock_client = AsyncMock()
    mock_client.get.return_value = mock_resp
    mock_client.__aenter__.return_value = mock_client
    mock_client.__aexit__.return_value = None

    adapter = GreenhouseAdapter(load_resume=None, authorize=None)
    with patch("app.adapters.greenhouse.get_settings", return_value=MagicMock(browser_automation_enabled=True)), \
         patch("app.adapters.greenhouse.httpx.AsyncClient", return_value=mock_client):
        schema = await adapter.inspect("https://job-boards.greenhouse.io/discord/jobs/8945798002")

    assert schema["version"] == "greenhouse-v1"
    keys = [f["field_key"] for f in schema["fields"]]
    assert keys == ["first_name", "email", "resume", "question_123"]
    assert schema["fields"][1]["input_type"] == "email"
    assert schema["fields"][2]["input_type"] == "file"
    assert schema["fields"][3]["input_type"] == "select"
    assert schema["fields"][3]["options"] == [{"value": "1", "label": "Yes"}, {"value": "0", "label": "No"}]


@pytest.mark.asyncio
async def test_greenhouse_inspect_404_raises_job_unavailable():
    mock_resp = MagicMock(status_code=404)
    mock_client = AsyncMock()
    mock_client.get.return_value = mock_resp
    mock_client.__aenter__.return_value = mock_client
    mock_client.__aexit__.return_value = None

    adapter = GreenhouseAdapter(load_resume=None, authorize=None)
    with patch("app.adapters.greenhouse.get_settings", return_value=MagicMock(browser_automation_enabled=True)), \
         patch("app.adapters.greenhouse.httpx.AsyncClient", return_value=mock_client):
        with pytest.raises(AppError) as exc:
            await adapter.inspect("https://job-boards.greenhouse.io/discord/jobs/999999")
    assert exc.value.code == "JOB_UNAVAILABLE"


def test_multi_ats_adapter_routes_ashby_and_greenhouse():
    multi = MultiATSAdapter(AshbyAdapter(None), GreenhouseAdapter(None))
    with patch("app.adapters.greenhouse.get_settings", return_value=MagicMock(browser_automation_enabled=True)), \
         patch("app.adapters.ashby.get_settings", return_value=MagicMock(browser_automation_enabled=True)):
        multi.check_url("https://job-boards.greenhouse.io/discord/jobs/8945798002")
        multi.check_url("https://jobs.ashbyhq.com/0g/f215ac30-02c2-4145-a7aa-17ed3f87ce1b/application")
        with pytest.raises(AppError) as exc:
            multi.check_url("https://example.com/jobs/1")
        assert exc.value.code == "UNSUPPORTED_APPLICATION"
        assert "Greenhouse" in exc.value.message


def test_parse_greenhouse_url_rejects_custom_employer_career_sites():
    assert parse_greenhouse_url("https://www.databricks.com/company/careers/open-positions/job?gh_jid=8805655002") is None
    assert parse_greenhouse_url("https://stripe.com/jobs/search?gh_jid=8332467") is None
