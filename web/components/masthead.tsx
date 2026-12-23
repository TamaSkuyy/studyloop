import Link from "next/link";

import { logoutAction } from "@/app/auth-actions";
import type { AuthState } from "@/lib/types";

export type MastheadSection = "library" | "observability" | "login";

/**
 * Brand masthead: carmine seal, serif wordmark, milestone stamp, and the M3
 * primary nav (Library, Observability). The wordmark links home so every page
 * has one obvious way back to the library.
 *
 * `auth` is resolved on the server (`requireSession` / `getAuthState`):
 * - auth enabled + signed in → shows a "Signed in · demo" note and Sign out.
 * - auth disabled → no sign-out control; pages require no login.
 * `logoutAction` is a server action, so this component stays renderable from
 * client error boundaries (which pass no auth state).
 */
export function Masthead({
  milestone = "M3 · Trust & Observability",
  auth,
  current,
}: {
  milestone?: string;
  auth?: AuthState;
  current?: MastheadSection;
}) {
  const signedIn = auth?.authEnabled === true && auth.authenticated;

  return (
    <header className="topbar">
      <Link className="brand" href="/" aria-label="StudyLoop home">
        <span className="brand-mark" aria-hidden="true">
          <svg viewBox="0 0 32 32" width="28" height="28">
            <rect className="brand-seal" width="32" height="32" rx="5" />
            <text className="brand-serif" x="16" y="22.5" textAnchor="middle">
              S
            </text>
          </svg>
        </span>
        <span className="brand-name">StudyLoop</span>
      </Link>

      <div className="topbar-right">
        {current !== "login" ? (
          <nav className="topnav" aria-label="Primary">
            <Link
              className="topnav-link"
              href="/"
              aria-current={current === "library" ? "page" : undefined}
            >
              Library
            </Link>
            <Link
              className="topnav-link"
              href="/observability"
              aria-current={current === "observability" ? "page" : undefined}
            >
              Observability
            </Link>
          </nav>
        ) : null}

        {signedIn ? (
          <div className="session-controls">
            <span className="session-note">
              Signed in{auth?.subject ? ` · ${auth.subject}` : ""}
            </span>
            <form action={logoutAction} className="logout-form">
              <button className="button button-quiet button-small" type="submit">
                Sign out
              </button>
            </form>
          </div>
        ) : null}

        <span className="milestone">{milestone}</span>
      </div>
    </header>
  );
}
