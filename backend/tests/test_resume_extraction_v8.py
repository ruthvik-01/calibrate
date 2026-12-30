"""Unit tests for rules-v8-universal-pdf extraction upgrades."""

import pytest

from app.services.resume_layout import ordered_text
from app.services.resume_parser import parse_resume
from app.services.resume_pipeline import PARSER_VERSION
from app.services.resume_text import normalize_text


class _FakePage:
    def __init__(self, words, width=612):
        self._words = words
        self.width = width

    def extract_words(self, x_tolerance=2, y_tolerance=3, keep_blank_chars=False):
        return self._words


def _w(text, x0, x1, top, bottom=None):
    return {"text": text, "x0": x0, "x1": x1, "top": top, "bottom": bottom if bottom is not None else top + 10}


def test_parser_version_bumped_to_v9():
    assert PARSER_VERSION == "rules-v9-universal-pdf"


def test_normalize_text_strips_cid_icons_and_collapses_spaced_caps_headings():
    raw = "Jane Doe\n(cid:127) jane@example.com (cid:45) +1 555 234 5678\n\nE X P E R I E N C E\nSoftware Engineer | Acme\n"
    cleaned = normalize_text(raw)
    assert "(cid:" not in cleaned
    assert "EXPERIENCE" in cleaned.splitlines()
    assert "jane@example.com" in cleaned


def test_sidebar_two_column_layout_splits_even_with_one_sided_headings():
    words = [
        # Left sidebar (no section heading, contact + 4 distinct lines)
        _w("Jane", 20, 48, 20), _w("Doe", 52, 74, 20),
        _w("jane@example.com", 20, 110, 40),
        _w("+1", 20, 32, 58), _w("555-234-5678", 36, 100, 58),
        _w("Austin,", 20, 56, 76), _w("TX", 60, 74, 76), _w("78701", 78, 104, 76),
        _w("github.com/janedoe", 20, 110, 94),
        # Right column (has section heading + body lines)
        _w("Experience", 200, 260, 20),
        _w("Senior", 200, 232, 40), _w("Engineer", 236, 280, 40), _w("|", 284, 288, 40), _w("Acme", 292, 320, 40),
        _w("Built", 200, 224, 58), _w("distributed", 228, 280, 58), _w("APIs", 284, 310, 58),
        _w("Education", 200, 255, 86),
        _w("B.S.", 200, 220, 104), _w("Computer", 224, 270, 104), _w("Science", 274, 312, 104),
    ]
    out = ordered_text(_FakePage(words), "")
    # Left sidebar block and right Experience block should not be merged on the same line.
    assert "jane@example.com" in out
    assert "Experience" in out
    assert "jane@example.com Senior Engineer" not in out


def test_extract_name_with_pipe_title_and_zip_location():
    text = (
        "Jane Doe | Senior Software Engineer\n"
        "Austin, TX 78701 | jane@example.com | +1 512 555 0199\n"
        "Summary\n"
        "Backend engineer focused on distributed systems.\n"
    )
    parsed = parse_resume(text)
    assert parsed.full_name == "Jane Doe"
    assert parsed.location == "Austin, TX 78701"
    assert parsed.contact_email == "jane@example.com"
    assert parsed.phone == "+1 512 555 0199"


def test_extract_indian_pin_location_and_full_text_contact_fallback():
    text = (
        "Aarav Sharma\n"
        "Hyderabad, Telangana 500081\n"
        "Summary\n"
        "Full-stack developer building web apps.\n"
        "Other\n"
        "Email: aarav.sharma@example.com\n"
        "LinkedIn: @aaravsharma\n"
        "https://github.com/aaravsharma\n"
    )
    parsed = parse_resume(text)
    assert parsed.full_name == "Aarav Sharma"
    assert parsed.location == "Hyderabad, Telangana 500081"
    assert parsed.contact_email == "aarav.sharma@example.com"
    assert parsed.linkedin_url == "https://www.linkedin.com/in/aaravsharma"
    assert parsed.github_url == "https://github.com/aaravsharma"


