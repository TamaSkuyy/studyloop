import { Masthead } from "@/components/masthead";
import { NotFoundPanel } from "@/components/not-found-panel";
import { SiteFooter } from "@/components/site-footer";

/** Fallback 404 for any unknown route. */
export default function RootNotFound() {
  return (
    <div className="page">
      <Masthead />
      <main id="main">
        <header className="workspace-head">
          <h1 className="workspace-title">Page not found</h1>
        </header>
        <NotFoundPanel
          title="This page does not exist"
          message="Check the address, or head back to the notebook library to keep studying."
        />
      </main>
      <SiteFooter />
    </div>
  );
}
