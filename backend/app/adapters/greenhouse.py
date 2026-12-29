"""Greenhouse job application adapter (API inspection + Playwright submission)."""

from __future__ import annotations

import logging
import os
import re
import tempfile
from pathlib import Path
from urllib.parse import urlparse

import httpx

from app.adapters.ashby import browser_operation, chromium_launch_kwargs, get_browser_semaphore
from app.core.config import get_settings
from app.core.errors import AppError
from app.ml.scoring import digest

logger = logging.getLogger(__name__)

GREENHOUSE_HOSTS = {"boards.greenhouse.io", "job-boards.greenhouse.io"}
GREENHOUSE_PATH_RE = re.compile(r"^/([a-zA-Z0-9_-]+)/jobs/(\d+)(?:/.*)?$")
CONFIRMATION_RE = re.compile(
    r"thank you for applying|application (has been )?(submitted|received)|we have received your application|application confirmed",
    re.IGNORECASE,
)
VERIFICATION_CODE_RE = re.compile(
    r"verification code|security code|enter the code|sent a code to your email",
    re.IGNORECASE,
)

VERSION = "greenhouse-v1"


def parse_greenhouse_url(url: str) -> tuple[str, str] | None:
    try:
        parts = urlparse(url)
    except ValueError:
        return None
    if parts.scheme != "https" or parts.hostname not in GREENHOUSE_HOSTS or parts.port not in {None, 443}:
        return None
    if parts.username or parts.password:
        return None
    match = GREENHOUSE_PATH_RE.match(parts.path)
    if not match:
        return None
    return match.group(1), match.group(2)


