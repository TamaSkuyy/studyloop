import Link from "next/link";

import { ArrowLeftIcon } from "@/components/icons";
import { Masthead } from "@/components/masthead";
import { NotFoundPanel } from "@/components/not-found-panel";
import { SiteFooter } from "@/components/site-footer";
import { getAuthState } from "@/lib/auth";

/** Friendly 404 for `/notebooks/<id>` when the notebook does not exist. */
export default async function NotebookNotFound() {
  const authState = await getAuthState();
  return (
    <div className="page">
      <Masthead auth={authState} current="library" />
      <main id="main">
        <header className="workspace-head">
          <Link className="back-link" href="/">
            <ArrowLeftIcon />
            Back to library
          </Link>
          <h1 className="workspace-title">Notebook not found</h1>
        </header>
        <NotFoundPanel
          title="This notebook does not exist"
          message="The notebook may have been deleted, or the link is wrong. Your other notebooks are still in the library."
        />
      </main>
      <SiteFooter />
    </div>
  );
}
