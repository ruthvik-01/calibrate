"""Approved Ashby form-state RPCs, original-file upload and one final action.

Queries are pinned from public frontend 5da946847bf97ca3d47371b9c5dca6f548db144a.
The site's normal reCAPTCHA flow runs unchanged; challenges are never solved here.
"""
import asyncio
import base64
import json
import logging
import math
import re
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from urllib.parse import urlparse

from app.adapters.native_submission import FileProof, SubmissionPermit
from app.core.config import get_settings
from app.core.errors import AppError
from app.ml.scoring import digest
from app.services.agent_telemetry import set_stage

logger = logging.getLogger(__name__)

QUERIES = json.loads(Path(__file__).with_name("ashby_mutations.json").read_text(encoding="utf-8"))
TRANSPORT = "ashby-hosted-v2"
SUPPORTED_TYPES = {"String", "LongText", "Email", "Phone", "Url", "Number", "Boolean", "ValueSelect", "Location", "File", "Date"}

_LOCATION_ABBREVS = {
    "uk": {"united", "kingdom"},
    "gb": {"united", "kingdom"},
    "usa": {"united", "states"},
    "us": {"united", "states"},
    "uae": {"united", "arab", "emirates"},
    "al": {"alabama"}, "ak": {"alaska"}, "az": {"arizona"}, "ar": {"arkansas"},
    "ca": {"california", "canada"}, "co": {"colorado"}, "ct": {"connecticut"},
    "de": {"delaware"}, "fl": {"florida"}, "ga": {"georgia"}, "hi": {"hawaii"},
    "id": {"idaho"}, "il": {"illinois"}, "in": {"indiana"}, "ia": {"iowa"},
    "ks": {"kansas"}, "ky": {"kentucky"}, "la": {"louisiana"}, "me": {"maine"},
    "md": {"maryland"}, "ma": {"massachusetts"}, "mi": {"michigan"},
    "mn": {"minnesota"}, "ms": {"mississippi"}, "mo": {"missouri"},
    "mt": {"montana"}, "ne": {"nebraska"}, "nv": {"nevada"},
    "nh": {"new", "hampshire"}, "nj": {"new", "jersey"}, "nm": {"new", "mexico"},
    "ny": {"new", "york"}, "nc": {"north", "carolina"}, "nd": {"north", "dakota"},
    "oh": {"ohio"}, "ok": {"oklahoma"}, "or": {"oregon"}, "pa": {"pennsylvania"},
    "ri": {"rhode", "island"}, "sc": {"south", "carolina"}, "sd": {"south", "dakota"},
    "tn": {"tennessee", "tamil", "nadu"}, "tx": {"texas"}, "ut": {"utah"},
    "vt": {"vermont"}, "va": {"virginia"}, "wa": {"washington"},
    "wv": {"west", "virginia"}, "wi": {"wisconsin"}, "wy": {"wyoming"},
    "dc": {"district", "of", "columbia"},
    "ap": {"andhra", "pradesh"}, "ka": {"karnataka"}, "kl": {"kerala"},
    "mh": {"maharashtra"}, "dl": {"delhi"}, "ts": {"telangana"}, "tg": {"telangana"},
    "up": {"uttar", "pradesh"}, "wb": {"west", "bengal"},
    "on": {"ontario"}, "bc": {"british", "columbia"}, "qc": {"quebec"},
    "nsw": {"new", "south", "wales"}, "vic": {"victoria"},
}


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON key")
        result[key] = value
    return result


def json_equal(left, right):
    if isinstance(left, bool) or isinstance(right, bool):
        return type(left) is type(right) and left == right
    if isinstance(left, (int, float)) and isinstance(right, (int, float)):
        return math.isfinite(left) and math.isfinite(right) and left == right
    if type(left) is not type(right):
        return False
    if isinstance(left, dict):
        return left.keys() == right.keys() and all(json_equal(left[key], right[key]) for key in left)
    if isinstance(left, list):
        return len(left) == len(right) and all(json_equal(a, b) for a, b in zip(left, right))
    return left == right


def request_body(request):
    if request.method != "POST" or request.headers.get("content-type", "").split(";", 1)[0] != "application/json":
        raise ValueError("Unexpected transport")
    raw = request.post_data_buffer or b""
    if len(raw) > 256 * 1024:
        raise ValueError("Oversized RPC")
    return json.loads(raw, object_pairs_hook=unique_object)


