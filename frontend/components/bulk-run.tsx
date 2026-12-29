"use client";
import { createContext, useCallback, useContext, useRef, useState, type ReactNode } from "react";
import { api, ApiError, requestKey } from "@/lib/api";
import { approvalFingerprint, automaticBlocker, batchApprovalFresh, companyConcurrencyKey, runWithConcurrency } from "@/lib/bulk";
import type { Application, Job, Profile } from "@/lib/types";

const PREPARE_CONCURRENCY = 3;
const SUBMIT_CONCURRENCY = 2;

export type AgentLiveStatus = { stage: string; message: string; host?: string | null };
export type BulkResult = {
  job: Job;
  application?: Application;
  error?: string;
  stage?: "prepare" | "review" | "submit";
  queued?: boolean;
  active?: boolean;
  liveStatus?: AgentLiveStatus;
  startedAt?: number;
  finishedAt?: number;
};
export type BulkProgress = { done: number; total: number; label: string; startedAt: number };

type Context = {
  running: boolean;
  progress: BulkProgress | null;
  submissionVersion: number;
  notice: string;
  error: string;
  results: Record<string, BulkResult>;
  heldForReview: Record<string, boolean>;
  unavailable: Record<string, true>;
  acknowledgeUnavailable: (ids: string[]) => void;
  setHeldForReview: (update: (previous: Record<string, boolean>) => Record<string, boolean>) => void;
  setError: (value: string) => void;
  setNotice: (value: string) => void;
  prepare: (jobs: Job[], options: { automatic: boolean; aiConsent: boolean }) => Promise<void>;
  submitReady: () => Promise<void>;
  requestStop: () => void;
  clear: () => void;
  mergeResults: (applications: Application[]) => void;
  refreshResults: (ids: string[]) => Promise<void>;
};

const BulkRunContext = createContext<Context | null>(null);

