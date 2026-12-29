"""Hosted preparation and manual handoff; no employer submissions."""
import copy
import io
import json

import pytest

from app.adapters.ashby import AshbyAdapter
from app.core.config import get_settings
from app.core.errors import AppError
from test_applications import FORM, flow


def test_ashby_posting_outside_original_trial_is_eligible(monkeypatch):
    monkeypatch.setattr(get_settings(), "browser_automation_enabled", True)
    AshbyAdapter(None).check_url("https://jobs.ashbyhq.com/0x/c6510c38-a082-4d6b-8872-4645071543f3/application")


@pytest.mark.parametrize("url", [
    "http://jobs.ashbyhq.com/0x/job/application",
    "https://jobs.ashbyhq.com.evil.invalid/0x/job/application",
    "https://user@jobs.ashbyhq.com/0x/job/application",
    "https://jobs.ashbyhq.com:8443/0x/job/application",
    "https://jobs.ashbyhq.com/",
    "https://jobs.ashbyhq.com/../job/application",
])
def test_ashby_url_boundary_remains_restricted(monkeypatch, url):
    monkeypatch.setattr(get_settings(), "browser_automation_enabled", True)
    with pytest.raises(AppError):
        AshbyAdapter(None).check_url(url)


async def hosted_review(client, flow):
    headers, app, adapter = flow
    schema = copy.deepcopy(FORM)
    schema["version"] = "ashby-hosted-v1"
    schema["fields"] = schema["fields"][:2]

    async def inspect(url):
        return copy.deepcopy(schema)

    adapter.inspect = inspect
    prefix = f"/api/v1/applications/{app['id']}"
    assert (await client.post(prefix + "/start", headers=headers)).status_code == 200
    result = await client.post(prefix + "/review", headers=headers)
    assert result.status_code == 200, result.text
    return headers, prefix, adapter, result.json()["data"]


async def test_hosted_review_does_not_send_values_before_handoff_approval(client, flow):
    _, _, adapter, data = await hosted_review(client, flow)
    assert data["manual_submission_required"] is True
    assert data["review_token"]
    assert adapter.fills == [] and adapter.submissions == []


async def test_hosted_automatic_submission_is_rejected(client, flow):
    headers, prefix, adapter, data = await hosted_review(client, flow)
    response = await client.post(prefix + "/approve-submit", headers={**headers, "Idempotency-Key": "no-auto"},
        json={"approved": True, "review_token": data["review_token"]})
    assert response.status_code == 422
    assert adapter.submissions == []


async def test_handoff_requires_current_review_and_never_marks_submitted(client, flow):
    headers, prefix, adapter, data = await hosted_review(client, flow)
    handoffs = []

    async def handoff(url, snapshot):
        handoffs.append(copy.deepcopy(snapshot))

    adapter.handoff = handoff
    payload = {"approved": True, "review_token": data["review_token"]}
    assert (await client.post(prefix + "/handoff", headers={"Idempotency-Key": "unauthenticated"}, json=payload)).status_code == 401
    from support import auth_headers
    other = await auth_headers(client, "other-handoff@example.com")
    assert (await client.post(prefix + "/handoff", headers={**other, "Idempotency-Key": "other-owner"}, json=payload)).status_code == 404
    assert (await client.post(prefix + "/handoff", headers={**headers, "Idempotency-Key": "unapproved"},
        json={**payload, "approved": False})).status_code == 422
    assert (await client.post(prefix + "/handoff", headers={**headers, "Idempotency-Key": "stale"},
        json={**payload, "review_token": "0" * 64})).status_code == 409
    request_headers = {**headers, "Idempotency-Key": "manual-handoff"}
    response = await client.post(prefix + "/handoff", headers=request_headers, json=payload)
    assert response.status_code == 200, response.text
    result = response.json()["data"]
    assert result["status"] == "ready_for_review" and result["submitted_at"] is None
    assert result["submission_method"] is None and result["review_token"] is None
    assert any(event["event_type"] == "manual_handoff_ready" for event in result["events"])
    assert len(handoffs) == 1 and handoffs[0]["answers"]["name"] == "Candidate One"
    repeated = await client.post(prefix + "/handoff", headers=request_headers, json=payload)
    assert repeated.json()["data"] == result and len(handoffs) == 1
    assert adapter.submissions == []


