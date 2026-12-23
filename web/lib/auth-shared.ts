/**
 * Pure auth constants and path sanitisation shared by the request guard
 * (`web/proxy.ts`) and the server-only auth helpers (`lib/auth.ts`).
 *
 * No `next/headers` import here: the proxy guard and client-safe code may
 * import this module without pulling in request-scope APIs.
 */

/** Cookie name fixed by the M3 auth contract (spec §3, docs/ARCHITECTURE.md). */
export const SESSION_COOKIE_NAME = "studyloop_session";

/** Sign-in route. Also rejected as a `next` target to avoid redirect loops. */
export const LOGIN_PATH = "/login";

/**
 * Reduce an untrusted `next` value to a safe internal path.
 * Rejects absolute URLs, protocol-relative URLs, backslashes, control
 * characters, and loops back to `/login`.
 */
export function safeNextPath(value: string | null | undefined): string {
  if (!value) {
    return "/";
  }
  const trimmed = value.trim();
  if (!trimmed.startsWith("/") || trimmed.startsWith("//") || trimmed.startsWith("/\\")) {
    return "/";
  }
  if (/[\u0000-\u001f\u007f]/.test(trimmed) || trimmed.includes("\\")) {
    return "/";
  }
  if (
    trimmed === LOGIN_PATH ||
    trimmed.startsWith(`${LOGIN_PATH}?`) ||
    trimmed.startsWith(`${LOGIN_PATH}/`)
  ) {
    return "/";
  }
  return trimmed;
}
