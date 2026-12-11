"use client";

import Link from "next/link";

export type WorkflowStep = {
  id: string;
  step: number;
  title: string;
  detail: string;
  status: "done" | "current" | "upcoming";
  href?: string;
};

export type FocusStat = {
  label: string;
  value: string | number;
  href?: string;
  warning?: boolean;
};

export function WorkflowStepper({
  steps,
  ariaLabel = "Workflow progress",
  compact = false,
}: {
  steps: WorkflowStep[];
  ariaLabel?: string;
  compact?: boolean;
}) {
  return (
    <nav aria-label={ariaLabel} className={`step-strip${compact ? " is-compact" : ""}`}>
      <ol className="step-strip-list">
        {steps.map((item) => (
          <li key={item.id} className={`step-strip-item is-${item.status}`}>
            <span className="step-strip-num" aria-hidden="true">
              {item.status === "done" ? "✓" : item.step}
            </span>
            {item.href ? (
              <Link href={item.href} className="step-strip-title">
                {item.title}
              </Link>
            ) : (
              <span className="step-strip-title">{item.title}</span>
            )}
            {!compact && item.detail ? (
              <span className="step-strip-detail">{item.detail}</span>
            ) : null}
          </li>
        ))}
      </ol>
    </nav>
  );
}

export function FocusJourneyCard({
  steps,
  actionLabel,
}: {
  steps: WorkflowStep[];
  actionLabel?: string;
  stepLabel?: string;
  title?: string;
  description?: string;
  actionHref?: string;
  secondaryLabel?: string;
  secondaryHref?: string;
  stats?: FocusStat[];
}) {
  const doneCount = steps.filter((s) => s.status === "done").length;

  return (
    <section className="panel matte-surface workspace-checklist" aria-label="Next steps">
      <div className="workspace-checklist-head">
        <h2>Next steps</h2>
        <span className="checklist-progress">
          {doneCount} of {steps.length} complete
        </span>
      </div>
      <ol className="checklist-rows">
        {steps.map((item) => (
          <li key={item.id} className={`checklist-row is-${item.status}`}>
            <span className="checklist-mark" aria-hidden="true">
              {item.status === "done" ? "✓" : item.step}
            </span>
            <div className="checklist-body">
              <span className="checklist-title">{item.title}</span>
              <span className="checklist-detail">{item.detail}</span>
            </div>
            {item.href ? (
              item.status === "current" ? (
                <Link className="button primary small" href={item.href}>
                  {actionLabel || "Continue →"}
                </Link>
              ) : (
                <Link className="checklist-link" href={item.href}>
                  {item.status === "done" ? "Edit" : "Open"} →
                </Link>
              )
            ) : null}
          </li>
        ))}
      </ol>
    </section>
  );
}
