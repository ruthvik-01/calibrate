"""Hosted form inspection and approved filling. Submission stays with the user."""
import asyncio
import html
import logging
import re
from datetime import datetime, timezone
from urllib.parse import parse_qs, urlparse

import httpx

from app.adapters.ashby_queries import PUBLIC_QUERIES, PUBLIC_QUERY_VARIANTS
from app.core.errors import AppError
from app.ml.scoring import digest

logger = logging.getLogger(__name__)

VERSION = "ashby-hosted-v1"
_GENERIC_HELP_RE = re.compile(r"^(?:type here|enter text|your answer)[.\s…]*$", re.IGNORECASE)
_SCALAR_RPC_TYPES = frozenset({
    "String", "LongText", "Email", "Phone", "Url", "Number",
    "Boolean", "ValueSelect", "Location", "File", "Date",
})
_PLAIN_INPUT_TYPES = {
    "LongText": "textarea",
    "Email": "email",
    "Phone": "tel",
    "Url": "url",
    "Number": "number",
    "File": "file",
    "String": "text",
}


def css_escape(value: str) -> str:
    """Escape a string per CSSOM §2.1 CSS.escape()."""
    if not value:
        return ""
    length = len(value)
    out: list[str] = []
    for index, ch in enumerate(value):
        code = ord(ch)
        if code == 0x0000:
            out.append("\uFFFD")
        elif (
            (0x0001 <= code <= 0x001F)
            or code == 0x007F
            or (index == 0 and 0x0030 <= code <= 0x0039)
            or (index == 1 and 0x0030 <= code <= 0x0039 and value[0] == "-")
        ):
            out.append(f"\\{code:x} ")
        elif index == 0 and length == 1 and ch == "-":
            out.append("\\-")
        elif (
            code >= 0x0080
            or ch in ("-", "_")
            or (0x0030 <= code <= 0x0039)
            or (0x0041 <= code <= 0x005A)
            or (0x0061 <= code <= 0x007A)
        ):
            out.append(ch)
        else:
            out.append("\\" + ch)
    return "".join(out)


def _strip_html_entities(html_str: str | None) -> str:
    if not html_str:
        return ""
    return html.unescape(re.sub(r"<[^>]*>", " ", html_str)).strip()


def _normalize_posting_metadata(posting: dict | None) -> tuple[dict | None, list[dict] | None, str | None]:
    """Normalize ApiJobPosting payload into the form metadata dict used by inspection."""
    if posting is None:
        return None, None, "The employer has removed this posting. It has been hidden from active jobs."
    deadline = posting.get("applicationDeadline")
    if deadline:
        parsed = datetime.fromisoformat(deadline.replace("Z", "+00:00"))
        if parsed.tzinfo is not None and parsed < datetime.now(timezone.utc):
            return None, None, "The employer's application deadline has passed. It has been hidden from active jobs."
    raw_form = posting["applicationForm"]
    forms = [raw_form, *(posting.get("surveyForms") or [])]
    form = {**raw_form, "sections": list(raw_form["sections"])}
    form["sections"] = [
        {**s, "_calibrate_form_index": index}
        for index, group in enumerate(forms)
        for s in group.get("sections") or []
    ]
    form["_calibrate_form_controls"] = (
        [{"definition_id": f.get("sourceFormDefinitionId"), "controls": f.get("formControls", [])} for f in forms]
        if any(f.get("formControls") for f in forms)
        else []
    )
    form["_calibrate_notice_id"] = (posting.get("automatedProcessingLegalNotice") or {}).get(
        "automatedProcessingLegalNoticeRuleId"
    )
    return form, forms, None


def schema_from_metadata(metadata: dict) -> dict | None:
    """Build an ashby-hosted-v1 schema directly from normalized ApiJobPosting metadata.

    Returns ``None`` when any field requires DOM inspection (e.g. ``isMany``, unknown
    field types, or select fields without ``selectableValues``) or when the payload
    shape is malformed, so callers fall back transparently to Chromium inspection.
    """
    try:
        return _build_schema_from_metadata(metadata)
    except (ValueError, KeyError, TypeError, AttributeError):
        return None


