"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import type { MatchPage, Profile, ResumeMeta, Summary } from "@/lib/types";
import { useSession } from "./session";
import { useBulkRun } from "./bulk-run";
import { Empty, JobCard, Notice, Workspace } from "./ui";
import { DashboardSkeleton, JobGridSkeleton } from "./ui/skeleton";
import { FocusJourneyCard, type WorkflowStep } from "./workflow-guide";

const SBERT_MIN_SCORE = 0.4;

export function Dashboard() {
  const { user } = useSession();
  const run = useBulkRun();
  const [data, setData] = useState<{ profile: Profile; summary: Summary; resume: ResumeMeta | null } | null>(null);
  const [matches, setMatches] = useState<MatchPage | null>(null);
  const [matchError, setMatchError] = useState("");
  const [error, setError] = useState("");
  useEffect(() => {
    if (!user) return;
    let active = true;
    Promise.all([
      api<Profile>("/profiles/me"),
      api<Summary>("/applications/summary"),
      api<ResumeMeta | null>("/resumes/latest").catch(() => null),
    ])
      .then(([profile, summary, resume]) => { if (active) setData({ profile, summary, resume }); })
      .catch(error => { if (active) setError(error.message); });
    api<MatchPage>(`/matches?method=sbert&limit=3&exclude_applied=true&min_score=${SBERT_MIN_SCORE}`).then(value => { if (active) setMatches(value); })
      .catch(error => { if (active) setMatchError(error.message); });
    return () => { active = false; };
  }, [user, run.submissionVersion]);
  const s = data?.summary;
  const needsAttention = s?.needs_attention ?? 0;
  const submitted = s?.total ? s.submitted / s.total * 100 : 0;
  const active = s?.total ? s.in_progress / s.total * 100 : 0;
  const attention = s?.total ? needsAttention / s.total * 100 : 0;
  const greetingName = data?.profile.first_name || data?.profile.full_name?.split(" ")[0] || user?.email.split("@")[0] || "There";
  const inProgress = s?.in_progress ?? 0;
  const total = s?.total ?? 0;
  const hasResume = !!data?.resume;
  const hasProfileDetails = !!(data?.profile.full_name && data.profile.skills.length > 0);
  const step1Done = hasResume || hasProfileDetails;
  const matchCount = matches?.total ?? 0;
  const step2Done = matchCount > 0;
  const step3Done = (s?.submitted ?? 0) > 0 && inProgress === 0 && needsAttention === 0;

  const doneFlags = [step1Done, step2Done, step3Done];
  const firstPendingIdx = doneFlags.indexOf(false);
  const statusFor = (idx: number): WorkflowStep["status"] =>
    doneFlags[idx] ? "done" : firstPendingIdx === idx ? "current" : "upcoming";

  const step3Detail =
    inProgress > 0 && needsAttention > 0
      ? `${inProgress} pending answers · ${needsAttention} failed`
      : inProgress > 0
        ? `${inProgress} waiting for answers or review`
        : needsAttention > 0
          ? `${needsAttention} failed`
          : (s?.submitted ?? 0) > 0
            ? `${s?.submitted ?? 0} submitted`
            : "Pick jobs & confirm fields";

  const steps: WorkflowStep[] = [
    {
      id: "profile",
      step: 1,
      title: "Profile & resume",
      detail: hasResume ? `${data?.profile.skills.length ?? 0} skills saved` : hasProfileDetails ? "Details saved (add PDF)" : "Upload PDF & confirm skills",
      status: statusFor(0),
      href: "/profile",
    },
    {
      id: "matches",
      step: 2,
      title: "Match jobs",
      detail: step2Done ? `${matchCount.toLocaleString()} matched roles` : "Rank jobs against your profile",
      status: statusFor(1),
      href: "/jobs?tab=matches",
    },
    {
      id: "apply",
      step: 3,
      title: "Prepare & apply",
      detail: step3Detail,
      status: statusFor(2),
      href: inProgress > 0 || needsAttention > 0 ? "/applications" : "/jobs",
    },
  ];

  const actionLabel = [
    "Set up profile",
    "Match my profile",
    inProgress > 0 || needsAttention > 0 ? "Review applications" : "Browse jobs",
  ][firstPendingIdx] ?? "View applications";

  return <Workspace>{error && <Notice kind="error">{error}</Notice>}{!data && !error ? <DashboardSkeleton /> : data && s && <>
    <section className="dashboard-hero minimal-hero">
      <div>
        <h1>{greetingName}, {inProgress > 0 ? `${inProgress} applications in progress` : total > 0 ? `${total} applications tracked` : "ready to find your next role"}</h1>
        <p className="hero-copy">Check your next steps or explore matching roles.</p>
      </div>
    </section>

    <FocusJourneyCard steps={steps} actionLabel={actionLabel} />

    {/* Progressive disclosure for analytics (MATTER.MD §4.5 & §7) */}
    <details className="more-panel panel matte-surface">
      <summary className="more-summary">
        <span>Application insights & daily trends</span>
        <span className="small muted">View charts</span>
      </summary>
      <div className="analytics-row" style={{ marginTop: 16 }}>
        <article className="panel chart-panel">
          <div className="chart-heading"><h2>Applications over time</h2><span className="small muted">Last 4 weeks · UTC</span></div>
          <div className="bar-chart" role="group" aria-label={`${s.days.reduce((sum, day) => sum + day.count, 0)} applications created in the last 28 days`}>{s.days.map(day => <div key={day.date} tabIndex={0} role="img" aria-label={`${day.date}: ${day.count} applications`} title={`${day.date}: ${day.count}`}><span className="bar-mark" style={{ height: `${day.count / Math.max(1, ...s.days.map(d => d.count)) * 100}%` }} /><span className="chart-tooltip" aria-hidden>{day.count} · {day.date}</span></div>)}</div>
          <div className="chart-axis"><span>{s.days[0]?.date.slice(5)}</span><span>{s.days[13]?.date.slice(5)}</span><span>{s.days[27]?.date.slice(5)}</span></div>
          {!s.total && <p className="small muted" style={{ marginTop: 12 }}>Application counts appear here once you create an application.</p>}
          <details><summary>View daily counts</summary><table><caption className="small muted">Applications created · Last 28 days · UTC</caption><thead><tr><th scope="col">Date</th><th scope="col">Applications</th></tr></thead><tbody>{s.days.map(day => <tr key={day.date}><th scope="row">{day.date}</th><td>{day.count}</td></tr>)}</tbody></table></details>
        </article>
        <article className="panel chart-panel">
          <div className="chart-heading"><h2>Application status</h2><span className="small muted">All time</span></div>
          <div className="donut-layout">
            <div className="donut" role="img" aria-label={needsAttention ? `${s.submitted} submitted, ${s.in_progress} in progress, ${needsAttention} need attention, ${s.cancelled} cancelled` : `${s.submitted} submitted, ${s.in_progress} in progress, ${s.cancelled} cancelled`} style={{ background: s.total ? `conic-gradient(var(--chart-submitted) 0 ${submitted}%,var(--chart-active) ${submitted}% ${submitted + active}%,var(--error) ${submitted + active}% ${submitted + active + attention}%,var(--chart-cancelled) ${submitted + active + attention}% 100%)` : "var(--neutral-soft)" }}><div className="donut-center">{s.total}<small>applications</small></div></div>
            <div className="legend"><span><i style={{ background: "var(--chart-submitted)" }} />Submitted {s.submitted}</span><span><i style={{ background: "var(--chart-active)" }} />In progress {s.in_progress}</span><span><i style={{ background: "var(--chart-cancelled)" }} />Cancelled {s.cancelled}</span></div>
          </div>
          {needsAttention > 0 && <p className="small muted" style={{ marginTop: 12 }}>Needs attention: {needsAttention}</p>}
          <details><summary>View status counts</summary><table><caption className="small muted">Application status · All time</caption><thead><tr><th scope="col">Status</th><th scope="col">Applications</th></tr></thead><tbody><tr><th scope="row">Submitted</th><td>{s.submitted}</td></tr><tr><th scope="row">In progress</th><td>{s.in_progress}</td></tr><tr><th scope="row">Needs attention</th><td>{needsAttention}</td></tr><tr><th scope="row">Cancelled</th><td>{s.cancelled}</td></tr></tbody></table></details>
        </article>
      </div>
    </details>

    <div className="section-title"><h2>Recommended for you</h2><Link className="inline-link" href="/jobs">Explore opportunities ↗</Link></div>
    {matchError ? <Notice kind="error">{matchError} <Link className="inline-link" href="/jobs">Open recommendations</Link></Notice> : !matches ? <JobGridSkeleton count={3} /> : matches.matches.length ? <div className="job-grid">{matches.matches.map(match => <JobCard key={match.id} job={match.job} match={match} />)}</div> :
      <Empty title={matches.stale ? "Recommendations need updating" : "No recommendations yet"} action={<Link className="button secondary" href="/jobs">Find recommendations</Link>}>{matches.stale ? "Refresh your matches to use your latest profile and the current job inventory." : "Add your skills and experience, then generate recommendations from the jobs in your inventory."}</Empty>}
  </>}</Workspace>;
}