@dataclass
class JsonPermit:
    action: str
    body: dict
    consumed: bool = False
    rejected: bool = False
    request: object | None = None

    def allow(self, request):
        if request.url != self.action:
            return False
        try:
            if self.consumed or self.rejected or request.url != self.action or not json_equal(request_body(request), self.body):
                raise ValueError("RPC differs from review")
        except (ValueError, TypeError, UnicodeError):
            self.rejected = True
            return False
        self.consumed, self.request = True, request
        return True


def query_tokens(query):
    # Token comparison preserves word boundaries; whitespace/comma formatting is irrelevant.
    if not isinstance(query, str) or len(query) > 100000:
        raise ValueError("Invalid query")
    pattern = r"\.\.\.|[_A-Za-z][_0-9A-Za-z]*|[!$():{}\[\]@]"
    if re.sub(pattern, "", query).strip(" \t\r\n,"):
        raise ValueError("Unpinned query syntax")
    return re.findall(pattern, query)


class FinalPermit(JsonPermit):
    def __init__(self, url, forms, notice_id=None, current_forms=None):
        company, posting = urlparse(url).path.strip("/").split("/")[:2]
        main = forms[0]
        self.operation = "ApiSubmitMultipleFormsAction" if len(forms) > 1 else "ApiSubmitSingleApplicationFormAction"
        variables = {"organizationHostedJobsPageName": company, "jobPostingId": posting}
        if len(forms) == 1:
            variables.update(formRenderIdentifier=main["id"], formDefinitionIdentifier=main.get("sourceFormDefinitionId"),
                             actionIdentifier=main["formControls"][0]["identifier"])
        else:
            variables.update(applicationFormRenderIdentifier=main["id"],
                             applicationFormDefinitionIdentifier=main.get("sourceFormDefinitionId"),
                             applicationFormActionIdentifier=main["formControls"][0]["identifier"],
                             surveyIdentifiers=[{"formRenderId": f["id"], "actionIdentifier": f["formControls"][0]["identifier"],
                                                 "sourceFormDefinitionId": f.get("sourceFormDefinitionId")} for f in forms[1:]])
        self.variables = variables
        self.notice_id = notice_id
        self.current_forms = current_forms or forms
        self.post_data_override = None
        super().__init__(f"https://jobs.ashbyhq.com/api/non-user-graphql?op={self.operation}", {})

    def allow(self, request):
        if request.url != self.action:
            return False
        try:
            body = request_body(request)
            variables = body["variables"]
            extras = {"recaptchaToken", "sourceAttributionCode", "viewedAutomatedProcessingLegalNoticeRuleId",
                      "deviceFingerprint", "applicationRequestId"}
            if (self.consumed or self.rejected or request.url != self.action or set(body) != {"operationName", "query", "variables"}
                or body["operationName"] != self.operation or query_tokens(body["query"]) != query_tokens(QUERIES[self.operation])
                or not set(self.variables) <= set(variables) or set(variables) - (set(self.variables) | extras)
                or any(variables.get(key) != value for key, value in self.variables.items())
                or variables.get("sourceAttributionCode") not in {None, ""}
                or variables.get("viewedAutomatedProcessingLegalNoticeRuleId") != self.notice_id
                or not isinstance(variables.get("recaptchaToken"), str) or not 1 <= len(variables["recaptchaToken"]) <= 16000
                or variables.get("applicationRequestId") is not None
                or any(value is not None and (not isinstance(value, str) or len(value) > 4096)
                       for value in (variables.get("deviceFingerprint"),))):
                raise ValueError("Final action differs from approval")
        except (ValueError, TypeError, KeyError, UnicodeError) as exc:
            try:
                b = request_body(request)
                v = b.get("variables") or {}
                q_ok = isinstance(b.get("query"), str) and query_tokens(b["query"]) == query_tokens(QUERIES[self.operation])
                mismatched = [k for k, val in self.variables.items() if v.get(k) != val]
                extra_v = sorted(set(v) - (set(self.variables) | {"recaptchaToken", "sourceAttributionCode", "viewedAutomatedProcessingLegalNoticeRuleId", "deviceFingerprint", "applicationRequestId"}))
                logger.warning(
                    "final_permit_rejected url=%s op=%s expected_op=%s query_ok=%s mismatched=%s extra_vars=%s has_recaptcha=%s notice_ok=%s err=%s",
                    request.url, b.get("operationName"), self.operation, q_ok, mismatched, extra_v,
                    bool(v.get("recaptchaToken")), v.get("viewedAutomatedProcessingLegalNoticeRuleId") == self.notice_id, exc,
                )
            except Exception:
                logger.warning("final_permit_rejected_unparseable url=%s err=%s", request.url, exc)
            self.rejected = True
            return False
        if len(self.current_forms) == 1:
            latest_id = self.current_forms[0]["formControls"][0]["identifier"]
            if latest_id != variables.get("actionIdentifier"):
                patched = {**body, "variables": {**variables, "actionIdentifier": latest_id}}
                self.post_data_override = json.dumps(patched).encode("utf-8")
        elif len(self.current_forms) > 1:
            latest_main = self.current_forms[0]["formControls"][0]["identifier"]
            latest_surveys = [{"formRenderId": f["id"], "actionIdentifier": f["formControls"][0]["identifier"],
                               "sourceFormDefinitionId": f.get("sourceFormDefinitionId")} for f in self.current_forms[1:]]
            if latest_main != variables.get("applicationFormActionIdentifier") or latest_surveys != variables.get("surveyIdentifiers"):
                patched = {**body, "variables": {**variables, "applicationFormActionIdentifier": latest_main, "surveyIdentifiers": latest_surveys}}
                self.post_data_override = json.dumps(patched).encode("utf-8")
        self.consumed, self.request = True, request
        return True


