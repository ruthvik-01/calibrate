"use client";
import Link from "next/link";
import { useEffect, useState, type Dispatch, type SetStateAction } from "react";
import { saveApplicationAnswers } from "@/lib/api";
import { automaticBlocker, filledValue, sharedQuestionKey } from "@/lib/bulk";
import type { Application, Field, Job } from "@/lib/types";
import { Notice, Status } from "./ui";
import { Select } from "./select";
import { useBulkRun } from "./bulk-run";

export function BulkApplications({
  selected,
  onSelect,
  visibleJobs,
  loading = false,
  externalBusy = false,
  onBusyChange,
  initialApplications,
  onUpdated,
}: {
  selected: Record<string, Job>;
  onSelect: Dispatch<SetStateAction<Record<string, Job>>>;
  visibleJobs: Job[];
  loading?: boolean;
  externalBusy?: boolean;
  onBusyChange?: (busy: boolean) => void;
  initialApplications?: Application[];
  onUpdated?: () => void;
}) {
  const run = useBulkRun();
  const busy = externalBusy || run.running;
  const [bulkMode, setBulkMode] = useState<"review" | "automatic">("review");
  const [bulkApproved, setBulkApproved] = useState(false);
  const [bulkAiConsent, setBulkAiConsent] = useState(false);
  const [sharedValues, setSharedValues] = useState<Record<string, Field["value"]>>({});
  const [showPrepared, setShowPrepared] = useState(false);

  const selectedCount = Object.keys(selected).length;

  useEffect(() => {
    onBusyChange?.(run.running);
  }, [run.running, onBusyChange]);

  useEffect(() => {
    if (initialApplications) run.mergeResults(initialApplications);
  }, [initialApplications, run.mergeResults]);

  useEffect(() => {
    setBulkApproved(false);
  }, [selected]);

  useEffect(() => {
    if (run.running || selectedCount > 0) setShowPrepared(true);
  }, [run.running, selectedCount]);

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
      ? `Start automatic applications for these ${queue.length} selected jobs? I approve sending my current stored resume, profile and confirmed saved answers to eligible employers. Turio will prepare and submit them in this run. Missing answers, held jobs, unsupported forms and uncertain submissions remain pending. Approval expires after 15 minutes.`
      : `Allow Turio to inspect ${queue.length} employer application forms using your stored profile, resume and saved answers? Nothing will be submitted until you explicitly approve.`;
    if (
      !queue.length ||
      !window.confirm(
        `${approval} ${bulkAiConsent ? "The AI assistance service will receive employer field labels and options for this batch, not your profile values." : "AI assistance is off for this batch."}`,
      )
    )
      return;
    const aiConsent = bulkAiConsent;
    setBulkAiConsent(false);
    setBulkApproved(false);
    await run.prepare(queue, { automatic, aiConsent });
    onUpdated?.();
  }

  async function submitBulk() {
    if (busy || bulkMode !== "automatic" || !bulkApproved || !automaticQueue.length) return;
    setBulkApproved(false);
    await run.submitReady();
    onUpdated?.();
  }

  // Results live in the provider and outlive this page, so show every prepared job,
  // not just the ones selected on the page the user happens to be on.
  const selectedResults = Object.values(run.results);
  const automaticQueue = selectedResults.filter(
    (result) =>
      result.application &&
      !result.error &&
      !run.heldForReview[result.job.id] &&
      automaticBlocker(result.application) === null,
  );
  const sharedQuestions = new Map<string, { field: Field; application: Application; count: number }>();
  for (const result of selectedResults) {
    const application = result.application;
    if (!application || !["needs_input", "ready_for_review"].includes(application.status)) continue;
    for (const field of application.fields) {
      const key = sharedQuestionKey(field);
      if (
        !key ||
        !field.required ||
        ["profile", "ai_profile", "application_only"].includes(field.value_source) ||
        (field.user_confirmed &&
          field.value !== null &&
          field.value !== "" &&
          (!Array.isArray(field.value) || field.value.length))
      )
        continue;
      const previous = sharedQuestions.get(key);
      sharedQuestions.set(key, previous ? { ...previous, count: previous.count + 1 } : { field, application, count: 1 });
    }
  }

  async function saveSharedAnswers() {
    setBulkApproved(false);
    run.setError("");
    try {
      for (const [key, question] of sharedQuestions) {
        const value = sharedValues[key];
        if (value === undefined || value === null || value === "" || (Array.isArray(value) && !value.length)) continue;
        await saveApplicationAnswers(question.application, [
          { field_id: question.field.id, value, user_confirmed: true, save_for_reuse: true },
        ]);
      }
      await run.refreshResults(selectedResults.map((result) => result.job.id));
      onUpdated?.();
      setSharedValues({});
      run.setNotice("Shared answers saved across matching pending applications.");
    } catch (caught) {
      run.setError((caught as Error).message);
    }
  }

  return (
    <>
      {run.error && <Notice kind="error">{run.error}</Notice>}
      {run.notice && <Notice>{run.notice}</Notice>}
      <section
        className={`panel detail-panel minimal-bulk-panel matte-surface${run.running ? " bulk-active" : ""}`}
        style={{ marginBottom: 24 }}
      >
        <div className="bulk-panel-head">
          <div className="bulk-panel-title">
            <h2>Bulk applications</h2>
            <span className="small muted">
              {selectedCount} selected
              {bulkMode === "automatic" && selectedResults.length > 0 ? ` · ${automaticQueue.length} ready` : ""}
            </span>
          </div>
          {selectedResults.length > 0 && (
            <button
              type="button"
              className="text-button small"
              aria-expanded={showPrepared}
              onClick={() => setShowPrepared((v) => !v)}
            >
              Prepared ({selectedResults.length}) {showPrepared ? "▴" : "▾"}
            </button>
          )}
        </div>

        <div className="bulk-controls-row">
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
                { value: "review", label: "Fill & review" },
                { value: "automatic", label: "Automatic submission" },
              ]}
            />
          </div>
          <div className="bulk-actions">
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
              Select visible
            </button>
            <button
              type="button"
              className="button primary small"
              disabled={busy || !selectedCount}
              onClick={() => void prepareBulk(false, bulkMode === "automatic")}
            >
              {bulkMode === "automatic" ? "Start automatic" : "Prepare selected"}
            </button>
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

        <label className="bulk-consent-row">
          <input
            type="checkbox"
            checked={bulkAiConsent}
            disabled={busy}
            onChange={(e) => setBulkAiConsent(e.target.checked)}
          />
          <span>
            Use AI for unfamiliar employer fields in this batch (field labels/options sent to the AI assistance service; profile values stay local).
          </span>
        </label>

        {!!sharedQuestions.size && (
          <div className="bulk-shared-box">
            <h3>Answer once for selected applications</h3>
            <p className="small muted">
              Confirmed answers update matching questions across your pending applications.
            </p>
            {Array.from(sharedQuestions, ([key, { field, count }]) => (
              <label key={key} style={{ marginTop: 14 }}>
                {field.label} *{" "}
                <span className="small muted">
                  ({count} pending {count === 1 ? "field" : "fields"})
                </span>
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
                    disabled={busy}
                    maxLength={10000}
                    value={String(sharedValues[key] ?? "")}
                    onChange={(e) => setSharedValues((values) => ({ ...values, [key]: e.target.value }))}
                  />
                ) : (
                  <input
                    disabled={busy}
                    type={["email", "tel", "url", "number"].includes(field.input_type) ? field.input_type : "text"}
                    maxLength={10000}
                    value={String(sharedValues[key] ?? "")}
                    onChange={(e) => setSharedValues((values) => ({ ...values, [key]: e.target.value }))}
                  />
                )}
                {field.help_text && <span className="small muted">{field.help_text}</span>}
              </label>
            ))}
            <button
              type="button"
              className="button secondary small"
              style={{ marginTop: 14 }}
              disabled={
                busy ||
                !Object.values(sharedValues).some(
                  (value) => value !== null && value !== "" && (!Array.isArray(value) || !!value.length),
                )
              }
              onClick={() => void saveSharedAnswers()}
            >
              Save shared answers
            </button>
          </div>
        )}

        {showPrepared && selectedResults.length > 0 && (
          <ol className={`bulk-result-list${run.running ? " bulk-active" : ""}`}>
            {selectedResults.map((result) => {
              const isHeld = !!run.heldForReview[result.job.id];
              const blocker = result.application ? automaticBlocker(result.application) : null;
              const missingCount = result.application?.missing_fields.length ?? 0;
              return (
                <li key={result.job.id} className="bulk-result-row">
                  <div className="bulk-result-top">
                    <div className="bulk-result-info">
                      <span className="bulk-result-title">{result.job.title}</span>
                      <span className="bulk-result-sub">
                        {result.job.company}
                        {missingCount > 0 ? ` · ${missingCount} required answers needed` : ""}
                      </span>
                      {result.error && (
                        <span className="bulk-result-error" role="alert">
                          {result.error}
                        </span>
                      )}
                    </div>
                    <div className="bulk-result-actions">
                      {result.application && <Status value={result.application.status} />}
                      {result.application && bulkMode === "automatic" && (
                        <label className="bulk-hold-toggle">
                          <input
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
                      {result.application && (
                        <Link className="checklist-link" href={`/applications/${result.application.id}`}>
                          Open →
                        </Link>
                      )}
                    </div>
                  </div>
                  {result.application && bulkMode === "automatic" && (isHeld || blocker) && (
                    <p className="bulk-result-note">
                      {isHeld ? "Held for your review; excluded from automatic submission." : blocker}
                    </p>
                  )}
                  {result.application && result.application.fields.length > 0 && (
                    <details className="bulk-fields-details">
                      <summary>Filled fields ({result.application.fields.length})</summary>
                      <dl>
                        {result.application.fields.map((field) => (
                          <div className="answer-row" key={field.id}>
                            <dt>{field.label}</dt>
                            <dd title={filledValue(field)}>
                              {filledValue(field)}
                              {!field.user_confirmed && <span className="small muted"> · not confirmed</span>}
                            </dd>
                            {field.help_text && <span className="help">{field.help_text}</span>}
                          </div>
                        ))}
                      </dl>
                    </details>
                  )}
                </li>
              );
            })}
          </ol>
        )}

        {bulkMode === "automatic" && selectedResults.length > 0 && (
          <div className="bulk-approve-bar">
            <div className="bulk-approve-head">
              <strong>{automaticQueue.length} ready for submission</strong>
              <span className="small muted">Approval lasts 15 min; changed answers require new approval.</span>
            </div>
            <div className="bulk-approve-row">
              <label className="bulk-consent-row" style={{ margin: 0, flex: 1 }}>
                <input
                  type="checkbox"
                  checked={bulkApproved}
                  disabled={busy || !automaticQueue.length}
                  onChange={(e) => setBulkApproved(e.target.checked)}
                />
                <span>
                  I explicitly approve submitting the eligible applications above with these prepared answers and my stored resume.
                </span>
              </label>
              <button
                type="button"
                className="button primary small"
                disabled={busy || !bulkApproved || !automaticQueue.length}
                onClick={() => void submitBulk()}
              >
                Approve & submit ({automaticQueue.length})
              </button>
            </div>
          </div>
        )}
      </section>
    </>
  );
}