def _build_schema_from_metadata(metadata: dict) -> dict | None:
    if not isinstance(metadata, dict):
        return None
    fields: list[dict] = []
    for section in metadata.get("sections") or []:
        if section.get("isHidden"):
            continue
        form_index = section.get("_calibrate_form_index") or 0
        for entry in section.get("fieldEntries") or []:
            if entry.get("isHidden"):
                continue
            field = entry.get("field") or {}
            key = field.get("path") or ""
            fallback_key_title = re.sub(r"[_-]+", " ", re.sub(r"^_systemfield_", "", key)).strip() if key else ""
            title = next(
                (
                    v.strip()
                    for v in (field.get("title"), field.get("humanReadablePath"), fallback_key_title)
                    if isinstance(v, str) and v.strip()
                ),
                "",
            )
            if not key or not title:
                return None
            if field.get("isMany"):
                return None

            field_type = field.get("type")
            selectable_values = field.get("selectableValues") or []
            options: list[dict] = []

            if field_type == "Date":
                kind, input_type = "plain", "date"
            elif field_type == "Boolean":
                kind, input_type = "manual", "select"
                options = [{"value": "true", "label": "Yes"}, {"value": "false", "label": "No"}]
            elif field_type == "ValueSelect":
                if not selectable_values:
                    return None
                kind, input_type = "manual", "select"
                options = [
                    {"value": o["value"], "label": o["label"]}
                    for o in selectable_values
                    if not o.get("isArchived")
                ]
            elif field_type == "MultiValueSelect":
                if not selectable_values:
                    return None
                if len(selectable_values) > 1:
                    kind, input_type = "manual", "multiselect"
                    options = [
                        {"value": o["value"], "label": o["label"]}
                        for o in selectable_values
                        if not o.get("isArchived")
                    ]
                else:
                    kind, input_type = "plain", "checkbox"
            elif field_type in _PLAIN_INPUT_TYPES:
                kind, input_type = "plain", _PLAIN_INPUT_TYPES[field_type]
            elif field_type == "Location":
                kind, input_type = "manual", "text"
            else:
                return None

            source = f'[data-field-path="{css_escape(key)}"]'
            desc = _strip_html_entities(entry.get("descriptionHtml"))
            help_text = desc if desc and not _GENERIC_HELP_RE.fullmatch(desc) else None
            rpc_supported = bool(
                field_type in _SCALAR_RPC_TYPES
                or (field_type == "MultiValueSelect" and len(selectable_values) > 0)
            )
            fields.append(
                {
                    "field_key": key,
                    "name": key,
                    "label": title,
                    "input_type": input_type,
                    "required": bool(entry.get("isRequired")),
                    "source_locator": source,
                    "options": options,
                    "control_kind": kind,
                    "help_text": help_text,
                    "hosted_type": field_type,
                    "form_index": form_index,
                    "rpc_supported": rpc_supported,
                    "selectable_values": selectable_values,
                    "location_types": field.get("locationTypes") or None,
                }
            )

    if not fields or len(fields) > 100 or len({f["field_key"] for f in fields}) != len(fields):
        return None

    forms = metadata.get("_calibrate_form_controls") or []
    supported = (
        len(forms) > 0
        and all(
            len(f.get("controls") or []) == 1
            and bool(f["controls"][0].get("identifier"))
            and bool(re.fullmatch(r"submit", str(f["controls"][0].get("title") or ""), re.IGNORECASE))
            for f in forms
        )
        and all((not f["required"]) or f["rpc_supported"] for f in fields)
    )
    stable_forms = [
        {"definition_id": f.get("definition_id"), "controls": [{"title": c.get("title")} for c in f.get("controls") or []]}
        for f in forms
    ]
    return {
        "version": VERSION,
        "inspect_source": "graphql",
        "definition_id": metadata.get("sourceFormDefinitionId") or None,
        "fields": fields,
        "manual_submission_required": not supported,
        "submission_transport": "ashby-hosted-v2" if supported else None,
        "schema_contract_version": "stable-actions-v1" if supported else None,
        "form_controls": stable_forms,
        "notice_id": metadata.get("_calibrate_notice_id") or None,
    }