async def test_failed_handoff_remains_unsubmitted_and_replay_does_not_reopen(client, flow):
    headers, prefix, adapter, data = await hosted_review(client, flow)
    async def handoff(url, snapshot):
        raise AppError("BROWSER_ACTION_FAILED", "Synthetic browser startup failure", 503)
    adapter.handoff = handoff
    payload = {"approved": True, "review_token": data["review_token"]}
    headers = {**headers, "Idempotency-Key": "failed-handoff"}
    response = await client.post(prefix + "/handoff", headers=headers, json=payload)
    assert response.status_code == 200, response.text
    result = response.json()["data"]
    assert result["status"] == "automation_failed" and result["submitted_at"] is None
    assert result["review_token"] is None and result["operation_kind"] is None
    assert (await client.post(prefix + "/handoff", headers=headers, json=payload)).json()["data"] == result
    assert adapter.submissions == []


async def test_browser_bootstrap_rechecks_authorization_before_releasing_values(monkeypatch):
    from app.adapters import ashby
    monkeypatch.setattr(get_settings(), "browser_automation_enabled", True)
    class Input(io.BytesIO):
        saved = b""
        def close(self):
            self.saved = self.getvalue()
            super().close()
    class Process:
        def __init__(self):
            self.stdin = Input()
            self.stdout = io.BytesIO(b'{"inspected":true}\n{"ready":true}\n')
            self.killed = False
        def kill(self):
            self.killed = True
        def wait(self):
            return 0
    process = Process()
    monkeypatch.setattr(ashby.subprocess, "Popen", lambda *args, **kwargs: process)
    calls = []
    async def authorize(snapshot):
        calls.append(snapshot)
        if len(calls) == 2:
            raise AppError("SUBMISSION_NOT_APPROVED", "Profile changed during bootstrap", 409)
    adapter = AshbyAdapter(None)
    adapter.authorize_handoff = authorize
    snapshot = {"schema": {"version": "ashby-hosted-v1", "fields": []}, "answers": {}, "resume_id": None}
    with pytest.raises(AppError, match="changed"):
        await adapter.handoff("https://jobs.ashbyhq.com/0x/fixture/application", snapshot)
    assert len(calls) == 2 and process.killed
    lines = process.stdin.saved.splitlines()
    assert len(lines) == 1 and json.loads(lines[0])["snapshot"] == snapshot