class GreenhouseAdapter:
    """Greenhouse ATS adapter matching Calibrate's explicit review & approval contract."""

    def __init__(self, load_resume, authorize=None):
        self.load_resume = load_resume
        self.authorize = authorize
        self.operation_token = None

    def check_url(self, url: str) -> tuple[str, str]:
        if not get_settings().browser_automation_enabled:
            raise AppError(
                "UNSUPPORTED_APPLICATION",
                "Browser assistance is disabled. You can open the employer site and track a manual application.",
                409,
            )
        parsed = parse_greenhouse_url(url)
        if not parsed:
            raise AppError(
                "UNSUPPORTED_APPLICATION",
                "Browser preparation supports HTTPS Ashby and Greenhouse job postings. Open other employer sites manually.",
                422,
            )
        return parsed

    async def inspect(self, url: str) -> dict:
        board, job_id = self.check_url(url)
        api_url = f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs/{job_id}"
        async with httpx.AsyncClient(timeout=20.0, follow_redirects=True) as client:
            resp = await client.get(api_url, params={"questions": "true"})
        if resp.status_code in (404, 410):
            raise AppError(
                "JOB_UNAVAILABLE",
                "The employer has removed this posting. It has been hidden from active jobs.",
                404,
            )
        if resp.status_code != 200:
            raise AppError(
                "BROWSER_ACTION_FAILED",
                f"Greenhouse returned HTTP {resp.status_code} while reading the application form.",
                503,
            )
        payload = resp.json()
        questions = payload.get("questions") or []
        fields = []
        seen: set[str] = set()
        for q in questions:
            label = (q.get("label") or "").strip()
            required = bool(q.get("required"))
            help_text = (q.get("description") or "").strip() or None
            subfields = q.get("fields") or []
            # For Resume / Cover Letter, prefer the file input and skip the companion *_text fallback.
            has_file = any(sf.get("type") == "input_file" for sf in subfields)
            for sf in subfields:
                name = (sf.get("name") or "").strip()
                gh_type = (sf.get("type") or "").strip()
                if not name or name in seen or gh_type == "input_hidden":
                    continue
                if has_file and gh_type != "input_file":
                    continue
                seen.add(name)
                options = []
                if gh_type == "input_file":
                    input_type = "file"
                elif gh_type == "textarea":
                    input_type = "textarea"
                elif gh_type == "multi_value_single_select":
                    input_type = "select"
                    options = [
                        {"value": str(v["value"]), "label": str(v["label"])}
                        for v in (sf.get("values") or [])
                        if v.get("value") is not None and v.get("label") is not None
                    ]
                elif gh_type == "multi_value_multi_select":
                    input_type = "multiselect"
                    options = [
                        {"value": str(v["value"]), "label": str(v["label"])}
                        for v in (sf.get("values") or [])
                        if v.get("value") is not None and v.get("label") is not None
                    ]
                elif name == "email":
                    input_type = "email"
                elif name == "phone":
                    input_type = "tel"
                else:
                    input_type = "text"
                fields.append(
                    {
                        "field_key": name,
                        "name": name,
                        "label": label or name.replace("_", " ").title(),
                        "input_type": input_type,
                        "required": required,
                        "source_locator": f"#{name}",
                        "options": options,
                        "help_text": help_text,
                        "gh_type": gh_type,
                    }
                )
        if not fields:
            raise AppError(
                "UNSUPPORTED_APPLICATION",
                "This Greenhouse posting has no supported application fields.",
                422,
            )
        return {
            "version": VERSION,
            "board": board,
            "job_id": job_id,
            "fields": fields,
            "manual_submission_required": False,
        }

    async def fill(self, url: str, snapshot: dict) -> dict:
        observed = await self.inspect(url)
        if digest(observed) != digest(snapshot["schema"]):
            raise AppError("CONFLICT", "The employer form changed. Prepare and review again.", 409)
        return {"verified": True, "form_schema_version": VERSION}

    @browser_operation
    async def submit(self, url: str, snapshot: dict) -> dict:
        board, job_id = self.check_url(url)
        if not self.authorize:
            raise AppError("SUBMISSION_NOT_APPROVED", "Submission requires live authorization.", 409)
        await self.authorize(snapshot)

        observed = await self.inspect(url)
        if digest(observed) != digest(snapshot["schema"]):
            raise AppError("CONFLICT", "The employer form changed. Prepare and review again.", 409)

        from playwright.async_api import async_playwright

        settings = get_settings()
        fields_by_key = {f["field_key"]: f for f in observed["fields"]}
        answers = snapshot.get("answers") or {}
        temp_files: list[str] = []

        try:
            async with get_browser_semaphore(settings.browser_max_concurrency):
                async with async_playwright() as driver:
                    browser = await driver.chromium.launch(**chromium_launch_kwargs(settings))
                    try:
                        context = await browser.new_context(accept_downloads=False)
                        page = await context.new_page()
                        page.set_default_timeout(15000)

                        target_url = f"https://job-boards.greenhouse.io/{board}/jobs/{job_id}"
                        response = await page.goto(target_url, wait_until="load")
                        if response is not None and response.status in (404, 410):
                            raise AppError(
                                "JOB_UNAVAILABLE",
                                "The employer has removed this posting. It has been hidden from active jobs.",
                                404,
                            )
                        try:
                            await page.wait_for_load_state("networkidle", timeout=5000)
                        except Exception:
                            pass
                        await page.wait_for_timeout(500)
                        if not parse_greenhouse_url(page.url):
                            raise AppError(
                                "UNSUPPORTED_APPLICATION",
                                "This employer hosts its own application page instead of Greenhouse. Apply on the employer site.",
                                422,
                            )
                        await page.wait_for_selector(
                            "form#application-form, form#application_form, #first_name",
                            timeout=15000,
                        )

                        await self.authorize(snapshot)

                        for key, value in answers.items():
                            field = fields_by_key.get(key)
                            if not field or value is None or value == "":
                                continue
                            locator = page.locator(f'[id="{key.replace("[]", "")}"], [name="{key}"]').first
                            if field["input_type"] == "file":
                                if value != snapshot.get("resume_id") or not self.load_resume:
                                    raise AppError("FORBIDDEN", "Only the reviewed, owned original resume may be uploaded.", 403)
                                filename, original = await self.load_resume(value)
                                safe_name = Path(filename or "resume.pdf").name
                                tmp_dir = tempfile.mkdtemp(prefix="calibrate_gh_")
                                tmp_path = os.path.join(tmp_dir, safe_name)
                                Path(tmp_path).write_bytes(original)
                                temp_files.append(tmp_path)
                                await locator.set_input_files(tmp_path)
                                continue

                            if field["input_type"] in ("select", "multiselect"):
                                values_to_pick = value if isinstance(value, list) else [value]
                                tag = await locator.evaluate("el => el.tagName")
                                if tag == "SELECT":
                                    await locator.select_option(value=[str(v) for v in values_to_pick] if len(values_to_pick) > 1 else str(values_to_pick[0]))
                                else:
                                    opt_map = {str(o["value"]): o["label"] for o in field.get("options", [])}
                                    for pick in values_to_pick:
                                        label_text = opt_map.get(str(pick), str(pick)).strip()
                                        container = locator.locator("xpath=ancestor::div[contains(@class,'select__container')][1]")
                                        toggle = container.locator('button[aria-label="Toggle flyout"]').first
                                        ctrl = container.locator('.select__control').first
                                        if await toggle.count():
                                            await toggle.scroll_into_view_if_needed()
                                            await toggle.click()
                                        elif await ctrl.count():
                                            await ctrl.scroll_into_view_if_needed()
                                            await ctrl.click()
                                        else:
                                            await locator.scroll_into_view_if_needed()
                                            await locator.click()
                                        await page.wait_for_timeout(200)
                                        exact_re = re.compile(rf"^\s*{re.escape(label_text)}\s*$")
                                        opt = page.locator('[role="option"]:visible').filter(has_text=exact_re).first
                                        if not await opt.count():
                                            await locator.fill(label_text)
                                            await page.wait_for_timeout(200)
                                            opt = page.locator('[role="option"]:visible').filter(has_text=exact_re).first
                                        if not await opt.count():
                                            opt = page.locator('[role="option"]:visible').filter(has_text=label_text).first
                                        if await opt.count():
                                            await opt.click()
                                        else:
                                            await locator.press("Enter")
                                continue

                            await locator.fill(str(value))

                        # Check for visible CAPTCHA challenge before clicking submit (never bypass).
                        captcha_visible = await page.evaluate(
                            """() => [...document.querySelectorAll('iframe[src*="recaptcha"], iframe[src*="hcaptcha"], iframe[src*="turnstile"]')].some(f => f.offsetWidth > 200 && f.offsetHeight > 200)"""
                        )
                        if captcha_visible:
                            raise AppError(
                                "SUBMISSION_VERIFICATION_FAILED",
                                "Greenhouse presented a CAPTCHA challenge. Complete it manually on the employer site.",
                                409,
                            )

                        await self.authorize(snapshot)
                        submit_btn = page.locator(
                            'form#application-form button[type="submit"], form#application_form input[type="submit"], button:has-text("Submit application")'
                        ).first
                        await submit_btn.click()

                        # Wait for confirmation page/banner, email verification code prompt, or validation error.
                        confirmed = False
                        confirmation_text = ""
                        for _ in range(30):
                            await page.wait_for_timeout(1000)
                            body_text = await page.evaluate("() => (document.body?.innerText || '').slice(0, 6000)")
                            if "/confirmation" in page.url or CONFIRMATION_RE.search(body_text):
                                confirmed = True
                                confirmation_text = "Greenhouse confirmed application submission."
                                break
                            if VERIFICATION_CODE_RE.search(body_text):
                                raise AppError(
                                    "SUBMISSION_VERIFICATION_FAILED",
                                    "Greenhouse requested an email security/verification code to finish submission. Check your email or complete manually on the employer site.",
                                    409,
                                )
                            captcha_after = await page.evaluate(
                                """() => [...document.querySelectorAll('iframe[src*="recaptcha"], iframe[src*="hcaptcha"], iframe[src*="turnstile"]')].some(f => f.offsetWidth > 200 && f.offsetHeight > 200)"""
                            )
                            if captcha_after:
                                raise AppError(
                                    "SUBMISSION_VERIFICATION_FAILED",
                                    "Greenhouse presented a CAPTCHA challenge after submit. Complete it manually on the employer site.",
                                    409,
                                )
                            errors = await page.evaluate(
                                """() => [...document.querySelectorAll('[role="alert"], .field-error, .error-message, .helper-text--error, [class*="error"]')].map(e => (e.innerText || '').trim()).filter(Boolean).slice(0, 5)"""
                            )
                            if errors:
                                logger.warning("greenhouse_submit_validation_errors url=%s errors=%s", target_url, errors)
                                raise AppError(
                                    "SUBMISSION_VERIFICATION_FAILED",
                                    f"Greenhouse reported validation errors: {'; '.join(errors[:2])}",
                                    409,
                                )

                        if not confirmed:
                            raise AppError(
                                "SUBMISSION_VERIFICATION_FAILED",
                                "Greenhouse did not confirm submission within 30 seconds. Check the employer site before retrying.",
                                409,
                            )
                        return {
                            "verified": True,
                            "confirmation": confirmation_text,
                            "form_schema_version": VERSION,
                            "adapter_version": "greenhouse-playwright-v1",
                        }
                    finally:
                        await browser.close()
        finally:
            for path in temp_files:
                try:
                    os.remove(path)
                    os.rmdir(os.path.dirname(path))
                except OSError:
                    pass


