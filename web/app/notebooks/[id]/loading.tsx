import { Masthead } from "@/components/masthead";

/**
 * Notebook route loading state. Streams while the notebook detail and its
 * selected tab data load; the silhouette matches the workspace header so the
 * tab bar does not jump when content arrives.
 */
export default function NotebookLoading() {
  return (
    <div className="page">
      <Masthead />
      <main id="main" aria-busy="true">
        <section className="workspace-head" aria-labelledby="notebook-loading-heading">
          <p className="eyebrow">Loading notebook</p>
          <div className="workspace-title-row">
            <h1 id="notebook-loading-heading">Opening your notebook…</h1>
          </div>
        </section>

        <section className="panel loading-panel" role="status" aria-live="polite">
          <span className="loading-bar" aria-hidden="true" />
          <p className="loading-note">
            Loading the notebook, its sources, and the selected study tab from the API…
          </p>
        </section>
      </main>
    </div>
  );
}
