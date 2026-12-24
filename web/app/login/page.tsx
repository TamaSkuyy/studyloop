import type { Metadata } from "next";
import { redirect } from "next/navigation";

import { LoginForm } from "@/app/login/login-form";
import { Masthead } from "@/components/masthead";
import { SiteFooter } from "@/components/site-footer";
import { getAuthState, safeNextPath } from "@/lib/auth";

export const dynamic = "force-dynamic";

export const metadata: Metadata = {
  title: "Sign in — StudyLoop",
  description: "Enter the operator's access code to open your StudyLoop library.",
};

type PageProps = {
  searchParams: Promise<Record<string, string | string[] | undefined>>;
};

function firstParam(value: string | string[] | undefined): string | null {
  if (Array.isArray(value)) {
    return value[0] ?? null;
  }
  return value ?? null;
}

/**
 * M3 sign-in page. Server component + server action (`loginAction`).
 * - Auth disabled on the API → redirect home (no login requirement).
 * - Already signed in → redirect to the safe `next` path (or `/`).
 * - The default access code and the operator's env var are deliberately never
 *   printed here; the hint only tells the learner the code is set by the
 *   operator and to ask them for it (the README/demo docs carry the default).
 */
export default async function LoginPage({ searchParams }: PageProps) {
  const query = await searchParams;
  const next = safeNextPath(firstParam(query.next));
  const state = await getAuthState();

  if (!state.authEnabled) {
    redirect("/");
  }
  if (state.authenticated) {
    redirect(next);
  }

  return (
    <div className="page">
      <Masthead current="login" auth={state} />

      <main id="main">
        <div className="login-layout">
          <section className="hero hero-compact login-hero" aria-labelledby="login-heading">
            <p className="eyebrow">Access</p>
            <h1 id="login-heading">
              Sign in to your{" "}
              <span className="hero-em">
                <em>study library.</em>
              </span>
            </h1>
            <p className="lede">
              StudyLoop is a single-user, local-first workspace. Enter the access code set by the
              operator to open the library. This page never stores the code in the browser: the
              API checks it once and the browser keeps only a signed, HttpOnly session cookie.
            </p>
          </section>

          <section className="panel login-panel" aria-labelledby="login-form-heading">
            <div className="panel-head">
              <h2 id="login-form-heading">Enter access code</h2>
            </div>
            {next !== "/" ? (
              <p className="panel-note login-next-note">
                After you sign in, you will return to the page you asked for.
              </p>
            ) : null}
            <LoginForm next={next} />
            <div className="login-notes">
              <p className="panel-note">
                Repeated wrong codes and sign-in attempts are rate-limited for a short time. The
                code is never shown, echoed, or written to logs by this page.
              </p>
              <p className="panel-note">
                Sessions expire automatically. Use <strong>Sign out</strong> in the masthead to
                clear this browser&apos;s cookie immediately.
              </p>
            </div>
          </section>
        </div>
      </main>

      <SiteFooter />
    </div>
  );
}
