import Link from "next/link";

import { FormError } from "@/components/form-message";
import { NotesList } from "@/components/notes-list";
import { Stamp } from "@/components/stamp";
import {
  attemptSourceLabel,
  formatDateTime,
  gradedByLabel,
  percentLabel,
  percentValue,
} from "@/lib/format";
import type { ConceptProgress, Note, ProgressResponse } from "@/lib/types";

function MasteryMeter({ concept }: { concept: ConceptProgress }) {
  const assessed =
    concept.attempt_count > 0 && Number.isFinite(concept.mastery) && concept.mastery !== null;
  const meterPercent = assessed ? percentValue(concept.mastery) : 0;
  const meterText = assessed ? percentLabel(concept.mastery) : "Not assessed yet";
  return (
    <div
      className="mastery-meter"
      role="progressbar"
      aria-label={`${concept.name} mastery`}
      aria-valuemin={0}
      aria-valuemax={100}
      aria-valuenow={meterPercent}
      aria-valuetext={meterText}
    >
      <span className="mastery-fill" style={{ width: `${meterPercent}%` }} />
    </div>
  );
}

/**
 * Progress tab: study totals, concept mastery (from recorded quiz attempts
 * only), recent attempts, and the notebook's notes. When nothing has been
 * attempted, accuracy and mastery honestly read "Not assessed yet".
 */
export function ProgressView({
  notebookId,
  progress,
  notes,
  notesError,
}: {
  notebookId: string;
  progress: ProgressResponse;
  notes: Note[] | null;
  notesError: string | null;
}) {
  const hasAttempts = progress.attempt_count > 0;
  const accuracyValue =
    hasAttempts && progress.accuracy !== null ? percentLabel(progress.accuracy) : "Not assessed yet";
  const quizzesHref = `/notebooks/${encodeURIComponent(notebookId)}?tab=quizzes`;

  return (
    <div className="progress-view">
      <div className="stat-grid progress-stats">
        <div className="stat-card">
          <p className="stat-label">Due now</p>
          <p className="stat-value">{progress.due_cards}</p>
          <p className="stat-note">flashcards waiting for review</p>
        </div>
        <div className="stat-card">
          <p className="stat-label">Total cards</p>
          <p className="stat-value">{progress.total_cards}</p>
          <p className="stat-note">in this notebook&apos;s deck</p>
        </div>
        <div className="stat-card">
          <p className="stat-label">Quizzes</p>
          <p className="stat-value">{progress.quiz_count}</p>
          <p className="stat-note">generated from your sources</p>
        </div>
        <div className="stat-card">
          <p className="stat-label">Attempts</p>
          <p className="stat-value">{progress.attempt_count}</p>
          <p className="stat-note">
            {hasAttempts
              ? `${progress.correct_count} of ${progress.attempt_count} correct`
              : "no answers submitted yet"}
          </p>
        </div>
        <div className="stat-card">
          <p className="stat-label">Accuracy</p>
          <p className={accuracyValue === "Not assessed yet" ? "stat-value stat-value-small" : "stat-value"}>
            {accuracyValue}
          </p>
          <p className="stat-note">
            {hasAttempts ? "share of recorded attempts correct" : "take a quiz to record attempts"}
          </p>
        </div>
      </div>

      <div className="study-grid progress-grid">
        <section className="panel" aria-labelledby="concepts-heading">
          <h2 id="concepts-heading">Concepts &amp; mastery</h2>
          <p className="panel-note">
            Mastery starts at 0% and moves only from recorded quiz attempts — correct answers raise
            it, incorrect answers lower it. Flashcard ratings are learner scheduling evidence and
            never change mastery.
          </p>
          {progress.concepts.length === 0 ? (
            <div className="empty-state">
              <p className="empty-title">No concepts yet</p>
              <p className="empty-body">
                Concepts appear here as quizzes and flashcards are generated from your sources.
                Generate a quiz to start assessing them.
              </p>
              <p>
                <Link className="button button-quiet" href={quizzesHref}>
                  Go to quizzes
                </Link>
              </p>
            </div>
          ) : (
            <ul className="concept-list">
              {progress.concepts.map((concept) => {
                const assessed =
                  concept.attempt_count > 0 &&
                  Number.isFinite(concept.mastery) &&
                  concept.mastery !== null;
                return (
                  <li key={concept.concept_id} className="concept-item">
                    <div className="concept-head">
                      <span className="concept-name">{concept.name}</span>
                      {assessed ? (
                        <span className="concept-percent">{percentLabel(concept.mastery)}</span>
                      ) : (
                        <Stamp tone="neutral">Not assessed yet</Stamp>
                      )}
                    </div>
                    <MasteryMeter concept={concept} />
                    <p className="concept-meta">
                      {concept.attempt_count}{" "}
                      {concept.attempt_count === 1 ? "attempt" : "attempts"} ·{" "}
                      {concept.correct_count} correct · {concept.due_cards}{" "}
                      {concept.due_cards === 1 ? "card due" : "cards due"}
                      {concept.last_attempt_at
                        ? ` · last attempt ${formatDateTime(concept.last_attempt_at)}`
                        : ""}
                    </p>
                  </li>
                );
              })}
            </ul>
          )}
        </section>

        <section className="panel" aria-labelledby="attempts-heading">
          <h2 id="attempts-heading">Recent attempts</h2>
          <p className="panel-note">
            Every graded answer is recorded as an attempt, whether it came from a quiz or from the
            study assistant.
          </p>
          {progress.recent_attempts.length === 0 ? (
            <div className="empty-state">
              <p className="empty-title">No attempts yet</p>
              <p className="empty-body">
                Take a quiz in the Quizzes tab. Each graded answer appears here with its score,
                grader, and mastery effect.
              </p>
              <p>
                <Link className="button button-quiet" href={quizzesHref}>
                  Go to quizzes
                </Link>
              </p>
            </div>
          ) : (
            <ul className="attempt-list">
              {progress.recent_attempts.map((attempt) => (
                <li key={attempt.attempt_id} className="attempt-item">
                  <div className="attempt-head">
                    <span className="attempt-prompt">{attempt.question_prompt}</span>
                    <span className="attempt-tags">
                      <Stamp tone={attempt.correct ? "ok" : "error"}>
                        {attempt.correct ? "Correct" : "Incorrect"}
                      </Stamp>
                      <span className="attempt-score">Score {attempt.score.toFixed(2)}</span>
                    </span>
                  </div>
                  <p className="attempt-meta">
                    {attempt.quiz_title} · {gradedByLabel(attempt.graded_by)} ·{" "}
                    {attemptSourceLabel(attempt.source)} · {formatDateTime(attempt.created_at)}
                  </p>
                  <p className="attempt-answer">
                    <span className="feedback-label">Your answer</span>{" "}
                    {attempt.user_answer.trim() || "—"}
                  </p>
                </li>
              ))}
            </ul>
          )}
        </section>
      </div>

      <section className="panel" aria-labelledby="notes-heading">
        <h2 id="notes-heading">Notes</h2>
        <p className="panel-note">
          Notes written by the study assistant, kept with the source context they were grounded in.
        </p>
        {notesError ? (
          <>
            <FormError message={notesError} />
            <p className="panel-note">Progress above is unaffected; reload the tab to retry notes.</p>
          </>
        ) : (
          <NotesList notebookId={notebookId} notes={notes ?? []} />
        )}
      </section>
    </div>
  );
}
