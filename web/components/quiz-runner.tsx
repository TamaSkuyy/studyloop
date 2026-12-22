"use client";

import Link from "next/link";
import { useEffect, useRef, useState, useTransition } from "react";
import type { FormEvent } from "react";

import { gradeAnswerAction } from "@/app/study-actions";
import { FormError } from "@/components/form-message";
import { Stamp } from "@/components/stamp";
import {
  gradedByLabel,
  percentLabel,
  percentValue,
  questionKindLabel,
} from "@/lib/format";
import type { GradeResult, QuizDetail, QuizOption, QuizQuestion } from "@/lib/types";

const INITIAL_GRADE_STATE = { ok: false as const, error: "" };

/* -------------------------------------------------------------------------- */
/* Pure helpers                                                               */
/* -------------------------------------------------------------------------- */

/**
 * Resolve which option key is the correct one for an MCQ, using the grading
 * result only (never quiz-detail data — answers are not available before
 * grading). Prefers the authoritative correct option text, then the key/index.
 */
function correctOptionKey(result: GradeResult, options: QuizOption[]): string | null {
  const correctText = result.correct_option_text?.trim();
  if (correctText) {
    const byText = options.find((option) => option.text.trim() === correctText);
    if (byText) {
      return byText.key;
    }
  }
  const code = result.correct_option;
  if (code === null) {
    return null;
  }
  if (/^[A-Za-z]$/.test(code)) {
    const match = options.find((option) => option.key.toUpperCase() === code.toUpperCase());
    return match ? match.key : code.toUpperCase();
  }
  if (/^\d+$/.test(code)) {
    const option = options[Number.parseInt(code, 10)];
    return option ? option.key : null;
  }
  return null;
}

function correctAnswerLine(result: GradeResult, question: QuizQuestion): string | null {
  if (question.kind === "mcq") {
    const key = correctOptionKey(result, question.options);
    const optionText = result.correct_option_text?.trim();
    if (key && optionText) {
      return `${key} — ${optionText}`;
    }
    if (optionText) {
      return optionText;
    }
    if (key) {
      const option = question.options.find((item) => item.key === key);
      return option ? `${option.key} — ${option.text}` : key;
    }
    return null;
  }
  return result.reference_answer?.trim() || result.correct_option_text?.trim() || null;
}

function masteryLine(result: GradeResult, fallbackConceptName: string | null): string | null {
  if (result.mastery_before === null || result.mastery_after === null) {
    return null;
  }
  const change = `${percentLabel(result.mastery_before)} → ${percentLabel(result.mastery_after)}`;
  const conceptName = result.concept_name || fallbackConceptName;
  return conceptName ? `${conceptName}: ${change}` : change;
}

function EvidenceBlock({ result }: { result: GradeResult }) {
  if (result.evidence.length === 0 && result.evidence_chunk_ids.length === 0) {
    return null;
  }
  return (
    <div className="quiz-evidence">
      <p className="feedback-label">Evidence</p>
      {result.evidence.length > 0 ? (
        <ul className="quiz-evidence-list">
          {result.evidence.map((citation) => (
            <li key={citation.chunk_id || citation.evidence_id}>
              <span className="quiz-evidence-source">
                {citation.source_title}
                {citation.heading ? ` · ${citation.heading}` : ""}
              </span>
              {citation.snippet ? (
                <span className="quiz-evidence-snippet"> “{citation.snippet}”</span>
              ) : null}
            </li>
          ))}
        </ul>
      ) : (
        <p className="quiz-evidence-refs">
          {result.evidence_chunk_ids.map((chunkId) => (
            <code key={chunkId} title={chunkId}>
              {chunkId.slice(0, 8)}…
            </code>
          ))}
        </p>
      )}
    </div>
  );
}

function FeedbackFacts({
  result,
  question,
}: {
  result: GradeResult;
  question: QuizQuestion;
}) {
  const correctLine = correctAnswerLine(result, question);
  const mastery = masteryLine(result, question.concept_name);
  return (
    <dl className="feedback-facts">
      <div>
        <dt>Your answer</dt>
        <dd>{result.user_answer.trim() || "—"}</dd>
      </div>
      {correctLine ? (
        <div>
          <dt>{question.kind === "mcq" ? "Correct answer" : "Reference answer"}</dt>
          <dd>{correctLine}</dd>
        </div>
      ) : null}
      {mastery ? (
        <div>
          <dt>Mastery</dt>
          <dd>{mastery}</dd>
        </div>
      ) : null}
    </dl>
  );
}

