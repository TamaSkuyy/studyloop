"use client";

import { useEffect, useRef, useState, useTransition } from "react";

import { reviewCardAction } from "@/app/study-actions";
import { FormError } from "@/components/form-message";
import {
  cardStateLabel,
  formatDateTime,
  formatInterval,
} from "@/lib/format";
import type { Flashcard, ReviewRating, ReviewResult } from "@/lib/types";

const INITIAL_REVIEW_STATE = { ok: false as const, error: "" };

const RATING_OPTIONS: { value: ReviewRating; label: string; hint: string }[] = [
  { value: 1, label: "Again", hint: "Forgot it" },
  { value: 2, label: "Hard", hint: "Struggled" },
  { value: 3, label: "Good", hint: "Recalled" },
  { value: 4, label: "Easy", hint: "Instant" },
];

function ratingLabel(rating: ReviewRating): string {
  return RATING_OPTIONS.find((option) => option.value === rating)?.label ?? String(rating);
}

type LastReview = { rating: ReviewRating; intervalDays: number };

function earlierDue(current: string | null, candidate: string): string {
  if (!current) {
    return candidate;
  }
  return Date.parse(candidate) < Date.parse(current) ? candidate : current;
}

/**
 * FSRS review session. The learner reveals the back and chooses Again / Hard /
 * Good / Easy; only those learner ratings are posted to the API. The UI never
 * auto-rates and never invents review state.
 */
