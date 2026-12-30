"use client";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import { api, ApiError, requestKey, runTask, safeExternalUrl } from "@/lib/api";
import type { Application, Job, JobPage, Match, MatchPage, Method } from "@/lib/types";
import { useSession } from "./session";
import { CompanyFilter } from "./company-filter";
import { LocationFilter } from "./location-filter";
import { Select } from "./select";
import { Badge, Empty, JobCard, Loading, Notice, PageHeading, Pagination, SegmentedTabs, Workspace } from "./ui";
import { JobGridSkeleton } from "./ui/skeleton";
import { GlassButton } from "./liquid-glass";
import { GlassSearch, type GlassSearchLayer } from "./liquid-glass/glass-search";
import { useMobileGlass } from "@/lib/use-mobile-glass";

import { BulkApplications } from "./bulk-applications";
import { useBulkRun } from "./bulk-run";

const SBERT_MIN_SCORE = 0.4;

export function Jobs({ initialTab = "all" }: { initialTab?: "all" | "matches" }) {
  const { user } = useSession();
  const router = useRouter();
  const { pull, tempo } = useMobileGlass();
  const [tab, setTab] = useState<"all" | "matches">(initialTab);
  const [query, setQuery] = useState("");
  const [searchText, setSearchText] = useState("");
  const [offset, setOffset] = useState(0);
  const [method, setMethod] = useState<Method>("sbert");
  const [platform, setPlatform] = useState("");
  const [showFilters, setShowFilters] = useState(false);
  const [searchKey, setSearchKey] = useState(0);
  const [companyKey, setCompanyKey] = useState(0);
  const [locationKey, setLocationKey] = useState(0);
  const [jobs, setJobs] = useState<JobPage | null>(null);
  const [matches, setMatches] = useState<MatchPage | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [version, setVersion] = useState(0);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [selected, setSelected] = useState<Record<string, Job>>({});
  const [sbertCount, setSbertCount] = useState(10);
  const activeFilters = useMemo(() => {
    const params = new URLSearchParams(query);
    const items: { key: "q" | "company" | "location" | "ats"; label: string; value: string }[] = [];
    const q = params.get("q")?.trim();
    const company = params.get("company")?.trim();
    const location = params.get("location")?.trim();
    const ats = params.get("ats")?.trim();
    if (q) items.push({ key: "q", label: "Search", value: q });
    if (company) items.push({ key: "company", label: "Company", value: company });
    if (location) items.push({ key: "location", label: "Location", value: location });
    if (ats) items.push({ key: "ats", label: "Platform", value: ats === "ashby" ? "Ashby" : ats });
    return items;
  }, [query]);
  function removeFilter(key: "q" | "company" | "location" | "ats") {
    const params = new URLSearchParams(query);
    params.delete(key);
    setQuery(params.toString());
    setOffset(0);
    if (key === "q") {
      setSearchText("");
      setSearchKey((k) => k + 1);
    } else if (key === "company") {
      setCompanyKey((k) => k + 1);
    } else if (key === "location") {
      setLocationKey((k) => k + 1);
    } else if (key === "ats") {
      setPlatform("");
    }
  }
  function clearAllFilters() {
    setQuery("");
    setOffset(0);
    setSearchText("");
    setPlatform("");
    setSearchKey((k) => k + 1);
    setCompanyKey((k) => k + 1);
    setLocationKey((k) => k + 1);
  }
  function removeUnavailableJob(id: string) {
    setSelected(items=>{ const next={...items}; delete next[id]; return next; });
    setJobs(page=>page ? {...page,jobs:page.jobs.filter(item=>item.id!==id),total:Math.max(0,page.total-1)} : page);
    setMatches(page=>page ? {...page,matches:page.matches.filter(item=>item.job.id!==id),total:Math.max(0,page.total-1)} : page);
    setVersion(value=>value+1);
  }
  const run = useBulkRun();
  const wasRunningRef = useRef(false);
  useEffect(() => {
    if (wasRunningRef.current && !run.running) {
      setVersion(value => value + 1);
    }
    wasRunningRef.current = run.running;
  }, [run.running]);
  useEffect(() => {
    const ids = Object.keys(run.unavailable);
    if (!ids.length) return;
    ids.forEach(removeUnavailableJob);
    run.acknowledgeUnavailable(ids);
  }, [run.unavailable]);
  useEffect(() => {
    if (!user) return;
    let active = true;
    setLoading(true); setError("");
    const task = tab === "all"
      ? api<JobPage>(`/jobs?limit=12&offset=${offset}&${query}`).then(value => { if (active) setJobs(value); })
      : api<MatchPage>(`/matches?method=${method}&limit=12&offset=${offset}&exclude_applied=true&min_score=${SBERT_MIN_SCORE}`).then(value => { if (active) { setMatches(value); if (offset > 0 && offset >= value.total) setOffset(0); } });
    task.catch(error => { if (active) setError(error.message); }).finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [user, tab, query, offset, method, version, run.submissionVersion]);
  useEffect(() => {
    if (!user || tab === "matches") return;
    let active = true;
    api<MatchPage>(`/matches?method=${method}&limit=1&offset=0&exclude_applied=true&min_score=${SBERT_MIN_SCORE}`)
      .then(value => { if (active) setMatches(prev => prev && prev.total === value.total && prev.stale === value.stale ? prev : value); })
      .catch(() => {});
    return () => { active = false; };
  }, [user, tab, method, version, run.submissionVersion]);
  function search(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    const params = showFilters ? new URLSearchParams() : new URLSearchParams(query);
    if (!showFilters) {
      params.delete("q");
    }
    data.forEach((value, key) => {
      const trimmed = String(value).trim();
      if (trimmed) params.set(key, trimmed);
      else if (showFilters) params.delete(key);
    });
    setQuery(params.toString()); setOffset(0);
  }
  async function generate() {
    setBusy(true); setError(""); setNotice("Generating recommendations. Large inventories can take a few minutes.");
    try { await runTask("matches_refresh", method, run => setNotice(run.state === "queued" ? "Recommendations queued. Waiting for the worker…" : "Generating recommendations in the background…")); setOffset(0); setVersion(v => v + 1); setNotice("Recommendations updated using your current profile."); }
    catch (error) { setError((error as Error).message); setNotice(""); } finally { setBusy(false); }
  }
  async function refreshJobs() {
    setBusy(true); setError(""); setNotice("Refreshing the configured dataset. Keep this page open.");
    try {
      const result = await runTask<{ inserted: number; updated: number; unchanged: number }>("jobs_refresh", undefined,
        run => setNotice(run.state === "queued" ? "Inventory refresh queued. Waiting for the worker…" : "Refreshing the inventory in the background…"));
      setNotice(`Inventory refreshed: ${result.inserted} new, ${result.updated} changed, ${result.unchanged} unchanged.`);
      setVersion(v => v + 1); setOffset(0);
    } catch (error) { setError((error as Error).message); setNotice(""); } finally { setBusy(false); }
  }
  async function selectTopSbert(count: number) {
    const clamped = Math.max(1, Math.min(500, Math.round(count) || 100));
    setSbertCount(clamped);
    setBusy(true); setError("");
    try {
      const data = await api<MatchPage>(`/matches?method=sbert&limit=${clamped}&offset=0&exclude_applied=true&min_score=${SBERT_MIN_SCORE}`);
      if (!data.matches.length) {
        setNotice(data.stale ? "Your SBERT matches are stale. Click Refresh my matches first." : "No unapplied SBERT matches found at this threshold. Click Refresh my matches to update.");
        setTab("matches");
        return;
      }
      setSelected(Object.fromEntries(data.matches.map(item => [item.job.id, item.job])));
      setNotice(`Selected top ${data.matches.length} unapplied SBERT-matched jobs. Use Bulk applications below to prepare or start automatic submission.`);
    } catch (caught) {
      setError((caught as Error).message);
    } finally {
      setBusy(false);
    }
  }
  function jobSelection(job: Job) {
    const isSelected = !!selected[job.id];
    return (
      <label className={`job-card-select${isSelected ? " is-selected" : ""}`}>
        <input
          name={`select-job-${job.id}`}
          type="checkbox"
          aria-label={`Select ${job.title} at ${job.company}`}
          checked={isSelected}
          disabled={busy}
          onChange={e => {
            setSelected(values => {
              const next = { ...values };
              if (e.target.checked) next[job.id] = job;
              else delete next[job.id];
              return next;
            });
          }}
        />
        <span>{isSelected ? "Selected" : "Select"}</span>
      </label>
    );
  }
  const visibleJobs = tab === "all" ? jobs?.jobs ?? [] : matches?.matches.map(match => match.job) ?? [];
  const searchLayers = useMemo<GlassSearchLayer[]>(() => [
    {
      value: "roles",
      label: "Roles",
      icon: <svg aria-hidden="true" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.75" strokeLinecap="round" strokeLinejoin="round"><rect x="3" y="7" width="18" height="13" rx="2.5" /><path d="M8 7V5a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2" /></svg>,
      search: async (q, signal) => {
        if (!q.trim()) return [];
        const res = await fetch(`/api/jobs?limit=6&q=${encodeURIComponent(q.trim())}`, { signal });
        if (!res.ok) return [];
        const json = await res.json();
        const items: Job[] = json?.data?.jobs ?? [];
        return items.map(j => ({
          value: j.id,
          label: j.title,
          description: `${j.company}${j.location ? ` · ${j.location}` : ""}`,
        }));
      },
    },
    {
      value: "companies",
      label: "Companies",
      icon: <svg aria-hidden="true" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.75" strokeLinecap="round" strokeLinejoin="round"><path d="M5 21V3h14v18M3 21h18M9 21v-4h6v4" /></svg>,
      search: async (q, signal) => {
        if (!q.trim()) return [];
        const res = await fetch(`/api/jobs/companies?limit=6&q=${encodeURIComponent(q.trim())}`, { signal });
        if (!res.ok) return [];
        const json = await res.json();
        const items: { company: string; slug: string }[] = json?.data?.companies ?? [];
        return items.map(c => ({ value: c.company, label: c.company, description: c.slug }));
      },
    },
  ], []);
  return <Workspace>
    <div className="page-heading">
      <div>
        <h1>Jobs</h1>
        <p className="muted">Search live Ashby opportunities or select top SBERT matches to apply.</p>
      </div>
      <button type="button" className="link small" disabled={busy} onClick={refreshJobs} title="Refresh dataset inventory">
        ↻ Refresh inventory
      </button>
    </div>
    <SegmentedTabs
      ariaLabel="Job views"
      className="minimal-tabs"
      value={tab}
      onChange={value => { setTab(value); setOffset(0); }}
      items={[
        { value: "all", label: "All opportunities" },
        { value: "matches", label: matches ? `For you (${matches.total.toLocaleString()})` : "For you" },
      ]}
    />
    {tab === "all" ? (
      <>
        <form className="filters minimal-search-card" onSubmit={search}>
          <div className="minimal-search-row">
            <div className="search-filter" style={{ flex: 1, minWidth: 0 }}>
              <input type="hidden" name="q" value={searchText} />
              <GlassSearch
                key={searchKey}
                label="Search jobs"
                placeholder="Search roles, skills, or companies…"
                className="!w-full"
                tempo={tempo}
                layers={searchLayers}
                onQueryChange={setSearchText}
                onAction={(item, layer) => {
                  if (layer.value === "roles") router.push(`/jobs/${item.value}`);
                  else if (layer.value === "companies") {
                    setQuery(`company=${encodeURIComponent(item.value)}`);
                    setOffset(0);
                  }
                }}
              />
            </div>
            <GlassButton type="button" material="clear" size="sm" pull={pull} tempo={tempo} className={`calibrate-glass-secondary${showFilters ? " is-active" : ""}`} aria-expanded={showFilters} onClick={() => setShowFilters(v => !v)}>
              Filters{showFilters ? " ▴" : " ▾"}
            </GlassButton>
            <GlassButton material="tinted" size="sm" pull={pull} tempo={tempo} className="calibrate-glass-primary" type="submit">Search</GlassButton>
          </div>
          {showFilters && (
            <div className="filters-expanded-row">
              <CompanyFilter key={companyKey} />
              <LocationFilter key={locationKey} />
              <label>Platform<Select label="Platform" name="ats" value={platform} onChange={setPlatform} options={[{ value: "", label: "All platforms" }, { value: "ashby", label: "Ashby" }]} /></label>
            </div>
          )}
        </form>
        {activeFilters.length > 0 && (
          <div className="active-filter-chips" role="region" aria-label="Active filters">
            {activeFilters.map((item) => (
              <span key={item.key} className="filter-chip">
                <span className="filter-chip-label">{item.label}:</span>
                <span className="filter-chip-value">{item.value}</span>
                <button
                  type="button"
                  className="filter-chip-remove"
                  aria-label={`Remove ${item.label} filter`}
                  onClick={() => removeFilter(item.key)}
                >
                  ×
                </button>
              </span>
            ))}
            <button type="button" className="text-button small filter-chips-clear" onClick={clearAllFilters}>
              Clear all
            </button>
          </div>
        )}
      </>
    ) :
      (
        <div className="filters minimal-search-card match-method-card">
          <div style={{ margin: 0, flex: 1 }}>
            <p className="small muted" style={{ margin: 0 }}>Matching method</p>
            <p style={{ margin: "4px 0 0", fontWeight: 500 }}>
              SBERT semantic + structured signals
            </p>
            <p className="small muted" style={{ margin: "4px 0 0" }}>
              {matches
                ? `${matches.total.toLocaleString()} ${matches.total === 1 ? "job" : "jobs"} matched with SBERT (unapplied, score ≥ ${Math.round(SBERT_MIN_SCORE * 100)}%)`
                : "Counting unapplied SBERT matches…"}
            </p>
          </div>
          <GlassButton material="tinted" size="sm" pull={pull} tempo={tempo} className="calibrate-glass-primary" disabled={busy} onClick={generate}>{busy ? "Working…" : "Refresh my matches"}</GlassButton>
        </div>
      )}
    {error && <Notice kind="error">{error}</Notice>}{notice && <Notice>{notice}</Notice>}
    <BulkApplications
      selected={selected}
      onSelect={setSelected}
      visibleJobs={visibleJobs}
      loading={loading}
      externalBusy={busy}
      onBusyChange={setBusy}
      sbertBatch={{ count: sbertCount, onCountChange: setSbertCount, onSelect: selectTopSbert }}
    />
    {loading ? <JobGridSkeleton /> : tab === "all" ? jobs && (jobs.jobs.length ? <><div className="job-grid">{jobs.jobs.map(job => <JobCard key={job.id} job={job} selection={jobSelection(job)} />)}</div><Pagination offset={offset} total={jobs.total} onChange={setOffset} /></> :
      <Empty title="No jobs found">No jobs match these filters, or your job inventory has not been imported yet. Try a broader search or refresh the configured dataset.</Empty>) :
      matches && (matches.matches.length ? <><p className="small muted" style={{ marginBottom: 20 }}>Scores describe relevance, not hiring probability. Open an opportunity to see the evidence.</p><div className="job-grid">{matches.matches.map(match => <JobCard key={match.id} job={match.job} match={match} selection={jobSelection(match.job)} />)}</div><Pagination offset={offset} total={matches.total} onChange={setOffset} /></> :
        <Empty title={matches.stale ? "Recommendations need updating" : "No SBERT recommendations yet"}
          action={<Link className="button secondary" href="/profile">Review profile</Link>}>
          {matches.stale ? "Your profile, inventory or ranking configuration changed. Refresh your matches."
            : "Add your skills and experience, then click Refresh my matches above to rank roles with SBERT."}
        </Empty>)}
  </Workspace>;
}

export function JobDetail({ jobId, matchId }: { jobId: string; matchId?: string }) {
  const { user } = useSession(); const router = useRouter();
  const [job, setJob] = useState<Job | null>(null); const [match, setMatch] = useState<Match | null>(null);
  const [error, setError] = useState(""); const [staleNotice, setStaleNotice] = useState(""); const [busy, setBusy] = useState(false);
  const key = useRef<Record<string, string> | null>(null);
  const run = useBulkRun();
  useEffect(() => {
    if (!user) return;
    api<Job>(`/jobs/${jobId}`).then(setJob).catch(error => setError(error.message));
    if (matchId) api<Match>(`/matches/${matchId}`).then(value => { setMatch(value); setStaleNotice(""); }).catch(error => { if (error instanceof ApiError && error.status === 409) setStaleNotice(error.message || "This recommendation comes from an older match snapshot. Refresh your matches to see updated relevance details."); else setError((error as Error).message); });
  }, [user, jobId, matchId]);
  async function refreshFromDetail() { setBusy(true); setError(""); try { await runTask("matches_refresh", "sbert"); const value = await api<MatchPage>("/matches?limit=50&offset=0"); const updated = value.matches.find(item => item.job.id === jobId); setMatch(updated ?? null); setStaleNotice(""); if (!updated) router.push("/jobs?tab=matches"); } catch (error) { setError((error as Error).message); } finally { setBusy(false); } }
  async function apply() {
    setBusy(true); setError(""); key.current ||= requestKey();
    try { const app = await api<Application>("/applications", { method: "POST", headers: key.current, body: JSON.stringify({ job_id: jobId, reuse_existing: true }) }); router.push(`/applications/${app.id}`); }
    catch (error) { setError((error as Error).message); } finally { setBusy(false); }
  }
  return <Workspace><Link className="inline-link" href="/jobs">← All opportunities</Link>{error && <Notice kind="error">{error}</Notice>}{staleNotice && <Notice>{staleNotice} <button type="button" className="text-button" style={{ marginLeft: 8 }} disabled={busy} onClick={refreshFromDetail}>Refresh recommendations</button></Notice>}{!job ? !error && <Loading /> : <>
    <div style={{ marginTop: 28 }}><PageHeading eyebrow={job.company} title={job.title}>{job.location || "Location not specified"}</PageHeading></div>
    <div className="two-column"><article className="panel detail-panel matte-surface"><h2>About this opportunity</h2><div className="prose">{job.description || "No description was supplied by the job source. Check the original posting."}</div><h3>Extracted skills</h3><div className="chips">{job.required_skills.map(skill => <Badge key={skill}>{skill}</Badge>)}</div>
      {match && <><h3>Why this appeared for you</h3><p>{match.explanation.summary}</p><dl>{Object.entries(match.explanation.scores).map(([name, score]) => <div className="focus-item" key={name}><dt>{name}</dt><dd>{score === null ? "Not enough evidence" : `${Math.round(score * 100)}/100`}</dd></div>)}</dl><p className="small muted">{match.explanation.disclaimer}</p></>}</article>
      <aside className="panel detail-panel detail-aside matte-surface"><h2>Apply for this job</h2><p className="muted">Create an application to prepare your answers and track its status.</p><dl><dt>Company</dt><dd>{job.company}</dd><dt>Location</dt><dd>{job.location || "Not specified"}</dd><dt>Source</dt><dd>{job.ats || "Job dataset"}</dd>{match && <><dt>Relevance · {match.method}</dt><dd>{Math.round(match.final_score * 100)}/100</dd></>}</dl>
      <button type="button" className="button primary full" disabled={busy} onClick={apply}>{busy ? "Creating…" : "Prepare application ↗"}</button><a className="button secondary full" href={safeExternalUrl(job.application_url || job.job_url)} target="_blank" rel="noopener noreferrer">Original posting ↗</a><p className="small muted" style={{ marginTop: 16 }}>Creating an application does not submit anything.</p></aside></div>
  </>}</Workspace>;
}
