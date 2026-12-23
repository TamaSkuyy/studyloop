import { Masthead } from "@/components/masthead";
import { NotFoundPanel } from "@/components/not-found-panel";
import { SiteFooter } from "@/components/site-footer";
import { getAuthState } from "@/lib/auth";

/** Fallback 404 for any unknown route. */
export default async function RootNotFound() {
  // Auth-aware masthead only; a missing route never reveals or changes data.
  const authState = await getAuthState();
  return (
    <div className="page">
      <Masthead auth={authState} current="library" />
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