/* -------------------------------------------------------------------------- */
/* Runner                                                                     */
/* -------------------------------------------------------------------------- */

type View = "question" | "summary";

/**
 * Quiz-taking flow: one question at a time, submit to POST .../grade, then
 * show correctness, score, feedback, correct/reference answer, mastery change,
 * and evidence refs. The quiz summary reviews every graded question.
 */
export function QuizRunner({ notebookId, quiz }: { notebookId: string; quiz: QuizDetail }) {
  const total = quiz.questions.length;

  const [answers, setAnswers] = useState<Record<string, string>>({});
  const [results, setResults] = useState<Record<string, GradeResult>>({});
  const [index, setIndex] = useState(0);
  const [view, setView] = useState<View>("question");
  const [error, setError] = useState<string | null>(null);
  const [status, setStatus] = useState("");
  const [focusTick, setFocusTick] = useState(0);
  const [pending, startTransition] = useTransition();

  const firstRadioRef = useRef<HTMLInputElement>(null);
  const answerRef = useRef<HTMLTextAreaElement>(null);
  const feedbackRef = useRef<HTMLDivElement>(null);
  const summaryRef = useRef<HTMLHeadingElement>(null);
  const lastGradedIdRef = useRef<string | null>(null);

  const question = quiz.questions[index];
  const result = question ? results[question.id] : undefined;
  const answered = result !== undefined;
  const selectedAnswer = question ? (answers[question.id] ?? "") : "";
  const isMcq = question ? question.kind === "mcq" : false;

  // Move focus after grading: to the feedback block, so the result is read.
  useEffect(() => {
    if (result && lastGradedIdRef.current === result.question_id) {
      feedbackRef.current?.focus();
    }
  }, [result]);

  // Focus the first input of a freshly shown question (Next / Retake).
  useEffect(() => {
    if (focusTick === 0) {
      return;
    }
    if (isMcq) {
      firstRadioRef.current?.focus();
    } else {
      answerRef.current?.focus();
    }
    // Only react to explicit focus requests; `question`/`isMcq` are current.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [focusTick]);

  // Focus the summary heading when the summary opens.
  useEffect(() => {
    if (view === "summary") {
      summaryRef.current?.focus();
    }
  }, [view]);

  if (!question || total === 0) {
    return (
      <div className="empty-state">
        <p className="empty-title">This quiz has no questions</p>
        <p className="empty-body">
          Generate a new quiz from the Quizzes tab; the study loop needs at least one question.
        </p>
      </div>
    );
  }

  const gradedCount = quiz.questions.filter((item) => results[item.id] !== undefined).length;
  const isLast = index >= total - 1;
  const correctKey = result && isMcq ? correctOptionKey(result, question.options) : null;

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (pending || answered) {
      return;
    }
    const raw = selectedAnswer.trim();
    if (!raw) {
      setError(isMcq ? "Choose an answer before submitting." : "Enter an answer before submitting.");
      setStatus("No answer submitted.");
      return;
    }

    const formData = new FormData();
    formData.set("notebookId", notebookId);
    formData.set("quizId", quiz.id);
    formData.set("questionId", question.id);
    formData.set("answer", raw);

    setError(null);
    setStatus("Grading your answer…");
    const questionId = question.id;

    startTransition(async () => {
      try {
        const outcome = await gradeAnswerAction(INITIAL_GRADE_STATE, formData);
        if (!outcome.ok) {
          setError(outcome.error || "Could not grade this answer. Try again.");
          setStatus("The answer could not be graded.");
          return;
        }
        const graded = outcome.result;
        lastGradedIdRef.current = questionId;
        setResults((previous) => ({ ...previous, [questionId]: graded }));
        setStatus(
          `${graded.correct ? "Correct" : "Incorrect"} — score ${graded.score.toFixed(2)}. Feedback ready.`,
        );
      } catch {
        setError("Could not grade this answer. Your attempt was not recorded — try again.");
        setStatus("The answer could not be graded.");
      }
    });
  }

  function goNext() {
    if (isLast) {
      setView("summary");
      setStatus("Quiz summary ready.");
      return;
    }
    setIndex(index + 1);
    setError(null);
    setStatus(`Question ${index + 2} of ${total}.`);
    setFocusTick((tick) => tick + 1);
  }

  function retake() {
    setAnswers({});
    setResults({});
    setIndex(0);
    setView("question");
    setError(null);
    setStatus(`Quiz reset. Question 1 of ${total}.`);
    setFocusTick((tick) => tick + 1);
  }

  const gradedResults = quiz.questions
    .map((item) => results[item.id])
    .filter((item): item is GradeResult => item !== undefined);
  const correctCount = gradedResults.filter((item) => item.correct).length;
  const averageScore =
    gradedResults.length > 0
      ? gradedResults.reduce((sum, item) => sum + item.score, 0) / gradedResults.length
      : 0;
  const accuracyRatio = total > 0 ? correctCount / total : 0;
  const summaryTone = accuracyRatio >= 0.8 ? "ok" : accuracyRatio >= 0.5 ? "warn" : "error";

  if (view === "summary") {
    return (
      <div className="quiz-runner quiz-summary" aria-busy={pending}>
        <div className="quiz-summary-head">
          <div>
            <p className="quiz-kicker">
              {quiz.title} · {quiz.questions.length}{" "}
              {quiz.questions.length === 1 ? "question" : "questions"}
            </p>
            <h3 id="quiz-summary-heading" className="quiz-summary-title" tabIndex={-1} ref={summaryRef}>
              Quiz summary
            </h3>
          </div>
          <Stamp tone={summaryTone}>{percentLabel(accuracyRatio)} correct</Stamp>
        </div>

        <div className="quiz-summary-stats">
          <div className="quiz-summary-stat">
            <p className="stat-label">Correct</p>
            <p className="stat-value">
              {correctCount} / {total}
            </p>
          </div>
          <div className="quiz-summary-stat">
            <p className="stat-label">Average score</p>
            <p className="stat-value">{averageScore.toFixed(2)}</p>
          </div>
          <div className="quiz-summary-stat">
            <p className="stat-label">Accuracy</p>
            <p className="stat-value">{percentLabel(accuracyRatio)}</p>
          </div>
        </div>

        <p className="panel-note">
          Every question was graded on submit; each attempt is recorded and updates concept mastery.
          Answers below show what the grader saw.
        </p>

        <ol className="quiz-summary-list">
          {quiz.questions.map((item, itemIndex) => {
            const itemResult = results[item.id];
            if (!itemResult) {
              return null;
            }
            return (
              <li key={item.id}>
                <details className="summary-item" open={!itemResult.correct}>
                  <summary className="summary-summary">
                    <span className="summary-number">Q{itemIndex + 1}</span>
                    <span className="summary-prompt">{item.prompt}</span>
                    <span className="summary-tags">
                      <Stamp tone={itemResult.correct ? "ok" : "error"}>
                        {itemResult.correct ? "Correct" : "Incorrect"}
                      </Stamp>
                      <span className="summary-score">Score {itemResult.score.toFixed(2)}</span>
                    </span>
                  </summary>
                  <div className="summary-body">
                    <FeedbackFacts result={itemResult} question={item} />
                    {itemResult.feedback ? (
                      <p className="quiz-feedback-text">{itemResult.feedback}</p>
                    ) : null}
                    {itemResult.explanation && itemResult.explanation !== itemResult.feedback ? (
                      <p className="quiz-explanation">
                        <span className="feedback-label">Explanation</span> {itemResult.explanation}
                      </p>
                    ) : null}
                    <EvidenceBlock result={itemResult} />
                    <p className="quiz-graded-by">
                      Graded by: {gradedByLabel(itemResult.graded_by)}
                      {itemResult.model ? ` (${itemResult.model})` : ""}
                    </p>
                  </div>
                </details>
              </li>
            );
          })}
        </ol>

        <div className="form-actions quiz-summary-actions">
          <button type="button" className="button button-primary" onClick={retake}>
            Retake quiz
          </button>
          <Link
            className="button button-quiet"
            href={`/notebooks/${encodeURIComponent(notebookId)}?tab=quizzes`}
          >
            Back to quizzes
          </Link>
          <p className="chat-status" role="status" aria-live="polite">
            {status}
          </p>
        </div>
        <p className="panel-note">
          Retaking the quiz records new attempts (and may change mastery). Previous attempts stay
          in Progress.
        </p>
      </div>
    );
  }

  return (
    <div className="quiz-runner" aria-busy={pending}>
      <div className="quiz-progress-row">
        <p className="quiz-kicker">
          Question {index + 1} of {total}
          {question.concept_name ? ` · ${question.concept_name}` : ""} ·{" "}
          {questionKindLabel(question.kind)}
        </p>
        <div
          className="quiz-progress"
          role="progressbar"
          aria-valuemin={0}
          aria-valuemax={total}
          aria-valuenow={gradedCount}
          aria-label="Questions graded"
        >
          <span className="quiz-progress-fill" style={{ width: `${percentValue(gradedCount / total)}%` }} />
        </div>
        <p className="quiz-progress-label">
          {gradedCount} of {total} graded
        </p>
      </div>

      <form className="quiz-form" onSubmit={handleSubmit} aria-label={`Question ${index + 1}`}>
        {isMcq ? (
          <fieldset className="quiz-options" disabled={pending || answered}>
            <legend className="quiz-prompt">{question.prompt}</legend>
            {question.options.map((option, optionIndex) => {
              const isSelected = selectedAnswer === option.key;
              const isCorrectOption = answered && correctKey === option.key;
              const isWrongSelected = answered && isSelected && !isCorrectOption;
              const optionClass = [
                "quiz-option",
                isCorrectOption ? "quiz-option-correct" : "",
                isWrongSelected ? "quiz-option-wrong" : "",
              ]
                .filter(Boolean)
                .join(" ");
              return (
                <label key={option.key} className={optionClass}>
                  <input
                    ref={optionIndex === 0 ? firstRadioRef : undefined}
                    type="radio"
                    name={`answer-${question.id}`}
                    value={option.key}
                    checked={isSelected}
                    onChange={() => {
                      setError(null);
                      setAnswers((previous) => ({ ...previous, [question.id]: option.key }));
                    }}
                  />
                  <span className="quiz-option-key" aria-hidden="true">
                    {option.key}
                  </span>
                  <span className="quiz-option-text">{option.text}</span>
                  {answered ? (
                    <span className="quiz-option-tags">
                      {isSelected ? <span className="quiz-option-tag">Your answer</span> : null}
                      {isCorrectOption ? (
                        <span className="quiz-option-tag quiz-option-tag-correct">Correct answer</span>
                      ) : null}
                    </span>
                  ) : null}
                </label>
              );
            })}
          </fieldset>
        ) : (
          <div className="field quiz-short-field">
            <label className="quiz-prompt" htmlFor={`answer-${question.id}`}>
              {question.prompt}
            </label>
            <textarea
              ref={answerRef}
              id={`answer-${question.id}`}
              name={`answer-${question.id}`}
              rows={3}
              maxLength={2000}
              value={selectedAnswer}
              onChange={(event) => {
                setError(null);
                setAnswers((previous) => ({ ...previous, [question.id]: event.target.value }));
              }}
              placeholder="Type your answer in your own words…"
              disabled={pending || answered}
              aria-describedby="quiz-answer-hint"
            />
            <p className="field-hint" id="quiz-answer-hint">
              Short answers are checked against the reference answer or judged by the configured
              model; both paths are recorded as an attempt.
            </p>
          </div>
        )}

        <FormError message={error} />

        {answered ? (
          <div
            ref={feedbackRef}
            tabIndex={-1}
            className={`quiz-feedback ${result.correct ? "quiz-feedback-correct" : "quiz-feedback-wrong"}`}
            aria-label="Grading feedback"
          >
            <div className="quiz-feedback-head">
              <Stamp tone={result.correct ? "ok" : "error"}>
                {result.correct ? "Correct" : "Incorrect"}
              </Stamp>
              <span className="quiz-score">Score {result.score.toFixed(2)}</span>
              <span className="quiz-graded-by">
                Graded by: {gradedByLabel(result.graded_by)}
                {result.model ? ` (${result.model})` : ""}
              </span>
            </div>
            <FeedbackFacts result={result} question={question} />
            {result.feedback ? <p className="quiz-feedback-text">{result.feedback}</p> : null}
            {result.explanation && result.explanation !== result.feedback ? (
              <p className="quiz-explanation">
                <span className="feedback-label">Explanation</span> {result.explanation}
              </p>
            ) : null}
            <EvidenceBlock result={result} />
          </div>
        ) : null}

        <div className="form-actions quiz-actions">
          {answered ? (
            <button type="button" className="button button-primary" onClick={goNext}>
              {isLast ? "See quiz summary" : "Next question"}
            </button>
          ) : (
            <button
              type="submit"
              className="button button-primary"
              disabled={pending || selectedAnswer.trim().length === 0}
            >
              {pending ? "Grading…" : "Submit answer"}
            </button>
          )}
          <p className="chat-status" role="status" aria-live="polite">
            {status}
          </p>
        </div>
      </form>
    </div>
  );
}