def trusted_upload(url):
    try:
        target = urlparse(url)
        return bool(target.scheme == "https" and not target.username and not target.password and target.port in {None, 443}
                    and re.fullmatch(r"(?:[a-z0-9][a-z0-9.-]*\.)?s3(?:[.-][a-z0-9-]+)?\.amazonaws\.com", target.hostname or ""))
    except ValueError:
        return False


def recaptcha_request(request):
    try:
        target = urlparse(request.url)
        return (target.scheme == "https" and target.port in {None, 443} and not target.username and not target.password
                and target.hostname in {"www.google.com", "www.recaptcha.net", "www.gstatic.com"}
                and target.path.startswith("/recaptcha/"))
    except ValueError:
        return False


async def rpc(page, gate, authorize, operation, variables):
    await authorize()
    body = {"operationName": operation, "query": QUERIES[operation], "variables": variables}
    permit = JsonPermit(f"https://jobs.ashbyhq.com/api/non-user-graphql?op={operation}", body)
    gate.update(permit=permit, approved=True, sealed=True, authorize=authorize, hosted=True)
    result = await page.evaluate("""async ({url, body}) => {
      const response=await fetch(url,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
      const text=await response.text();
      if(text.length>2000000) throw Error('Oversized form response');
      return {ok:response.ok,data:JSON.parse(text)};
    }""", {"url": permit.action, "body": body})
    if not permit.consumed or permit.rejected or not result["ok"] or result["data"].get("errors"):
        logger.warning(
            "ashby_rpc_rejected operation=%s ok=%s consumed=%s rejected=%s errors=%s",
            operation,
            result.get("ok"),
            permit.consumed,
            permit.rejected,
            str(result.get("data", {}).get("errors"))[:240],
        )
        raise AppError("BROWSER_ACTION_FAILED", "The employer did not accept an approved form update. No submission is verified.", 409)
    return result["data"].get("data", {})


async def location_value(page, gate, authorize, field, value):
    cleaned = re.sub(r"^[+•·\-*]+\s*", "", value or "").strip()
    if not cleaned:
        raise AppError("MISSING_REQUIRED_FIELD", "Your location has no unique employer match. Use a complete city, region and country, or continue manually.", 422)
    data = await rpc(page, gate, authorize, "ApiAutocompleteGeoLocation", {"text": cleaned, "locationTypes": field.get("location_types")})
    suggestions = [s for s in data.get("result", {}).get("suggestions", []) if s.get("geoLocationPath")]
    needle = cleaned.casefold()
    words = set(re.findall(r"[a-z0-9]+", needle))
    exact = [s for s in suggestions if s.get("name", "").casefold().strip() == needle]
    prefix = [s for s in suggestions if needle and s.get("name", "").casefold().strip().startswith(needle + ",")]
    word_matches = [s for s in suggestions if words and words <= set(re.findall(r"[a-z0-9]+", s.get("name", "").casefold()))]

    def expanded_match(suggestion_name: str) -> bool:
        s_words = set(re.findall(r"[a-z0-9]+", suggestion_name.casefold()))
        for token in words:
            if token in s_words:
                continue
            exp = _LOCATION_ABBREVS.get(token)
            if not exp or not (exp & s_words):
                return False
        return bool(words)

    expanded_matches = [s for s in suggestions if expanded_match(s.get("name", ""))]
    city = cleaned.split(",", 1)[0].strip().casefold()
    city_prefix_matches = [
        s for s in suggestions
        if len(city) >= 2 and s.get("name", "").casefold().strip().startswith(city + ",") and expanded_match(s.get("name", ""))
    ]
    candidates = exact or prefix or word_matches or city_prefix_matches or expanded_matches
    if not candidates:
        raise AppError("MISSING_REQUIRED_FIELD", "Your location has no unique employer match. Use a complete city, region and country, or continue manually.", 422)
    selected = candidates[0]
    provider_id = selected["geoLocationPath"][-1].get("providerLocationId")
    if not isinstance(provider_id, str) or not provider_id:
        raise AppError("UNSUPPORTED_APPLICATION", "The employer's location format is unsupported. Continue manually.", 422)
    return {"text": selected["name"], "providerLocationId": provider_id}


