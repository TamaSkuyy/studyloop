"use server";

import { redirect } from "next/navigation";

import { ApiError } from "@/lib/api";
import {
  agentChat,
  generateFlashcards,
  generateQuiz,
  gradeQuestion,
  reviewFlashcard,
} from "@/lib/study-api";
import type {
  AgentChatState,
  Difficulty,
  GenerateState,
  GradeState,
  ReviewRating,
  ReviewState,
} from "@/lib/types";

/**
 * M2 study server actions. Every provider call happens here or in the API
 * client on the server; client components only send form data and receive
 * narrowed, serializable results. Error messages are hand-written or come
 * from the API's `{detail}` envelope — never raw provider payloads.
 */

const QUIZ_COUNTS = [3, 5, 10] as const;
const FLASHCARD_COUNTS = [5, 10] as const;
const DIFFICULTIES: readonly Difficulty[] = ["easy", "medium", "hard"];
const MAX_QUIZ_TITLE = 120;
const MAX_ANSWER_CHARS = 2000;
const MAX_AGENT_MESSAGE = 4000;

function readField(formData: FormData, name: string): string {
  const value = formData.get(name);
  return typeof value === "string" ? value : "";
}

function unexpectedError(action: string, error: unknown): void {
  // Log only the message: server logs must never carry secrets or full bodies.
  const message = error instanceof Error ? error.message : "unknown error";
  console.error(`${action} failed unexpectedly: ${message}`);
}

function actionFailure(action: string, error: unknown, fallback: string): { error: string } {
  if (error instanceof ApiError) {
    return { error: error.message };
  }
  unexpectedError(action, error);
  return { error: fallback };
}

/* -------------------------------------------------------------------------- */
/* Generation                                                                 */
/* -------------------------------------------------------------------------- */

export async function generateQuizAction(
  _prevState: GenerateState,
  formData: FormData,
): Promise<GenerateState> {
  const notebookId = readField(formData, "notebookId").trim();
  if (!notebookId) {
    return { error: "Notebook not found. Reload the page and try again." };
  }

  const title = readField(formData, "title").trim();
  if (title.length > MAX_QUIZ_TITLE) {
    return { error: `Keep the quiz title to ${MAX_QUIZ_TITLE} characters or fewer.` };
  }

  const questionCount = Number.parseInt(readField(formData, "questionCount"), 10);
  if (!(QUIZ_COUNTS as readonly number[]).includes(questionCount)) {
    return { error: "Choose a question count of 3, 5, or 10." };
  }

  const difficulty = readField(formData, "difficulty").trim() as Difficulty;
  if (!DIFFICULTIES.includes(difficulty)) {
    return { error: "Choose a difficulty: Easy, Medium, or Hard." };
  }

  const sourceId = readField(formData, "sourceId").trim();
  const input = {
    ...(title ? { title } : {}),
    ...(sourceId ? { source_ids: [sourceId] } : {}),
    question_count: questionCount,
    difficulty,
  };

  let quizId: string;
  try {
    const quiz = await generateQuiz(notebookId, input);
    quizId = quiz.id;
  } catch (error) {
    return actionFailure(
      "generateQuizAction",
      error,
      "Could not generate a quiz from your sources. Try again in a moment.",
    );
  }

  // redirect() throws a control-flow signal: keep it outside the try/catch.
  redirect(
    `/notebooks/${encodeURIComponent(notebookId)}?tab=quizzes&quiz=${encodeURIComponent(quizId)}`,
  );
}

export async function generateFlashcardsAction(
  _prevState: GenerateState,
  formData: FormData,
): Promise<GenerateState> {
  const notebookId = readField(formData, "notebookId").trim();
  if (!notebookId) {
    return { error: "Notebook not found. Reload the page and try again." };
  }

  const count = Number.parseInt(readField(formData, "count"), 10);
  if (!(FLASHCARD_COUNTS as readonly number[]).includes(count)) {
    return { error: "Choose a flashcard count of 5 or 10." };
  }

  try {
    await generateFlashcards(notebookId, { count });
  } catch (error) {
    return actionFailure(
      "generateFlashcardsAction",
      error,
      "Could not generate flashcards from your sources. Try again in a moment.",
    );
  }

  redirect(`/notebooks/${encodeURIComponent(notebookId)}?tab=review`);
}

