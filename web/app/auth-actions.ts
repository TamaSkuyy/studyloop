"use server";

/**
 * M3 auth server actions. Next.js requires server actions to live in a
 * "use server" module, so these thin wrappers call the helpers in
 * `lib/auth.ts` (`loginWithAccessCode`, `setSessionCookie`, `notifyLogout`,
 * `clearSessionCookie`). Keep this module free of secrets: the access code and
 * the session token are never logged or returned in action state.
 */

import { redirect } from "next/navigation";

import { ApiError } from "@/lib/api";
import {
  clearSessionCookie,
  loginWithAccessCode,
  notifyLogout,
  safeNextPath,
  setSessionCookie,
} from "@/lib/auth";
import type { LoginState } from "@/lib/types";

function readField(formData: FormData, name: string): string {
  const value = formData.get(name);
  return typeof value === "string" ? value : "";
}

/** Exchange the access code for a session cookie, then continue to `next`. */
export async function loginAction(
  _prevState: LoginState,
  formData: FormData,
): Promise<LoginState> {
  const accessCode = readField(formData, "access_code").trim();
  const next = safeNextPath(readField(formData, "next"));

  if (!accessCode) {
    return { error: "Enter the access code to continue." };
  }

  let token: string;
  let ttlSeconds: number;
  try {
    const session = await loginWithAccessCode(accessCode);
    token = session.token;
    ttlSeconds = session.ttlSeconds;
  } catch (error) {
    if (error instanceof ApiError) {
      if (error.status === 401) {
        return {
          error:
            "That access code was not accepted. Check the code set by the operator, then try again.",
        };
      }
      if (error.status === 429) {
        const wait = error.retryAfterSeconds;
        return {
          error:
            wait !== null && wait > 0
              ? `Too many sign-in attempts. Try again in ${wait} seconds.`
              : "Too many sign-in attempts. Wait a moment and try again.",
        };
      }
      if (error.status === 400) {
        return {
          error:
            "Authentication is turned off on this stack. Open the library to continue.",
        };
      }
      return { error: error.message };
    }
    // Log only the message: never the access code or request body.
    console.error(
      "loginAction failed unexpectedly:",
      error instanceof Error ? error.message : "unknown error",
    );
    return { error: "Could not sign in right now. Try again in a moment." };
  }

  await setSessionCookie(token, ttlSeconds);
  // redirect() throws a control-flow signal: keep it outside the try/catch.
  redirect(next);
}

/** Clear the local session cookie and return to the sign-in page. */
export async function logoutAction(): Promise<void> {
  await notifyLogout();
  await clearSessionCookie();
  redirect("/login");
}