def scalar_value(field, value):
    kind = field["hosted_type"]
    if kind == "Boolean":
        if isinstance(value, bool):
            return value
        if isinstance(value, str):
            norm = value.strip().casefold()
            if norm in {"true", "yes"} or norm.startswith(("yes,", "yes ")):
                return True
            if norm in {"false", "no"} or norm.startswith(("no,", "no ")):
                return False
        raise AppError("MISSING_REQUIRED_FIELD", "Confirm yes or no for the employer question.", 422)
    if kind == "MultiValueSelect":
        if isinstance(value, bool) and len(field["selectable_values"]) == 1:
            return [field["selectable_values"][0]["value"]] if value else []
        if not isinstance(value, list) or len(set(value)) != len(value) or not set(value) <= {o["value"] for o in field["selectable_values"]}:
            raise AppError("MISSING_REQUIRED_FIELD", "Choose available employer options.", 422)
        return value
    if kind == "ValueSelect":
        val_norm = str(value).strip().casefold() if value is not None else ""
        option = next(
            (o for o in field["options"] if o["value"] == value or o["label"].strip().casefold() == val_norm),
            None,
        )
        choices = [
            o for o in field["selectable_values"]
            if (option and (o.get("value") == option["value"] or o.get("label") == option["label"]))
            or o.get("value") == value
            or (o.get("label") or "").strip().casefold() == val_norm
        ]
        if len(choices) != 1:
            raise AppError("UNSUPPORTED_APPLICATION", "The reviewed employer option is ambiguous.", 422)
        return choices[0]["value"]
    if kind == "Number":
        try:
            number = float(value)
            if not math.isfinite(number) or abs(number) > 9007199254740991:
                raise ValueError()
            return number
        except (ValueError, TypeError):
            raise AppError("MISSING_REQUIRED_FIELD", "The employer requires a finite number.", 422) from None
    if kind == "Date":
        if not isinstance(value, str):
            raise AppError("MISSING_REQUIRED_FIELD", "Enter a valid date (YYYY-MM-DD).", 422)
        try:
            return date.fromisoformat(value.strip()[:10]).isoformat()
        except ValueError:
            raise AppError("MISSING_REQUIRED_FIELD", "Enter a valid date (YYYY-MM-DD).", 422) from None
    if kind not in SUPPORTED_TYPES or not isinstance(value, str):
        raise AppError("UNSUPPORTED_APPLICATION", "This employer field requires manual completion.", 422)
    return value


def audit_forms(original, current, expected):
    def entries(forms):
        return {e["field"]["path"]: e for f in forms for s in f.get("sections", []) for e in s.get("fieldEntries", [])}

    def contract(forms):
        return [{"id": f["id"], "definition": f.get("sourceFormDefinitionId"),
                 "controls": [{"title": c.get("title")} for c in (f.get("formControls") or [])],
                 "sections": [{"hidden": s.get("isHidden"), "fields": [
                     {"field": {k: e["field"].get(k) for k in ("path", "type", "title", "humanReadablePath", "isMany", "selectableValues", "locationTypes")},
                      "required": e.get("isRequired"), "hidden": e.get("isHidden"), "help": e.get("descriptionHtml")}
                     for e in s.get("fieldEntries", [])]} for s in f.get("sections", [])]} for f in forms]

    if digest(contract(original)) != digest(contract(current)):
        raise AppError("CONFLICT", "The employer changed the form during preparation. Submission stopped.", 409)
    before, after = entries(original), entries(current)
    for key, entry in after.items():
        received = entry.get("fieldValue") or {}
        if key in expected:
            wanted = expected[key]
            if any(not json_equal(received.get(k), v) for k, v in wanted.items()):
                raise AppError("CONFLICT", "An employer-stored answer or resume changed after verification. Submission stopped.", 409)
        elif entry.get("isHidden"):
            if digest(received) != digest(before[key].get("fieldValue") or {}):
                raise AppError("CONFLICT", "An unreviewed hidden employer value changed. Submission stopped.", 409)
        else:
            value = received.get("value")
            baseline = (before[key].get("fieldValue") or {}).get("value")
            blank = value is None or (value is False and baseline is False) or value == "" or value == [] or value == {}
            if not blank or received.get("id") or received.get("files"):
                raise AppError("CONFLICT", "The employer populated an answer you did not approve. Submission stopped.", 409)


