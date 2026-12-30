"use client";
import Link from "next/link";
import { useEffect, useRef, useState, type FormEvent } from "react";
import { api } from "@/lib/api";
import type { Application, ApplicationPage, Education, Experience, Profile, Project, ResumeMeta, SavedAnswerItem } from "@/lib/types";
import { useSession } from "./session";
import { Loading, Notice, PageHeading, Workspace } from "./ui";
import { Select } from "./select";
import { TagInput } from "./ui/tag-input";
import { WorkflowStepper } from "./workflow-guide";

const blankExperience: Experience = { company: "", title: "", start_date: null, end_date: null, description: "" };
const blankEducation: Education = { institution: "", degree: "", field: "", start_date: null, end_date: null };
const blankProject: Project = { name: "", description: "", technologies: [] };
const cleanList = (items: string[]) => [...new Set(items.map(s => s.trim()).filter(Boolean))];

export function ProfileEditor({ onboarding = false }: { onboarding?: boolean }) {
  const { user } = useSession();
  const [profile, setProfile] = useState<Profile | null>(null);
  const [skills, setSkills] = useState<string[]>([]); const [roles, setRoles] = useState<string[]>([]);
  const [busy, setBusy] = useState(false); const [error, setError] = useState(""); const [notice, setNotice] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const [dragging, setDragging] = useState(false);
  const fileInput = useRef<HTMLInputElement>(null);
  const [resume, setResume] = useState<ResumeMeta | null>(null);
  const [dirty, setDirty] = useState(false);
  const [snapshots, setSnapshots] = useState<Application[]>([]);
  const [savedAnswers, setSavedAnswers] = useState<SavedAnswerItem[]>([]);
  const [answerFilter, setAnswerFilter] = useState("");
  const [showAllAnswers, setShowAllAnswers] = useState(false);
  function selectResume(value: ResumeMeta | null) { setResume(value); }
  function markDirty() { setDirty(true); }
  function populate(p: Profile) {
    const parts = (p.full_name || "").trim().split(/\s+/).filter(Boolean);
    const first = p.first_name ?? (parts.length ? parts[0] : null);
    const last = p.last_name ?? (parts.length > 1 ? parts.slice(1).join(" ") : null);
    setProfile({ ...p, first_name: first, last_name: last });
    setSkills(cleanList(p.skills.map(s => s.name)));
    setRoles(cleanList(p.preferred_roles || []));
    setDirty(false);
  }
  useEffect(() => {
    if (!user) return;
    Promise.all([
      api<Profile>("/profiles/me"),
      api<ResumeMeta | null>("/resumes/latest"),
      api<ApplicationPage>("/applications?limit=12&offset=0&status=submitted").catch(() => ({ applications: [], total: 0 })),
      api<{ answers: SavedAnswerItem[] }>("/profiles/me/saved-answers").catch(() => ({ answers: [] })),
    ]).then(([p, r, subs, extra]) => {
      populate(p);
      selectResume(r);
      setSnapshots(subs.applications.filter(a => a.has_filled_screenshot));
      setSavedAnswers(extra.answers || []);
    }).catch(error => setError(error.message));
  }, [user]);
  async function removeSavedAnswer(questionKey: string) {
    try {
      await api(`/profiles/me/saved-answers/${encodeURIComponent(questionKey)}`, { method: "DELETE" });
      setSavedAnswers(items => items.filter(item => item.question_key !== questionKey));
    } catch (caught) {
      setError((caught as Error).message);
    }
  }
  function update(key: keyof Profile, value: unknown) {
    markDirty();
    setProfile(p => {
      if (!p) return p;
      const next: Profile = { ...p, [key]: value };
      if (key === "first_name" || key === "last_name") {
        const joined = [next.first_name, next.last_name].map(s => (s || "").trim()).filter(Boolean).join(" ");
        next.full_name = joined || null;
      } else if (key === "full_name") {
        const parts = String(value || "").trim().split(/\s+/).filter(Boolean);
        next.first_name = parts.length ? parts[0] : null;
        next.last_name = parts.length > 1 ? parts.slice(1).join(" ") : null;
      }
      return next;
    });
    setNotice("");
  }
  function choose(selected?: File) {
    if (!selected) { setFile(null); return; }
    if (!(selected.type === "application/pdf" || ((!selected.type || selected.type === "application/octet-stream") && /\.pdf$/i.test(selected.name))) || selected.size > 5 * 1024 * 1024) { setFile(null); setError("Choose a PDF of 5 MB or less."); return; }
    setFile(selected); setError("");
  }
  async function upload() {
    if (!file) return;
    if (profile && (dirty || profile.version > 1) && !window.confirm("Uploading a new resume will replace your current profile details and manual edits. Continue?")) return;
    setBusy(true); setError(""); setNotice("Extracting your resume. Review the results before continuing.");
    try {
      const data = new FormData(); data.append("file", file);
      const result = await api<{ profile: Profile; resume: ResumeMeta; reprocessed: boolean }>("/resumes", { method: "POST", body: data });
      populate(result.profile); selectResume(result.resume); setFile(null); if (fileInput.current) fileInput.current.value = ""; setNotice(result.reprocessed ? "Resume extracted. Check and correct the details below." : "This resume was already processed. Your stored profile has been loaded.");
    } catch (error) { setError((error as Error).message); setNotice(""); } finally { setBusy(false); }
  }
  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); if (!profile) return; setBusy(true); setError(""); setNotice("");
    const { id, version, skills: _, ...values } = profile;
    const first_name = values.first_name?.trim() || null;
    const last_name = values.last_name?.trim() || null;
    const full_name = values.full_name?.trim() || [first_name, last_name].filter(Boolean).join(" ") || null;
    try {
      populate(await api<Profile>("/profiles/me", { method: "PATCH", body: JSON.stringify({ ...values, first_name, last_name, full_name, expected_profile_version: version, projects: values.projects.map(project => ({ ...project, technologies: cleanList(project.technologies) })), skills: cleanList(skills), preferred_roles: cleanList(roles) }) }));
      setNotice("Profile saved. Recommendations and application reviews will use this updated version.");
    } catch (error) { setError((error as Error).message); } finally { setBusy(false); }
  }
  const hasResume = !!resume;
  const hasSavedDetails = !!(profile?.full_name && profile.skills.length > 0 && !dirty);
  return <Workspace><PageHeading eyebrow="" title={onboarding ? "Set up your profile" : "Profile"} action={<Link className="button secondary small" href="/home">Back to home</Link>}>Check the information you want to reuse in applications.</PageHeading>
    <WorkflowStepper
      compact
      ariaLabel="Profile setup steps"
      steps={[
        { id: "upload", step: 1, title: "Upload PDF resume", detail: hasResume ? resume.original_filename : "Extract skills & history locally", status: hasResume ? "done" : "current" },
        { id: "review", step: 2, title: "Review & save details", detail: hasSavedDetails ? `${profile?.skills.length ?? 0} skills saved` : dirty ? "Unsaved edits — click Save profile" : "Check contact info & skills", status: hasSavedDetails ? "done" : hasResume ? "current" : "upcoming" },
        { id: "jobs", step: 3, title: "Find matching jobs", detail: "Score roles against your saved profile", status: hasSavedDetails ? "current" : "upcoming", href: "/jobs?tab=matches" },
      ]}
    />
    {error && <Notice kind="error">{error}</Notice>}{notice && <Notice kind={busy ? "info" : "success"}>{notice}</Notice>}
    <section className={`panel form-panel matte-surface${!hasResume ? " is-current-step" : ""}`}>
      <h2>Start with your resume</h2>
      <p className="muted">Text-based PDF up to 5 MB (30 pages). Saved once and reused across applications.</p>
      <div
        role="button"
        tabIndex={busy ? -1 : 0}
        aria-label="Choose or drop PDF resume"
        className={`resume-dropzone${dragging ? " is-dragging" : ""}${file ? " has-file" : ""}`}
        onClick={() => { if (!busy) fileInput.current?.click(); }}
        onKeyDown={e => { if (!busy && (e.key === "Enter" || e.key === " ")) { e.preventDefault(); fileInput.current?.click(); } }}
        onDragEnter={e => { e.preventDefault(); if (!busy) setDragging(true); }}
        onDragOver={e => { e.preventDefault(); if (!busy) setDragging(true); }}
        onDragLeave={e => { if (e.currentTarget.contains(e.relatedTarget as Node | null)) return; setDragging(false); }}
        onDrop={e => { e.preventDefault(); setDragging(false); if (!busy) choose(e.dataTransfer.files?.[0]); }}
      >
        <input
          ref={fileInput}
          name="resume_file"
          type="file"
          accept="application/pdf,.pdf"
          disabled={busy}
          style={{ display: "none" }}
          onChange={e => choose(e.target.files?.[0])}
        />
        <span className="resume-dropzone-icon" aria-hidden="true">
          <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.75" strokeLinecap="round" strokeLinejoin="round">
            <path d="M12 16V4" />
            <path d="m7 9 5-5 5 5" />
            <path d="M20 16.5v2a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2v-2" />
          </svg>
        </span>
        {file ? (
          <div className="resume-dropzone-file">
            <strong>{file.name}</strong>
            <span className="small muted">{file.size >= 1024 * 1024 ? `${(file.size / (1024 * 1024)).toFixed(2)} MB` : `${Math.max(1, Math.round(file.size / 1024))} KB`} · PDF ready</span>
          </div>
        ) : (
          <div className="resume-dropzone-copy">
            <strong>{dragging ? "Drop your PDF here" : "Drop your PDF resume here, or click to browse"}</strong>
            <span className="small muted">{resume ? `Current: ${resume.original_filename}` : "PDF only · Max 5 MB"}</span>
          </div>
        )}
      </div>
      {file && (
        <div className="actions" style={{ marginTop: 14 }}>
          <button type="button" className="button primary" disabled={busy} onClick={upload}>{busy ? "Extracting…" : "Upload resume"}</button>
          <button type="button" className="button secondary small" disabled={busy} onClick={() => { setFile(null); if (fileInput.current) fileInput.current.value = ""; }}>Remove</button>
        </div>
      )}
    </section>
    {!profile ? !error && <Loading /> : <form onSubmit={save}>
      <section className={`panel form-panel matte-surface${hasResume && !hasSavedDetails ? " is-current-step" : ""}`}><h2>The essentials</h2><p className="muted">Only include information you want to reuse in applications. Your account email is {user?.email}.</p><div className="form-grid">
        {([["first_name", "First name", "text"], ["last_name", "Last name", "text"], ["full_name", "Full name", "text"], ["contact_email", "Application email (does not change login)", "email"], ["phone", "Phone number", "tel"], ["location", "Current location", "text"], ["linkedin_url", "LinkedIn URL", "url"], ["github_url", "GitHub URL", "url"], ["portfolio_url", "Portfolio URL", "url"]] as const).map(([key, label, type]) => <label key={key}>{label}<input name={key} type={type} value={profile[key] || ""} onChange={e => update(key, e.target.value || null)} /></label>)}
        <div className="field-group span-two">
          <label htmlFor="profile-preferred-roles">Preferred roles</label>
          <TagInput
            id="profile-preferred-roles"
            values={roles}
            onChange={next => { markDirty(); setRoles(next); }}
            placeholder="Backend engineer, Software developer"
            ariaLabel="Preferred roles"
          />
          <span className="small muted">Press Enter or comma to add roles.</span>
        </div>
        <div className="field-group span-two">
          <label htmlFor="profile-skills">Skills</label>
          <TagInput
            id="profile-skills"
            values={skills}
            onChange={next => { markDirty(); setSkills(next); }}
            placeholder="Python, FastAPI, PostgreSQL"
            ariaLabel="Skills"
          />
          <span className="small muted">Press Enter or comma to add skills. These become matching evidence.</span>
        </div>
      </div></section>
      <section className="panel form-panel matte-surface"><h2>Experience</h2><p className="muted">Keep titles, dates, and descriptions accurate. Leave the end date blank for a current role.</p>
        {profile.experiences.map((item, i) => <div className="entity" key={i}><div className="form-grid">{([["company", "Company"], ["title", "Title"], ["start_date", "Start date"], ["end_date", "End date"], ["description", "Description"]] as const).map(([key, label]) => <label className={key === "description" ? "span-two" : ""} key={key}>{label}{key === "description" ? <textarea name={`exp-${i}-${key}`} value={item[key] || ""} onChange={e => update("experiences", profile.experiences.map((x, j) => j === i ? { ...x, [key]: e.target.value || null } : x))} /> :
          <input name={`exp-${i}-${key}`} type={key.includes("date") ? "date" : "text"} value={item[key] || ""} onChange={e => update("experiences", profile.experiences.map((x, j) => j === i ? { ...x, [key]: e.target.value || null } : x))} />}</label>)}</div><button className="text-button" type="button" onClick={() => update("experiences", profile.experiences.filter((_, j) => i !== j))}>Remove experience</button></div>)}
        <button className="button secondary small" type="button" onClick={() => update("experiences", [...profile.experiences, { ...blankExperience }])}>+ Add experience</button></section>
      <section className="panel form-panel matte-surface"><h2>Education</h2>{profile.educations.map((item, i) => <div className="entity" key={i}><div className="form-grid">{([["institution", "Institution"], ["degree", "Degree"], ["field", "Field"], ["start_date", "Start date"], ["end_date", "End date"]] as const).map(([key, label]) => <label key={key}>{label}<input name={`edu-${i}-${key}`} type={key.includes("date") ? "date" : "text"} value={item[key] || ""} onChange={e => update("educations", profile.educations.map((x, j) => j === i ? { ...x, [key]: e.target.value || null } : x))} /></label>)}</div><button className="text-button" type="button" onClick={() => update("educations", profile.educations.filter((_, j) => i !== j))}>Remove education</button></div>)}
        <button className="button secondary small" type="button" onClick={() => update("educations", [...profile.educations, { ...blankEducation }])}>+ Add education</button></section>
      <section className="panel form-panel matte-surface"><h2>Projects</h2>{profile.projects.map((item, i) => <div className="entity" key={i}><div className="form-grid"><label>Project name<input name={`proj-${i}-name`} value={item.name || ""} onChange={e => update("projects", profile.projects.map((x, j) => j === i ? { ...x, name: e.target.value || null } : x))} /></label><div className="field-group"><label htmlFor={`proj-${i}-tech`}>Technologies</label><TagInput id={`proj-${i}-tech`} values={item.technologies} onChange={next => update("projects", profile.projects.map((x, j) => j === i ? { ...x, technologies: next } : x))} placeholder="Python, React, PostgreSQL" ariaLabel={`Technologies for project ${i + 1}`} /></div><label className="span-two">Description<textarea name={`proj-${i}-desc`} value={item.description || ""} onChange={e => update("projects", profile.projects.map((x, j) => j === i ? { ...x, description: e.target.value || null } : x))} /></label></div><button className="text-button" type="button" onClick={() => update("projects", profile.projects.filter((_, j) => i !== j))}>Remove project</button></div>)}
        <button className="button secondary small" type="button" onClick={() => update("projects", [...profile.projects, { ...blankProject }])}>+ Add project</button></section>
      <section className="panel form-panel matte-surface"><h2>Summary and credentials</h2><div className="form-grid">
        <label className="span-two">Professional summary<textarea name="summary" maxLength={10000} value={profile.summary || ""} onChange={e => update("summary", e.target.value || null)} /></label>
        {(["certifications", "achievements"] as const).map(key => <label className="span-two" key={key}>{key === "certifications" ? "Certifications" : "Achievements"}<textarea name={key} value={(profile[key] || []).join("\n")} onChange={e => update(key, e.target.value.split("\n"))} onBlur={() => update(key, (profile[key] || []).map(value => value.trim()).filter(Boolean))} /><span className="small muted">One source-backed fact per line. Review before saving.</span></label>)}
      </div></section>
      <section className="panel form-panel matte-surface"><h2>Application preferences</h2><p className="muted">You provide these answers. They are not inferred from your resume. Leave them blank if the answer depends on the country or role.</p><div className="form-grid"><label>Work authorization status<input name="work_authorization_status" value={profile.work_authorization_status || ""} onChange={e => update("work_authorization_status", e.target.value || null)} placeholder="Optional; include the relevant country" /></label><label>Do you require sponsorship?<Select label="Do you require sponsorship?" value={profile.sponsorship_required === null ? "" : String(profile.sponsorship_required)} onChange={value => update("sponsorship_required", value === "" ? null : value === "true")} placeholder="Not specified / depends on role" options={[{ value: "", label: "Not specified / depends on role" }, { value: "true", label: "Yes" }, { value: "false", label: "No" }]} /></label></div></section>
      {error && <Notice kind="error">{error}</Notice>}
      <div className="actions"><button type="submit" className="button primary" disabled={busy}>{busy ? "Saving…" : "Save profile"}</button><Link className="button secondary" href="/jobs">Explore opportunities ↗</Link><span className="small muted">Profile version {profile.version}</span></div>
    </form>}
    {savedAnswers.length > 0 && (() => {
      const q = answerFilter.trim().toLowerCase();
      const filteredAnswers = savedAnswers.filter(item =>
        !q || item.label.toLowerCase().includes(q) || item.display_value.toLowerCase().includes(q),
      );
      const visibleAnswers = q || showAllAnswers ? filteredAnswers : filteredAnswers.slice(0, 6);
      return (
        <section className="panel form-panel matte-surface" style={{ marginTop: 24 }}>
          <div className="bulk-section-head" style={{ marginBottom: 12 }}>
            <div>
              <h2 style={{ margin: 0 }}>Saved application answers</h2>
              <p className="small muted" style={{ margin: "4px 0 0" }}>
                Reused automatically on matching questions.
              </p>
            </div>
            <span className="bulk-field-count">{savedAnswers.length} saved</span>
          </div>
          {savedAnswers.length > 6 && (
            <div style={{ marginBottom: 8 }}>
              <input
                type="search"
                placeholder="Filter saved questions or answers…"
                value={answerFilter}
                onChange={e => setAnswerFilter(e.target.value)}
              />
            </div>
          )}
          <dl className="saved-answer-list">
            {visibleAnswers.map(item => (
              <div key={item.question_key} className="saved-answer-row">
                <div className="saved-answer-copy">
                  <dt>{item.label}</dt>
                  <dd style={{ whiteSpace: "pre-wrap" }}>{item.display_value}</dd>
                </div>
                {item.saved_for_reuse && (
                  <button
                    type="button"
                    className="text-button small"
                    style={{ flexShrink: 0 }}
                    onClick={() => void removeSavedAnswer(item.question_key)}
                  >
                    Remove
                  </button>
                )}
              </div>
            ))}
          </dl>
          {!q && filteredAnswers.length > 6 && (
            <button
              type="button"
              className="text-button small"
              style={{ marginTop: 10 }}
              onClick={() => setShowAllAnswers(v => !v)}
            >
              {showAllAnswers ? "Show fewer" : `Show all (${filteredAnswers.length})`}
            </button>
          )}
        </section>
      );
    })()}
    {snapshots.length > 0 && (
      <section className="panel form-panel matte-surface" style={{ marginTop: 24 }}>
        <div className="bulk-section-head" style={{ marginBottom: 14 }}>
          <div>
            <h2 style={{ margin: 0 }}>Applied form snapshots</h2>
            <p className="muted" style={{ margin: "4px 0 0" }}>Full-page captures of the fields the agent filled for your submitted applications.</p>
          </div>
          <Link className="inline-link" href="/applications">View all applications →</Link>
        </div>
        <div className="bulk-shared-grid">
          {snapshots.map(app => (
            <Link
              key={app.id}
              href={`/applications/${app.id}#snapshot`}
              className="panel matte-surface"
              style={{ display: "block", padding: 12, textDecoration: "none", color: "inherit", borderRadius: 12 }}
            >
              <div style={{ borderRadius: 8, overflow: "hidden", border: "1px solid var(--border)", marginBottom: 10, height: 160 }}>
                <img
                  src={`/api/applications/${app.id}/screenshot`}
                  alt={`Filled form for ${app.job.title} at ${app.job.company}`}
                  style={{ width: "100%", height: "100%", objectFit: "cover", objectPosition: "top", display: "block" }}
                />
              </div>
              <strong style={{ display: "block", fontSize: 14 }}>{app.job.title}</strong>
              <span className="small muted">{app.job.company}{app.submitted_at ? ` · ${new Date(app.submitted_at).toLocaleDateString()}` : ""}</span>
            </Link>
          ))}
        </div>
      </section>
    )}
  </Workspace>;
}
