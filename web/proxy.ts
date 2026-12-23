import { NextResponse, type NextRequest } from "next/server";

import { LOGIN_PATH, SESSION_COOKIE_NAME, safeNextPath } from "@/lib/auth-shared";

/**
 * M3 request guard (Next.js 16 proxy; runs on the Node.js runtime).
 *
 * Why this exists in addition to `requireSession` in the pages:
 * a route-level `loading.tsx` makes Next.js stream the shell before the page's
 * server component resolves, so a `redirect()` thrown after the stream starts
 * becomes a 200 response with a client-side meta refresh. That is a poor
 * experience (the loading skeleton flashes) and it makes `curl`-based smoke
 * checks unable to see the redirect. This guard performs the same session
 * check before rendering and answers with a real HTTP 307:
 *
 *   - protected routes (`/`, `/notebooks/*`, `/observability`), auth enabled,
 *     signed out → 307 `/login?next=<original path + query>`
 *   - `/login` with auth disabled → 307 `/`
 *   - `/login` while already signed in → 307 safe `next` (default `/`)
 *
 * The page-level `requireSession` remains the source of truth for auth-aware
 * rendering and still redirects whenever this guard lets a request through
 * (for example if the API is briefly unreachable here, or auth changes between
 * the guard and the page). The guard fails open on any API/network error so
 * pages can show their own error panel instead of trapping the user in a
 * redirect loop. Never logs the session token or Authorization header.
 */

type SessionState = { authEnabled: boolean; authenticated: boolean };

function isProtectedPath(pathname: string): boolean {
  return (
    pathname === "/" ||
    pathname === "/observability" ||
    pathname === "/notebooks" ||
    pathname.startsWith("/notebooks/")
  );
}

async function readSession(request: NextRequest): Promise<SessionState | null> {
  const apiUrl = (process.env.API_URL ?? "http://127.0.0.1:8100").replace(/\/+$/, "");
  const token = request.cookies.get(SESSION_COOKIE_NAME)?.value;
  const forwardedFor = request.headers.get("x-forwarded-for");
  const headers: Record<string, string> = { Accept: "application/json" };
  if (token) {
    headers.Authorization = `Bearer ${token}`;
  }
  if (forwardedFor) {
    headers["X-Forwarded-For"] = forwardedFor.replace(/[\r\n]+/g, " ").trim();
  }
  try {
    const response = await fetch(`${apiUrl}/api/auth/session`, {
      method: "GET",
      headers,
      cache: "no-store",
      signal: AbortSignal.timeout(2500),
    });
    if (!response.ok) {
      return null;
    }
    const payload = (await response.json()) as {
      auth_enabled?: unknown;
      authenticated?: unknown;
    };
    return {
      authEnabled: payload.auth_enabled === true,
      authenticated: payload.authenticated === true,
    };
  } catch {
    // Fail open: the page-level guard and data fetch handle the error state.
    return null;
  }
}

export default async function proxy(request: NextRequest): Promise<NextResponse> {
  const { pathname, search } = request.nextUrl;
  const isLogin = pathname === LOGIN_PATH;
  const isProtected = isProtectedPath(pathname);
  if (!isLogin && !isProtected) {
    return NextResponse.next();
  }

  const session = await readSession(request);
  if (!session) {
    return NextResponse.next();
  }

  if (!session.authEnabled) {
    // Auth disabled on the stack: only `/login` has somewhere to go.
    if (isLogin) {
      return NextResponse.redirect(new URL("/", request.url));
    }
    return NextResponse.next();
  }

  if (isProtected && !session.authenticated) {
    const target = new URL(LOGIN_PATH, request.url);
    target.searchParams.set("next", safeNextPath(`${pathname}${search}`));
    return NextResponse.redirect(target);
  }

  if (isLogin && session.authenticated) {
    const next = safeNextPath(request.nextUrl.searchParams.get("next"));
    return NextResponse.redirect(new URL(next, request.url));
  }

  return NextResponse.next();
}

export const config = {
  matcher: ["/", "/login", "/observability", "/notebooks/:path*"],
};
