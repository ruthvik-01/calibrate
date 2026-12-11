import Link from "next/link";

export default function NotFound() {
  return (
    <main className="container workspace">
      <section className="empty panel">
        <span className="empty-mark" aria-hidden>↗</span>
        <h2>Page not found</h2>
        <p>That page does not exist. It may have been moved or the link may be out of date.</p>
        <Link className="button secondary" href="/home">Back to your workspace</Link>
      </section>
    </main>
  );
}
