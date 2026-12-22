"use client";

import { useState } from "react";

import { FlashcardGenerateForm } from "@/components/flashcard-generate-form";
import { ReviewSession } from "@/components/review-session";
import { cardStateLabel, formatDateTime } from "@/lib/format";
import type { Flashcard, FlashcardList, ReviewResult } from "@/lib/types";

/** Earliest future due timestamp among cards that are not yet due (if any). */
function nextDueAt(cards: Flashcard[]): string | null {
  let earliest: string | null = null;
  for (const card of cards) {
    if (card.due) {
      continue;
    }
    if (!earliest || Date.parse(card.due_at) < Date.parse(earliest)) {
      earliest = card.due_at;
    }
  }
  return earliest;
}

/**
 * Review tab: generate flashcards + deck overview on the left, the due-card
 * FSRS review session on the right. Only learner ratings are posted; the UI
 * never auto-rates or fabricates review state.
 */
export function ReviewView({
  notebookId,
  dueList,
  allList,
}: {
  notebookId: string;
  dueList: FlashcardList;
  allList: FlashcardList;
}) {
  const [dueCount, setDueCount] = useState(dueList.due_count);
  const [totalCount, setTotalCount] = useState(dueList.total_count);
  const [cards, setCards] = useState(allList.cards);
  const upcoming = nextDueAt(cards);

  // Keep the Deck panel honest during a session: the API returns the updated
  // card plus fresh due/total counts with every saved learner rating.
  function handleDeckChange(result: ReviewResult) {
    const reviewed = result.flashcard;
    setDueCount(result.due_count);
    setTotalCount(result.total_count);
    setCards((previous) =>
      previous.map((card) => (card.id === reviewed.id ? reviewed : card)),
    );
  }

  return (
    <div className="study-grid review-grid">
      <div className="study-column">
        <section className="panel" aria-labelledby="flashcard-generate-heading">
          <h2 id="flashcard-generate-heading">Generate flashcards</h2>
          <p className="panel-note">
            Cards are generated from your ready sources and added to this notebook&apos;s deck.
            Existing cards stay in the deck.
          </p>
          <FlashcardGenerateForm notebookId={notebookId} />
        </section>

        <section className="panel" aria-labelledby="deck-heading">
          <h2 id="deck-heading">Deck</h2>
          <div className="stat-grid review-stats">
            <div className="stat-card">
              <p className="stat-label">Due now</p>
              <p className="stat-value">{dueCount}</p>
            </div>
            <div className="stat-card">
              <p className="stat-label">Total cards</p>
              <p className="stat-value">{totalCount}</p>
            </div>
          </div>

          {cards.length > 0 ? (
            <details className="deck-details">
              <summary>All cards in this notebook ({totalCount})</summary>
              {cards.length < totalCount ? (
                <p className="panel-note">
                  Showing the first {cards.length} of {totalCount} cards.
                </p>
              ) : null}
              <ul className="deck-list">
                {cards.map((card) => (
                  <li key={card.id} className="deck-item">
                    <span className="deck-front">{card.front}</span>
                    <span className="deck-meta">
                      {cardStateLabel(card.state, card.reps)} ·{" "}
                      {card.due ? "due now" : `due ${formatDateTime(card.due_at)}`}
                      {card.concept_name ? ` · ${card.concept_name}` : ""}
                    </span>
                  </li>
                ))}
              </ul>
            </details>
          ) : (
            <p className="panel-note">No cards in this deck yet.</p>
          )}
        </section>
      </div>

      <section className="panel" aria-labelledby="review-session-heading">
        <h2 id="review-session-heading">Review session</h2>
        <p className="panel-note">
          Recall the answer, reveal the back, then rate your recall: Again, Hard, Good, or Easy.
          Ratings update FSRS scheduling and are chosen only by you. They do not change concept
          mastery — mastery comes from quiz attempts.
        </p>
        <ReviewSession
          key={`${dueList.cards.map((card) => card.id).join(",")}`}
          notebookId={notebookId}
          initialDue={dueList.cards}
          initialDueCount={dueCount}
          initialTotalCount={totalCount}
          initialNextDueAt={upcoming}
          onDeckChange={handleDeckChange}
        />
      </section>
    </div>
  );
}