async def inspect_via_graphql(url: str) -> dict | None:
    """Fast-path hosted Ashby form inspection via pinned public ApiJobPosting GraphQL query.

    Raises ``AppError("JOB_UNAVAILABLE", ..., 404)`` for removed or expired postings.
    Returns ``None`` on network/HTTP/GraphQL errors or unsupported fields so the caller
    falls back transparently to Chromium inspection.
    """
    parts = urlparse(url)
    segments = parts.path.strip("/").split("/")
    if len(segments) < 2:
        return None
    company, posting_id = segments[:2]
    endpoint = "https://jobs.ashbyhq.com/api/non-user-graphql?op=ApiJobPosting"
    body = {
        "operationName": "ApiJobPosting",
        "variables": {
            "organizationHostedJobsPageName": company,
            "jobPostingId": posting_id,
        },
        "query": PUBLIC_QUERIES["ApiJobPosting"],
    }
    try:
        async with httpx.AsyncClient(timeout=10.0, follow_redirects=False) as client:
            response = await client.post(
                endpoint,
                json=body,
                headers={"Accept": "application/json", "Content-Type": "application/json"},
            )
    except httpx.HTTPError:
        logger.debug("ashby_graphql_inspect_http_error", exc_info=True)
        return None

    if response.status_code != 200:
        return None

    try:
        payload = response.json()
    except ValueError:
        return None

    if not isinstance(payload, dict) or payload.get("errors") or "jobPosting" not in (payload.get("data") or {}):
        return None

    try:
        metadata, _, unavailable = _normalize_posting_metadata(payload["data"]["jobPosting"])
    except (ValueError, KeyError, TypeError, AttributeError):
        return None

    if unavailable:
        raise AppError("JOB_UNAVAILABLE", unavailable, 404)
    if metadata is None:
        return None
    return schema_from_metadata(metadata)


def schemas_match(page, observed: dict, expected: dict) -> bool:
    """Fail-closed schema parity check supporting both DOM-inspected and GraphQL-inspected snapshots."""
    if not isinstance(observed, dict) or not isinstance(expected, dict):
        return False
    if expected.get("inspect_source") != "graphql":
        return digest(observed) == digest(expected)

    metadata = getattr(page, "_calibrate_hosted_form", None)
    canonical = schema_from_metadata(metadata) if metadata else None
    if canonical is None or digest(canonical) != digest(expected):
        return False

    if (
        observed.get("version") != expected.get("version")
        or observed.get("definition_id") != expected.get("definition_id")
        or automatic_supported(observed) != automatic_supported(expected)
        or observed.get("form_controls") != expected.get("form_controls")
        or observed.get("notice_id") != expected.get("notice_id")
    ):
        return False

    obs_fields = observed.get("fields")
    exp_fields = expected.get("fields")
    if obs_fields is None:
        obs_fields = []
    if exp_fields is None:
        exp_fields = []
    if not isinstance(obs_fields, list) or not isinstance(exp_fields, list):
        return False
    if len(obs_fields) != len(exp_fields):
        return False

    for obs_f, exp_f in zip(obs_fields, exp_fields):
        if not isinstance(obs_f, dict) or not isinstance(exp_f, dict):
            return False
        for attr in ("field_key", "required", "hosted_type", "form_index", "rpc_supported", "selectable_values", "location_types"):
            if obs_f.get(attr) != exp_f.get(attr):
                return False
    return True


