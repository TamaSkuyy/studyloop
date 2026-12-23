import { Masthead } from "@/components/masthead";

/**
 * Root route-level loading state. Streams while the library (or any page
 * without its own loading file) waits on the API. Mirrors the page silhouette
 * so the first paint does not jump.
 */
export default function Loading() {
  return (
    <div className="page">
      <Masthead />
      <main id="main" aria-busy="true">
        <section className="hero hero-compact" aria-labelledby="loading-heading">
          <p className="eyebrow">Loading</p>
          <h1 id="loading-heading">
            Opening your{" "}
            <span className="hero-em">
              <em>study library.</em>
            </span>
          </h1>
        </section>
        <section className="panel loading-panel" role="status" aria-live="polite">
          <span className="loading-bar" aria-hidden="true" />
          <p className="loading-note">Gathering the latest page from the API…</p>
        </section>
      </main>
    </div>
  );
}
