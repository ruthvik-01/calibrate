import type { Application, Field } from "./types";

export const BATCH_SIZE_PRESETS = [10, 20, 50, 100] as const;

export function estimateBulkSeconds(count: number, mode: "review" | "automatic"): number {
  if (count <= 0) return 0;
  // Measured/estimated timings with direct GraphQL inspect + warm Chromium pool + bounded parallel runner:
  // ~1s/job effective for Fill & review (3x parallel), ~4s/job effective for Automatic submission (2x parallel).
  return count * (mode === "automatic" ? 4 : 1);
}

export function companyConcurrencyKey(job: {
  id: string;
  company?: string | null;
  application_url?: string | null;
  job_url?: string | null;
}): string {
  for (const rawUrl of [job.application_url, job.job_url]) {
    if (!rawUrl) continue;
    try {
      const parsed = new URL(rawUrl);
      if (parsed.hostname.toLowerCase() === "jobs.ashbyhq.com") {
        const slug = parsed.pathname.split("/").filter(Boolean)[0]?.toLowerCase();
        if (slug) return `ashby:${slug}`;
      }
    } catch {
      // Ignore invalid URL and fall back to company name or job ID.
    }
  }
  const normalizedCompany = job.company?.trim().toLowerCase().replace(/\s+/g, " ");
  if (normalizedCompany) return `company:${normalizedCompany}`;
  for (const rawUrl of [job.application_url, job.job_url]) {
    if (!rawUrl) continue;
    try {
      const parsed = new URL(rawUrl);
      if (parsed.hostname) return `host:${parsed.hostname.toLowerCase()}`;
    } catch {
      // Ignore invalid URL.
    }
  }
  return `job:${job.id}`;
}

export function runWithConcurrency<T>(
  items: readonly T[],
  concurrency: number,
  keyOf: (item: T) => string,
  worker: (item: T) => Promise<void>,
  shouldStop?: () => boolean,
): Promise<void> {
  const limit = Number.isFinite(concurrency) ? Math.max(1, Math.floor(concurrency)) : 1;
  const pending = [...items];
  const inFlightKeys = new Set<string>();
  let inFlight = 0;
  let hasError = false;
  let firstError: unknown;
  let settled = false;

  return new Promise<void>((resolve, reject) => {
    const finishIfIdle = () => {
      if (settled || inFlight !== 0) return;
      settled = true;
      if (hasError) reject(firstError);
      else resolve();
    };

    const dispatch = () => {
      if (settled) return;
      try {
        if (hasError || shouldStop?.()) {
          finishIfIdle();
          return;
        }

        while (inFlight < limit) {
          const nextIndex = pending.findIndex((candidate) => !inFlightKeys.has(keyOf(candidate)));
          if (nextIndex === -1) break;
          const [item] = pending.splice(nextIndex, 1);
          const key = keyOf(item);
          inFlightKeys.add(key);
          inFlight += 1;

          Promise.resolve()
            .then(() => worker(item))
            .catch((err) => {
              if (!hasError) {
                hasError = true;
                firstError = err;
              }
            })
            .finally(() => {
              inFlightKeys.delete(key);
              inFlight -= 1;
              dispatch();
            });
        }

        if (inFlight === 0) {
          finishIfIdle();
        }
      } catch (err) {
        if (!hasError) {
          hasError = true;
          firstError = err;
        }
        finishIfIdle();
      }
    };

    dispatch();
  });
}

export function formatBulkDuration(seconds: number): string {
  const s = Math.max(0, Math.round(seconds));
  if (s === 0) return "0s";
  if (s < 60) return `~${s}s`;
  const mins = Math.round(s / 60);
  if (mins < 60) return `~${mins} min`;
  const hrs = Math.floor(mins / 60);
  const rem = mins % 60;
  return rem ? `~${hrs}h ${rem}m` : `~${hrs}h`;
}