def automatic_supported(form):
    return bool(form and form.get("version") == VERSION and form.get("submission_transport") == "ashby-hosted-v2"
                and form.get("schema_contract_version") == "stable-actions-v1"
                and form.get("manual_submission_required") is False)


def require_available(page):
    reason = getattr(page, "_calibrate_hosted_unavailable", None)
    if reason:
        raise AppError("JOB_UNAVAILABLE", reason, 404)


def bind_metadata(page, url):
    page._calibrate_metadata_ready = asyncio.Event()

    async def receive(response):
        if not public_read(response.request, url) or response.request.post_data_json["operationName"] != "ApiJobPosting":
            return
        try:
            payload = await response.json()
            if payload.get("errors") or "jobPosting" not in (payload.get("data") or {}):
                return
            form, forms, unavailable = _normalize_posting_metadata(payload["data"]["jobPosting"])
            if unavailable:
                page._calibrate_hosted_unavailable = unavailable
                return
            page._calibrate_hosted_forms = forms
            page._calibrate_hosted_form = form
        except (ValueError, KeyError, TypeError, AttributeError):
            pass
        finally:
            page._calibrate_metadata_ready.set()
    page.on("response", receive)


def public_read(request, application_url):
    """Permit only pinned public queries with posting/company-only variables."""
    target, page = urlparse(request.url), urlparse(application_url)
    if request.method != "POST" or target.path != "/api/non-user-graphql" or target.hostname != page.hostname:
        return False
    try:
        body = request.post_data_json
        operation = body["operationName"]
        variables = body["variables"]
        company, posting = page.path.strip("/").split("/")[:2]
        queries = (PUBLIC_QUERIES.get(operation), *PUBLIC_QUERY_VARIANTS.get(operation, []))
        if set(body) != {"operationName", "variables", "query"} or not isinstance(body["query"], str) or body["query"] not in queries:
            return False
        if parse_qs(target.query) != {"op": [operation]}:
            return False
        if operation == "ApiJobPosting":
            return variables == {"organizationHostedJobsPageName": company, "jobPostingId": posting}
        return operation == "ApiOrganizationFromHostedJobsPageName" and variables in (
            {"organizationHostedJobsPageName": company},
            {"organizationHostedJobsPageName": company, "searchContext": "JobPosting"},
        )
    except (ValueError, KeyError, TypeError):
        return False


RADIO_OPTIONS = r"""els => {
  const options = els.map(e=>({value:e.value,label:[...(e.labels||[])].map(l=>l.textContent.trim()).join(' ') || e.value}));
  if (new Set(options.map(o=>o.value)).size !== options.length)
    return options.map(o=>({value:o.label,label:o.label}));
  return options;
}"""

