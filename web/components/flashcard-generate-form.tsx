"use client";

import { useActionState, useState } from "react";

import { generateFlashcardsAction } from "@/app/study-actions";
import { FormError } from "@/components/form-message";
import type { GenerateState } from "@/lib/types";

const INITIAL_STATE: GenerateState = { error: null };
const COUNT_OPTIONS = [5, 10] as const;

/**
 * Flashcard generation form. Provider work happens in the server action
 * (through the API); on success the action redirects to the Review tab.
 */
export function FlashcardGenerateForm({ notebookId }: { notebookId: string }) {
  const [state, formAction, pending] = useActionState(generateFlashcardsAction, INITIAL_STATE);
  const [count, setCount] = useState("5");

  return (
    <form className="study-form" action={formAction} aria-label="Generate flashcards">
      <input type="hidden" name="notebookId" value={notebookId} />

      <div className="field">
        <label htmlFor="flashcard-count">Cards</label>
        <select
          id="flashcard-count"
          name="count"
          value={count}
          onChange={(event) => setCount(event.target.value)}
          disabled={pending}
          aria-describedby="flashcard-count-hint"
        >
          {COUNT_OPTIONS.map((option) => (
            <option key={option} value={String(option)}>
              {option} cards
            </option>
          ))}
        </select>
        <p className="field-hint" id="flashcard-count-hint">
          Cards are generated from your ready sources. Existing cards stay in your deck.
        </p>
      </div>

      <FormError message={state.error} />

      <div className="form-actions">
        <button className="button button-primary" type="submit" disabled={pending}>
          {pending ? "Generating…" : "Generate flashcards"}
        </button>
        <p className="chat-status" role="status" aria-live="polite">
          {pending ? "Generating flashcards from your ready sources…" : ""}
        </p>
      </div>
    </form>
  );
}
