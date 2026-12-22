import Link from "next/link";

import { QuizGenerateForm } from "@/components/quiz-generate-form";
import { QuizRunner } from "@/components/quiz-runner";
import { Stamp } from "@/components/stamp";
import { difficultyLabel, formatDate } from "@/lib/format";
import type { QuizDetail, QuizSummary } from "@/lib/types";

/**
 * Quizzes tab: generation form + notebook quiz list, or the active quiz runner.
 * Quiz detail never carries answer-key data before grading; answers come back
 * only in each grade response.
 */
export function QuizzesView({
  notebookId,
  quizzes,
  selectedQuiz,
  readySources,
}: {
  notebookId: string;
  quizzes: QuizSummary[];
  selectedQuiz: QuizDetail | null;
  readySources: { id: string; title: string }[];
}) {
  const base = `/notebooks/${encodeURIComponent(notebookId)}?tab=quizzes`;

  if (selectedQuiz) {
    return (
      <section className="panel" aria-labelledby="quiz-detail-heading">
        <div className="panel-head">
          <div>
            <p className="quiz-kicker">Quizzes</p>
            <h2 id="quiz-detail-heading">{selectedQuiz.title}</h2>
            <div className="stamp-row">
              <Stamp tone="neutral">{difficultyLabel(selectedQuiz.difficulty)}</Stamp>
              <span className="panel-meta">
                {selectedQuiz.questions.length}{" "}
                {selectedQuiz.questions.length === 1 ? "question" : "questions"} · Created{" "}
                {formatDate(selectedQuiz.created_at)}
              </span>
            </div>
          </div>
          <Link className="button button-quiet" href={base}>
            All quizzes
          </Link>
        </div>
        <p className="panel-note">
          Answers stay hidden until you submit each question. Submitting records an attempt and
          updates mastery immediately; feedback shows the score, the correct or reference answer,
          the explanation, and the evidence behind it.
        </p>
        <QuizRunner key={selectedQuiz.id} notebookId={notebookId} quiz={selectedQuiz} />
      </section>
    );
  }

  return (
    <div className="study-grid">
      <section className="panel" aria-labelledby="quiz-generate-heading">
        <h2 id="quiz-generate-heading">Generate a quiz</h2>
        <p className="panel-note">
          Quizzes are built only from your ready sources. Questions are grounded in those sources,
          and each answer you submit is recorded as an attempt.
        </p>
        <QuizGenerateForm
          notebookId={notebookId}
          readySources={readySources.map((source) => ({ id: source.id, title: source.title }))}
        />
      </section>

      <section className="panel" aria-labelledby="quiz-list-heading">
        <h2 id="quiz-list-heading">Quizzes</h2>
        <p className="panel-note">
          {quizzes.length === 0
            ? "Quizzes you generate appear here."
            : "Open a quiz to take it. Attempts and mastery changes show up in Progress."}
        </p>
        {quizzes.length === 0 ? (
          <div className="empty-state">
            <p className="empty-title">No quizzes yet</p>
            <p className="empty-body">
              Use the form to generate a short quiz from your ready sources. Every answer you submit
              is recorded as an attempt, and concept mastery updates from the result.
            </p>
          </div>
        ) : (
          <ul className="quiz-list">
            {quizzes.map((quiz) => (
              <li key={quiz.id}>
                <Link
                  className="quiz-item"
                  href={`${base}&quiz=${encodeURIComponent(quiz.id)}`}
                >
                  <span className="quiz-item-head">
                    <span className="quiz-item-title">{quiz.title}</span>
                    <Stamp tone="neutral">{difficultyLabel(quiz.difficulty)}</Stamp>
                  </span>
                  <span className="quiz-item-meta">
                    {quiz.question_count} {quiz.question_count === 1 ? "question" : "questions"} ·
                    Created {formatDate(quiz.created_at)} · Open quiz
                  </span>
                </Link>
              </li>
            ))}
          </ul>
        )}
      </section>
    </div>
  );
}
