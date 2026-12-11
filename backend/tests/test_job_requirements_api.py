"""Opt-in requirement extraction route: fixed-choice, job-side text only."""
import pytest

from app.core.config import get_settings
from app.adapters import river
from support import auth_headers, job_row, write_jobs_csv
from app.services.job_ingestion import ingest_dataset


@pytest.fixture
async def dataset(session, tmp_path):
    # Distinct ats_id/url: identity is (source, external_id), so two rows
    # sharing the default fixture id would collapse into one posting.
    path = write_jobs_csv(tmp_path / "requirements.csv", [
        job_row(external_id="r1", ats_id="r1", title="Backend Engineer", company="Acme",
                url="https://jobs.ashbyhq.com/acme/r1",
                description="3+ years of Python. Bachelor's degree required."),
        job_row(external_id="r2", ats_id="r2", title="Office Assistant", company="Beta",
                url="https://jobs.ashbyhq.com/beta/r2",
                description="Friendly and organised."),
    ])
    await ingest_dataset(session, path=str(path))


async def test_disabled_assistance_writes_nothing(client, session, dataset):
    headers = await auth_headers(client)
    response = await client.post("/api/v1/jobs/requirements", headers=headers)
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["status"] == "unavailable"
    assert data["years_written"] == 0 and data["education_written"] == 0
    jobs = (await client.get("/api/v1/jobs", headers=headers)).json()["data"]["jobs"]
    assert all(not job["required_education"] and job["experience_requirement"] is None for job in jobs)


async def test_stated_requirements_are_stored_and_unstated_ones_are_not(client, monkeypatch, dataset):
    monkeypatch.setattr(get_settings(), "assistance_enabled", True)
    monkeypatch.setattr(river, "load_key", lambda: __import__("pydantic").SecretStr("synthetic"))

    async def evaluate(self, items):
        result = {}
        for item in items:
            stated = "3+ years of Python" in item["text"]
            if item["id"].endswith(":years"):
                result[item["id"]] = {"choice": "3-5" if stated else "unclear",
                                      "confidence": None, "winner_probability": None}
            else:
                result[item["id"]] = {"choice": "bachelor" if stated else "unclear",
                                      "confidence": None, "winner_probability": None}
        return result

    monkeypatch.setattr(river.RiverOperation, "evaluate", evaluate)
    headers = await auth_headers(client)
    data = (await client.post("/api/v1/jobs/requirements", headers=headers)).json()["data"]
    assert data["examined"] == 2
    assert data["years_written"] == 1 and data["education_written"] == 1
    assert data["unresolved"] == 1

    jobs = {job["title"]: job for job in (await client.get("/api/v1/jobs", headers=headers)).json()["data"]["jobs"]}
    assert jobs["Backend Engineer"]["experience_requirement"]["min_years"] == 3.5
    assert jobs["Backend Engineer"]["required_education"] == ["bachelor"]
    assert jobs["Office Assistant"]["experience_requirement"] is None
    assert jobs["Office Assistant"]["required_education"] == []


async def test_extraction_does_not_reprocess_a_posting(client, monkeypatch, dataset):
    monkeypatch.setattr(get_settings(), "assistance_enabled", True)
    monkeypatch.setattr(river, "load_key", lambda: __import__("pydantic").SecretStr("synthetic"))

    async def evaluate(self, items):
        return {item["id"]: {"choice": "3-5" if item["id"].endswith(":years") else "bachelor",
                             "confidence": None, "winner_probability": None} for item in items}

    monkeypatch.setattr(river.RiverOperation, "evaluate", evaluate)
    headers = await auth_headers(client)
    first = (await client.post("/api/v1/jobs/requirements", headers=headers)).json()["data"]
    second = (await client.post("/api/v1/jobs/requirements", headers=headers)).json()["data"]
    assert first["examined"] == 2
    assert second["examined"] == 0
