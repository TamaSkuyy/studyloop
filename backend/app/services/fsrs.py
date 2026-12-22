"""FSRS spaced-repetition scheduling wrapped for the flashcard review loop.

The ``fsrs`` package schedules a card from its previous state and a learner
rating. This module is the only place that touches the library so the rest of
the backend deals in plain JSON-ready dictionaries:

- ``state`` maps to the card's FSRS state (1 learning, 2 review, 3 relearning).
- ``step`` is the learning/relearning step (``None`` in the review state).
- ``stability`` and ``difficulty`` are FSRS memory parameters.
- ``due_at`` and ``last_review_at`` are timezone-aware UTC datetimes.
- ``reps`` and ``lapses`` are carried alongside the FSRS card because the
  library's ``Card`` does not track them.

Scheduling is deterministic (fuzzing disabled) so tests and trace replays are
reproducible.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

from fsrs import Card, Rating, Scheduler, State

from app.errors import InputError

# Learner-facing rating scale: 1 again, 2 hard, 3 good, 4 easy.
RATING_NAMES: dict[int, str] = {
    1: "again",
    2: "hard",
    3: "good",
    4: "easy",
}
# Spec §5 calls this mapping ``RATINGS``; keep both names importable.
RATINGS = RATING_NAMES
STATE_NAMES: dict[int, str] = {1: "learning", 2: "review", 3: "relearning"}

_SCHEDULER = Scheduler(enable_fuzzing=False)


def utc(value: datetime | str) -> datetime:
    """Return a timezone-aware UTC datetime (naive values are treated as UTC).

    ISO-8601 strings are accepted so state snapshots from :func:`state_from_row`
    can be fed straight back into :func:`card_from_row` / :func:`schedule`.
    """
    if isinstance(value, str):
        value = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def rating_name(rating: int) -> str:
    """Validate a 1..4 learner rating and return its name."""
    if isinstance(rating, bool) or not isinstance(rating, int) or rating not in RATING_NAMES:
        raise InputError("Rating must be an integer from 1 to 4 (1 again, 2 hard, 3 good, 4 easy).")
    return RATING_NAMES[rating]


def _read(row: Mapping[str, Any], *names: str, default: Any = None) -> Any:
    for name in names:
        if name in row:
            return row[name]
    return default


def new_card_fields(now: datetime) -> dict[str, Any]:
    """Initial review state for a brand-new flashcard (due immediately)."""
    return {
        "state": 1,
        "step": 0,
        "stability": None,
        "difficulty": None,
        "due_at": utc(now),
        "last_review_at": None,
        "reps": 0,
        "lapses": 0,
    }


def initial_state(now: datetime) -> dict[str, Any]:
    """Alias for :func:`new_card_fields`; a fresh, due-now learning card."""
    return new_card_fields(now)


def card_from_row(row: Mapping[str, Any] | Card) -> Card:
    """Build an ``fsrs.Card`` from a ``flashcards`` row or a state mapping."""
    if isinstance(row, Card):
        return row
    state_value = int(_read(row, "fsrs_state", "state", default=1) or 1)
    if state_value not in STATE_NAMES:
        raise InputError("Flashcard has an invalid review state.")
    step = _read(row, "fsrs_step", "step")
    stability = _read(row, "stability")
    difficulty = _read(row, "difficulty")
    due = _read(row, "due_at", "due")
    last_review = _read(row, "last_review_at", "last_review")
    return Card(
        card_id=0,
        state=State(state_value),
        step=int(step) if step is not None else None,
        stability=float(stability) if stability is not None else None,
        difficulty=float(difficulty) if difficulty is not None else None,
        due=utc(due) if due is not None else datetime.now(UTC),
        last_review=utc(last_review) if last_review is not None else None,
    )


def state_from_row(
    row: Mapping[str, Any], *, due_fallback: datetime | None = None
) -> dict[str, Any]:
    """Return JSON-ready review state from a ``flashcards`` row (or state dict).

    Datetimes become ISO-8601 strings so the result can be stored in ``jsonb``.
    A missing ``due_at`` falls back to ``due_fallback`` (or "now") so a log row
    is always complete.
    """
    due = _read(row, "due_at", "due")
    if due is None:
        due = due_fallback or datetime.now(UTC)
    last_review = _read(row, "last_review_at", "last_review")
    stability = _read(row, "stability")
    difficulty = _read(row, "difficulty")
    return {
        "state": int(_read(row, "fsrs_state", "state", default=1) or 1),
        "step": _read(row, "fsrs_step", "step"),
        "stability": float(stability) if stability is not None else None,
        "difficulty": float(difficulty) if difficulty is not None else None,
        "due_at": utc(due).isoformat(),
        "last_review_at": utc(last_review).isoformat() if last_review is not None else None,
        "reps": int(_read(row, "reps", default=0) or 0),
        "lapses": int(_read(row, "lapses", default=0) or 0),
    }


def schedule(
    card: Card | Mapping[str, Any],
    rating: int,
    now: datetime,
) -> tuple[Card, dict[str, Any], dict[str, Any], float]:
    """Apply one learner rating and return the new card and state snapshots.

    Returns ``(card_after, state_before, state_after, interval_days)`` where
    ``state_before``/``state_after`` are JSON-ready snapshots and
    ``interval_days`` is ``(due_at - now)`` in days (never negative). Invalid
    ratings raise ``InputError``; scheduling is deterministic (no fuzzing).
    """
    rating_name(rating)
    reviewed_at = utc(now)
    previous = card_from_row(card) if not isinstance(card, Card) else card
    state_before: dict[str, Any] = {
        "state": int(previous.state),
        "step": previous.step,
        "stability": previous.stability,
        "difficulty": previous.difficulty,
        "due_at": utc(previous.due).isoformat(),
        "last_review_at": (
            utc(previous.last_review).isoformat() if previous.last_review is not None else None
        ),
        "reps": int(_read(card, "reps", "fsrs_reps", default=0) or 0)
        if isinstance(card, Mapping)
        else 0,
        "lapses": int(_read(card, "lapses", "fsrs_lapses", default=0) or 0)
        if isinstance(card, Mapping)
        else 0,
    }
    reviewed_card, _log = _SCHEDULER.review_card(
        previous,
        Rating(rating),
        review_datetime=reviewed_at,
    )
    due = utc(reviewed_card.due)
    interval_days = max(0.0, (due - reviewed_at).total_seconds() / 86400.0)
    state_after: dict[str, Any] = {
        "state": int(reviewed_card.state),
        "step": reviewed_card.step,
        "stability": reviewed_card.stability,
        "difficulty": reviewed_card.difficulty,
        "due_at": due.isoformat(),
        "last_review_at": reviewed_at.isoformat(),
        "reps": state_before["reps"] + 1,
        "lapses": state_before["lapses"] + (1 if rating == 1 else 0),
    }
    return reviewed_card, state_before, state_after, interval_days


def state_to_json(fields: Mapping[str, Any]) -> dict[str, Any]:
    """Convert a state mapping's datetimes to ISO-8601 strings for JSON columns."""
    result: dict[str, Any] = {}
    for key, value in fields.items():
        if isinstance(value, datetime):
            result[key] = utc(value).isoformat()
        else:
            result[key] = value
    return result
