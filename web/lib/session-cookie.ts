/**
 * Session-cookie primitives shared by the auth helpers and the API client.
 *
 * Server-only: reads Next.js request cookies. Kept in its own module so
 * `lib/api.ts` can attach the bearer token without importing `lib/auth.ts`
 * (which imports `lib/api.ts`). Browser code never sees the token: the cookie
 * is HttpOnly and is only read on the server.
 */

import { cookies } from "next/headers";

import { SESSION_COOKIE_NAME } from "@/lib/auth-shared";

export { SESSION_COOKIE_NAME };

/**
 * Read the session token from the incoming request cookie, or null when the
 * request has no session cookie. Never logs or returns the cookie elsewhere.
 */
export async function getSessionToken(): Promise<string | null> {
  try {
    const store = await cookies();
    const value = store.get(SESSION_COOKIE_NAME)?.value;
    return value && value.length > 0 ? value : null;
  } catch {
    // Called outside a request scope (for example during a prerender): treat
    // as anonymous rather than failing the page.
    return null;
  }
}