def _sample_posting(
    *,
    extra_fields=None,
    survey_forms=None,
    deadline="2099-01-01T00:00:00.000Z",
    notice_id="notice-rule-1",
):
    fields = [
        {
            "id": "e1",
            "isRequired": True,
            "isHidden": False,
            "descriptionHtml": "<p>Your <b>full</b> name &amp; surname</p>",
            "field": {"path": "_systemfield_name", "title": "Full Name", "type": "String", "isMany": False},
        },
        {
            "id": "e2",
            "isRequired": True,
            "isHidden": False,
            "descriptionHtml": "Type here...",
            "field": {"path": "_systemfield_email", "title": "Email", "type": "Email", "isMany": False},
        },
        {
            "id": "e3",
            "isRequired": False,
            "isHidden": False,
            "field": {"path": "_systemfield_phone", "title": "Phone", "type": "Phone", "isMany": False},
        },
        {
            "id": "e4",
            "isRequired": False,
            "isHidden": False,
            "field": {"path": "linkedin", "title": "LinkedIn", "type": "Url", "isMany": False},
        },
        {
            "id": "e5",
            "isRequired": False,
            "isHidden": False,
            "field": {"path": "years", "title": "Years of experience", "type": "Number", "isMany": False},
        },
        {
            "id": "e6",
            "isRequired": False,
            "isHidden": False,
            "field": {"path": "start_date", "title": "Start Date", "type": "Date", "isMany": False},
        },
        {
            "id": "e7",
            "isRequired": True,
            "isHidden": False,
            "field": {"path": "0abc-authorized", "title": "Authorized to work?", "type": "Boolean", "isMany": False},
        },
        {
            "id": "e8",
            "isRequired": True,
            "isHidden": False,
            "field": {
                "path": "work_mode",
                "title": "Work mode",
                "type": "ValueSelect",
                "isMany": False,
                "selectableValues": [
                    {"value": "remote", "label": "Remote", "isArchived": False},
                    {"value": "old", "label": "Archived", "isArchived": True},
                ],
            },
        },
        {
            "id": "e9",
            "isRequired": False,
            "isHidden": False,
            "field": {
                "path": "segments",
                "title": "Segments",
                "type": "MultiValueSelect",
                "isMany": False,
                "selectableValues": [
                    {"value": "smb", "label": "SMB", "isArchived": False},
                    {"value": "ent", "label": "Enterprise", "isArchived": False},
                ],
            },
        },
        {
            "id": "e10",
            "isRequired": True,
            "isHidden": False,
            "field": {
                "path": "consent",
                "title": "Consent",
                "type": "MultiValueSelect",
                "isMany": False,
                "selectableValues": [{"value": "yes", "label": "I agree", "isArchived": False}],
            },
        },
        {
            "id": "e11",
            "isRequired": False,
            "isHidden": False,
            "field": {"path": "city", "title": "Location", "type": "Location", "isMany": False, "locationTypes": ["City"]},
        },
        {
            "id": "e12",
            "isRequired": True,
            "isHidden": False,
            "field": {"path": "_systemfield_resume", "title": "Resume", "type": "File", "isMany": False},
        },
        {
            "id": "e13",
            "isRequired": False,
            "isHidden": False,
            "field": {"path": "bio", "title": "Bio", "type": "LongText", "isMany": False},
        },
    ]
    if extra_fields:
        fields.extend(extra_fields)
    return {
        "applicationDeadline": deadline,
        "automatedProcessingLegalNotice": {"automatedProcessingLegalNoticeRuleId": notice_id} if notice_id else None,
        "applicationForm": {
            "id": "render-main",
            "sourceFormDefinitionId": "def-main",
            "formControls": [{"identifier": "nonce-1", "title": "Submit"}],
            "sections": [{"title": "Main", "isHidden": False, "fieldEntries": fields}],
        },
        "surveyForms": survey_forms or [],
    }


def test_css_escape_matches_cssom_rules():
    from app.adapters.ashby_hosted import css_escape

    assert css_escape("_systemfield_name") == "_systemfield_name"
    assert css_escape("0abc-uuid") == "\\30 abc-uuid"
    assert css_escape("-0abc") == "-\\30 abc"
    assert css_escape("-") == "\\-"
    assert css_escape("a.b:c") == "a\\.b\\:c"


