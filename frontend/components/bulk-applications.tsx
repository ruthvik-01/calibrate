"use client";
import Link from "next/link";
import { useEffect, useState, type Dispatch, type SetStateAction } from "react";
import { saveApplicationAnswers, type ApplicationAnswerInput } from "@/lib/api";
import { automaticBlocker, BATCH_SIZE_PRESETS, estimateBulkSeconds, followUpContext, formatBulkDuration, isSalaryExpectationField } from "@/lib/bulk";
import type { Application, Field, Job } from "@/lib/types";
import { Empty, Notice, Status } from "./ui";
import { Select } from "./select";
import { QuickAnswerInput } from "./quick-answer-input";
import { useBulkRun } from "./bulk-run";
import { ToolCallCard, type ToolCallState } from "./ui/tool-call-card";

export function BulkApplications({
  selected,
  onSelect,
  visibleJobs,
  loading = false,
  externalBusy = false,
  onBusyChange,
  initialApplications,
  onUpdated,
  variant = "full",
  focusMode = "all",
  sbertBatch,
}: {
  selected: Record<string, Job>;
  onSelect: Dispatch<SetStateAction<Record<string, Job>>>;
  visibleJobs: Job[];
  loading?: boolean;
  externalBusy?: boolean;
  onBusyChange?: (busy: boolean) => void;
  initialApplications?: Application[];
  onUpdated?: () => void;
  variant?: "full" | "focused";
  focusMode?: "all" | "ready_only";
  sbertBatch?: { count: number; onCountChange: (count: number) => void; onSelect: (count: number) => void };
}) {
  const run = useBulkRun();
  const busy = externalBusy || run.running;
  const [bulkMode, setBulkMode] = useState<"review" | "automatic">("review");
  const [bulkApproved, setBulkApproved] = useState(false);
  const [sharedValues, setSharedValues] = useState<Record<string, Field["value"]>>({});
  const [savingShared, setSavingShared] = useState(false);

  const selectedCount = Object.keys(selected).length;
  const isFocused = variant === "focused";

  useEffect(() => {
    onBusyChange?.(run.running);
  }, [run.running, onBusyChange]);

  useEffect(() => {
    if (initialApplications) run.mergeResults(initialApplications);
  }, [initialApplications, run.mergeResults]);

  useEffect(() => {
    setBulkApproved(false);
  }, [selected]);

  async function prepareBulk(failedOnly = false, automatic = false) {
    if (busy) return;
    const queue = Object.values(selected).filter(
      (job) =>
        run.results[job.id]?.stage !== "submit" &&
        !["preparing", "approved_for_submission", "submitting", "submitted", "cancelled", "verification_failed"].includes(
          run.results[job.id]?.application?.status || "",
        ) &&
        (automatic ||
          (failedOnly
            ? !!run.results[job.id]?.error
            : !!initialApplications || !run.results[job.id]?.application || !!run.results[job.id]?.error)),
    );
    const approval = automatic
      ? `Start automatic applications for these ${queue.length} selected jobs? I approve sending my current stored resume, profile and confirmed saved answers to eligible employers. Calibrate will prepare and submit them in this run. Missing answers, held jobs, unsupported forms and uncertain submissions remain pending. Approval expires after 15 minutes.`
      : `Allow Calibrate to inspect ${queue.length} employer application forms using your stored profile, resume and saved answers? Nothing will be submitted until you explicitly approve.`;
    if (!queue.length || !window.confirm(approval)) return;
    setBulkApproved(false);
    await run.prepare(queue, { automatic, aiConsent: false });
    onUpdated?.();
  }

  async function submitBulk() {
    if (busy || !bulkApproved || !automaticQueue.length) return;
    if (!isFocused && bulkMode !== "automatic") return;
    setBulkApproved(false);
    await run.submitReady();
    onUpdated?.();
  }

  const selectedResults = Object.values(run.results);
  const trackedResults = selectedResults.filter(
    (result) => result.active || result.queued || result.liveStatus || result.error || result.stage === "submit",
  );
  const finishedCount = trackedResults.filter((result) => !result.queued && !result.active && (result.finishedAt || result.error || result.application?.status === "submitted" || result.application?.status === "ready_for_review" || result.application?.status === "needs_input")).length;
  const remainingEtaSeconds = run.progress
    ? estimateBulkSeconds(Math.max(0, run.progress.total - run.progress.done), bulkMode)
    : 0;
  const agentActivitySection = trackedResults.length > 0 && (run.running || !isFocused || trackedResults.some((r) => r.active || r.queued || r.stage === "submit" || !!r.error || r.liveStatus)) && (
    <section className={`panel detail-panel matte-surface${run.running ? " bulk-active" : ""}`} style={{ marginBottom: 24 }} aria-live="polite">
      <div className="bulk-section-head">
        <div>
          <h2 style={{ margin: 0, fontSize: 18 }}>Agent activity</h2>
          <p className="small muted" style={{ margin: "4px 0 0" }}>
            {run.running && run.progress
              ? `Running ${run.progress.done} of ${run.progress.total} · Est. ${formatBulkDuration(remainingEtaSeconds)} remaining`
              : `${finishedCount} of ${trackedResults.length} processed by the browser agent`}
          </p>
        </div>
        <div className="bulk-section-meta">
          <span className="bulk-field-count">
            {run.running && run.progress ? `${run.progress.done}/${run.progress.total}` : `${trackedResults.length} tracked`}
          </span>
          {!run.running && (
            <button
              type="button"
              className="agent-activity-dismiss"
              aria-label="Clear agent activity"
              title="Dismiss agent activity"
              onClick={() => run.clear()}
            >
              ×
            </button>
          )}
        </div>
      </div>
      {run.running && run.progress && (
        <div className="progress-track" style={{ marginTop: 12, marginBottom: 8 }}>
          <span style={{ width: `${Math.max(4, Math.round((run.progress.done / run.progress.total) * 100))}%` }} />
        </div>
      )}
      <ol className="bulk-result-list bulk-agent-list">
        {trackedResults.map((result) => {
          const app = result.application;
          const live = result.liveStatus;
          const stepLabel = result.active
            ? (live?.message || "Running browser agent…")
            : result.queued
              ? (live?.message || "Queued…")
              : result.error
                ? result.error
                : (live?.message || (app ? `Status: ${app.status.replaceAll("_", " ")}` : "Done"));
          const state: ToolCallState = result.active
            ? "running"
            : result.queued
              ? "queued"
              : result.error || !app || ["automation_failed", "verification_failed"].includes(app.status)
                ? "error"
                : "done";
          const stageLabel = result.active
            ? (live?.stage ? live.stage.replaceAll("_", " ") : "running")
            : result.queued
              ? "queued"
              : !app
                ? "failed"
                : undefined;
          const hrefAriaLabel = app
            ? `Open ${result.job.title} (${
                result.active
                  ? (live?.stage ? live.stage.replaceAll("_", " ") : "running")
                  : result.queued
                    ? "queued"
                    : app.status.replaceAll("_", " ")
              })`
            : undefined;
          return (
            <ToolCallCard
              key={result.job.id}
              as="li"
              className={result.active ? "is-active-job" : undefined}
              state={state}
              title={result.job.title}
              subtitle={`${result.job.company}${result.job.location ? ` · ${result.job.location}` : ""}`}
              stage={stageLabel}
              statusBadge={!result.active && !result.queued && app ? <Status value={app.status} /> : undefined}
              href={app ? `/applications/${app.id}` : undefined}
              hrefAriaLabel={hrefAriaLabel}
              detail={stepLabel}
              startedAt={result.startedAt}
              finishedAt={result.finishedAt}
              defaultExpanded={Boolean(result.error)}
            />
          );
        })}
      </ol>
    </section>
  );
  const readyResults = selectedResults.filter(
    (result) =>
      result.application &&
      !result.error &&
      result.application.status === "ready_for_review" &&
      result.application.missing_fields.length === 0,
  );
  const automaticQueue = readyResults.filter(
    (result) =>
      result.application &&
      !run.heldForReview[result.job.id] &&
      automaticBlocker(result.application) === null,
  );

  const sharedQuestions = new Map<string, { field: Field; application: Application; count: number; isSalary: boolean }>();
  for (const result of selectedResults) {
    const application = result.application;
    if (!application || !["needs_input", "ready_for_review"].includes(application.status)) continue;
    for (const field of application.fields) {
      const isSalary = isSalaryExpectationField(field);
      const key = `${field.input_type}:${field.normalized_intent}:${field.label.toLowerCase().replaceAll("résumé", "resume").replace(/[^a-z0-9 ]/g, " ").trim().replace(/\s+/g, " ")}:${JSON.stringify(field.options)}`;
      const isContactFact =
        ["full_name", "first_name", "last_name", "current_employer", "email", "phone", "location", "linkedin_url", "github_url", "portfolio_url"].includes(field.normalized_intent) &&
        ["text", "email", "tel", "url"].includes(field.input_type);
      const canonicalKey = isSalary
        ? `salary:${application.id}:${field.id}`
        : isContactFact
          ? `contact:${field.normalized_intent}`
          : ["sponsorship_required", "work_authorization_status"].includes(field.normalized_intent)
            ? `canonical:${field.normalized_intent}:${field.input_type}:${JSON.stringify(field.options)}`
            : key;
      if (
        field.input_type === "file" ||
        (field.input_type === "checkbox" && field.required) ||
        !field.required ||
        ["profile", "ai_profile", "application_only"].includes(field.value_source) ||
        (field.user_confirmed &&
          field.value !== null &&
          field.value !== "" &&
          (!Array.isArray(field.value) || field.value.length))
      )
        continue;
      const previous = sharedQuestions.get(canonicalKey);
      sharedQuestions.set(
        canonicalKey,
        previous ? { ...previous, count: previous.count + 1 } : { field, application, count: 1, isSalary },
      );
    }
  }

  async function saveSharedAnswers() {
    setBulkApproved(false);
    run.setError("");
    setSavingShared(true);
    try {
      const byApp = new Map<string, { application: Application; answers: ApplicationAnswerInput[] }>();
      for (const [key, question] of sharedQuestions) {
        const value = sharedValues[key];
        if (value === undefined || value === null || value === "" || (Array.isArray(value) && !value.length)) continue;
        const entry = byApp.get(question.application.id) ?? { application: question.application, answers: [] };
        entry.answers.push({ field_id: question.field.id, value, user_confirmed: true, save_for_reuse: !question.isSalary });
        byApp.set(question.application.id, entry);
      }
      for (const { application, answers } of byApp.values()) {
        await saveApplicationAnswers(application, answers);
      }
      await run.refreshResults(selectedResults.map((result) => result.job.id));
      onUpdated?.();
      setSharedValues({});
      run.setNotice("Answers saved across matching pending applications.");
    } catch (caught) {
      run.setError((caught as Error).message);
    } finally {
      setSavingShared(false);
    }
  }

  const hasPendingSharedEdits = Array.from(sharedQuestions.keys()).some((key) => {
    const value = sharedValues[key];
    return (
      value !== undefined &&
      value !== null &&
      (typeof value !== "string" || value.trim() !== "") &&
      (!Array.isArray(value) || value.length > 0)
    );
  });

  const requiredFieldsSection = sharedQuestions.size > 0 && (
    <section className="panel detail-panel matte-surface" style={{ marginBottom: 24 }}>
      <div className="bulk-section-head">
        <div>
          <h2 style={{ margin: 0, fontSize: 18 }}>Required fields to fill</h2>
          <p className="small muted" style={{ margin: "4px 0 0" }}>
            Save once to update matching pending applications.
          </p>
        </div>
        <span className="bulk-field-count">{sharedQuestions.size} remaining</span>
      </div>
      <div className="bulk-shared-grid">
        {Array.from(sharedQuestions, ([key, { field, application, count, isSalary }]) => {
          const index = application.fields.findIndex((item) => item.id === field.id);
          const context = followUpContext(application.fields, index);
          return (
          <div key={key} className="bulk-shared-field">
            {isSalary && (
              <Link href={`/applications/${application.id}`} className="bulk-field-job-context">
                <strong>{application.job.title}</strong>
                <span>· {application.job.company}</span>
              </Link>
            )}
            <div className="bulk-shared-field-head">
              <span>{context && <span className="bulk-field-context">{context}<br /></span>}{field.label} *</span>
              <span className="bulk-field-count">
                {isSalary ? "Role-specific" : `${count} ${count === 1 ? "app" : "apps"}`}
              </span>
            </div>
            {field.input_type === "select" || field.input_type === "multiselect" ? (
              field.input_type === "multiselect" ? (
                <Select
                  multiple
                  disabled={busy}
                  value={(sharedValues[key] as string[]) || []}
                  onChange={(value) => setSharedValues((values) => ({ ...values, [key]: value }))}
                  options={field.options}
                />
              ) : (
                <Select
                  disabled={busy}
                  value={String(sharedValues[key] ?? "")}
                  onChange={(value) => setSharedValues((values) => ({ ...values, [key]: value }))}
                  options={field.options}
                />
              )
            ) : field.input_type === "textarea" ? (
              <textarea
                name={`shared-${field.field_key}`}
                disabled={busy || savingShared}
                maxLength={10000}
                value={String(sharedValues[key] ?? "")}
                onChange={(e) => {
                  const nextVal = e.currentTarget.value;
                  setSharedValues((values) => ({ ...values, [key]: nextVal }));
                }}
                onInput={(e) => {
                  const nextVal = e.currentTarget.value;
                  setSharedValues((values) => (values[key] === nextVal ? values : { ...values, [key]: nextVal }));
                }}
              />
            ) : (
              <QuickAnswerInput
                field={field}
                disabled={busy}
                value={String(sharedValues[key] ?? "")}
                onChange={(value) => setSharedValues((values) => ({ ...values, [key]: value }))}
              />
            )}
            {field.help_text && <span className="small muted">{field.help_text}</span>}
          </div>
          );
        })}
      </div>
      <button
        type="button"
        className="button primary small"
        style={{ marginTop: 16 }}
        disabled={busy || savingShared || !hasPendingSharedEdits}
        onClick={() => void saveSharedAnswers()}
      >
        {savingShared ? "Saving…" : "Save answers"}
      </button>
    </section>
  );

  const readyToSubmitSection = readyResults.length > 0 && (
    <section className="panel detail-panel matte-surface" style={{ marginBottom: 24 }}>
      <div className="bulk-section-head">
        <h2 style={{ margin: 0, fontSize: 18 }}>Ready to submit</h2>
        <span className="bulk-field-count">{readyResults.length} ready</span>
      </div>
      <ol className={`bulk-result-list${run.running ? " bulk-active" : ""}`}>
        {readyResults.map((result) => {
          const isHeld = !!run.heldForReview[result.job.id];
          const blocker = result.application ? automaticBlocker(result.application) : null;
          const showAutomaticControls = isFocused || bulkMode === "automatic";
          return (
            <li key={result.job.id} className="bulk-result-row">
              <div className="bulk-result-top">
                <div className="bulk-result-info">
                  <span className="bulk-result-title">{result.job.title}</span>
                  <span className="bulk-result-sub">
                    {result.job.company}
                    {result.job.location ? ` · ${result.job.location}` : ""}
                  </span>
                </div>
                <div className="bulk-result-actions">
                  {result.application ? (
                    <Link className="status-link" href={`/applications/${result.application.id}`} aria-label={`Open ${result.job.title} (ready for review)`}>
                      <Status value="ready_for_review" />
                    </Link>
                  ) : (
                    <Status value="ready_for_review" />
                  )}
                  {showAutomaticControls && !blocker && (
                    <label className="bulk-hold-toggle">
                      <input
                        name={`hold-${result.job.id}`}
                        type="checkbox"
                        checked={isHeld}
                        disabled={busy}
                        onChange={(e) => {
                          run.setHeldForReview((values) => ({ ...values, [result.job.id]: e.target.checked }));
                          setBulkApproved(false);
                        }}
                      />
                      <span>Hold</span>
                    </label>
                  )}
                </div>
              </div>
              {showAutomaticControls && (isHeld || blocker) && (
                <p className="bulk-result-note">
                  {isHeld ? "Held for your review; excluded from batch submission." : blocker}
                </p>
              )}
            </li>
          );
        })}
      </ol>
      {(isFocused || bulkMode === "automatic") && automaticQueue.length > 0 && (
        <div className="bulk-approve-bar">
          <div className="bulk-approve-head">
            <strong>{automaticQueue.length} ready for submission</strong>
            <span className="small muted">Approval lasts 15 min; changed answers require new approval.</span>
          </div>
          <div className="bulk-approve-row">
            <label className="bulk-consent-row" style={{ margin: 0, flex: 1 }}>
              <input
                name="bulk_approved"
                type="checkbox"
                checked={bulkApproved}
                disabled={busy}
                onChange={(e) => setBulkApproved(e.target.checked)}
              />
              <span>
                I explicitly approve submitting the eligible applications above with these prepared answers and my stored resume.
              </span>
            </label>
            <button
              type="button"
              className="button primary small"
              disabled={busy || !bulkApproved}
              onClick={() => void submitBulk()}
            >
              Approve & submit ({automaticQueue.length})
            </button>
          </div>
        </div>
      )}
    </section>
  );

  if (isFocused) {
    if (focusMode === "ready_only") {
      return (
        <>
          {run.error && <Notice kind="error">{run.error}</Notice>}
          {run.notice && <Notice>{run.notice}</Notice>}
          {agentActivitySection}
          {readyToSubmitSection}
        </>
      );
    }
    return (
      <>
        {run.error && <Notice kind="error">{run.error}</Notice>}
        {run.notice && <Notice>{run.notice}</Notice>}
        {agentActivitySection}
        {requiredFieldsSection}
        {readyToSubmitSection}
        {!loading && !sharedQuestions.size && !readyResults.length && !trackedResults.length && (
          <Empty
            title="No pending fields or ready applications"
            action={
              <Link href="/jobs" className="button secondary">
                Browse jobs
              </Link>
            }
          >
            Select jobs on the Jobs page and prepare them to see required questions and ready-to-submit applications here.
          </Empty>
        )}
      </>
    );
  }

  const pendingPreparedCount = trackedResults.filter(
    (r) => r.application && ["needs_input", "ready_for_review"].includes(r.application.status),
  ).length;
  const unpreparedSelectedCount = Object.values(selected).filter(
    (job) =>
      run.results[job.id]?.stage !== "submit" &&
      !["preparing", "approved_for_submission", "submitting", "submitted", "cancelled", "verification_failed"].includes(
        run.results[job.id]?.application?.status || "",
      ) &&
      (bulkMode === "automatic" ||
        !run.results[job.id]?.application ||
        !!run.results[job.id]?.error),
  ).length;

  return (
    <>
      {run.error && <Notice kind="error">{run.error}</Notice>}
      {run.notice && <Notice>{run.notice}</Notice>}
      <section
        className={`panel detail-panel minimal-bulk-panel matte-surface${run.running ? " bulk-active" : ""}`}
        style={{ marginBottom: 24 }}
      >
        <div className="bulk-panel-head">
          <h2>Bulk applications</h2>
          <span className="bulk-eta">
            {selectedCount > 0 ? `Est. ${formatBulkDuration(estimateBulkSeconds(selectedCount, bulkMode))}` : "—"}
          </span>
        </div>

        {sbertBatch && (
          <div className="sbert-batch-bar">
            <div className="sbert-left">
              <span className="bulk-row-label">Top SBERT</span>
              <div className="sbert-presets" role="group" aria-label="Top SBERT presets">
                {BATCH_SIZE_PRESETS.map((preset) => (
                  <button
                    key={preset}
                    type="button"
                    className={`sbert-preset-btn${sbertBatch.count === preset ? " is-active" : ""}`}
                    disabled={busy}
                    onClick={() => {
                      sbertBatch.onCountChange(preset);
                      sbertBatch.onSelect(preset);
                    }}
                  >
                    {preset}
                  </button>
                ))}
              </div>
              <input
                name="sbert_batch_count"
                className="sbert-batch-input"
                aria-label="Number of top SBERT jobs to select"
                type="number"
                min={1}
                max={500}
                value={sbertBatch.count}
                disabled={busy}
                onChange={(e) => {
                  const next = Math.max(1, Math.min(500, Number(e.target.value) || 1));
                  sbertBatch.onCountChange(next);
                  sbertBatch.onSelect(next);
                }}
                onKeyDown={(e) => {
                  if (e.key === "Enter") {
                    const next = Math.max(1, Math.min(500, Number(e.currentTarget.value) || 1));
                    sbertBatch.onCountChange(next);
                    sbertBatch.onSelect(next);
                  }
                }}
              />
            </div>

            <div className="sbert-right">
              <button
                type="button"
                className="button secondary small"
                disabled={busy || loading || !visibleJobs.length}
                onClick={() => {
                  setBulkApproved(false);
                  onSelect((values) => ({
                    ...values,
                    ...Object.fromEntries(visibleJobs.map((job) => [job.id, job])),
                  }));
                }}
              >
                {visibleJobs.length > 0 ? `Select visible (${visibleJobs.length})` : "Select visible"}
              </button>
              {run.running ? (
                <button type="button" className="text-button small" onClick={run.requestStop}>
                  Stop after current
                </button>
              ) : (
                selectedCount > 0 && (
                  <button
                    type="button"
                    className="text-button small"
                    disabled={busy}
                    onClick={() => {
                      onSelect({});
                      run.clear();
                      setBulkApproved(false);
                      setSharedValues({});
                    }}
                  >
                    Clear
                  </button>
                )
              )}
            </div>
          </div>
        )}

        <div className="bulk-controls-row">
          <div className="bulk-mode-wrap">
            <span className="bulk-row-label">Mode</span>
            <div className="bulk-mode-select">
              <Select
                label="Bulk application mode"
                value={bulkMode}
                disabled={busy}
                onChange={(value) => {
                  setBulkMode(value as "review" | "automatic");
                  setBulkApproved(false);
                }}
                options={[
                  { value: "review", label: "Fill & review (~1s/job)" },
                  { value: "automatic", label: "Automatic submission (~4s/job)" },
                ]}
              />
            </div>
          </div>
          <div className="bulk-actions">
            {!sbertBatch && (
              <button
                type="button"
                className="button secondary small"
                disabled={busy || loading || !visibleJobs.length}
                onClick={() => {
                  setBulkApproved(false);
                  onSelect((values) => ({
                    ...values,
                    ...Object.fromEntries(visibleJobs.map((job) => [job.id, job])),
                  }));
                }}
              >
                {visibleJobs.length > 0 ? `Select visible (${visibleJobs.length})` : "Select visible"}
              </button>
            )}
            {!run.running && pendingPreparedCount > 0 && unpreparedSelectedCount === 0 ? (
              <Link className="button primary small" href="/applications">
                Req fields ({pendingPreparedCount})
              </Link>
            ) : (
              <>
                <button
                  type="button"
                  className="button primary small"
                  disabled={busy || !selectedCount}
                  onClick={() => void prepareBulk(false, bulkMode === "automatic")}
                >
                  {bulkMode === "automatic"
                    ? (selectedCount > 0 ? `Start automatic (${selectedCount})` : "Start automatic")
                    : (selectedCount > 0 ? `Prepare ${selectedCount} selected` : "Prepare selected")}
                </button>
                {!run.running && pendingPreparedCount > 0 && (
                  <Link className="button secondary small" href="/applications">
                    Req fields ({pendingPreparedCount})
                  </Link>
                )}
              </>
            )}
            {selectedResults.some((result) => result.error && result.stage !== "submit") && (
              <button
                type="button"
                className="button secondary small"
                disabled={busy}
                onClick={() => void prepareBulk(true, bulkMode === "automatic")}
              >
                Retry failed
              </button>
            )}
            {!sbertBatch && (run.running ? (
              <button type="button" className="text-button small" onClick={run.requestStop}>
                Stop after current
              </button>
            ) : (
              selectedCount > 0 && (
                <button
                  type="button"
                  className="text-button small"
                  disabled={busy}
                  onClick={() => {
                    onSelect({});
                    run.clear();
                    setBulkApproved(false);
                    setSharedValues({});
                  }}
                >
                  Clear
                </button>
              )
            ))}
          </div>
        </div>

        {bulkMode === "automatic" && selectedCount > 100 && (
          <p className="bulk-tip small muted">
            Tip: Automatic approval lasts 15 minutes (~150+ jobs per batch). Batches of 20–100 finish well within one approval window.
          </p>
        )}
      </section>

      {agentActivitySection}
      {!run.running && pendingPreparedCount > 0 && (
        <Notice>
          {pendingPreparedCount} prepared application{pendingPreparedCount === 1 ? "" : "s"} need required answers or final review.{" "}
          <Link className="inline-link" href="/applications">
            Req fields →
          </Link>
        </Notice>
      )}
    </>
  );
}
