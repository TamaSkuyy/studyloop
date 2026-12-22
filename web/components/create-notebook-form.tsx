"use client";

import { useActionState, useState } from "react";

import { createNotebookAction } from "@/app/actions";
import { FormError } from "@/components/form-message";
import type { CreateNotebookState } from "@/lib/types";

const INITIAL_STATE: CreateNotebookState = { error: null };

/**
 * Create-notebook form. The server action redirects to the new workspace on
 * success; on failure the inline alert appears and the typed title survives.
 */
export function CreateNotebookForm() {
  const [state, formAction, pending] = useActionState(createNotebookAction, INITIAL_STATE);
  const [title, setTitle] = useState("");
  const errorId = "create-notebook-error";

  return (
    <form
      action={formAction}
      className="stack-form"
      aria-label="Create notebook"
      aria-describedby={state.error ? errorId : undefined}
    >
      <div className="field">
        <label htmlFor="notebook-title">Notebook title</label>
        <input
          id="notebook-title"
          name="title"
          type="text"
          value={title}
          onChange={(event) => setTitle(event.target.value)}
          required
          maxLength={160}
          autoComplete="off"
          placeholder="e.g. Cognitive Science 101"
          disabled={pending}
          aria-describedby="notebook-title-hint"
        />
        <p className="field-hint" id="notebook-title-hint">
          Name it after the course, paper, or topic you are studying.
        </p>
      </div>

      {state.error ? (
        <div id={errorId}>
          <FormError message={state.error} />
        </div>
      ) : null}

      <div className="form-actions">
        <button className="button button-primary" type="submit" disabled={pending}>
          {pending ? "Creating notebook…" : "Create notebook"}
        </button>
      </div>
    </form>
  );
}
