"use client";

import { useActionState, useState } from "react";

import { loginAction } from "@/app/auth-actions";
import { FormError } from "@/components/form-message";
import type { LoginState } from "@/lib/types";

const INITIAL_STATE: LoginState = { error: null };

/**
 * Access-code form. The code is typed into a password field, submitted to a
 * server action, and never pre-filled, echoed in the page, or logged. The
 * server action sets the HttpOnly session cookie and redirects to `next`.
 */
export function LoginForm({ next }: { next: string }) {
  const [state, formAction, pending] = useActionState(loginAction, INITIAL_STATE);
  const [code, setCode] = useState("");
  const errorId = "login-error";

  return (
    <form
      action={formAction}
      className="stack-form login-form"
      aria-label="Sign in with access code"
      aria-describedby={state.error ? errorId : undefined}
    >
      <input type="hidden" name="next" value={next} />

      <div className="field">
        <label htmlFor="access-code">Access code</label>
        <input
          id="access-code"
          name="access_code"
          type="password"
          value={code}
          onChange={(event) => setCode(event.target.value)}
          required
          maxLength={256}
          autoComplete="current-password"
          autoCapitalize="none"
          autoCorrect="off"
          spellCheck={false}
          autoFocus
          placeholder="Enter the access code"
          disabled={pending}
          aria-describedby="access-code-hint"
        />
        <p className="field-hint" id="access-code-hint">
          The access code is set by the operator; ask them for it.
        </p>
      </div>

      {state.error ? (
        <div id={errorId}>
          <FormError message={state.error} />
        </div>
      ) : null}

      <div className="form-actions">
        <button className="button button-primary" type="submit" disabled={pending}>
          {pending ? "Checking code…" : "Open the library"}
        </button>
      </div>
    </form>
  );
}