export function ReviewSession({
  notebookId,
  initialDue,
  initialDueCount,
  initialTotalCount,
  initialNextDueAt,
  onDeckChange,
}: {
  notebookId: string;
  initialDue: Flashcard[];
  initialDueCount: number;
  initialTotalCount: number;
  initialNextDueAt: string | null;
  onDeckChange?: (result: ReviewResult) => void;
}) {
  const sessionTotal = initialDue.length;
  const reloadHref = `/notebooks/${encodeURIComponent(notebookId)}?tab=review`;

  const [queue, setQueue] = useState<Flashcard[]>(initialDue);
  const [dueCount, setDueCount] = useState(initialDueCount);
  const [totalCount, setTotalCount] = useState(initialTotalCount);
  const [nextDueAt, setNextDueAt] = useState<string | null>(initialNextDueAt);
  const [revealed, setRevealed] = useState(false);
  const [lastReview, setLastReview] = useState<LastReview | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [status, setStatus] = useState("");
  const [focusTick, setFocusTick] = useState(0);
  const [pending, startTransition] = useTransition();

  const card = queue[0] ?? null;
  const emptyHeadingRef = useRef<HTMLHeadingElement>(null);
  const showButtonRef = useRef<HTMLButtonElement>(null);
  const ratingRowRef = useRef<HTMLDivElement>(null);

  // After revealing the back, move keyboard focus to the rating group — not
  // straight onto a rating button. Focusing a button here means the same Enter
  // keypress that activated "Show answer" can also activate "Again" before the
  // learner has read the back. From the group, one Tab reaches the ratings.
  useEffect(() => {
    if (!revealed) {
      return;
    }
    ratingRowRef.current?.focus();
  }, [revealed]);

  // After a rating is saved, focus the next card's "Show answer" button (or
  // the empty state heading) so keyboard users are not dropped on <body>.
  useEffect(() => {
    // Wait for the rating transition to settle: the next "Show answer" button
    // renders disabled while `pending` is true, and a disabled button cannot
    // take focus. Re-run once `pending` flips back to false.
    if (focusTick === 0 || pending) {
      return;
    }
    if (queue.length > 0) {
      showButtonRef.current?.focus();
    } else {
      emptyHeadingRef.current?.focus();
    }
  }, [focusTick, queue.length, pending]);

  function reveal() {
    setError(null);
    setRevealed(true);
    setStatus("Answer revealed. Rate your recall.");
  }

  function rate(rating: ReviewRating) {
    if (!card || pending) {
      return;
    }
    const flashcardId = card.id;
    const formData = new FormData();
    formData.set("notebookId", notebookId);
    formData.set("flashcardId", flashcardId);
    formData.set("rating", String(rating));

    setError(null);
    setStatus("Saving your rating…");

    startTransition(async () => {
      try {
        const outcome = await reviewCardAction(INITIAL_REVIEW_STATE, formData);
        if (!outcome.ok) {
          setError(outcome.error || "Could not save the rating. Try again.");
          setStatus("The rating was not saved.");
          return;
        }
        const result: ReviewResult = outcome.result;
        const reviewed = result.flashcard;
        setQueue((previous) => previous.filter((item) => item.id !== flashcardId));
        setRevealed(false);
        setDueCount(result.due_count);
        setTotalCount(result.total_count);
        setNextDueAt((previous) => earlierDue(previous, reviewed.due_at));
        setLastReview({ rating, intervalDays: result.interval_days });
        setStatus(`Rated ${ratingLabel(rating)} — next review ${formatInterval(result.interval_days)}.`);
        setFocusTick((tick) => tick + 1);
        onDeckChange?.(result);
      } catch {
        setError("Could not save the rating. Your review was not recorded — try again.");
        setStatus("The rating was not saved.");
      }
    });
  }

  const reviewedCount = sessionTotal - queue.length;

  return (
    <div className="review-session" aria-busy={pending}>
      <p className="quiz-kicker">
        {totalCount === 0
          ? "Empty deck"
          : queue.length > 0
            ? `Card ${reviewedCount + 1} of ${sessionTotal} this session`
            : "Session complete"}
        {totalCount > 0 ? ` · ${dueCount} due now · ${totalCount} in deck` : ""}
      </p>

      <FormError message={error} />

      {card ? (
        <>
          <article className="review-card" aria-label="Flashcard">
            <p className="feedback-label">Front</p>
            <h3 className="review-front">{card.front}</h3>
            {revealed ? (
              <div className="review-back-wrap" aria-live="polite">
                <hr className="review-divider" />
                <p className="feedback-label">Back</p>
                <p className="review-back">{card.back}</p>
              </div>
            ) : null}
            <p className="review-meta">
              {card.concept_name ? `${card.concept_name} · ` : ""}
              {cardStateLabel(card.state, card.reps)}
              {card.reps > 0 ? ` · ${card.reps} ${card.reps === 1 ? "review" : "reviews"}` : ""}
            </p>
          </article>

          {revealed ? (
            <div className="review-rating">
              <div
                className="rating-row"
                role="group"
                aria-label="Rate your recall"
                tabIndex={-1}
                ref={ratingRowRef}
              >
                {RATING_OPTIONS.map((option) => (
                  <button
                    key={option.value}
                    type="button"
                    className="button rating-button"
                    data-rating={option.value}
                    onClick={() => rate(option.value)}
                    disabled={pending}
                  >
                    <span className="rating-label">
                      {option.value} · {option.label}
                    </span>
                    <span className="rating-hint">{option.hint}</span>
                  </button>
                ))}
              </div>
              <p className="field-hint">
                Your rating is learner evidence for FSRS scheduling only. It does not change concept
                mastery — mastery comes from quiz attempts.
              </p>
            </div>
          ) : (
            <div className="form-actions">
              <button
                type="button"
                className="button button-primary"
                onClick={reveal}
                ref={showButtonRef}
                disabled={pending}
              >
                Show answer
              </button>
              <p className="field-hint">Recall the answer first, then reveal it and rate honestly.</p>
            </div>
          )}
        </>
      ) : totalCount === 0 ? (
        <div className="empty-state">
          <h3 className="empty-title" tabIndex={-1} ref={emptyHeadingRef}>
            No flashcards yet
          </h3>
          <p className="empty-body">
            Generate flashcards from your ready sources on the left, then come back to review them.
          </p>
        </div>
      ) : dueCount > 0 ? (
        <div className="empty-state">
          <h3 className="empty-title" tabIndex={-1} ref={emptyHeadingRef}>
            More due cards remain
          </h3>
          <p className="empty-body">
            This session reviewed the cards that were loaded; {dueCount} more are due now.
          </p>
          <p>
            <a className="button button-primary" href={reloadHref}>
              Load due cards
            </a>
          </p>
        </div>
      ) : (
        <div className="empty-state">
          <h3 className="empty-title" tabIndex={-1} ref={emptyHeadingRef}>
            All caught up
          </h3>
          <p className="empty-body">
            No cards are due right now.{" "}
            {nextDueAt
              ? `Next card due ${formatDateTime(nextDueAt)}.`
              : "There are no upcoming reviews in this deck."}
          </p>
          {lastReview ? (
            <p className="empty-body">
              Last card rated {ratingLabel(lastReview.rating)} — next review{" "}
              {formatInterval(lastReview.intervalDays)}.
            </p>
          ) : null}
          <p>
            <a className="button button-quiet" href={reloadHref}>
              Check for due cards
            </a>
          </p>
        </div>
      )}

      <p className="chat-status" role="status" aria-live="polite">
        {status}
      </p>
    </div>
  );
}
