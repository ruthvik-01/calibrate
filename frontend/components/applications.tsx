"use client";
import Link from "next/link";
import { useEffect, useRef, useState, type FormEvent } from "react";
import { api, requestKey, safeExternalUrl, saveApplicationAnswers, type ApplicationAnswerInput } from "@/lib/api";
import { filledValue, isSalaryExpectationField, sharedQuestionKey } from "@/lib/bulk";
import type { Application, ApplicationPage, Field, Job } from "@/lib/types";
import { useSession } from "./session";
import { CompanyLogo, Empty, Loading, Notice, PageHeading, Pagination, SegmentedTabs, Status, Workspace } from "./ui";
import { Select } from "./select";
import { QuickAnswerInput } from "./quick-answer-input";
import { WorkflowStepper, type WorkflowStep } from "./workflow-guide";
import { ApplicationListSkeleton } from "./ui/skeleton";
import { ToolCallCard } from "./ui/tool-call-card";
import { RecommendationCard } from "./ui/recommendation-card";

import { BulkApplications } from "./bulk-applications";
import { useBulkRun } from "./bulk-run";

const outcomes = ["under_review", "offer", "rejected", "withdrawn", "accepted"];
const statuses = ["created", "preparing", "needs_input", "ready_for_review", "submitting", "submitted", "verification_failed", "automation_failed", "cancelled"];
function answered(field: Field) {
  return field.user_confirmed && field.value !== null && (typeof field.value !== "string" || !!field.value.trim())
    && (!Array.isArray(field.value) || field.value.length > 0)
    && !(field.required && field.input_type === "checkbox" && field.value !== true);
}
export function Applications({ initialOutcome = "" }: { initialOutcome?: string }) {
  const { user } = useSession(); const [data, setData] = useState<ApplicationPage | null>(null);
  const [view, setView] = useState<"req_fields" | "pending" | "submitted">("req_fields");
  const [outcome, setOutcome] = useState(initialOutcome);
  const [selected, setSelected] = useState<Record<string, Job>>({});
  const run = useBulkRun();
  const [version, setVersion] = useState(0);
  const bulkApps = data?.applications.filter(app => !["preparing", "approved_for_submission", "submitting", "submitted", "cancelled", "verification_failed"].includes(app.status)) ?? [];
  const visibleJobs = bulkApps.map(app => app.job);
  const [offset, setOffset] = useState(0); const [error, setError] = useState(""); const [loading, setLoading] = useState(true);
  useEffect(() => {
    if (!user) return;
    let active = true; setLoading(true); setError("");
    if (view === "req_fields" || view === "pending") {
      api<ApplicationPage>("/applications?limit=100&offset=0")
        .then(page => {
          if (!active) return;
          const visible = page.applications.filter(
            app => !["submitted", "cancelled"].includes(app.status)
              && (view !== "req_fields" || ["needs_input", "ready_for_review"].includes(app.status)),
          );
          visible.sort((a, b) => {
            const rank = (s: string) => s === "ready_for_review" ? 0 : ["verification_failed", "automation_failed"].includes(s) ? 1 : s === "needs_input" ? 2 : 3;
            return rank(a.status) - rank(b.status);
          });
          setData({ applications: visible, total: visible.length });
        })
        .catch(error => { if (active) setError(error.message); })
        .finally(() => { if (active) setLoading(false); });
      return () => { active = false; };
    }
    const query = `/applications?limit=12&offset=${offset}&status=submitted${outcome ? `&outcome=${outcome}` : ""}`;
    api<ApplicationPage>(query)
      .then(value => { if (active) setData(value); }).catch(error => { if (active) setError(error.message); }).finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [user, offset, outcome, version, view, run.submissionVersion]);
  const allBulkSelected = bulkApps.length > 0 && bulkApps.every(app => !!selected[app.job.id]);
  const toggleSelectAll = () => {
    setSelected(values => {
      const next = { ...values };
      if (allBulkSelected) {
        bulkApps.forEach(app => { delete next[app.job.id]; });
      } else {
        bulkApps.forEach(app => { next[app.job.id] = app.job; });
      }
      return next;
    });
  };

  return <Workspace><PageHeading eyebrow="" title="Applications" action={<Link className="button primary" href="/jobs">Browse jobs</Link>}>Fill required fields, check pending applications, and track submitted ones.</PageHeading>
    <SegmentedTabs
      ariaLabel="Application views"
      className="minimal-tabs"
      value={view}
      onChange={value => { setView(value); setOffset(0); }}
      items={[
        { value: "req_fields", label: "Req fields" },
        { value: "pending", label: "Pending" },
        { value: "submitted", label: "Submitted" },
      ]}
    />
    {view === "req_fields" ? (
      <>
        {error && <Notice kind="error">{error}</Notice>}
        {loading && !data ? <ApplicationListSkeleton /> : (
          <BulkApplications
            variant="focused"
            selected={selected}
            onSelect={setSelected}
            visibleJobs={visibleJobs}
            loading={loading}
            initialApplications={data?.applications}
            onUpdated={() => setVersion(value => value + 1)}
          />
        )}
      </>
    ) : view === "pending" ? (
      <>
        <div className="app-toolbar">
          <div className="app-toolbar-meta">
            {data ? <span>{data.applications.length} pending application{data.applications.length === 1 ? "" : "s"}</span> : null}
          </div>
          <div className="app-toolbar-controls">
            {data && data.applications.some(a => a.status === "needs_input") && (
              <button type="button" className="button secondary small" onClick={() => setView("req_fields")}>
                Fill req fields
              </button>
            )}
          </div>
        </div>
        {error && <Notice kind="error">{error}</Notice>}
        {loading && !data ? <ApplicationListSkeleton /> : data && (data.applications.length ? (
          <>
            {data.applications.some(a => a.status === "ready_for_review") && (
              <BulkApplications
                variant="focused"
                focusMode="ready_only"
                selected={selected}
                onSelect={setSelected}
                visibleJobs={visibleJobs}
                loading={loading}
                initialApplications={data.applications}
                onUpdated={() => setVersion(value => value + 1)}
              />
            )}
            {data.applications.some(a => a.status !== "ready_for_review") && (
              <section className="panel matte-surface app-list" aria-label="Pending applications">
              <ol className="app-list-rows">
                {data.applications.filter(app => app.status !== "ready_for_review").map(app => {
                  const missingCount = app.missing_fields.length;
                  const reasonText = app.status === "verification_failed"
                    ? "Verification uncertain — check employer"
                    : app.status === "automation_failed"
                      ? "Preparation failed — open to retry"
                      : app.status === "created"
                        ? "Not prepared yet"
                        : ["preparing", "approved_for_submission", "submitting"].includes(app.status)
                          ? "In progress"
                          : `${missingCount} req field${missingCount === 1 ? "" : "s"} missing`;
                  const rightMeta = app.status === "needs_input" ? `${missingCount} req` : null;
                  return (
                    <li key={app.id} className="app-row">
                      <Link className="app-row-main" href={`/applications/${app.id}`}>
                        <CompanyLogo job={app.job} />
                        <div className="app-row-info">
                          <span className="app-row-title">{app.job.title}</span>
                          <span className="app-row-sub">
                            {app.job.company}{app.job.location ? ` · ${app.job.location}` : ""} · {reasonText}
                          </span>
                        </div>
                      </Link>
                      <div className="app-row-meta">
                        <Link className="status-link" href={`/applications/${app.id}`} aria-label={`Open ${app.job.title} (${app.status.replaceAll("_", " ")})`}>
                          <Status value={app.status} />
                        </Link>
                        {rightMeta && (
                          <span className="app-row-outcome">
                            {rightMeta}
                          </span>
                        )}
                        <Link className="app-row-arrow" aria-label={`Open ${app.job.title}`} href={`/applications/${app.id}`}>→</Link>
                      </div>
                    </li>
                  );
                })}
              </ol>
            </section>
            )}
          </>
        ) : (
          <Empty title="No pending applications" action={<Link href="/jobs" className="button secondary">Browse jobs</Link>}>
            All prepared applications have been submitted or cleared. Select jobs on the Jobs page to start a new batch.
          </Empty>
        ))}
      </>
    ) : (
      <>
    <div className="app-toolbar">
      <div className="app-toolbar-meta">
        {data ? <span>{data.total.toLocaleString()} submitted application{data.total === 1 ? "" : "s"}</span> : null}
      </div>
      <div className="app-toolbar-controls">
        <div className="app-toolbar-select">
          <Select label="Outcome" value={outcome} onChange={value => { setOutcome(value); setOffset(0); }} placeholder="All outcomes" options={[{ value: "", label: "All outcomes" }, ...outcomes.map(s => ({ value: s, label: s.replaceAll("_", " ").replace(/^./, c => c.toUpperCase()) }))]} />
        </div>
        {outcome && (
          <button type="button" className="text-button small" onClick={() => { setOutcome(""); setOffset(0); }}>
            Reset
          </button>
        )}
      </div>
    </div>
    {error && <Notice kind="error">{error}</Notice>}{loading ? <ApplicationListSkeleton /> : data && (data.applications.length ? <>
      <section className="panel matte-surface app-list" aria-label="Submitted applications">
        <ol className="app-list-rows">
          {data.applications.map(app => {
            return (
              <li key={app.id} className="app-row">
                <Link className="app-row-main" href={`/applications/${app.id}`}>
                  <CompanyLogo job={app.job} />
                  <div className="app-row-info">
                    <span className="app-row-title">{app.job.title}</span>
                    <span className="app-row-sub">
                      {app.job.company}{app.job.location ? ` · ${app.job.location}` : ""}
                    </span>
                  </div>
                </Link>
                <div className="app-row-meta">
                  <Link className="status-link" href={`/applications/${app.id}`} aria-label={`Open ${app.job.title} (${app.status.replaceAll("_", " ")})`}>
                    <Status value={app.status} />
                  </Link>
                  {app.has_filled_screenshot && (
                    <Link className="badge" href={`/applications/${app.id}#snapshot`} style={{ textDecoration: "none" }}>
                      Snapshot
                    </Link>
                  )}
                  <span className={`app-row-outcome${app.outcome ? "" : " is-empty"}`}>
                    {app.outcome ? app.outcome.replaceAll("_", " ") : "—"}
                  </span>
                  <time className="app-row-date" dateTime={app.created_at}>
                    {new Date(app.created_at).toLocaleDateString(undefined, { month: "short", day: "numeric" })}
                  </time>
                  <Link className="app-row-arrow" aria-label={`Review ${app.job.title}`} href={`/applications/${app.id}`}>→</Link>
                </div>
              </li>
            );
          })}
        </ol>
      </section>
      <Pagination total={data.total} offset={offset} onChange={setOffset} />
    </> :
      <Empty title="No submitted applications yet" action={<Link href="/jobs" className="button secondary">Explore jobs</Link>}>Applications you submit will appear here.</Empty>)}
      </>
    )}
  </Workspace>;
}

export function ApplicationDetail({ applicationId, reviewMode = false }: { applicationId: string; reviewMode?: boolean }) {
  const { user } = useSession();
  const [app, setApp] = useState<Application | null>(null); const [fields, setFields] = useState<Field[]>([]);
  const [showFilled, setShowFilled] = useState(false); const [notes, setNotes] = useState(""); const [outcome, setOutcome] = useState("");
  const [busy, setBusy] = useState(false); const [error, setError] = useState(""); const [notice, setNotice] = useState("");
  const [approved, setApproved] = useState(false); const [manual, setManual] = useState(false); const [dirty, setDirty] = useState(false);
  const [capability, setCapability] = useState<{ available: boolean; reason: string | null } | null>(null);
  const [reuse, setReuse] = useState<Record<string, boolean>>({});
  const [notSubmitted, setNotSubmitted] = useState(false);
  const [nowMs, setNowMs] = useState(() => Date.now());
  const [aiConfirmed, setAiConfirmed] = useState<Record<string, boolean>>({});
  const [agentStep, setAgentStep] = useState<{ stage: string; message: string } | null>(null);
  const [agentStartedAt, setAgentStartedAt] = useState<number | null>(null);
  const approvalKey = useRef<Record<string, string> | null>(null);
  const prefix = `/applications/${applicationId}`;
  function populate(value: Application) { setApp(value); setFields(value.fields); setNotes(value.notes || ""); setOutcome(value.outcome || ""); setDirty(false); setApproved(false); setShowFilled(false); setAiConfirmed({}); setReuse({}); setNotSubmitted(false); approvalKey.current = null; }
  useEffect(() => {
    if (!user) return;
    const controller = new AbortController();
    api<Application>(prefix, { signal: controller.signal })
      .then(populate)
      .catch(error => { if (!controller.signal.aborted) setError(error.message); });
    return () => controller.abort();
  }, [user, prefix]);
  useEffect(() => {
    if (!app?.reviewed_at || app.status !== "ready_for_review") return;
    setNowMs(Date.now());
    const id = window.setInterval(() => setNowMs(Date.now()), 15000);
    return () => window.clearInterval(id);
  }, [app?.reviewed_at, app?.status]);
  useEffect(() => {
    if (!user) return;
    let active = true;
    setCapability(null);
    api<{ available: boolean; reason: string | null }>(`${prefix}/capability`)
      .then(value => { if (active) setCapability(value); })
      .catch(() => { if (active) setCapability({ available: false, reason: "Browser availability could not be checked. Reload to retry, or continue on the employer site." }); });
    return () => { active = false; };
  }, [user, prefix]);
  async function act(path: string, payload?: object, method = "POST", headers?: Record<string, string>) {
    setBusy(true); setError(""); setNotice(""); setAgentStep(null);
    const shouldPoll = ["/start", "/review", "/approve-submit"].includes(path);
    setAgentStartedAt(shouldPoll ? Date.now() : null);
    let active = shouldPoll;
    const poll = async () => {
      if (!active) return;
      try {
        const res = await api<{ live: { stage: string; message: string } | null }>(`${prefix}/agent-status`);
        if (active && res.live) setAgentStep(res.live);
      } catch { /* Non-fatal telemetry poll. */ }
    };
    const timer = shouldPoll ? window.setInterval(() => { void poll(); }, 700) : null;
    if (shouldPoll) void poll();
    try {
      const result = path === "/answers" && app
        ? await saveApplicationAnswers(app, (payload as { answers: ApplicationAnswerInput[] }).answers, headers)
        : await api<Application>(prefix + path, { method, headers, body: payload ? JSON.stringify(payload) : undefined }); populate(result); if (path === "/handoff") { const message = String(result.events.at(-1)?.event_data.message || "Browser handoff updated."); if (result.status === "automation_failed") setError(message); else setNotice(message); } else setNotice("Application updated.");
    }
    catch (error) { setError((error as Error).message); } finally { active = false; if (timer !== null) window.clearInterval(timer); setAgentStep(null); setAgentStartedAt(null); setBusy(false); }
  }
  function change(id: string, value: Field["value"]) {
    setFields(items => {
      const current = items.find(f => f.id === id)!;
      const key = sharedQuestionKey(current);
      return items.map(f => f.id === id || (key && !["profile", "application_only"].includes(current.value_source) && reuse[id] !== false && sharedQuestionKey(f) === key && !["profile", "ai_profile", "application_only"].includes(f.value_source))
        ? { ...f, value, user_confirmed: f.value_source !== "ai_profile" } : f);
    }); setReuse(values => ({ ...values, [id]: values[id] ?? !["profile", "application_only"].includes(fields.find(f => f.id === id)!.value_source) })); setAiConfirmed(values => ({ ...values, [id]: false })); setDirty(true); setApproved(false);
  }
  async function prepare() {
    if (!window.confirm("Allow Calibrate to open this employer's application form and prepare it using your saved profile and resume? You will review the answers before filling. Nothing will be submitted without your separate final approval.")) return;
    await act("/start", { ai_assist: false });
  }
  async function saveAnswers(event: FormEvent) {
    event.preventDefault();
    await act("/answers", { answers: visibleFields.filter(f => f.input_type !== "file" && (f.value_source !== "profile" || reuse[f.id] !== undefined || app?.fields.find(original => original.id === f.id)?.value !== f.value)).map(f => ({ field_id: f.id, value: f.value, user_confirmed: f.user_confirmed, ai_confirmed: !!aiConfirmed[f.id], save_for_reuse: f.value_source !== "ai_profile" && (reuse[f.id] ?? !["profile", "application_only"].includes(f.value_source)) })) }, "POST", requestKey());
  }
  const locked = busy || !!app && ["preparing", "approved_for_submission", "submitting", "submitted", "cancelled", "verification_failed"].includes(app.status);
  const filledFields = app?.fields.filter(answered) ?? [];
  const reviewRemainingMs = app?.reviewed_at ? Math.max(0, new Date(app.reviewed_at).getTime() + 15 * 60 * 1000 - nowMs) : null;
  const reviewExpired = reviewRemainingMs !== null && reviewRemainingMs <= 0;
  const visibleFields = fields.filter(field => showFilled ? field.input_type !== "file" : field.required && !filledFields.some(f => f.id === field.id));
  const formPrepared = !!app && (app.fields.length > 0 || app.status !== "created");
  const answersReady = !!app && app.fields.length > 0 && visibleFields.length === 0 && !dirty;
  const inFinalReview = !!app && app.status === "ready_for_review" && !dirty;
  const isSubmitted = app?.status === "submitted";
  const isSubmitting = app?.status === "submitting";
  const appSteps: WorkflowStep[] = [
    { id: "prep", step: 1, title: "Prepare form", detail: formPrepared ? "Employer fields loaded" : "Click Apply with Agent", status: formPrepared ? "done" : "current" },
    { id: "answers", step: 2, title: "Complete answers", detail: answersReady ? "All required fields confirmed" : visibleFields.length ? `${visibleFields.length} required field(s) left` : "Save any edits", status: answersReady ? "done" : formPrepared ? "current" : "upcoming" },
    { id: "review", step: 3, title: "Final review & approve", detail: isSubmitted || isSubmitting ? "Approved" : inFinalReview ? "Ready for your decision" : "Prepare final review", status: isSubmitted || isSubmitting ? "done" : answersReady ? "current" : "upcoming" },
    { id: "done", step: 4, title: "Submitted & track", detail: isSubmitted ? "Recorded — log outcome on right" : "Awaiting submission", status: isSubmitted ? "done" : isSubmitting ? "current" : "upcoming" },
  ];
  const nextHint = !app ? "" : isSubmitted ? "This application is submitted. Record recruiter outcomes and notes in Keep track on the right." : inFinalReview && app.review_token ? "Next: Review the summary below, check the approval box, and click the submit/handoff button." : answersReady ? "Next: Click 'Prepare final review' below to lock your answers before approval." : formPrepared ? `Next: Fill in the ${visibleFields.length} missing required field(s) below and click 'Save answers'.` : "Next: Click 'Apply with Agent' in Step 1 below to inspect the employer form, or open the employer link directly.";
  return <Workspace><Link className="inline-link" href="/applications">← All applications</Link>{error && <Notice kind="error">{error}</Notice>}{notice && <Notice kind="success">{notice}</Notice>}{!app ? !error && <Loading /> : <>
    <div style={{ marginTop: 28 }}><PageHeading eyebrow={app.job.company} title={reviewMode ? "Review application" : app.job.title} action={<Status value={app.status} />}>Check your answers before preparing the final review.</PageHeading></div>
    <WorkflowStepper compact steps={appSteps} ariaLabel="Application steps" />
    <div className="two-column"><div><section className={`panel detail-panel matte-surface${!formPrepared ? " is-current-step" : ""}`}><h2>Application preparation</h2><p className="small muted" role="status">{!capability ? "Checking browser availability…" : capability.available ? (app.resume_id ? "Ready to prepare fields with your stored resume. Review and approval happen before submission." : <>Ready to inspect form. <Link className="inline-link" href="/profile">Upload a PDF resume</Link> first to reuse it.</>) : capability.reason}</p>{busy && agentStep && <div style={{ marginTop: 12 }} role="status" aria-live="polite"><ToolCallCard state="running" title={agentStep.stage ? agentStep.stage.replaceAll("_", " ") : "Browser agent"} subtitle={app.job.company} stage="running" detail={agentStep.message} startedAt={agentStartedAt ?? undefined} defaultExpanded /></div>}<div className="actions" style={{ marginTop: 16 }}><a className="button secondary" href={safeExternalUrl(app.application_url)} target="_blank" rel="noopener noreferrer">Open employer application ↗</a><button type="button" className="button primary" disabled={locked || !capability?.available} onClick={prepare}>{busy ? "Working…" : "Apply with Agent"}</button><button className="text-button" disabled={busy} onClick={() => act("/recover")}>Check status</button></div>
      {app.fields.length > 0 && <><h3>Required-field readiness · {Math.round(app.readiness_score * 100)}%</h3><div className="progress-track"><span style={{ width: `${app.readiness_score * 100}%` }} /></div><p className="small muted">This measures confirmed required fields, not hiring likelihood or live submission success.</p></>}
      {(() => {
        const latestFailure = [...app.events].reverse().find(e => (e.event_type === "verification_failed" || e.event_type === "automation_failed") && typeof e.event_data.message === "string")?.event_data.message as string | undefined;
        if (app.status === "verification_failed") {
          return <Notice kind="error">{latestFailure || "The submission outcome is uncertain."} Check the employer site before any manual retry. Automatic resubmission is disabled.</Notice>;
        }
        if (app.status === "automation_failed" && latestFailure) {
          return <Notice kind="error">{latestFailure}</Notice>;
        }
        return null;
      })()}
      {app.status === "verification_failed" && <div className="review-box"><label className="check-label"><input name="not_submitted" type="checkbox" checked={notSubmitted} disabled={busy} onChange={e => setNotSubmitted(e.target.checked)} />I checked the employer site and confirmed this application was not submitted.</label><button type="button" className="button secondary" disabled={busy || !notSubmitted} onClick={() => act("", { reset_to_review: true, confirmed_not_submitted: true }, "PATCH")}>Reset to review</button><p className="small muted">Resetting clears prior approval. Prepare a fresh review before another submission.</p></div>}
    </section>
      {app.fields.length > 0 && <section className={`panel detail-panel matte-surface${formPrepared && !isSubmitted ? " is-current-step" : ""}`} style={{ marginTop: 24 }}><h2>{visibleFields.length ? "Missing information" : "Your answers are ready"}</h2><p className="small muted" style={{ marginBottom: 22 }}>Your resume, profile and saved answers are reused automatically. New answers are saved for future applications. Only required questions need your attention; unanswered optional fields are skipped.</p>
        {filledFields.length > 0 && <details className="answer-summary" style={{ marginBottom: 22 }}><summary>View filled answers ({filledFields.length})</summary><dl>{filledFields.map(field => <div className="answer-row" key={field.id}><dt>{field.label}</dt><dd title={field.input_type === "file" ? "Your stored original resume is selected." : filledValue(field)}>{field.input_type === "file" ? "Your stored original resume is selected." : filledValue(field)}</dd>{field.help_text && <span className="help">{field.help_text}</span>}</div>)}</dl><div className="actions"><Link className="inline-link" href="/profile">Edit profile</Link>{filledFields.some(f => f.input_type !== "file") && <button type="button" className="text-button" disabled={locked} onClick={() => setShowFilled(value => !value)}>{showFilled ? "Hide filled fields" : "Edit filled answers"}</button>}</div></details>}
        <form onSubmit={saveAnswers}>
          {visibleFields.map(field => <div className="field-row" key={field.id}>{isSalaryExpectationField(field) && <span className="bulk-field-job-context"><strong>{app.job.title}</strong><span>· {app.job.company}</span></span>}<label>{field.label}{field.required ? " *" : " (optional)"}
            {field.input_type === "file" ? <span className="muted small">{field.value ? "Your stored original resume is selected." : "No resume selected. Upload one in your profile, then use Apply with Agent again."}</span> :
              field.input_type === "checkbox" ? <input name={`field-${field.field_key}`} type="checkbox" checked={field.value === true} disabled={locked} onChange={e => change(field.id, e.target.checked)} /> :
                field.input_type === "multiselect" ? <Select multiple describedBy={field.help_text ? `field-help-${field.id}` : undefined} value={Array.isArray(field.value) ? field.value : []} disabled={locked} onChange={value => change(field.id, value)} options={field.options} /> :
                  field.input_type === "select" ? <Select describedBy={field.help_text ? `field-help-${field.id}` : undefined} value={String(field.value ?? "")} disabled={locked} onChange={value => change(field.id, value || null)} options={field.options} /> :
                    field.input_type === "textarea" ? <textarea name={`field-${field.field_key}`} aria-describedby={field.help_text ? `field-help-${field.id}` : undefined} maxLength={10000} value={String(field.value ?? "")} disabled={locked} onChange={e => change(field.id, e.currentTarget.value || null)} onInput={e => change(field.id, e.currentTarget.value || null)} /> :
                      <QuickAnswerInput field={field} describedBy={field.help_text ? `field-help-${field.id}` : undefined} value={String(field.value ?? "")} disabled={locked} onChange={value => change(field.id, value || null)} />}</label>
            {field.input_type !== "file" && field.value_source !== "ai_profile" && <label className="check-label small"><input name={`reuse-${field.id}`} type="checkbox" disabled={locked} checked={reuse[field.id] ?? !["profile", "application_only"].includes(field.value_source)} onChange={e => { setReuse(values => ({ ...values, [field.id]: e.target.checked })); setDirty(true); setApproved(false); }} />Save for future applications and update matching profile contact details.</label>}
            {field.help_text && <p className="small muted" id={`field-help-${field.id}`}>{field.help_text}</p>}
            <p className="small muted">{field.value_source === "profile" ? "From your stored profile" : field.value_source === "ai_profile" ? "AI suggestion from your profile. Editing clears confirmation; explicitly confirm before use." : field.value_source === "draft" ? "Factual starter from your profile — review and confirm before using." : field.user_confirmed ? "Confirmed answer" : "Needs your confirmation"}</p>
            {field.value_source === "ai_profile" && (
              <RecommendationCard
                value={field.value}
                confidence={field.ai_confidence}
                winnerProbability={field.ai_winner_probability}
                uncertain={field.ai_uncertain}
                confirmed={field.user_confirmed}
                disabled={locked}
                onConfirm={() => {
                  setFields(items => items.map(f => f.id === field.id ? { ...f, user_confirmed: true } : f));
                  setAiConfirmed(values => ({ ...values, [field.id]: true }));
                  setDirty(true);
                  setApproved(false);
                }}
                onClear={() => change(field.id, field.input_type === "multiselect" ? [] : field.input_type === "checkbox" ? false : null)}
                onUndo={(previous) => change(field.id, previous)}
              />
            )}
            {["ai_profile", "draft"].includes(field.value_source) && <label className="check-label"><input name={`confirm-${field.id}`} type="checkbox" checked={field.user_confirmed} disabled={locked} onChange={e => { setFields(items => items.map(f => f.id === field.id ? { ...f, user_confirmed: e.target.checked } : f)); setAiConfirmed(values => ({ ...values, [field.id]: field.value_source === "ai_profile" && e.target.checked })); setDirty(true); setApproved(false); }} />{field.value_source === "ai_profile" ? "I explicitly confirm this AI suggestion is accurate." : "I confirm this answer is accurate."}</label>}</div>)}
          {visibleFields.some(f => f.input_type !== "file") && <button type="submit" className="button secondary" disabled={locked || !dirty}>Save answers</button>}
        </form><div className="review-box"><h3>{app.manual_submission_required ? "Review before browser filling" : "Review prepared answers"}</h3><p className="small muted">{app.manual_submission_required ? "Check and confirm your answers here. The agent rechecks the employer form without sending your answers. After your approval, it opens a visible browser and fills supported fields. You finish custom controls and submit yourself." : "Check the prepared answers. Calibrate rechecks the employer form; nothing is submitted until your final approval."}</p><button type="button" className="button primary" style={{ marginTop: 16 }} disabled={locked || dirty} onClick={() => act("/review")}>Prepare final review</button>{dirty && <p className="small muted">Save your changes first.</p>}</div>
        {app.review_token && !dirty && app.status === "ready_for_review" && <div className="review-box"><h3>Ready for your decision</h3><p>{app.manual_submission_required ? `Opening the filled form sends your reviewed answers and original resume to ${app.job.company}. The agent never clicks Submit Application. The browser stays open for up to 15 minutes.` : `Review every answer above. Submitting sends this exact reviewed information to ${app.job.company}.`}</p><label className="check-label" style={{ marginTop: 16 }}><input name="approved" type="checkbox" checked={approved} disabled={reviewExpired} onChange={e => setApproved(e.target.checked)} />{app.manual_submission_required ? "I approve sending these reviewed answers and my original resume to the employer form. I will submit it myself." : "I have reviewed all answers and explicitly approve submitting this application."}</label><button type="button" className="button primary" style={{ marginTop: 16 }} disabled={!approved || busy || reviewExpired} onClick={() => { approvalKey.current ||= requestKey(); void act(app.manual_submission_required ? "/handoff" : "/approve-submit", { approved: true, review_token: app.review_token }, "POST", approvalKey.current); }}>{app.manual_submission_required ? "Open filled employer form" : "Approve & submit application"}</button><p className="small muted" style={{ marginTop: 10 }}>{reviewExpired ? "This review has expired (15-minute limit). Click 'Prepare final review' above to generate a fresh review." : reviewRemainingMs !== null ? `Reviews expire after 15 minutes (${Math.ceil(reviewRemainingMs / 60000)} min remaining). Changes require a fresh review.` : "Reviews expire after 15 minutes. Changes require a fresh review."}</p></div>}
      </section>}
      {app.has_filled_screenshot && (
        <section id="snapshot" className="panel detail-panel matte-surface" style={{ marginTop: 24 }}>
          <div className="bulk-section-head" style={{ marginBottom: 12 }}>
            <div>
              <h2 style={{ margin: 0, fontSize: 18 }}>Applied form snapshot</h2>
              <p className="small muted" style={{ margin: "4px 0 0" }}>
                Full-page capture of every field the agent filled before submitting to {app.job.company}.
              </p>
            </div>
            <a className="button secondary small" href={`/api/applications/${app.id}/screenshot`} target="_blank" rel="noopener noreferrer">
              Open full image ↗
            </a>
          </div>
          <a href={`/api/applications/${app.id}/screenshot`} target="_blank" rel="noopener noreferrer" style={{ display: "block", borderRadius: 12, overflow: "hidden", border: "1px solid var(--border)" }}>
            <img
              src={`/api/applications/${app.id}/screenshot`}
              alt={`Filled application form for ${app.job.title} at ${app.job.company}`}
              style={{ width: "100%", height: "auto", maxHeight: 520, objectFit: "cover", objectPosition: "top", display: "block" }}
            />
          </a>
        </section>
      )}
      <section className="panel detail-panel matte-surface" style={{ marginTop: 24 }}><h2>Activity</h2><ol className="timeline">{app.events.map((event, i) => <li key={i}><p>{event.event_type.replaceAll("_", " ")}</p><time>{new Date(event.created_at).toLocaleString()}</time>{typeof event.event_data.message === "string" && <p className="small muted">{event.event_data.message}</p>}</li>)}</ol></section>
    </div><aside className="panel detail-panel detail-aside matte-surface"><h2>Keep track</h2><form onSubmit={e => { e.preventDefault(); void act("", { notes: notes || null, outcome: outcome || null }, "PATCH"); }}><label style={{ marginTop: 20 }}>Outcome<Select label="Outcome" value={outcome} onChange={setOutcome} placeholder="Not recorded" options={[{ value: "", label: "Not recorded" }, ...outcomes.map(value => ({ value, label: value.replaceAll("_", " ").replace(/^./, c => c.toUpperCase()) }))]} /></label><label style={{ marginTop: 20 }}>Notes<textarea name="notes" value={notes} maxLength={10000} onChange={e => setNotes(e.target.value)} placeholder="Interview dates, follow-ups, useful details…" /></label><button type="submit" className="button secondary full" disabled={busy}>Save tracking</button></form>
        {app.submission_method && <Notice>Submission recorded via {app.submission_method}. {app.submitted_at && new Date(app.submitted_at).toLocaleDateString()}</Notice>}
        {!["submitted", "cancelled", "submitting", "preparing"].includes(app.status) && <div style={{ marginTop: 24 }}><label className="check-label small"><input name="submitted_manually" type="checkbox" checked={manual} onChange={e => setManual(e.target.checked)} />I submitted this application myself on the employer site.</label><button type="button" className="button secondary full" disabled={!manual || busy} onClick={() => act("", { submitted_manually: true }, "PATCH")}>Record manual submission</button><button className="text-button" style={{ marginTop: 20 }} disabled={busy} onClick={() => act("", { cancel: true }, "PATCH")}>Cancel this application</button></div>}
      </aside></div>
  </>}</Workspace>;
}