INSPECT_HOSTED = r"""metadata => {
  const radioOptions = """ + RADIO_OPTIONS + r""";
  const visible = el => !!(el.offsetWidth || el.offsetHeight || el.getClientRects().length);
  const fields = [];
  for (const section of metadata.sections || []) {
    if (section.isHidden) continue;
    for (const entry of section.fieldEntries || []) {
      if (entry.isHidden) continue;
      const field = entry.field, key = field.path;
      const source = '[data-field-path="' + CSS.escape(key) + '"]';
      const wrappers = [...document.querySelectorAll(source)].filter(visible);
      if (wrappers.length !== 1) return {error:'A hosted field is missing or ambiguous. Continue manually.'};
      const wrapper = wrappers[0], label = wrapper.querySelector('label, legend');
      const controls = [...wrapper.querySelectorAll('input,select,textarea')];
      const control = controls.find(e => e.type === 'file' || visible(e));
      const fallbackKeyTitle = key ? key.replace(/^_systemfield_/, '').replace(/[_-]+/g, ' ').trim() : '';
      const title = [label?.textContent, field.title, field.humanReadablePath, control?.getAttribute('aria-label'), fallbackKeyTitle].map(v=>v?.trim()).find(Boolean) || '';
      if (!key || !title) return {error:'A hosted field has no stable identity or label.'};
      let kind = 'manual', type = field.type === 'LongText' ? 'textarea' : field.type === 'Date' ? 'date' : 'text', options = [];
      if (field.type === 'Date' && !field.isMany) {
        kind = 'plain'; type = 'date';
      } else if (field.type === 'Boolean' && !field.isMany) {
        kind = control && control.type === 'checkbox' ? 'boolean' : 'manual';
        type = 'select';
        options = [{value:'true',label:'Yes'},{value:'false',label:'No'}];
      } else if (control && !field.isMany) {
        if (control.type === 'radio') {
          kind = 'radio'; type = 'select';
          options = radioOptions(controls.filter(e=>e.type==='radio'));
          if (new Set(options.map(o=>o.value)).size !== options.length)
            return {error:'A radio question has indistinguishable choices. Continue manually.'};
        } else if (control.tagName === 'SELECT') {
          kind = 'select'; type = 'select';
          options = [...control.options].filter(o=>o.value).map(o=>({value:o.value,label:o.text}));
        } else if (field.type === 'ValueSelect' && control.getAttribute('role') === 'combobox') {
          kind = 'manual'; type = 'select';
          options = (field.selectableValues || []).filter(o=>!o.isArchived).map(o=>({value:o.value,label:o.label}));
        } else if (field.type === 'MultiValueSelect' && field.selectableValues?.length > 1) {
          kind = 'manual'; type = 'multiselect';
          options = field.selectableValues.filter(o=>!o.isArchived).map(o=>({value:o.value,label:o.label}));
        } else if (control.getAttribute('role') !== 'combobox' && ['text','email','tel','url','number','checkbox','file','textarea'].includes(control.type)) {
          kind = 'plain'; type = control.type;
        }
      }
      const description = document.createElement('textarea');
      description.innerHTML = (entry.descriptionHtml || '').replace(/<[^>]*>/g,' ');
      const help = [description.value.trim(),control?.getAttribute('placeholder')?.trim()]
        .filter(v=>v && !/^(type here|enter text|your answer)[.\s…]*$/i.test(v));
      const supported = !field.isMany && ['String','LongText','Email','Phone','Url','Number','Boolean','ValueSelect','Location','File','Date'].includes(field.type)
        || (!field.isMany && field.type === 'MultiValueSelect' && field.selectableValues?.length > 0);
      fields.push({field_key:key,name:key,label:title,input_type:type,required:!!entry.isRequired,
        source_locator:source,options,control_kind:kind,help_text:help.join(' ') || null,
        hosted_type:field.type,form_index:section._calibrate_form_index || 0,rpc_supported:!!supported,
        selectable_values:field.selectableValues || [],location_types:field.locationTypes || null});
    }
  }
  if (!fields.length || fields.length > 100 || new Set(fields.map(f=>f.field_key)).size !== fields.length)
    return {error:'Hosted fields must have bounded, unique identities.'};
  const keys = new Set(fields.map(f=>f.field_key));
  if ([...document.querySelectorAll('[data-field-path]')].some(el=>visible(el) && !keys.has(el.dataset.fieldPath)))
    return {error:'The page contains a field missing from its public form schema. Continue manually.'};
  const forms = metadata._calibrate_form_controls || [];
  const supported = forms.length > 0 && forms.every(f=>f.controls.length === 1 && f.controls[0].identifier && /^submit$/i.test(f.controls[0].title))
    && fields.every(f=>!f.required || f.rpc_supported);
  const stableForms = forms.map(f=>({definition_id:f.definition_id,controls:f.controls.map(c=>({title:c.title}))}));
  return {version:'ashby-hosted-v1',definition_id:metadata.sourceFormDefinitionId || null,fields,
    manual_submission_required:!supported,submission_transport:supported ? 'ashby-hosted-v2' : null,
    schema_contract_version:supported ? 'stable-actions-v1' : null,form_controls:stableForms,notice_id:metadata._calibrate_notice_id || null};
}"""


