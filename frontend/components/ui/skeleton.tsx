"use client";

export function SkeletonBlock({
  width,
  height,
  radius,
  className,
}: {
  width?: string | number;
  height?: string | number;
  radius?: string | number;
  className?: string;
}) {
  return (
    <span
      className={`skeleton-shimmer${className ? ` ${className}` : ""}`}
      style={{ width, height, borderRadius: radius }}
      aria-hidden="true"
    />
  );
}

export function JobGridSkeleton({ count = 6 }: { count?: number }) {
  return (
    <div
      className="job-grid"
      role="status"
      aria-busy="true"
      aria-label="Loading opportunities"
    >
      {Array.from({ length: count }).map((_, index) => (
        <article
          key={index}
          className="job-card panel matte-surface skeleton-card"
          aria-hidden="true"
        >
          <div className="job-card-top">
            <SkeletonBlock width={40} height={40} radius={10} />
            <div className="job-card-company skeleton-stack">
              <SkeletonBlock width="62%" height={14} />
              <SkeletonBlock width="44%" height={12} />
            </div>
          </div>
          <SkeletonBlock width="84%" height={20} className="skeleton-title" />
          <div className="chips">
            <SkeletonBlock width={68} height={24} radius={999} />
            <SkeletonBlock width={82} height={24} radius={999} />
            <SkeletonBlock width={56} height={24} radius={999} />
          </div>
          <div className="job-card-footer">
            <SkeletonBlock width={76} height={14} />
            <SkeletonBlock width={64} height={14} />
          </div>
        </article>
      ))}
    </div>
  );
}

export function DashboardSkeleton() {
  return (
    <div
      className="dashboard-skeleton"
      role="status"
      aria-busy="true"
      aria-label="Loading dashboard"
    >
      <section className="dashboard-hero minimal-hero" aria-hidden="true">
        <div className="skeleton-stack" style={{ width: "100%" }}>
          <SkeletonBlock width="58%" height={34} />
          <SkeletonBlock width="38%" height={18} />
        </div>
      </section>

      <section className="panel matte-surface workspace-checklist" aria-hidden="true">
        <div className="workspace-checklist-head">
          <SkeletonBlock width={110} height={18} />
          <SkeletonBlock width={96} height={14} />
        </div>
        <div className="checklist-progress-bar">
          <div className="checklist-progress-fill" style={{ width: "33%" }} />
        </div>
        <ol className="checklist-rows">
          {Array.from({ length: 3 }).map((_, index) => (
            <li key={index} className="checklist-row">
              <SkeletonBlock width={22} height={22} radius={999} />
              <div className="checklist-body skeleton-stack">
                <SkeletonBlock width="34%" height={15} />
                <SkeletonBlock width="54%" height={13} />
              </div>
              <SkeletonBlock width={78} height={28} radius={999} />
            </li>
          ))}
        </ol>
      </section>

      <div className="more-panel panel matte-surface skeleton-summary-bar" aria-hidden="true">
        <SkeletonBlock width={210} height={16} />
        <SkeletonBlock width={74} height={14} />
      </div>

      <div className="section-title" aria-hidden="true">
        <SkeletonBlock width={190} height={22} />
        <SkeletonBlock width={130} height={16} />
      </div>

      <JobGridSkeleton count={3} />
    </div>
  );
}

export function ApplicationListSkeleton({ count = 5 }: { count?: number }) {
  return (
    <section
      className="panel matte-surface app-list"
      role="status"
      aria-busy="true"
      aria-label="Loading applications"
    >
      <ol className="app-list-rows">
        {Array.from({ length: count }).map((_, index) => (
          <li key={index} className="app-row" aria-hidden="true">
            <div className="app-row-main">
              <SkeletonBlock width={40} height={40} radius={10} />
              <div className="app-row-info skeleton-stack">
                <SkeletonBlock width="48%" height={15} />
                <SkeletonBlock width="66%" height={13} />
              </div>
            </div>
            <div className="app-row-meta">
              <SkeletonBlock width={92} height={24} radius={999} />
              <SkeletonBlock width={52} height={14} />
              <SkeletonBlock width={16} height={14} />
            </div>
          </li>
        ))}
      </ol>
    </section>
  );
}