async def test_inspect_via_graphql_parses_all_field_types_and_surveys(monkeypatch):
    import httpx
    from app.adapters import ashby_hosted

    survey = {
        "id": "render-survey",
        "sourceFormDefinitionId": "def-survey",
        "formControls": [{"identifier": "nonce-s1", "title": "Submit"}],
        "sections": [
            {
                "title": "EEO",
                "isHidden": False,
                "fieldEntries": [
                    {
                        "id": "s1",
                        "isRequired": False,
                        "isHidden": False,
                        "field": {"path": "survey_note", "title": "Optional note", "type": "String", "isMany": False},
                    }
                ],
            }
        ],
    }
    posting = _sample_posting(survey_forms=[survey])

    class FakeClient:
        def __init__(self, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

        async def post(self, endpoint, json=None, headers=None):
            assert endpoint == "https://jobs.ashbyhq.com/api/non-user-graphql?op=ApiJobPosting"
            assert json["variables"] == {"organizationHostedJobsPageName": "acme", "jobPostingId": "role-1"}
            return httpx.Response(200, json={"data": {"jobPosting": posting}})

    monkeypatch.setattr(httpx, "AsyncClient", FakeClient)
    schema = await ashby_hosted.inspect_via_graphql("https://jobs.ashbyhq.com/acme/role-1/application")

    assert schema is not None
    assert schema["version"] == "ashby-hosted-v1"
    assert schema["inspect_source"] == "graphql"
    assert schema["manual_submission_required"] is False
    assert schema["submission_transport"] == "ashby-hosted-v2"
    assert schema["schema_contract_version"] == "stable-actions-v1"
    assert schema["notice_id"] == "notice-rule-1"
    assert len(schema["form_controls"]) == 2
    assert schema["form_controls"][0] == {"definition_id": "def-main", "controls": [{"title": "Submit"}]}

    by_key = {f["field_key"]: f for f in schema["fields"]}
    assert by_key["_systemfield_name"]["input_type"] == "text"
    assert by_key["_systemfield_name"]["help_text"] == "Your  full  name & surname"
    assert by_key["_systemfield_email"]["input_type"] == "email"
    assert by_key["_systemfield_email"]["help_text"] is None
    assert by_key["_systemfield_phone"]["input_type"] == "tel"
    assert by_key["linkedin"]["input_type"] == "url"
    assert by_key["years"]["input_type"] == "number"
    assert by_key["start_date"]["input_type"] == "date"
    assert by_key["0abc-authorized"]["source_locator"] == '[data-field-path="\\30 abc-authorized"]'
    assert by_key["0abc-authorized"]["options"] == [{"value": "true", "label": "Yes"}, {"value": "false", "label": "No"}]
    assert by_key["work_mode"]["options"] == [{"value": "remote", "label": "Remote"}]
    assert by_key["segments"]["input_type"] == "multiselect"
    assert by_key["consent"]["input_type"] == "checkbox"
    assert by_key["city"]["control_kind"] == "manual"
    assert by_key["city"]["location_types"] == ["City"]
    assert by_key["_systemfield_resume"]["input_type"] == "file"
    assert by_key["bio"]["input_type"] == "textarea"
    assert by_key["survey_note"]["form_index"] == 1


@pytest.mark.parametrize("posting,expected_msg", [
    (None, "removed this posting"),
    (_sample_posting(deadline="2020-01-01T00:00:00.000Z"), "deadline has passed"),
])
async def test_inspect_via_graphql_raises_404_for_removed_or_expired_posting(monkeypatch, posting, expected_msg):
    import httpx
    from app.adapters import ashby_hosted

    class FakeClient:
        def __init__(self, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

        async def post(self, endpoint, json=None, headers=None):
            return httpx.Response(200, json={"data": {"jobPosting": posting}})

    monkeypatch.setattr(httpx, "AsyncClient", FakeClient)
    with pytest.raises(AppError, match=expected_msg) as exc:
        await ashby_hosted.inspect_via_graphql("https://jobs.ashbyhq.com/acme/expired/application")
    assert exc.value.code == "JOB_UNAVAILABLE"
    assert exc.value.http_status == 404


@pytest.mark.parametrize("case", ["isMany", "unknown_type", "empty_select", "http_500", "graphql_errors", "network_error"])
async def test_inspect_via_graphql_returns_none_for_fallback_cases(monkeypatch, case):
    import httpx
    from app.adapters import ashby_hosted

    class FakeClient:
        def __init__(self, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

        async def post(self, endpoint, json=None, headers=None):
            if case == "network_error":
                raise httpx.ConnectTimeout("timeout")
            if case == "http_500":
                return httpx.Response(500, text="server error")
            if case == "graphql_errors":
                return httpx.Response(200, json={"errors": [{"message": "query changed"}]})
            if case == "isMany":
                posting = _sample_posting(extra_fields=[{"id": "x", "isRequired": False, "isHidden": False, "field": {"path": "many", "title": "Many", "type": "String", "isMany": True}}])
            elif case == "unknown_type":
                posting = _sample_posting(extra_fields=[{"id": "x", "isRequired": False, "isHidden": False, "field": {"path": "e", "title": "Enum", "type": "Enum", "isMany": False}}])
            else:
                posting = _sample_posting(extra_fields=[{"id": "x", "isRequired": False, "isHidden": False, "field": {"path": "s", "title": "Sel", "type": "ValueSelect", "isMany": False, "selectableValues": []}}])
            return httpx.Response(200, json={"data": {"jobPosting": posting}})

    monkeypatch.setattr(httpx, "AsyncClient", FakeClient)
    assert await ashby_hosted.inspect_via_graphql("https://jobs.ashbyhq.com/acme/fallback/application") is None


def test_schemas_match_reconciles_dom_only_differences_and_rejects_tampering():
    from types import SimpleNamespace
    from app.adapters import ashby_hosted

    posting = _sample_posting()
    metadata, _, _ = ashby_hosted._normalize_posting_metadata(posting)
    expected = ashby_hosted.schema_from_metadata(metadata)
    assert expected is not None

    # Simulate DOM-observed schema with placeholder in help_text, checkbox control_kind, and DOM label tweak.
    observed = copy.deepcopy(expected)
    observed.pop("inspect_source")
    observed["fields"][0]["help_text"] = "Your  full  name & surname Jane Doe"
    observed["fields"][0]["label"] = "Full Name *"
    observed["fields"][6]["control_kind"] = "boolean"
    observed["fields"][7]["control_kind"] = "radio"

    page = SimpleNamespace(_calibrate_hosted_form=metadata)
    assert ashby_hosted.schemas_match(page, observed, expected) is True

    # Tampering: required flag changed in DOM observed.
    tampered_req = copy.deepcopy(observed)
    tampered_req["fields"][2]["required"] = True
    assert ashby_hosted.schemas_match(page, tampered_req, expected) is False

    # Tampering: notice_id changed.
    tampered_notice = copy.deepcopy(observed)
    tampered_notice["notice_id"] = "different-notice"
    assert ashby_hosted.schemas_match(page, tampered_notice, expected) is False

    # Tampering: form_controls title changed.
    tampered_ctrl = copy.deepcopy(observed)
    tampered_ctrl["form_controls"][0]["controls"][0]["title"] = "Apply Now"
    assert ashby_hosted.schemas_match(page, tampered_ctrl, expected) is False

    # Tampering: underlying GraphQL metadata changed on page.
    changed_posting = _sample_posting(notice_id="other-rule")
    changed_meta, _, _ = ashby_hosted._normalize_posting_metadata(changed_posting)
    assert ashby_hosted.schemas_match(SimpleNamespace(_calibrate_hosted_form=changed_meta), observed, expected) is False

    # Non-GraphQL schema falls back to exact digest equality.
    dom_expected = copy.deepcopy(observed)
    assert ashby_hosted.schemas_match(page, observed, dom_expected) is True
    dom_expected["fields"][0]["help_text"] = "mutated"
    assert ashby_hosted.schemas_match(page, observed, dom_expected) is False


async def test_ashby_adapter_inspect_uses_fast_path_and_falls_back_on_none(monkeypatch):
    from contextlib import asynccontextmanager
    from app.adapters import ashby_hosted

    settings = get_settings()
    monkeypatch.setattr(settings, "browser_automation_enabled", True)
    monkeypatch.setattr(settings, "ashby_fast_inspect_enabled", True)

    fast_result = {"version": "ashby-hosted-v1", "inspect_source": "graphql", "fields": []}
    browser_called = []

    async def fake_fast(url):
        return fast_result

    @asynccontextmanager
    async def fake_page(self, url):
        browser_called.append(url)
        yield ("page", {})

    async def fake_schema(self, page):
        return {"version": "ashby-hosted-v1", "fields": ["from-browser"]}

    monkeypatch.setattr(ashby_hosted, "inspect_via_graphql", fake_fast)
    monkeypatch.setattr(AshbyAdapter, "page", fake_page)
    monkeypatch.setattr(AshbyAdapter, "schema", fake_schema)

    adapter = AshbyAdapter(None)
    assert await adapter.inspect("https://jobs.ashbyhq.com/acme/role-1/application") == fast_result
    assert browser_called == []

    # When fast path returns None, transparently fall back to browser page().
    async def fake_fast_none(url):
        return None

    monkeypatch.setattr(ashby_hosted, "inspect_via_graphql", fake_fast_none)
    assert await adapter.inspect("https://jobs.ashbyhq.com/acme/role-1/application") == {
        "version": "ashby-hosted-v1",
        "fields": ["from-browser"],
    }
    assert len(browser_called) == 1


@pytest.mark.parametrize("case", ["null_entry", "missing_selectable_value", "int_field_path", "null_form_control"])
async def test_inspect_via_graphql_returns_none_for_malformed_payloads(monkeypatch, case):
    import httpx
    from app.adapters import ashby_hosted

    posting = _sample_posting()
    if case == "null_entry":
        posting["applicationForm"]["sections"][0]["fieldEntries"] = [None]
    elif case == "missing_selectable_value":
        posting["applicationForm"]["sections"][0]["fieldEntries"] = [
            {
                "id": "bad-sel",
                "isRequired": False,
                "isHidden": False,
                "field": {
                    "path": "work_mode",
                    "title": "Work mode",
                    "type": "ValueSelect",
                    "isMany": False,
                    "selectableValues": [{"label": "x"}],
                },
            }
        ]
    elif case == "int_field_path":
        posting["applicationForm"]["sections"][0]["fieldEntries"] = [
            {
                "id": "bad-path",
                "isRequired": False,
                "isHidden": False,
                "field": {"path": 123, "title": "Bad", "type": "String", "isMany": False},
            }
        ]
    elif case == "null_form_control":
        posting["applicationForm"]["formControls"] = [None]

    class FakeClient:
        def __init__(self, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

        async def post(self, endpoint, json=None, headers=None):
            return httpx.Response(200, json={"data": {"jobPosting": posting}})

    monkeypatch.setattr(httpx, "AsyncClient", FakeClient)
    assert await ashby_hosted.inspect_via_graphql("https://jobs.ashbyhq.com/acme/malformed/application") is None


def test_schemas_match_returns_false_for_malformed_fields():
    from types import SimpleNamespace
    from app.adapters import ashby_hosted

    posting = _sample_posting()
    metadata, _, _ = ashby_hosted._normalize_posting_metadata(posting)
    expected = ashby_hosted.schema_from_metadata(metadata)
    assert expected is not None

    page = SimpleNamespace(_calibrate_hosted_form=metadata)

    malformed_non_dict = copy.deepcopy(expected)
    malformed_non_dict.pop("inspect_source")
    malformed_non_dict["fields"] = ["not-a-dict"] * len(expected["fields"])
    assert ashby_hosted.schemas_match(page, malformed_non_dict, expected) is False

    malformed_non_list = copy.deepcopy(expected)
    malformed_non_list.pop("inspect_source")
    malformed_non_list["fields"] = "not-a-list"
    assert ashby_hosted.schemas_match(page, malformed_non_list, expected) is False

