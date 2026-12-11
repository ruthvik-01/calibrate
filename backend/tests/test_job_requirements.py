"""Stated-requirement extraction stays fixed-choice and never guesses."""
from types import SimpleNamespace

import pytest

from app.services import job_requirements


def job(uuid, title="Backend Engineer", description="3+ years of Python. Bachelor's degree required."):
    return SimpleNamespace(id=uuid, title=title, company="Acme", description=description)


def test_each_posting_asks_two_questions_with_bucketed_criteria():
    items = job_requirements.items_for([job("j1")])
    assert [item["id"] for item in items] == ["j1:years", "j1:education"]
    assert set(items[0]["criteria"]) == set(job_requirements.YEARS)
    assert set(items[1]["criteria"]) == set(job_requirements.EDUCATION)
    # The posting itself is the only source; no profile data is present.
    assert "3+ years of Python" in items[0]["text"]
    assert "Acme" in items[0]["text"]


def test_unclear_answers_never_become_stored_requirements():
    years, education = job_requirements.accepted([job("j1")], {
        "j1:years": {"choice": "unclear", "confidence": None, "winner_probability": None},
        "j1:education": {"choice": "unclear", "confidence": None, "winner_probability": None},
    })
    assert years == {} and education == {}


def test_stated_answers_map_to_the_scoring_contract():
    years, education = job_requirements.accepted([job("j1")], {
        "j1:years": {"choice": "3-5", "confidence": None, "winner_probability": None},
        "j1:education": {"choice": "bachelor", "confidence": None, "winner_probability": None},
    })
    assert years["j1"]["min_years"] == 3.5
    assert years["j1"]["source"] == "ai_extracted"
    assert education["j1"] == ["bachelor"]


@pytest.mark.parametrize("decision", [
    {"choice": "seven years", "confidence": None},          # not an offered bucket
    {"choice": "3-5", "confidence": 0.2},                   # below the supported floor
    {"confidence": None},                                   # no choice at all
    None,                                                   # no decision
])
def test_unsupported_or_unoffered_answers_are_dropped(decision):
    years, education = job_requirements.accepted([job("j1")], {"j1:years": decision})
    assert years == {} and education == {}


def test_missing_decision_leaves_the_posting_untouched():
    years, education = job_requirements.accepted([job("j1")], {})
    assert years == {} and education == {}


async def test_no_postings_makes_no_provider_call(monkeypatch):
    async def forbidden(*args, **kwargs):
        pytest.fail("Provider called with no postings")

    monkeypatch.setattr(job_requirements, "assistance", forbidden)
    years, education, metadata = await job_requirements.extract(None, None, [])
    assert years == {} and education == {}
    assert metadata["status"] == "complete" and metadata["unresolved"] == 0