class MultiATSAdapter:
    """Dispatches application operations to Ashby or Greenhouse based on URL host."""

    def __init__(self, ashby_adapter, greenhouse_adapter):
        self.ashby = ashby_adapter
        self.greenhouse = greenhouse_adapter
        self._operation_token = None

    @property
    def operation_token(self):
        return self._operation_token

    @operation_token.setter
    def operation_token(self, value):
        self._operation_token = value
        self.ashby.operation_token = value
        self.greenhouse.operation_token = value

    @property
    def authorize_handoff(self):
        return getattr(self.ashby, "authorize_handoff", None)

    @authorize_handoff.setter
    def authorize_handoff(self, value):
        self.ashby.authorize_handoff = value

    async def load_resume(self, resume_id: str):
        return await self.ashby.load_resume(resume_id)

    def _for_url(self, url: str):
        if parse_greenhouse_url(url) is not None:
            return self.greenhouse
        return self.ashby

    def check_url(self, url: str):
        if parse_greenhouse_url(url) is not None:
            return self.greenhouse.check_url(url)
        try:
            return self.ashby.check_url(url)
        except AppError as exc:
            if exc.code == "UNSUPPORTED_APPLICATION" and "Ashby" in exc.message:
                raise AppError(
                    "UNSUPPORTED_APPLICATION",
                    "Browser preparation supports HTTPS Ashby and Greenhouse job postings. Open other employer sites manually.",
                    422,
                ) from exc
            raise

    async def inspect(self, url: str):
        return await self._for_url(url).inspect(url)

    async def fill(self, url: str, snapshot: dict):
        return await self._for_url(url).fill(url, snapshot)

    async def submit(self, url: str, snapshot: dict):
        return await self._for_url(url).submit(url, snapshot)

    async def handoff(self, url: str, snapshot: dict):
        return await self.ashby.handoff(url, snapshot)


# Legacy stub functions preserved for backward compatibility
async def apply_to_job(job_url: str, resume_url: str) -> str:
    return "manual_handoff"


async def check_form_fields(job_url: str) -> dict:
    return {}