const SALARY_EXPECTATION_RE = /\b(?:salary|compensation|pay\s+expectation|expected\s+pay|desired\s+pay|base\s+pay|total\s+comp(?:ensation)?|expected\s+ctc|current\s+ctc|ctc)\b/i;

export function isSalaryExpectationField(field: Pick<Field, "label" | "help_text" | "normalized_intent">): boolean {
  return SALARY_EXPECTATION_RE.test(`${field.label} ${field.help_text || ""} ${field.normalized_intent || ""}`);
}

export function sharedQuestionKey(field: Field): string | null {
  if (field.input_type === "file" || (field.input_type === "checkbox" && field.required)) return null;
  if (["full_name", "first_name", "last_name", "current_employer", "email", "phone", "location", "linkedin_url", "github_url", "portfolio_url"].includes(field.normalized_intent)
      && ["text", "email", "tel", "url"].includes(field.input_type)) return JSON.stringify(["contact_fact", field.normalized_intent]);
  if (["sponsorship_required", "work_authorization_status"].includes(field.normalized_intent)) {
    return JSON.stringify(["canonical_question", field.normalized_intent, field.input_type, field.options]);
  }
  const label = field.label.toLowerCase().replaceAll("résumé", "resume").replace(/[^a-z0-9 ]/g, " ").trim().replace(/\s+/g, " ");
  return JSON.stringify([label, field.input_type, field.options]);
}

export function automaticBlocker(app: Application): string | null {
  if (app.status === "submitted") return "Already submitted.";
  if (app.manual_submission_required !== false) return "Manual final submission required.";
  if (app.status !== "ready_for_review") return "Preparation or review is still needed.";
  if (!app.resume_id) return "A stored resume is required.";
  if (app.missing_fields.length || !app.fields.length) return "Required answers are missing or unconfirmed.";
  if (app.fields.some(field => field.required && (!field.user_confirmed || field.value === null || (Array.isArray(field.value) && !field.value.length) || (typeof field.value === "string" && !field.value.trim())
      || (field.input_type === "checkbox" && field.value !== true)))) return "Required answers are missing or unconfirmed.";
  if (app.fields.some(field => field.input_type === "file" && field.value && field.value !== app.resume_id)) return "The resume selection changed.";
  return null;
}

export function approvalFingerprint(app: Application): string {
  return JSON.stringify({ application_id: app.id, job_id: app.job.id, job_title: app.job.title, company: app.job.company, application_url: app.application_url, resume_id: app.resume_id,
    profile_version: app.profile_version,
    fields: app.fields.map(field => ({ key: field.field_key, label: field.label, type: field.input_type,
      required: field.required, options: field.options, help_text: field.help_text,
      value: field.value, source: field.value_source, confirmed: field.user_confirmed }))
      .sort((a, b) => a.key.localeCompare(b.key)) });
}

export function batchApprovalFresh(started: number, now = Date.now()): boolean {
  return now >= started && now - started <= 15 * 60 * 1000;
}

export function filledValue(field: Field): string {
  if (field.value === null || field.value === "") return "Not provided";
  if (field.input_type === "file") return "Stored original resume";
  if (typeof field.value === "boolean") return field.value ? "Yes" : "No";
  if (Array.isArray(field.value)) return field.value.map(value=>field.options.find(option=>option.value===value)?.label || value).join(", ");
  if (field.input_type === "select") return field.options.find(option => option.value === field.value)?.label || String(field.value);
  return String(field.value);
}

const PERSONAL_INTENTS = new Set([
  "full_name", "first_name", "last_name", "email", "phone", "location",
  "linkedin_url", "github_url", "portfolio_url", "current_employer",
  "resume", "summary", "certifications", "achievements",
]);

const PERSONAL_LABEL_RE = /\b(name|email|phone|telephone|address|street|zip|postal|city|state|country|linkedin|github|portfolio|website|url|salary|compensation|pay|ctc|employer|company name|job title|school|university|college|gpa|date of birth|dob|ssn|pronoun|gender|race|ethnicity|veteran|disability)\b/i;
const EXCEPTION_TOPIC_RE = /relocat|onsite|on-site|in-person|in office|from the office|commute|hybrid|work mode|based in|sponsorship|visa|work permit|authorized to work|work authorization|legally eligible|eligible to work|right to work|how did you hear|where did you hear|hear about/i;