/* -------------------------------------------------------------------------- */
/* Quiz grading                                                               */
/* -------------------------------------------------------------------------- */

export async function gradeAnswerAction(
  _prevState: GradeState,
  formData: FormData,
): Promise<GradeState> {
  const notebookId = readField(formData, "notebookId").trim();
  const quizId = readField(formData, "quizId").trim();
  const questionId = readField(formData, "questionId").trim();
  const answer = readField(formData, "answer").trim();

  if (!notebookId || !quizId || !questionId) {
    return { ok: false, error: "This quiz question is missing. Reload the page and try again." };
  }
  if (!answer) {
    return { ok: false, error: "Enter or choose an answer before submitting." };
  }
  if (answer.length > MAX_ANSWER_CHARS) {
    return { ok: false, error: `Keep answers to ${MAX_ANSWER_CHARS.toLocaleString("en-US")} characters or fewer.` };
  }

  try {
    const result = await gradeQuestion(notebookId, quizId, questionId, answer);
    return { ok: true, result };
  } catch (error) {
    if (error instanceof ApiError) {
      return { ok: false, error: error.message };
    }
    unexpectedError("gradeAnswerAction", error);
    return {
      ok: false,
      error: "Could not grade this answer. Your attempt was not recorded — try again.",
    };
  }
}

/* -------------------------------------------------------------------------- */
/* FSRS review — learner ratings only (1 Again, 2 Hard, 3 Good, 4 Easy)        */
/* -------------------------------------------------------------------------- */

export async function reviewCardAction(
  _prevState: ReviewState,
  formData: FormData,
): Promise<ReviewState> {
  const notebookId = readField(formData, "notebookId").trim();
  const flashcardId = readField(formData, "flashcardId").trim();
  const rawRating = readField(formData, "rating").trim();

  if (!notebookId || !flashcardId) {
    return { ok: false, error: "This flashcard is missing. Reload the page and try again." };
  }
  if (rawRating !== "1" && rawRating !== "2" && rawRating !== "3" && rawRating !== "4") {
    return { ok: false, error: "Choose a rating: Again, Hard, Good, or Easy." };
  }
  const rating = Number(rawRating) as ReviewRating;

  try {
    const result = await reviewFlashcard(notebookId, flashcardId, rating);
    return { ok: true, result };
  } catch (error) {
    if (error instanceof ApiError) {
      return { ok: false, error: error.message };
    }
    unexpectedError("reviewCardAction", error);
    return {
      ok: false,
      error: "Could not save the rating. Your review was not recorded — try again.",
    };
  }
}

/* -------------------------------------------------------------------------- */
/* Study assistant                                                            */
/* -------------------------------------------------------------------------- */

export async function agentChatAction(
  _prevState: AgentChatState,
  formData: FormData,
): Promise<AgentChatState> {
  const notebookId = readField(formData, "notebookId").trim();
  const message = readField(formData, "message").trim();
  const conversationId = readField(formData, "conversationId").trim();

  if (!notebookId) {
    return { ok: false, error: "Notebook not found. Reload the page and try again." };
  }
  if (!message) {
    return { ok: false, error: "Ask a question or request a study action first." };
  }
  if (message.length > MAX_AGENT_MESSAGE) {
    return { ok: false, error: `Keep messages to ${MAX_AGENT_MESSAGE.toLocaleString("en-US")} characters or fewer.` };
  }

  try {
    const response = await agentChat(notebookId, message, conversationId || undefined);
    return { ok: true, response };
  } catch (error) {
    if (error instanceof ApiError) {
      return { ok: false, error: error.message };
    }
    unexpectedError("agentChatAction", error);
    return {
      ok: false,
      error: "The study assistant did not respond. Try again in a moment.",
    };
  }
}