async def schema(page):
    if hasattr(page, "_calibrate_metadata_ready"):
        await asyncio.wait_for(page._calibrate_metadata_ready.wait(), 15)
    require_available(page)
    metadata = getattr(page, "_calibrate_hosted_form", None)
    if not metadata:
        raise AppError("UNSUPPORTED_APPLICATION", "The hosted application form could not be read. The posting may have expired.", 422)
    # Include optional survey questions; never silently omit a rendered section.
    result = await page.evaluate(INSPECT_HOSTED, metadata)
    if result.get("error"):
        raise AppError("UNSUPPORTED_APPLICATION", result["error"], 422)
    return result


async def fill(page, snapshot, resume):
    """Fill reviewed supported controls; return fields needing the user's browser interaction."""
    observed = await schema(page)
    if not schemas_match(page, observed, snapshot["schema"]):
        raise AppError("CONFLICT", "The employer form changed. Prepare and review again.", 409)
    keys = {f["field_key"] for f in observed["fields"]}
    if set(snapshot["answers"]) - keys:
        raise AppError("CONFLICT", "The review contains unknown fields.", 409)
    manual = []
    # Upload first, then write reviewed text values over any upload defaults.
    fields = sorted(observed["fields"], key=lambda f: f["input_type"] != "file")
    for field in fields:
        if not field["required"] and field["field_key"] not in snapshot["answers"]:
            continue
        value = snapshot["answers"].get(field["field_key"])
        wrapper = page.locator(field["source_locator"])
        kind = field["control_kind"]
        if (kind == "boolean"):
            if isinstance(value, bool):
                checked = value
            elif isinstance(value, str) and value.strip().casefold() in {"true", "false", "yes", "no"}:
                checked = value.strip().casefold() in {"true", "yes"}
            else:
                raise AppError("MISSING_REQUIRED_FIELD", "Confirm yes or no for this question.", 422)
            control = wrapper.locator('input[type="checkbox"]')
            await control.set_checked(checked)
            if await control.is_checked() != checked:
                raise AppError("BROWSER_ACTION_FAILED", "A filled value differs from your reviewed answer.", 409)
            continue
        if kind == "manual":
            manual.append(field["label"])
            continue
        if field["input_type"] == "file":
            if value:
                if value != snapshot["resume_id"] or resume is None:
                    raise AppError("FORBIDDEN", "Only the reviewed original resume can be uploaded.", 403)
                await wrapper.locator('input[type="file"]').set_input_files(resume)
            continue
        if kind == "radio":
            if value:
                radio = wrapper.locator('input[type="radio"]')
                options = await radio.evaluate_all(RADIO_OPTIONS)
                matches = [index for index, option in enumerate(options) if option["value"] == value]
                if options != field["options"] or len(matches) != 1:
                    raise AppError("CONFLICT", f"A reviewed option for {field['label']} is no longer available. Prepare and review again.", 409)
                await radio.nth(matches[0]).check()
                if not await radio.nth(matches[0]).is_checked():
                    raise AppError("BROWSER_ACTION_FAILED", "A filled choice differs from your reviewed answer.", 409)
            else:
                manual.append(field["label"])
            continue
        control = wrapper.locator("input,select,textarea").first
        if kind == "select":
            await control.select_option(value or "")
        elif field["input_type"] == "checkbox":
            await control.set_checked(bool(value))
        else:
            await control.fill(value or "")
        actual = await control.is_checked() if field["input_type"] == "checkbox" else await control.input_value()
        expected = bool(value) if field["input_type"] == "checkbox" else value or ""
        if actual != expected:
            raise AppError("BROWSER_ACTION_FAILED", "A filled value differs from your reviewed answer.", 409)
    return manual
