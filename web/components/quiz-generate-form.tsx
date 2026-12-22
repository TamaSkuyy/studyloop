"use client";

import { useActionState, useState } from "react";

import { generateQuizAction } from "@/app/study-actions";
import { FormError } from "@/components/form-message";
import type { GenerateState } from "@/lib/types";

const INITIAL_STATE: GenerateState = { error: null };

const COUNT_OPTIONS = [3, 5, 10] as const;
const DIFFICULTY_OPTIONS = [
  { value: "easy", label: "Easy" },
  { value: "medium", label: "Medium" },
  { value: "hard", label: "Hard" },
] as const;

/**
 * Quiz generation form. Provider work happens in the server action (through
 * the API); on success the action redirects to the new quiz. The selected
 * source filter is optional — empty means all ready sources.
 */
export function QuizGenerateForm({
  notebookId,
  readySources,
}: {
  notebookId: string;
  readySources: { id: string; title: string }[];
}) {
  const [state, formAction, pending] = useActionState(generateQuizAction, INITIAL_STATE);
  const [title, setTitle] = useState("");
  const [questionCount, setQuestionCount] = useState("5");
  const [difficulty, setDifficulty] = useState("medium");
  const [sourceId, setSourceId] = useState("");

  const noSources = readySources.length === 0;

  return (
    <form className="study-form" action={formAction} aria-label="Generate a quiz">
      <input type="hidden" name="notebookId" value={notebookId} />

      <div className="field">
        <label htmlFor="quiz-title">Quiz title (optional)</label>
        <input
          id="quiz-title"
          name="title"
          type="text"
          maxLength={120}
          value={title}
          onChange={(event) => setTitle(event.target.value)}
          placeholder="e.g. Cellular respiration check"
          disabled={pending}
        />
      </div>

      <div className="field-row">
        <div className="field">
          <label htmlFor="quiz-count">Questions</label>
          <select
            id="quiz-count"
            name="questionCount"
            value={questionCount}
            onChange={(event) => setQuestionCount(event.target.value)}
            disabled={pending}
          >
            {COUNT_OPTIONS.map((count) => (
              <option key={count} value={String(count)}>
                {count} questions
              </option>
            ))}
          </select>
        </div>

        <div className="field">
          <label htmlFor="quiz-difficulty">Difficulty</label>
          <select
            id="quiz-difficulty"
            name="difficulty"
            value={difficulty}
            onChange={(event) => setDifficulty(event.target.value)}
            disabled={pending}
          >
            {DIFFICULTY_OPTIONS.map((option) => (
              <option key={option.value} value={option.value}>
                {option.label}
              </option>
            ))}
          </select>
        </div>
      </div>

      <div className="field">
        <label htmlFor="quiz-source">Source filter (optional)</label>
        <select
          id="quiz-source"
          name="sourceId"
          value={sourceId}
          onChange={(event) => setSourceId(event.target.value)}
          disabled={pending || noSources}
          aria-describedby="quiz-source-hint"
        >
          <option value="">All ready sources</option>
          {readySources.map((source) => (
            <option key={source.id} value={source.id}>
              {source.title}
            </option>
          ))}
        </select>
        <p className="field-hint" id="quiz-source-hint">
          {noSources
            ? "Add a ready source in Library before generating a quiz."
            : "Questions are grounded in the selected source, or in all ready sources."}
        </p>
      </div>

      <FormError message={state.error} />

      <div className="form-actions">
        <button className="button button-primary" type="submit" disabled={pending || noSources}>
          {pending ? "Generating…" : "Generate quiz"}
        </button>
        <p className="chat-status" role="status" aria-live="polite">
          {pending ? "Generating a quiz from your ready sources…" : ""}
        </p>
      </div>
    </form>
  );
}