function toOptions(values: string[]): { value: string; label: string }[] {
  return values.map(value => ({ value, label: value }));
}

export function quickAnswerOptions(field: Field): { value: string; label: string }[] | null {
  if (field.input_type !== "text") return null;
  if (PERSONAL_INTENTS.has(field.normalized_intent)) return null;
  const label = field.label.trim();
  if (PERSONAL_LABEL_RE.test(label) && !EXCEPTION_TOPIC_RE.test(label)) return null;

  if (/relocat|onsite|on-site|in-person|in office|from the office|commute|hybrid|work mode|based in/i.test(label)) {
    return toOptions([
      "Yes, based in this location and able to work onsite",
      "Yes, willing to relocate",
      "Open to hybrid or onsite",
      "Remote only",
      "No",
    ]);
  }
  if (field.normalized_intent === "sponsorship_required" || /sponsorship|visa|work permit/i.test(label)) {
    return toOptions([
      "No, I do not require visa sponsorship",
      "Yes, I require visa sponsorship now or in the future",
    ]);
  }
  if (field.normalized_intent === "work_authorization_status" || /authorized to work|work authorization|legally eligible|eligible to work|right to work/i.test(label)) {
    return toOptions([
      "Yes, authorized to work without sponsorship",
      "Yes, authorized to work with sponsorship",
      "No",
    ]);
  }
  if (/notice period|start date|earliest start|when can you start|available to start|availability|able to join/i.test(label)) {
    return toOptions([
      "Immediately",
      "Within 2 weeks",
      "Within 30 days",
      "Within 60 days",
      "Flexible",
    ]);
  }
  if (/how did you hear|where did you hear|hear about|referred by|referral|source/i.test(label)) {
    return toOptions([
      "Company career page",
      "LinkedIn",
      "Job board",
      "Referral",
    ]);
  }
  if (/years of|how many years|experience level|total experience/i.test(label)) {
    return toOptions([
      "Less than 1 year",
      "1–2 years",
      "2–4 years",
      "5+ years",
    ]);
  }
  if (/highest level of education|degree|qualification|education level/i.test(label)) {
    return toOptions([
      "Bachelor's degree",
      "Master's degree",
      "Currently pursuing Bachelor's degree",
      "PhD / Doctorate",
    ]);
  }
  if (/^(are you|do you|will you|have you|can you|would you|is your)\b/i.test(label) || label.endsWith("?")) {
    return toOptions(["Yes", "No", "Not applicable"]);
  }
  return null;
}

const FOLLOW_UP_START = /^(if|when|otherwise|in case|in the event|please\s+(explain|specify|describe|provide|list|indicate|elaborate|detail|state|share|note)|explain|specify|describe|elaborate|provide details|details|comments?)/i;

/**
 * Follow-up questions ("If yes, who?", "Please explain") are meaningless without the
 * question before them. Returns that parent question's label, or "" for standalone fields.
 */
export function followUpContext(fields: Field[], index: number): string {
  const field = fields[index];
  const parent = index > 0 ? fields[index - 1] : null;
  if (!field || !parent || parent.input_type === "file") return "";
  const label = field.label.trim();
  if (FOLLOW_UP_START.test(parent.label.trim()) && parent.input_type !== "select") return "";
  const parentIsChoice = parent.input_type === "select" || parent.input_type === "checkbox" || parent.input_type === "multiselect";
  const answerIsFreeText = ["text", "textarea"].includes(field.input_type);
  const looksLikeFollowUp = FOLLOW_UP_START.test(label)
    || (parentIsChoice && answerIsFreeText && label.length <= 60 && !label.includes("?"));
  return looksLikeFollowUp ? parent.label.trim() : "";
}
