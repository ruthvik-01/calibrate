"""Fixed-choice extraction of stated job requirements. Never invents one.

The source CSV has no structured education or years fields, so both columns are
left null at ingestion (`job_normalize.py`). This pass asks the model to pick a
bucket from the posting's own words. Anything the posting does not state stays
null: `unclear` is a first-class answer, not a fallback guess.

Two questions per posting, because the shared assistance contract is one
fixed-choice answer per question id. Both reuse the same bounded source text.
"""
from app.adapters.assistance import assistance, supported

# Buckets, not free text. `unclear` must stay available so an unstated
# requirement cannot be silently promoted into a scored signal.
YEARS = {
    "none": "No prior experience is stated as required.",
    "0-1": "Under one year, or an internship/new-grad posting.",
    "1-2": "At least one year and under three.",
    "3-5": "At least three years and under six.",
    "5-8": "At least five years and under nine.",
    "8+": "Eight or more years.",
    "unclear": "The posting does not state a years requirement.",
}
EDUCATION = {
    "none": "No formal education is stated as required.",
    "high_school": "A high-school diploma or equivalent.",
    "associate": "An associate degree.",
    "bachelor": "A bachelor's degree.",
    "master": "A master's degree.",
    "doctorate": "A doctorate or PhD.",
    "unclear": "The posting does not state an education requirement.",
}
# Midpoint of each bucket, used as `min_years` by `ml/scoring.py`.
MIDPOINT = {"none": 0.0, "0-1": 0.5, "1-2": 1.5, "3-5": 3.5, "5-8": 5.5, "8+": 8.0}

_INSTRUCTION = ("Read the posting and report only what it explicitly requires. "
    "Use unclear when the posting does not state it; never infer a requirement "
    "from the seniority of the title or from general expectations for the role.")


def items_for(jobs):
    items = []
    for job in jobs:
        text = f"Job title: {job.title}\nCompany: {job.company}\n\n{(job.description or '')[:6000]}"
        items.append({"id": f"{job.id}:years", "text": text, "instruction": _INSTRUCTION, "criteria": YEARS})
        items.append({"id": f"{job.id}:education", "text": text, "instruction": _INSTRUCTION, "criteria": EDUCATION})
    return items


def accepted(jobs, decisions):
    """Only supported, non-unclear answers become stored requirements."""
    years, education = {}, {}
    for job in jobs:
        year = decisions.get(f"{job.id}:years")
        if year and supported(year) and year.get("choice") in MIDPOINT:
            bucket = year["choice"]
            years[job.id] = {"min_years": MIDPOINT[bucket], "bucket": bucket, "source": "ai_extracted"}
        level = decisions.get(f"{job.id}:education")
        if level and supported(level) and level.get("choice") in EDUCATION and level["choice"] != "unclear":
            education[job.id] = [level["choice"]]
    return years, education


async def extract(session, user_id, jobs):
    """Return (years, education, metadata). Nothing is written to the session."""
    if not jobs:
        return {}, {}, {"status": "complete", "provider": None, "model": None, "unresolved": 0, "overflow": 0}
    async with assistance(session, user_id) as op:
        decisions = await op.evaluate(items_for(jobs))
    years, education = accepted(jobs, decisions)
    unresolved = len(jobs) - len({*years, *education})
    return years, education, {"status": op.status, "provider": op.provider, "model": op.model,
        "unresolved": unresolved, "overflow": op.overflow}