async def upload(page, gate, authorize, company, filename, original):
    data = await rpc(page, gate, authorize, "ApiCreateFileUploadHandle", {
        "organizationHostedJobsPageName": company, "fileUploadContext": "NonUserFormEngine",
        "filename": filename, "contentType": "application/pdf", "contentLength": len(original)})
    handle = data.get("fileUploadHandle") or {}
    fields, url = handle.get("fields"), handle.get("url")
    if (not isinstance(fields, dict) or not fields or len(fields) > 25 or not trusted_upload(url or "")
        or not isinstance(handle.get("handle"), str) or not handle["handle"]
        or any(not isinstance(k, str) or not isinstance(v, str) for k, v in fields.items())
        or "file" in fields or "Content-Type" in fields):
        raise AppError("UNSUPPORTED_APPLICATION", "The employer upload destination or policy is unsupported.", 422)
    permit = SubmissionPermit(url, {"Content-Type": "application/pdf", **fields}, {"file": FileProof.from_bytes(filename, original)})
    permit.external_upload = True
    gate.update(permit=permit, authorize=authorize)
    await authorize()
    ok = await page.evaluate("""async ({url,fields,name,bytes}) => {
      const data=new FormData();data.append('Content-Type','application/pdf');
      for(const [key,value] of Object.entries(fields))data.append(key,value);
      const raw=Uint8Array.from(atob(bytes),c=>c.charCodeAt(0));
      data.append('file',new File([raw],name,{type:'application/pdf'}));
      return (await fetch(url,{method:'POST',body:data})).ok;
    }""", {"url": url, "fields": fields, "name": filename, "bytes": base64.b64encode(original).decode()})
    if not ok or not permit.consumed or permit.rejected:
        raise AppError("BROWSER_ACTION_FAILED", "The approved original PDF upload was not accepted.", 409)
    return handle["handle"]