export function BulkRunProvider({ children }: { children: ReactNode }) {
  const [running, setRunning] = useState(false);
  const [progress, setProgress] = useState<BulkProgress | null>(null);
  const [submissionVersion, setSubmissionVersion] = useState(0);
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  const [results, setResults] = useState<Record<string, BulkResult>>({});
  const [heldForReview, setHeldForReviewState] = useState<Record<string, boolean>>({});
  const [unavailable, setUnavailable] = useState<Record<string, true>>({});
  const stopRef = useRef(false);
  const keys = useRef<Record<string, Record<string, string>>>({});
  const submitKeys = useRef<Record<string, Record<string, string>>>({});
  const resultsRef = useRef<Record<string, BulkResult>>({});
  const heldRef = useRef<Record<string, boolean>>({});

  const write = useCallback((next: Record<string, BulkResult>) => {
    resultsRef.current = next;
    setResults(next);
  }, []);

  const patchJob = useCallback((jobId: string, updater: (prev: BulkResult | undefined) => BulkResult | undefined) => {
    const current = resultsRef.current;
    const updated = updater(current[jobId]);
    if (updated === undefined) {
      if (!(jobId in current)) return;
      const next = { ...current };
      delete next[jobId];
      write(next);
      return;
    }
    write({ ...current, [jobId]: updated });
  }, [write]);

  const setLiveForJob = useCallback((jobId: string, liveStatus: AgentLiveStatus) => {
    const prev = resultsRef.current[jobId];
    if (!prev) return;
    if (prev.liveStatus?.stage === liveStatus.stage && prev.liveStatus?.message === liveStatus.message) return;
    patchJob(jobId, (current) => (current ? { ...current, liveStatus } : current));
  }, [patchJob]);

  const startAgentPoller = useCallback((jobId: string, applicationId: string) => {
    let active = true;
    const poll = async () => {
      if (!active) return;
      try {
        const res = await api<{ application_id: string; status: string; live: AgentLiveStatus | null }>(
          `/applications/${applicationId}/agent-status`,
        );
        if (active && res.live) setLiveForJob(jobId, res.live);
      } catch { /* Non-fatal telemetry poll. */ }
    };
    void poll();
    const timer = window.setInterval(() => { void poll(); }, 700);
    return () => { active = false; window.clearInterval(timer); };
  }, [setLiveForJob]);

  const setHeldForReview = useCallback((update: (previous: Record<string, boolean>) => Record<string, boolean>) => {
    const next = update(heldRef.current);
    heldRef.current = next;
    setHeldForReviewState(next);
  }, []);
  const mergeResults = useCallback((applications: Application[]) => {
    write({ ...resultsRef.current,
      ...Object.fromEntries(applications.map(application => [application.job.id,
        { job: application.job, application, stage: "prepare" as const }])) });
  }, [write]);
  const refreshResults = useCallback(async (ids: string[]) => {
    const next = { ...resultsRef.current };
    for (const id of ids) {
      const result = next[id];
      if (!result?.application) continue;
      try {
        const application = await api<Application>(`/applications/${result.application.id}`);
        next[id] = { ...result, application, error: result.stage === "submit" ? result.error : undefined };
      } catch { /* Keep the last known state; the page reload will reconcile. */ }
    }
    write(next);
  }, [write]);

  const clearQueuedJobs = useCallback((jobIds: string[]) => {
    const current = resultsRef.current;
    let changed = false;
    const next = { ...current };
    for (const jobId of jobIds) {
      const item = next[jobId];
      if (item?.queued) {
        if (!item.application && !item.error) {
          delete next[jobId];
        } else {
          next[jobId] = { ...item, queued: false, liveStatus: undefined };
        }
        changed = true;
      }
    }
    if (changed) write(next);
  }, [write]);

  const submitPrepared = useCallback(async (prepared: Record<string, BulkResult>, approvedAt: number) => {
    const queue = Object.values(prepared).filter(result => result.application && !result.error && !heldRef.current[result.job.id] && automaticBlocker(result.application) === null)
      .map(result => ({ ...result, fingerprint: approvalFingerprint(result.application!) }));
    const seeded = { ...prepared };
    for (const item of queue) {
      seeded[item.job.id] = { ...seeded[item.job.id], queued: true, active: false, liveStatus: { stage: "queued", message: "Queued for browser submission…" } };
    }
    write(seeded);
    let approvalExpired = false;
    let completedCount = 0;
    const activeLabels = new Map<string, string>();
    const runStarted = Date.now();
    const syncSubmitProgress = () => {
      const activeList = [...activeLabels.values()];
      const label = activeList.length > 1
        ? `${activeList[0]} (+${activeList.length - 1} more)`
        : (activeList[0] || "Finishing batch…");
      setProgress({ done: completedCount, total: queue.length, label, startedAt: runStarted });
      if (activeList.length > 0) {
        setNotice(`Submitting ${completedCount}/${queue.length} completed (${activeList.length} active): ${label}.`);
      }
    };
    setRunning(true); setError(""); stopRef.current = false;
    if (queue.length > 0) {
      setProgress({ done: 0, total: queue.length, label: `${queue[0].job.company} — ${queue[0].job.title}`, startedAt: runStarted });
    }
    try {
      await runWithConcurrency(
        queue,
        SUBMIT_CONCURRENCY,
        (item) => companyConcurrencyKey(item.job),
        async (result) => {
          if (stopRef.current) return;
          if (!batchApprovalFresh(approvedAt)) { approvalExpired = true; return; }
          let application = result.application!;
          let stage: "review" | "submit" = "review";
          const startedAt = Date.now();
          const jobLabel = `${result.job.company} — ${result.job.title}`;
          activeLabels.set(result.job.id, jobLabel);
          syncSubmitProgress();
          patchJob(result.job.id, (prev) => ({
            ...(prev ?? { job: result.job, application }),
            queued: false,
            active: true,
            startedAt,
            stage: "review",
            liveStatus: { stage: "verifying_form", message: "Verifying employer form snapshot…" },
          }));
          const stopPoll = startAgentPoller(result.job.id, application.id);
          try {
            application = await api<Application>(`/applications/${application.id}`);
            const blocker = automaticBlocker(application);
            if (blocker) throw new Error(blocker);
            if (approvalFingerprint(application) !== result.fingerprint) throw new Error("Prepared job or answers changed. Review the updated details and approve again.");
            try {
              application = await api<Application>(`/applications/${application.id}/review`, { method: "POST" });
            } catch (reviewErr) {
              if (!(reviewErr instanceof ApiError) || reviewErr.status !== 409 || reviewErr.code !== "CONFLICT") throw reviewErr;
              setLiveForJob(result.job.id, { stage: "refreshing_form", message: "Employer form updated — re-preparing with your saved answers…" });
              const before = application;
              application = await api<Application>(`/applications/${application.id}/start`, { method: "POST", body: JSON.stringify({ ai_assist: false }) });
              if (application.status === "needs_input") {
                throw new Error(`Employer form updated — ${application.missing_fields.length} new required field(s) needed.`);
              }
              const refreshedBlocker = automaticBlocker(application);
              if (refreshedBlocker) throw new Error(refreshedBlocker);
              const sameAnswersAndResume =
                application.resume_id === before.resume_id &&
                application.profile_version === before.profile_version &&
                application.fields.length === before.fields.length &&
                before.fields.every(prevField => {
                  const curField = application.fields.find(f => f.field_key === prevField.field_key);
                  return !!curField
                    && curField.label === prevField.label
                    && curField.input_type === prevField.input_type
                    && curField.required === prevField.required
                    && JSON.stringify(curField.value) === JSON.stringify(prevField.value);
                });
              if (!sameAnswersAndResume) {
                throw new Error("Employer form changed — review the updated details and approve again.");
              }
              result.fingerprint = approvalFingerprint(application);
              application = await api<Application>(`/applications/${application.id}/review`, { method: "POST" });
            }
            if (automaticBlocker(application) || approvalFingerprint(application) !== result.fingerprint || !application.review_token) throw new Error("Review changed or expired. Open this application and review again.");
            if (!batchApprovalFresh(approvedAt)) { approvalExpired = true; throw new Error("Bulk approval expired. Approve remaining applications again."); }
            const token = application.review_token;
            const key = `${application.id}:${token}`;
            submitKeys.current[key] ||= requestKey();
            stage = "submit";
            patchJob(result.job.id, (prev) => ({
              ...(prev ?? { job: result.job }),
              application,
              stage: "submit",
              liveStatus: { stage: "authorizing", message: "Verifying approval & opening Chrome…" },
            }));
            application = await api<Application>(`/applications/${application.id}/approve-submit`, { method: "POST", headers: submitKeys.current[key], body: JSON.stringify({ approved: true, review_token: token }) });
            const finalMsg = application.status === "submitted"
              ? "Submitted — employer confirmed receipt."
              : String(application.events.at(-1)?.event_data.message || `Finished with status: ${application.status.replaceAll("_", " ")}`);
            patchJob(result.job.id, () => ({
              job: result.job,
              application,
              stage,
              active: false,
              queued: false,
              startedAt,
              finishedAt: Date.now(),
              liveStatus: { stage: application.status, message: finalMsg },
            }));
            if (application.status === "submitted" || application.status === "verification_failed") {
              setSubmissionVersion(v => v + 1);
            }
          } catch (caught) {
            if (caught instanceof ApiError && caught.code === "JOB_UNAVAILABLE") {
              patchJob(result.job.id, () => undefined);
              setUnavailable(values => ({ ...values, [result.job.id]: true }));
            } else {
              if (stage === "submit" || stage === "review") {
                try { application = await api<Application>(`/applications/${application.id}`); } catch { /* Check manually; never replay a submission. */ }
              }
              const errMsg = application.status === "submitted" ? undefined : `${(caught as Error).message}${stage === "submit" ? " Check status in the application; no automatic retry." : ""}`;
              patchJob(result.job.id, () => ({
                job: result.job,
                application,
                stage,
                active: false,
                queued: false,
                startedAt,
                finishedAt: Date.now(),
                error: errMsg,
                liveStatus: { stage: application.status === "submitted" ? "submitted" : "failed", message: errMsg || "Submitted — employer confirmed receipt." },
              }));
              if (application.status === "submitted" || application.status === "verification_failed") {
                setSubmissionVersion(v => v + 1);
              }
            }
          } finally {
            stopPoll();
            activeLabels.delete(result.job.id);
            completedCount += 1;
            syncSubmitProgress();
          }
        },
        () => {
          if (!batchApprovalFresh(approvedAt)) approvalExpired = true;
          return stopRef.current || approvalExpired;
        },
      );
      setNotice(approvalExpired ? "Bulk approval expired. Approve the remaining applications again." : stopRef.current ? "Stopped after the current job. Other applications remain pending." : "Automatic batch finished. Confirmed ready applications were submitted; missing answers, held and unsupported jobs remain pending.");
    } finally {
      clearQueuedJobs(queue.map((item) => item.job.id));
      setRunning(false);
      setProgress(null);
    }
  }, [write, patchJob, setLiveForJob, startAgentPoller, clearQueuedJobs]);

  const prepare = useCallback(async (jobs: Job[], options: { automatic: boolean; aiConsent: boolean }) => {
    if (!jobs.length) return;
    const approvedAt = Date.now();
    setRunning(true); setError(""); stopRef.current = false;
    const initial: Record<string, BulkResult> = {};
    for (const job of jobs) {
      const prev = resultsRef.current[job.id];
      const reusableApp = prev?.application && !["submitted", "cancelled"].includes(prev.application.status)
        ? prev.application
        : undefined;
      initial[job.id] = {
        job,
        application: reusableApp,
        stage: "prepare",
        queued: true,
        active: false,
        error: undefined,
        liveStatus: { stage: "queued", message: "Queued for form inspection…" },
      };
    }
    write(initial);
    let completedCount = 0;
    const activeLabels = new Map<string, string>();
    const syncPrepareProgress = () => {
      const activeList = [...activeLabels.values()];
      const label = activeList.length > 1
        ? `${activeList[0]} (+${activeList.length - 1} more)`
        : (activeList[0] || "Finishing preparation…");
      setProgress({ done: completedCount, total: jobs.length, label, startedAt: approvedAt });
      if (activeList.length > 0) {
        setNotice(`Preparing ${completedCount}/${jobs.length} completed (${activeList.length} active): ${label}.`);
      }
    };
    setProgress({ done: 0, total: jobs.length, label: `${jobs[0].company} — ${jobs[0].title}`, startedAt: approvedAt });
    try {
      const profileVersion = options.automatic ? (await api<Profile>("/profiles/me")).version : null;
      await runWithConcurrency(
        jobs,
        PREPARE_CONCURRENCY,
        companyConcurrencyKey,
        async (job) => {
          if (stopRef.current) return;
          const startedAt = Date.now();
          const jobLabel = `${job.company} — ${job.title}`;
          activeLabels.set(job.id, jobLabel);
          syncPrepareProgress();
          patchJob(job.id, (prev) => ({
            ...(prev ?? { job }),
            queued: false,
            active: true,
            startedAt,
            liveStatus: { stage: "creating", message: "Creating application record…" },
          }));
          let application = resultsRef.current[job.id]?.application;
          let stopPoll: (() => void) | null = null;
          try {
            keys.current[job.id] ||= requestKey();
            application ||= await api<Application>("/applications", { method: "POST", headers: keys.current[job.id], body: JSON.stringify({ job_id: job.id, reuse_existing: true }) });
            stopPoll = startAgentPoller(job.id, application.id);
            application = await api<Application>(`/applications/${application.id}`);
            if (["created", "automation_failed"].includes(application.status) || ((application.manual_submission_required || (options.automatic && application.profile_version !== profileVersion)) && ["needs_input", "ready_for_review"].includes(application.status))) {
              setLiveForJob(job.id, { stage: "checking_capability", message: "Checking ATS & browser availability…" });
              const capability = await api<{ available: boolean; reason: string | null }>(`/applications/${application.id}/capability`);
              if (!capability.available) throw new Error(capability.reason || "Agent preparation is unavailable for this job.");
              setLiveForJob(job.id, { stage: "reading_form", message: "Inspecting employer form…" });
              application = await api<Application>(`/applications/${application.id}/start`, { method: "POST", body: JSON.stringify({ ai_assist: options.aiConsent }) });
            }
            const doneMsg = application.status === "ready_for_review"
              ? "Ready — all required fields mapped & confirmed."
              : application.status === "needs_input"
                ? `Needs input — ${application.missing_fields.length} required field(s) missing.`
                : `Prepared (${application.status.replaceAll("_", " ")}).`;
            const preparedApp = application;
            patchJob(job.id, () => ({
              job,
              application: preparedApp,
              stage: "prepare",
              queued: false,
              active: false,
              startedAt,
              finishedAt: Date.now(),
              liveStatus: { stage: preparedApp.status, message: doneMsg },
            }));
          } catch (caught) {
            const msg = (caught as Error).message;
            const isUnavailable = caught instanceof ApiError && (caught.code === "JOB_UNAVAILABLE" || (caught.code === "CONFLICT" && caught.message === "The application deadline has passed."));
            if (application?.id && !isUnavailable) {
              try { application = await api<Application>(`/applications/${application.id}`); } catch { /* Keep last known state. */ }
            }
            patchJob(job.id, () => ({
              job,
              application,
              stage: "prepare",
              queued: false,
              active: false,
              startedAt,
              finishedAt: Date.now(),
              error: msg,
              liveStatus: { stage: "failed", message: msg },
            }));
            if (isUnavailable) {
              setUnavailable(values => ({ ...values, [job.id]: true }));
            }
          } finally {
            stopPoll?.();
            activeLabels.delete(job.id);
            completedCount += 1;
            syncPrepareProgress();
          }
        },
        () => stopRef.current,
      );
      if (options.automatic && !stopRef.current) {
        const batchResults: Record<string, BulkResult> = {};
        for (const job of jobs) {
          const item = resultsRef.current[job.id];
          if (item) batchResults[job.id] = item;
        }
        await submitPrepared(batchResults, approvedAt);
      } else {
        setNotice(stopRef.current ? "Bulk preparation stopped. Completed applications are saved." : options.automatic ? "Bulk preparation complete. Check the prepared values and explicitly approve eligible applications." : "Bulk preparation complete. View any job's filled fields and open it to edit or submit.");
      }
    } catch (caught) {
      setError((caught as Error).message);
      setNotice("Application run stopped. Prepared applications remain saved; check their status before starting again.");
    } finally {
      clearQueuedJobs(jobs.map((job) => job.id));
      setRunning(false);
      setProgress(null);
    }
  }, [write, patchJob, startAgentPoller, setLiveForJob, clearQueuedJobs, submitPrepared]);

  const submitReady = useCallback(async () => {
    const activeOnly: Record<string, BulkResult> = {};
    for (const [id, result] of Object.entries(resultsRef.current)) {
      if (result.application && !result.error && !heldRef.current[id] && automaticBlocker(result.application) === null) {
        activeOnly[id] = result;
      }
    }
    write(activeOnly);
    await submitPrepared(activeOnly, Date.now());
  }, [write, submitPrepared]);

  const requestStop = useCallback(() => {
    stopRef.current = true;
    setNotice("Stopping after the current job finishes.");
  }, []);

  const clear = useCallback(() => {
    write({});
    setHeldForReview(() => ({}));
    setNotice("");
    setError("");
  }, [write, setHeldForReview]);

  const acknowledgeUnavailable = useCallback((ids: string[]) => {
    setUnavailable(values => {
      const next = { ...values };
      for (const id of ids) delete next[id];
      return next;
    });
  }, []);

  return <BulkRunContext.Provider value={{ running, progress, submissionVersion, notice, error, results, heldForReview, unavailable, acknowledgeUnavailable,
    setHeldForReview, setError, setNotice, prepare, submitReady, requestStop, clear, mergeResults, refreshResults }}>
    {children}
  </BulkRunContext.Provider>;
}

export function useBulkRun() {
  const value = useContext(BulkRunContext);
  if (!value) throw new Error("useBulkRun must be used inside BulkRunProvider.");
  return value;
}