def test_three_part_experience_header_strips_location_and_work_mode():
    text = (
        "Jane Doe\n"
        "Experience\n"
        "Senior Backend Engineer | Acme Corp | Austin, TX | Remote | Jan 2022 - Present\n"
        "- Built fast APIs in Python.\n"
    )
    parsed = parse_resume(text)
    assert len(parsed.experiences) == 1
    exp = parsed.experiences[0]
    assert exp.title == "Senior Backend Engineer"
    assert exp.company == "Acme Corp"
    assert exp.start_date.year == 2022
    assert exp.start_date.month == 1


def test_education_strips_cgpa_and_parses_degree_without_in():
    text = (
        "Jane Doe\n"
        "Education\n"
        "B.S. Computer Science (GPA: 3.9/4.0), 2020 - 2024\n"
        "University of Texas at Austin\n"
    )
    parsed = parse_resume(text)
    assert len(parsed.educations) == 1
    edu = parsed.educations[0]
    assert edu.degree == "B.S."
    assert edu.field == "Computer Science"
    assert edu.institution == "University of Texas at Austin"
    assert edu.start_date.year == 2020
    assert edu.end_date.year == 2024


def test_skills_preserve_slash_terms_and_expanded_aliases():
    text = (
        "Jane Doe\n"
        "Areas of Expertise\n"
        "UI/UX, TCP/IP, PL/SQL, CI/CD, Python\n"
    )
    parsed = parse_resume(text)
    lowered = {s.lower() for s in parsed.skills}
    assert {"ui/ux", "tcp/ip", "pl/sql", "ci/cd", "python"} <= lowered


def test_two_line_experience_does_not_split_bullets_or_duplicate_company():
    text = (
        "Ruthvik P\n"
        "Experience\n"
        "Cloud, DevOps & AI Intern | May 2026 - Present\n"
        "Edubot Technologies\n"
        "- Built CI/CD pipelines using GitHub Actions.\n"
        "- Deployed containerized FastAPI services.\n"
        "- Automated cloud monitoring checks.\n"
    )
    parsed = parse_resume(text)
    assert len(parsed.experiences) == 1
    exp = parsed.experiences[0]
    assert exp.company == "Edubot Technologies"
    assert exp.title == "Cloud, DevOps & AI Intern"
    assert exp.start_date.year == 2026
    assert exp.start_date.month == 5
    assert exp.end_date is None
    assert "Built CI/CD pipelines" in (exp.description or "")
    assert "Automated cloud monitoring" in (exp.description or "")


def test_linkedin_subdomain_inline_and_schemeless_annotation():
    import io
    from pypdf import PdfWriter
    from pypdf.generic import DictionaryObject, ArrayObject, FloatObject, NameObject, TextStringObject
    from app.services.resume_text import extract_text

    parsed = parse_resume("Ruthvik P\nhttps://in.linkedin.com/in/ruthvik-p/\n")
    assert parsed.linkedin_url == "https://in.linkedin.com/in/ruthvik-p"

    parsed_inline = parse_resume("Ruthvik P\nruthvik@example.com | LinkedIn: @ruthvik-p\n")
    assert parsed_inline.linkedin_url == "https://www.linkedin.com/in/ruthvik-p"

    writer = PdfWriter()
    page = writer.add_blank_page(width=612, height=792)
    # Create minimal PDF with text + schemeless LinkedIn annotation
    from reportlab.pdfgen import canvas
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=(612, 792))
    c.drawString(50, 740, "Ruthvik P")
    c.drawString(50, 720, "LinkedIn")
    c.linkURL("linkedin.com/in/ruthvik-p", (50, 715, 110, 732), relative=0)
    c.save()
    extracted = extract_text(buf.getvalue(), "application/pdf")
    assert "https://linkedin.com/in/ruthvik-p" in extracted
    assert parse_resume(extracted).linkedin_url == "https://linkedin.com/in/ruthvik-p"
