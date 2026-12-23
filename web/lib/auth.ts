/**
 * Server-only M3 auth helpers for the web tier.
 *
 * The API is bearer-only: this module turns the HttpOnly `studyloop_session`
 * cookie into an `Authorization: Bearer` header (via `lib/api.ts`), checks the
 * public `/api/auth/session` endpoint for auth-aware rendering, and redirects
 * protected pages to `/login?next=` when authentication is enabled and the
 * visitor is not signed in.
 *
 * Never import this module from a "use client" module. The access code and the
 * session token are never logged, rendered, or returned to browser code; the
 * login/logout server actions live in `app/auth-actions.ts` (a "use server"
 * module) because Next.js requires server actions to be declared there.
 */

import { cookies } from "next/headers";
import { redirect } from "next/navigation";

import { ApiError, asRecord, request } from "@/lib/api";
import { LOGIN_PATH, SESSION_COOKIE_NAME, safeNextPath } from "@/lib/auth-shared";
import { getSessionToken } from "@/lib/session-cookie";
import type { AuthState } from "@/lib/types";

export { getSessionToken, safeNextPath };

/** True only when the operator opted into Secure cookies (HTTPS deployments). */
export function isCookieSecure(): boolean {
  return process.env.COOKIE_SECURE === "true";
}

function cookieSecureFlag(): boolean {
  return isCookieSecure();
}

/**
 * Ask the API who we are. `/api/auth/session` is public; the request carries
 * the bearer token when a cookie exists. Any failure is treated as anonymous
 * so an unreachable API does not trap the user in a redirect loop — the page's
 * own data fetch will show the API error panel instead.
 */
export async function getAuthState(): Promise<AuthState> {
  try {
    const payload = asRecord(await request<unknown>("/api/auth/session"), "session");
    return {
      authEnabled: payload.auth_enabled === true,
      authenticated: payload.authenticated === true,
      subject: typeof payload.subject === "string" ? payload.subject : null,
    };
  } catch {
    // Do not log tokens or headers. If the API is down, the page that called
    // this helper will surface its own error panel with the real failure.
    return { authEnabled: false, authenticated: false, subject: null };
  }
}

/**
 * Guard a protected page. Returns the resolved auth state for the masthead;
 * redirects to `/login?next=<path>` only when auth is enabled on the API and
 * the visitor is not authenticated. When auth is disabled, nothing changes.
 */
export async function requireSession(nextPath: string): Promise<AuthState> {
  const state = await getAuthState();
  if (state.authEnabled && !state.authenticated) {
    redirect(`${LOGIN_PATH}?next=${encodeURIComponent(safeNextPath(nextPath))}`);
  }
  return state;
}

type LoginResponse = {
  token: string;
  subject: string;
  expiresAt: string | null;
  ttlSeconds: number;
};

/**
 * Exchange an access code for a session token. The code and the returned token
 * are never logged. Explicitly disables the bearer header so a stale cookie
 * cannot affect the login call.
 */
export async function loginWithAccessCode(accessCode: string): Promise<LoginResponse> {
  const payload = asRecord(
    await request<unknown>("/api/auth/login", {
      method: "POST",
      body: { access_code: accessCode },
      auth: false,
    }),
    "login",
  );
  const token = payload.token;
  const ttlSeconds = payload.ttl_seconds;
  if (typeof token !== "string" || token.length === 0) {
    throw new ApiError("The API returned an unexpected login response.", 502);
  }
  if (typeof ttlSeconds !== "number" || !Number.isFinite(ttlSeconds) || ttlSeconds <= 0) {
    throw new ApiError("The API returned an unexpected login response.", 502);
  }
  return {
    token,
    subject: typeof payload.subject === "string" ? payload.subject : "demo",
    expiresAt: typeof payload.expires_at === "string" ? payload.expires_at : null,
    ttlSeconds: Math.floor(ttlSeconds),
  };
}

/**
 * Persist the session token in the HttpOnly cookie fixed by the M3 contract:
 * SameSite=Lax, Path=/, Max-Age=TTL, Secure only when `COOKIE_SECURE=true`.
 */
export async function setSessionCookie(token: string, ttlSeconds: number): Promise<void> {
  const store = await cookies();
  store.set(SESSION_COOKIE_NAME, token, {
    httpOnly: true,
    sameSite: "lax",
    secure: cookieSecureFlag(),
    path: "/",
    maxAge: Math.max(1, Math.floor(ttlSeconds)),
  });
}

/** Expire the session cookie in this browser. */
export async function clearSessionCookie(): Promise<void> {
  const store = await cookies();
  store.set(SESSION_COOKIE_NAME, "", {
    httpOnly: true,
    sameSite: "lax",
    secure: cookieSecureFlag(),
    path: "/",
    maxAge: 0,
  });
}

/**
 * Best-effort logout call: the API token is stateless and expires by TTL, so a
 * failed logout call must not prevent clearing the browser cookie. Never logs
 * the token.
 */
export async function notifyLogout(): Promise<void> {
  try {
    await request<unknown>("/api/auth/logout", { method: "POST" });
  } catch {
    // Stateless token: clearing the cookie is the effective logout.
  }
}
