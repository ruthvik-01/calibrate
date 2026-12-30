"use client";

import Link from "next/link";
import { useEffect, useState, type ReactNode } from "react";

export type ToolCallState = "queued" | "running" | "done" | "error";

export type ToolCallCardProps = {
  state: ToolCallState;
  title: string;
  subtitle?: string;
  stage?: string;
  statusBadge?: ReactNode;
  detail?: string;
  startedAt?: number;
  finishedAt?: number;
  href?: string;
  hrefAriaLabel?: string;
  defaultExpanded?: boolean;
  as?: "div" | "li";
  className?: string;
};

function formatElapsed(ms: number): string {
  if (ms < 60_000) {
    return `${(ms / 1000).toFixed(1)}s`;
  }
  const totalSeconds = Math.floor(ms / 1000);
  const minutes = Math.floor(totalSeconds / 60);
  const seconds = totalSeconds % 60;
  return `${minutes}m ${seconds}s`;
}

export function ToolCallCard({
  state,
  title,
  subtitle,
  stage,
  statusBadge,
  detail,
  startedAt,
  finishedAt,
  href,
  hrefAriaLabel,
  defaultExpanded = false,
  as = "div",
  className,
}: ToolCallCardProps) {
  const [expanded, setExpanded] = useState(defaultExpanded);
  const [now, setNow] = useState(() => Date.now());

  useEffect(() => {
    if (defaultExpanded) setExpanded(true);
  }, [defaultExpanded]);

  useEffect(() => {
    if (state !== "running" || startedAt == null) return;
    setNow(Date.now());
    const id = window.setInterval(() => setNow(Date.now()), 100);
    return () => window.clearInterval(id);
  }, [state, startedAt]);

  const elapsedMs =
    state === "running" && startedAt != null
      ? Math.max(0, now - startedAt)
      : startedAt != null && finishedAt != null
        ? Math.max(0, finishedAt - startedAt)
        : null;

  const badgeNode = statusBadge ? (
    statusBadge
  ) : stage ? (
    <span
      className={`agent-step-pill${
        state === "running" ? " is-running" : state === "error" ? " is-error" : ""
      }`}
    >
      {stage}
    </span>
  ) : null;

  const Wrapper = as;
  const classes = [
    "tool-call-card",
    `is-${state}`,
    expanded ? "is-expanded" : "",
    className || "",
  ]
    .filter(Boolean)
    .join(" ");

  return (
    <Wrapper className={classes}>
      <div className="tool-call-head">
        <span className={`tool-call-indicator is-${state}`} aria-hidden="true">
          {state === "running" ? (
            <span className="spinner tool-call-spinner" />
          ) : (
            <span className="tool-call-dot" />
          )}
        </span>
        <div className="tool-call-copy">
          <span className="tool-call-title">{title}</span>
          {subtitle ? <span className="tool-call-subtitle">{subtitle}</span> : null}
        </div>
        <div className="tool-call-meta">
          {elapsedMs !== null ? (
            <span className="tool-call-timer" aria-label={`Elapsed ${formatElapsed(elapsedMs)}`}>
              {formatElapsed(elapsedMs)}
            </span>
          ) : null}
          {badgeNode ? (
            href ? (
              <Link
                className="status-link"
                href={href}
                aria-label={hrefAriaLabel || `Open ${title}`}
              >
                {badgeNode}
              </Link>
            ) : (
              badgeNode
            )
          ) : null}
          {detail ? (
            <button
              type="button"
              className="tool-call-toggle"
              aria-expanded={expanded}
              aria-label={expanded ? `Hide details for ${title}` : `Show details for ${title}`}
              onClick={() => setExpanded((prev) => !prev)}
            >
              <svg
                className={`tool-call-chevron${expanded ? " is-open" : ""}`}
                width="14"
                height="14"
                viewBox="0 0 14 14"
                fill="none"
                aria-hidden="true"
              >
                <path
                  d="M3.5 5.25L7 8.75L10.5 5.25"
                  stroke="currentColor"
                  strokeWidth="1.6"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                />
              </svg>
            </button>
          ) : null}
        </div>
      </div>
      {expanded && detail ? (
        <div className={`tool-call-detail${state === "error" ? " is-error-text" : ""}`}>
          {detail}
        </div>
      ) : null}
    </Wrapper>
  );
}