async def submit(adapter, page, gate, url, snapshot):
    from app.adapters import ashby_hosted

    observed = await ashby_hosted.schema(page)
    if not ashby_hosted.automatic_supported(observed) or not ashby_hosted.schemas_match(page, observed, snapshot["schema"]):
        raise AppError("CONFLICT", "The employer form changed or cannot be submitted automatically. Prepare and review again.", 409)
    forms = page._calibrate_hosted_forms
    current = list(forms)
    expected = {}
    company = urlparse(url).path.strip("/").split("/")[0]
    host = urlparse(url).hostname
    app_id = getattr(adapter, "app_id", None)
    answers = snapshot["answers"]
    fields = {f["field_key"]: f for f in observed["fields"]}
    if set(answers) - set(fields) or any(f["required"] and f["field_key"] not in answers for f in fields.values()):
        raise AppError("MISSING_REQUIRED_FIELD", "The approved snapshot does not contain all required answers.", 422)
    authorize = lambda: adapter.authorize(snapshot)
    await authorize()

    # Start reloading only the site's own previously observed reCAPTCHA script
    # non-blockingly after approval so it overlaps with the sequential RPC loop.
    gate.update(hosted=True, approved=True, authorize=authorize, permit=None)
    await page.evaluate(r"""() => {
      window.__calibrateRecaptchaReady = new Promise(resolve => {
        const done = (() => {
          let finished = false;
          return (val) => { if (!finished) { finished = true; resolve(val); } };
        })();
        setTimeout(() => done(false), 5000);
        for (const old of document.querySelectorAll('script[src]')) {
          const url = new URL(old.src);
          if (['www.google.com', 'www.recaptcha.net'].includes(url.hostname) && /^\/recaptcha\/(api|enterprise)\.js$/.test(url.pathname)) {
            const script = document.createElement('script');
            script.src = old.src;
            script.nonce = old.nonce;
            script.onload = () => {
              const g = window.grecaptcha;
              const ready = g?.enterprise?.ready || g?.ready;
              if (typeof ready === 'function') {
                try { ready(() => done(true)); } catch { done(true); }
              } else {
                done(true);
              }
            };
            script.onerror = () => done(false);
            old.replaceWith(script);
            return;
          }
        }
        done(false);
      });
    }""")

    filled_count = 0
    for key, value in answers.items():
        field = fields[key]
        form = forms[field["form_index"]]
        base = {"organizationHostedJobsPageName": company, "formRenderIdentifier": form["id"],
                "formDefinitionIdentifier": form.get("sourceFormDefinitionId"), "path": key}
        if field["hosted_type"] == "File":
            set_stage(app_id, "uploading_resume", "Uploading original resume PDF to employer…", host=host)
            if value != snapshot["resume_id"] or not adapter.load_resume:
                raise AppError("FORBIDDEN", "Only the reviewed, owned original resume may be uploaded.", 403)
            filename, original = await adapter.load_resume(value)
            if not original or len(original) > 5 * 1024 * 1024:
                raise AppError("INVALID_RESUME", "The stored resume exceeds the supported limit.", 413)
            handle = await upload(page, gate, authorize, company, filename, original)
            data = await rpc(page, gate, authorize, "ApiSetFormValueToFile", {**base, "fileHandle": handle})
            updated = data.get("setFormValueToFile")
        else:
            filled_count += 1
            set_stage(app_id, "filling_answers", f"Filling form answers ({filled_count}/{len(answers)})…", host=host)
            converted = await location_value(page, gate, authorize, field, value) if field["hosted_type"] == "Location" else scalar_value(field, value)
            data = await rpc(page, gate, authorize, "ApiSetFormValue", {**base, "value": converted})
            updated = data.get("setFormValue")
        entries = [e for s in (updated or {}).get("sections", []) for e in s.get("fieldEntries", []) if (e.get("field") or {}).get("path") == key]
        if not updated or updated.get("id") != form["id"] or len(entries) != 1:
            raise AppError("BROWSER_ACTION_FAILED", "The employer did not return the updated form field.", 409)
        received = entries[0].get("fieldValue") or {}
        verified = received.get("filename") == filename and bool(received.get("id")) if field["hosted_type"] == "File" else json_equal(received.get("value"), converted)
        if not verified:
            raise AppError("BROWSER_ACTION_FAILED", "The employer's stored value differs from your reviewed answer.", 409)
        expected[key] = {"id": received["id"], "filename": received["filename"]} if field["hosted_type"] == "File" else {"value": converted}
        current[field["form_index"]] = updated

    audit_forms(forms, current, expected)

    # Await completion of the reCAPTCHA script reload started after initial approval.
    gate.update(hosted=True, approved=True, authorize=authorize, permit=None)
    await page.evaluate("() => window.__calibrateRecaptchaReady ?? false")
    permit = FinalPermit(url, forms, observed.get("notice_id"), current_forms=current)
    receipt = asyncio.get_running_loop().create_future()

    async def receive(response):
        if response.request != permit.request or receipt.done():
            return
        try:
            result = await response.json()
            data = result.get("data", {}).get("submitMultipleFormsAction" if len(forms) > 1 else "submitApplicationFormAction", {})
            confirmations = [data.get("applicationFormResult")] + (data.get("surveyFormResults", []) if len(forms) > 1 else [])
            ok = (200 <= response.status < 300 and not result.get("errors") and len(confirmations) == len(forms)
                  and all(c and c.get("__typename") == "FormSubmitSuccess" for c in confirmations)
                  and not (data.get("messages") or {}).get("blockMessageForCandidateHtml"))
            if not ok:
                logger.warning(
                    "ashby_submit_rejected status=%s errors=%s typenames=%s form_errors=%s error_messages=%s block_msg=%s",
                    response.status,
                    str(result.get("errors"))[:300],
                    [c.get("__typename") if isinstance(c, dict) else None for c in confirmations],
                    [c.get("formErrors") if isinstance(c, dict) else None for c in confirmations],
                    [c.get("errorMessages") if isinstance(c, dict) else None for c in confirmations],
                    str((data.get("messages") or {}).get("blockMessageForCandidateHtml"))[:200],
                )
            receipt.set_result(ok)
        except (ValueError, TypeError, AttributeError):
            receipt.set_result(False)

    def on_request_failed(request):
        if (request == permit.request or request.url == permit.action) and not receipt.done():
            receipt.set_result(False)

    page.on("response", receive)
    page.on("requestfailed", on_request_failed)
    await authorize()
    filled_screenshot = None
    if get_settings().browser_capture_screenshot:
        filled_screenshot = await _capture_company_form_screenshot(
            page,
            fields_list=observed["fields"],
            answers=answers,
            uploaded_filename=locals().get("filename"),
        )
    gate["permit"] = permit
    set_stage(app_id, "submitting_form", "Submitting application & awaiting employer confirmation…", host=host)
    await page.locator("button.ashby-application-form-submit-button").click()
    try:
        verified = await asyncio.wait_for(receipt, 30)
    except TimeoutError:
        diag = {}
        try:
            diag = await page.evaluate("""() => ({
                hasGrecaptcha: typeof window.grecaptcha !== 'undefined',
                captchaChallengeVisible: [...document.querySelectorAll('iframe[src*="recaptcha"]')].some(f => f.offsetWidth > 200 && f.offsetHeight > 200),
                buttonDisabled: !!document.querySelector('button.ashby-application-form-submit-button')?.disabled,
                invalidCount: document.querySelectorAll(':invalid').length,
                errorText: [...document.querySelectorAll('[role="alert"], .ashby-application-form-error, [class*="error"]')].map(e => (e.innerText || '').trim()).filter(Boolean).slice(0, 5),
            })""")
        except Exception:
            pass
        logger.warning("hosted_submit_timeout consumed=%s rejected=%s diag=%s", permit.consumed, permit.rejected, diag)
        if diag.get("captchaChallengeVisible"):
            raise AppError("SUBMISSION_VERIFICATION_FAILED", "Interactive CAPTCHA challenge blocked automatic submission. Continue manually via Open employer application.", 409) from None
        raise AppError("SUBMISSION_VERIFICATION_FAILED", "The employer did not confirm submission. CAPTCHA or another manual step may be required; check the employer before retrying.", 409) from None
    finally:
        page.remove_listener("response", receive)
        page.remove_listener("requestfailed", on_request_failed)
    if not verified or not permit.consumed or permit.rejected:
        logger.warning("ashby_submit_final_check_failed verified=%s consumed=%s rejected=%s", verified, permit.consumed, permit.rejected)
        raise AppError("SUBMISSION_VERIFICATION_FAILED", "The employer rejected or did not confirm the application; automatic retry is disabled.", 409)
    evidence = {
        "verified": True,
        "confirmation": "Employer returned FormSubmitSuccess for the approved application and surveys.",
        "form_schema_version": observed["version"],
        "adapter_version": TRANSPORT,
    }
    if filled_screenshot:
        evidence["filled_screenshot_bytes"] = filled_screenshot
    return evidence


