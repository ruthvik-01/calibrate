"use client";

import { useEffect } from "react";

export default function ErrorPage({
  error,
  reset,
}: {
  error: Error & { digest?: string };
  reset: () => void;
}) {
  useEffect(() => { console.error(error); }, [error]);
  return (
    <main className="container workspace">
      <section className="empty panel">
        <span className="empty-mark" aria-hidden>↗</span>
        <h2>Something went wrong</h2>
        <p>This page could not be shown. Your saved data is unaffected.</p>
        <button type="button" className="button primary" onClick={reset}>Try again</button>
      </section>
    </main>
  );
}