def _format_snapshot_value(field: dict, raw_value, uploaded_filename: str | None) -> str:
    """Format a verified submitted answer for display in the snapshot receipt."""
    if field.get("hosted_type") == "File":
        return uploaded_filename or "Uploaded resume PDF"
    if isinstance(raw_value, bool):
        return "Yes" if raw_value else "No"
    options_map = {str(opt.get("value")): str(opt.get("label") or opt.get("value")) for opt in field.get("options") or []}
    if isinstance(raw_value, list):
        return ", ".join(options_map.get(str(v), str(v)) for v in raw_value)
    if raw_value is None:
        return ""
    return options_map.get(str(raw_value), str(raw_value))


async def _capture_company_form_screenshot(
    page,
    *,
    fields_list: list[dict],
    answers: dict,
    uploaded_filename: str | None,
) -> bytes | None:
    """Visually populate filled values on the real company webpage for a full-page PNG, then restore DOM."""
    try:
        items = []
        for field in fields_list:
            key = field.get("field_key")
            if key not in answers:
                continue
            items.append({
                "key": str(key),
                "hosted_type": str(field.get("hosted_type") or ""),
                "display_value": _format_snapshot_value(field, answers[key], uploaded_filename),
                "raw_value": answers[key],
            })
        if not items:
            return None

        await page.evaluate(r"""(items) => {
          const cleanups = [];
          const esc = (s) => String(s).replace(/\\/g, '\\\\').replace(/"/g, '\\"');
          for (const item of items) {
            const container = document.querySelector(`[data-field-path="${esc(item.key)}"]`)
              || document.querySelector(`[name="${esc(item.key)}"]`)?.closest('[class*="field"], div')
              || document.getElementById(item.key)?.closest('[class*="field"], div');
            if (!container) continue;

            if (item.hosted_type === 'File') {
              const badge = document.createElement('div');
              badge.textContent = `✓ ${item.display_value}`;
              badge.style.cssText = 'margin-top:6px;padding:6px 10px;border-radius:8px;background:#e8f7ee;color:#137333;border:1px solid #bce3cb;font-size:13px;font-weight:600;display:inline-block;';
              container.appendChild(badge);
              cleanups.push(() => badge.remove());
              continue;
            }

            if (item.hosted_type === 'Boolean') {
              const wantYes = item.raw_value === true || String(item.raw_value).toLowerCase() === 'true' || item.display_value === 'Yes';
              const buttons = [...container.querySelectorAll('button')];
              const targetBtn = buttons.find(b => new RegExp(`^\\s*${wantYes ? 'yes' : 'no'}\\s*$`, 'i').test(b.innerText || ''));
              if (targetBtn) {
                const prevStyle = targetBtn.getAttribute('style') || '';
                targetBtn.style.outline = '2px solid #137333';
                targetBtn.style.backgroundColor = '#e8f7ee';
                targetBtn.style.color = '#137333';
                targetBtn.style.fontWeight = '600';
                cleanups.push(() => targetBtn.setAttribute('style', prevStyle));
              }
              const cb = container.querySelector('input[type="checkbox"]');
              if (cb) {
                const prev = cb.checked;
                cb.checked = !!wantYes;
                cleanups.push(() => { cb.checked = prev; });
              }
              continue;
            }

            const radiosOrChecks = [...container.querySelectorAll('input[type="radio"], input[type="checkbox"], [role="radio"], [role="checkbox"]')];
            if (radiosOrChecks.length) {
              const targets = (Array.isArray(item.raw_value)
                ? item.raw_value.map(v => String(v).trim().toLowerCase())
                : [String(item.display_value).trim().toLowerCase(), String(item.raw_value).trim().toLowerCase()]
              ).filter(Boolean);
              const labelFor = (rc) => {
                const parts = [
                  rc.closest('label')?.innerText,
                  rc.id ? document.querySelector(`label[for="${esc(rc.id)}"]`)?.innerText : '',
                  rc.parentElement?.innerText,
                  rc.innerText,
                  rc.getAttribute('aria-label'),
                  rc.value,
                ];
                return parts.find(p => p && String(p).trim())?.trim().toLowerCase() || '';
              };
              for (const rc of radiosOrChecks) {
                const lbl = labelFor(rc);
                if (targets.some(t => lbl === t || lbl.includes(t))) {
                  if ('checked' in rc) {
                    const prevChecked = rc.checked;
                    const hadAttr = rc.hasAttribute('checked');
                    rc.checked = true;
                    rc.setAttribute('checked', '');
                    cleanups.push(() => {
                      rc.checked = prevChecked;
                      if (!hadAttr) rc.removeAttribute('checked');
                    });
                  }
                  const prevAccent = rc.style.accentColor;
                  rc.style.accentColor = '#137333';
                  cleanups.push(() => { rc.style.accentColor = prevAccent; });
                  const row = (rc.id ? document.querySelector(`label[for="${esc(rc.id)}"]`) : null) || rc.closest('label') || rc.parentElement;
                  if (row) {
                    const prevRowStyle = row.getAttribute('style') || '';
                    row.style.backgroundColor = '#e8f7ee';
                    row.style.color = '#137333';
                    row.style.fontWeight = '600';
                    row.style.borderRadius = '6px';
                    row.style.padding = '2px 6px';
                    cleanups.push(() => row.setAttribute('style', prevRowStyle));
                  }
                }
              }
              continue;
            }

            const selectEl = container.querySelector('select');
            if (selectEl) {
              const prev = selectEl.value;
              const opt = [...selectEl.options].find(o => o.value === String(item.raw_value) || o.text.trim() === item.display_value);
              if (opt) {
                selectEl.value = opt.value;
                cleanups.push(() => { selectEl.value = prev; });
              }
              continue;
            }

            const textEl = container.querySelector('textarea, input:not([type="hidden"]):not([type="file"]):not([type="checkbox"]):not([type="radio"])');
            if (textEl) {
              const prev = textEl.value;
              textEl.value = item.display_value;
              cleanups.push(() => { textEl.value = prev; });
            }
          }
          window.__calibrateSnapshotRestore = () => {
            for (const fn of cleanups) { try { fn(); } catch {} }
            delete window.__calibrateSnapshotRestore;
          };
        }""", items)
        try:
            await page.evaluate("window.scrollTo(0, 0)")
            return await page.screenshot(type="png", full_page=True, timeout=10000)
        finally:
            await page.evaluate("() => window.__calibrateSnapshotRestore?.()")
    except Exception:
        logger.warning("company_form_screenshot_failed")
        return None
