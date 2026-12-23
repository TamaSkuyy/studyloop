/**
 * Server-side StudyLoop M2 API client (quizzes, flashcards, progress, notes,
 * study assistant). Imported only by server components and server actions;
 * never import this module from a "use client" module.
 *
 * Every response is narrowed here so components receive exact M2 contract
 * shapes (spec §5, §6, §8) and malformed payloads surface as ApiError(502)
 * instead of undefined fields. Hand-written error messages only; nothing from
 * provider internals or request bodies is echoed to the browser.
 */

import { ApiError, asRecord, request, LONG_TIMEOUT_MS } from "@/lib/api";
import type {
  AgentChatResponse,
  AgentResultKind,
  AgentRunDetail,
  AgentRunStep,
  AgentRunSummary,
  AgentRunStatus,
  AgentToolCall,
  AttemptSummary,
  ChatMessage,
  Citation,
  ConceptProgress,
  Difficulty,
  Flashcard,
  FlashcardList,
  FlashcardState,
  GradeResult,
  Note,
  NoteCitation,
  NotesResponse,
  ObservabilityAgent,
  ObservabilityCost,
  ObservabilityErrorItem,
  ObservabilityLimits,
  ObservabilityProvider,
  ObservabilityProviderUsage,
  ObservabilityRequests,
  ObservabilityRetrieval,
  ObservabilityRetrievalItem,
  ObservabilityRunItem,
  ObservabilitySummary,
  ObservabilityToday,
  ProgressResponse,
  QuizDetail,
  QuizOption,
  QuizQuestion,
  QuizSummary,
  ReviewRating,
  ReviewResult,
  TokenUsage,
} from "@/lib/types";

/* -------------------------------------------------------------------------- */
/* Narrowing helpers                                                          */
/* -------------------------------------------------------------------------- */

function unexpected(what: string): ApiError {
  return new ApiError(`The API returned an unexpected ${what} response.`, 502);
}

function recordOf(value: unknown, what: string): Record<string, unknown> {
  if (!value || typeof value !== "object" || Array.isArray(value)) {
    throw unexpected(what);
  }
  return value as Record<string, unknown>;
}

function requireString(rec: Record<string, unknown>, field: string, what: string): string {
  const value = rec[field];
  if (typeof value !== "string") {
    throw unexpected(what);
  }
  return value;
}

function text(rec: Record<string, unknown>, field: string, fallback = ""): string {
  const value = rec[field];
  return typeof value === "string" ? value : fallback;
}

function nullableText(rec: Record<string, unknown>, field: string): string | null {
  const value = rec[field];
  return typeof value === "string" ? value : null;
}

function count(rec: Record<string, unknown>, field: string, fallback = 0): number {
  const value = rec[field];
  return typeof value === "number" && Number.isFinite(value) ? value : fallback;
}

function requireCount(rec: Record<string, unknown>, field: string, what: string): number {
  const value = rec[field];
  if (typeof value !== "number" || !Number.isFinite(value)) {
    throw unexpected(what);
  }
  return value;
}

function nullableCount(rec: Record<string, unknown>, field: string): number | null {
  const value = rec[field];
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

function flag(rec: Record<string, unknown>, field: string, fallback = false): boolean {
  const value = rec[field];
  return typeof value === "boolean" ? value : fallback;
}

function requiredList(rec: Record<string, unknown>, field: string, what: string): unknown[] {
  const value = rec[field];
  if (!Array.isArray(value)) {
    throw unexpected(what);
  }
  return value;
}

function stringList(rec: Record<string, unknown>, field: string): string[] {
  const value = rec[field];
  if (!Array.isArray(value)) {
    return [];
  }
  return value.filter((item): item is string => typeof item === "string");
}

function tokenUsage(raw: unknown): TokenUsage | null {
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) {
    return null;
  }
  const rec = raw as Record<string, unknown>;
  return {
    input_tokens: count(rec, "input_tokens"),
    output_tokens: count(rec, "output_tokens"),
  };
}

function citationList(raw: unknown, what: string): Citation[] {
  if (raw === undefined || raw === null) {
    return [];
  }
  if (!Array.isArray(raw)) {
    throw unexpected(what);
  }
  return raw.map((item, index) => {
    const rec = recordOf(item, what);
    const fallbackId = `C${index + 1}`;
    return {
      evidence_id: text(rec, "evidence_id", fallbackId) || fallbackId,
      chunk_id: text(rec, "chunk_id"),
      source_id: text(rec, "source_id"),
      source_title: text(rec, "source_title", "Source"),
      heading: nullableText(rec, "heading"),
      ordinal: count(rec, "ordinal"),
      snippet: text(rec, "snippet"),
    };
  });
}

/* -------------------------------------------------------------------------- */
/* Chat messages (agent responses reuse the M1 message shape)                 */
/* -------------------------------------------------------------------------- */

function normalizeMessage(raw: unknown, what: string): ChatMessage {
  const rec = recordOf(raw, what);
  return {
    id: requireString(rec, "id", what),
    role: rec.role === "user" ? "user" : "assistant",
    content: requireString(rec, "content", what),
    citations: citationList(rec.citations, what),
    insufficient_evidence: flag(rec, "insufficient_evidence"),
    created_at: text(rec, "created_at"),
    model: nullableText(rec, "model"),
    prompt_version: nullableText(rec, "prompt_version"),
    latency_ms: nullableCount(rec, "latency_ms"),
    usage: tokenUsage(rec.usage),
    kind: nullableText(rec, "kind"),
    agent_run_id: nullableText(rec, "agent_run_id"),
  };
}

/* -------------------------------------------------------------------------- */
/* Quizzes                                                                    */
/* -------------------------------------------------------------------------- */

function optionKey(index: number): string {
  return String.fromCharCode(65 + index);
}

function normalizeOption(raw: unknown, index: number, what: string): QuizOption {
  if (typeof raw === "string") {
    return { key: optionKey(index), text: raw };
  }
  const rec = recordOf(raw, what);
  const optionText = text(rec, "text") || text(rec, "label");
  if (!optionText) {
    throw unexpected(what);
  }
  const key = text(rec, "key").trim();
  return { key: key || optionKey(index), text: optionText };
}

function normalizeQuestion(raw: unknown, index: number, what: string): QuizQuestion {
  const rec = recordOf(raw, what);
  const rawKind = text(rec, "kind", "short");
  const kind = rawKind === "mcq" ? "mcq" : rawKind === "short" || rawKind === "short_answer" ? "short" : rawKind;
  const rawOptions = Array.isArray(rec.options) ? rec.options : [];
  return {
    id: requireString(rec, "id", what),
    ordinal: count(rec, "ordinal", index + 1) || index + 1,
    kind,
    prompt: requireString(rec, "prompt", what),
    options: rawOptions.map((option, optionIndex) => normalizeOption(option, optionIndex, what)),
    concept_id: nullableText(rec, "concept_id"),
    concept_name: nullableText(rec, "concept_name"),
    evidence_chunk_ids: stringList(rec, "evidence_chunk_ids"),
  };
}

function normalizeQuizSummary(raw: unknown, what: string): QuizSummary {
  const rec = recordOf(raw, what);
  return {
    id: requireString(rec, "id", what),
    title: text(rec, "title", "Untitled quiz"),
    difficulty: text(rec, "difficulty", "medium"),
    question_count: count(rec, "question_count"),
    created_at: text(rec, "created_at"),
  };
}

function normalizeQuizDetail(raw: unknown, what: string): QuizDetail {
  const rec = recordOf(raw, what);
  const questions = requiredList(rec, "questions", what).map((question, index) =>
    normalizeQuestion(question, index, what),
  );
  return {
    ...normalizeQuizSummary(rec, what),
    notebook_id: text(rec, "notebook_id"),
    question_count: count(rec, "question_count", questions.length) || questions.length,
    rejected_count: count(rec, "rejected_count"),
    questions,
  };
}

function normalizeGradeResult(raw: unknown): GradeResult {
  const what = "grading result";
  const rec = recordOf(raw, what);
  const rawCorrectOption = rec.correct_option;
  const correctOption =
    typeof rawCorrectOption === "number"
      ? String(rawCorrectOption)
      : typeof rawCorrectOption === "string"
        ? rawCorrectOption
        : null;
  return {
    attempt_id: requireString(rec, "attempt_id", what),
    question_id: requireString(rec, "question_id", what),
    user_answer: text(rec, "user_answer"),
    correct: flag(rec, "correct"),
    score: count(rec, "score"),
    feedback: text(rec, "feedback"),
    graded_by: text(rec, "graded_by"),
    source: text(rec, "source"),
    evidence_chunk_ids: stringList(rec, "evidence_chunk_ids"),
    evidence: citationList(rec.citations ?? rec.evidence, what),
    concept_id: nullableText(rec, "concept_id"),
    concept_name: nullableText(rec, "concept_name"),
    mastery_before: nullableCount(rec, "mastery_before"),
    mastery_after: nullableCount(rec, "mastery_after"),
    correct_option: correctOption,
    correct_option_text: nullableText(rec, "correct_option_text"),
    reference_answer: nullableText(rec, "reference_answer"),
    explanation: text(rec, "explanation"),
    model: nullableText(rec, "model"),
    usage: tokenUsage(rec.usage),
    created_at: text(rec, "created_at"),
  };
}

export type GenerateQuizInput = {
  title?: string;
  source_ids?: string[];
  concept_ids?: string[];
  question_count: number;
  difficulty: Difficulty;
};

export async function generateQuiz(notebookId: string, input: GenerateQuizInput): Promise<QuizDetail> {
  const payload = await request<unknown>(
    `/api/notebooks/${encodeURIComponent(notebookId)}/quizzes`,
    { method: "POST", body: input, timeoutMs: LONG_TIMEOUT_MS },
  );
  return normalizeQuizDetail(payload, "quiz");
}

export async function listQuizzes(notebookId: string): Promise<QuizSummary[]> {
  const payload = asRecord(
    await request<unknown>(`/api/notebooks/${encodeURIComponent(notebookId)}/quizzes`),
    "quiz list",
  );
  return requiredList(payload, "quizzes", "quiz list").map((quiz) =>
    normalizeQuizSummary(quiz, "quiz list"),
  );
}

export async function getQuiz(notebookId: string, quizId: string): Promise<QuizDetail> {
  const payload = await request<unknown>(
    `/api/notebooks/${encodeURIComponent(notebookId)}/quizzes/${encodeURIComponent(quizId)}`,
  );
  return normalizeQuizDetail(payload, "quiz");
}

export async function gradeQuestion(
  notebookId: string,
  quizId: string,
  questionId: string,
  answer: string,
): Promise<GradeResult> {
  const payload = await request<unknown>(
    `/api/notebooks/${encodeURIComponent(notebookId)}/quizzes/${encodeURIComponent(quizId)}/grade`,
    {
      method: "POST",
      body: { question_id: questionId, answer },
      timeoutMs: LONG_TIMEOUT_MS,
    },
  );
  return normalizeGradeResult(payload);
}

/* -------------------------------------------------------------------------- */
/* Flashcards + FSRS review                                                   */
/* -------------------------------------------------------------------------- */

function normalizeCard(raw: unknown, what: string): Flashcard {
  const rec = recordOf(raw, what);
  const stateValue = rec.state;
  const state: FlashcardState =
    typeof stateValue === "number" || typeof stateValue === "string" ? stateValue : 1;
  return {
    id: requireString(rec, "id", what),
    notebook_id: text(rec, "notebook_id"),
    concept_id: nullableText(rec, "concept_id"),
    concept_name: nullableText(rec, "concept_name"),
    front: requireString(rec, "front", what),
    back: requireString(rec, "back", what),
    evidence_chunk_ids: stringList(rec, "evidence_chunk_ids"),
    state,
    step: nullableCount(rec, "step"),
    stability: nullableCount(rec, "stability"),
    difficulty: nullableCount(rec, "difficulty"),
    due_at: text(rec, "due_at"),
    last_review_at: nullableText(rec, "last_review_at"),
    reps: count(rec, "reps"),
    lapses: count(rec, "lapses"),
    created_at: text(rec, "created_at"),
    due: flag(rec, "due"),
  };
}

function normalizeFlashcardList(raw: unknown, what: string): FlashcardList {
  const rec = recordOf(raw, what);
  const cards = requiredList(rec, "cards", what).map((card) => normalizeCard(card, what));
  return {
    cards,
    due_count: requireCount(rec, "due_count", what),
    total_count: requireCount(rec, "total_count", what),
  };
}

export type GenerateFlashcardsInput = {
  source_ids?: string[];
  concept_ids?: string[];
  count: number;
};

export async function generateFlashcards(
  notebookId: string,
  input: GenerateFlashcardsInput,
): Promise<{ count: number; rejected_count: number }> {
  const what = "flashcard generation";
  const payload = recordOf(
    await request<unknown>(
      `/api/notebooks/${encodeURIComponent(notebookId)}/flashcards`,
      { method: "POST", body: input, timeoutMs: LONG_TIMEOUT_MS },
    ),
    what,
  );
  // Cards returned by generation are not rendered directly; the Review tab
  // re-reads the due queue after the redirect. Only counts are needed here.
  requiredList(payload, "flashcards", what);
  return {
    count: count(payload, "count"),
    rejected_count: count(payload, "rejected_count"),
  };
}

export async function listFlashcards(
  notebookId: string,
  options: { due?: boolean } = {},
): Promise<FlashcardList> {
  const query = options.due ? "?due=true" : "";
  const payload = await request<unknown>(
    `/api/notebooks/${encodeURIComponent(notebookId)}/flashcards${query}`,
  );
  return normalizeFlashcardList(payload, "flashcard list");
}

export async function reviewFlashcard(
  notebookId: string,
  flashcardId: string,
  rating: ReviewRating,
): Promise<ReviewResult> {
  const what = "review";
  const payload = recordOf(
    await request<unknown>(
      `/api/notebooks/${encodeURIComponent(notebookId)}/flashcards/${encodeURIComponent(flashcardId)}/review`,
      { method: "POST", body: { rating } },
    ),
    what,
  );
  return {
    flashcard: normalizeCard(payload.flashcard, what),
    interval_days: requireCount(payload, "interval_days", what),
    due_count: requireCount(payload, "due_count", what),
    total_count: requireCount(payload, "total_count", what),
  };
}

/* -------------------------------------------------------------------------- */
/* Progress + notes                                                           */
/* -------------------------------------------------------------------------- */

function normalizeConcept(raw: unknown): ConceptProgress {
  const what = "progress";
  const rec = recordOf(raw, what);
  return {
    concept_id: text(rec, "concept_id"),
    name: text(rec, "name", "Unnamed concept"),
    mastery: count(rec, "mastery"),
    attempt_count: count(rec, "attempt_count"),
    correct_count: count(rec, "correct_count"),
    last_attempt_at: nullableText(rec, "last_attempt_at"),
    due_cards: count(rec, "due_cards"),
  };
}

function normalizeAttempt(raw: unknown): AttemptSummary {
  const what = "progress";
  const rec = recordOf(raw, what);
  return {
    attempt_id: text(rec, "attempt_id"),
    question_id: text(rec, "question_id"),
    quiz_id: text(rec, "quiz_id"),
    quiz_title: text(rec, "quiz_title", "Quiz"),
    question_prompt: text(rec, "question_prompt"),
    user_answer: text(rec, "user_answer"),
    correct: flag(rec, "correct"),
    score: count(rec, "score"),
    graded_by: text(rec, "graded_by"),
    source: text(rec, "source"),
    created_at: text(rec, "created_at"),
  };
}

export async function getProgress(notebookId: string): Promise<ProgressResponse> {
  const what = "progress";
  const payload = asRecord(
    await request<unknown>(`/api/notebooks/${encodeURIComponent(notebookId)}/progress`),
    what,
  );
  const attemptCount = count(payload, "attempt_count");
  const correctCount = count(payload, "correct_count");
  const rawAccuracy = payload.accuracy;
  const accuracy =
    typeof rawAccuracy === "number" && Number.isFinite(rawAccuracy)
      ? rawAccuracy
      : attemptCount > 0
        ? correctCount / attemptCount
        : null;
  return {
    due_cards: count(payload, "due_cards"),
    total_cards: count(payload, "total_cards"),
    quiz_count: count(payload, "quiz_count"),
    attempt_count: attemptCount,
    correct_count: correctCount,
    accuracy,
    concepts: requiredList(payload, "concepts", what).map(normalizeConcept),
    recent_attempts: requiredList(payload, "recent_attempts", what).map(normalizeAttempt),
  };
}

function normalizeNoteCitation(raw: unknown, what: string): NoteCitation {
  const rec = recordOf(raw, what);
  return {
    chunk_id: text(rec, "chunk_id"),
    source_id: text(rec, "source_id"),
    source_title: text(rec, "source_title", "Source"),
    heading: nullableText(rec, "heading"),
    ordinal: count(rec, "ordinal"),
    snippet: text(rec, "snippet"),
  };
}

function normalizeNote(raw: unknown): Note {
  const what = "note";
  const rec = recordOf(raw, what);
  const rawCitations = rec.citations;
  const citations: NoteCitation[] = Array.isArray(rawCitations)
    ? rawCitations.map((citation) => normalizeNoteCitation(citation, what))
    : [];
  return {
    id: requireString(rec, "id", what),
    content: requireString(rec, "content", what),
    evidence_chunk_ids: stringList(rec, "evidence_chunk_ids"),
    citations,
    created_by: text(rec, "created_by", "agent"),
    run_id: nullableText(rec, "run_id"),
    created_at: text(rec, "created_at"),
  };
}

export async function listNotes(notebookId: string): Promise<NotesResponse> {
  const payload = asRecord(
    await request<unknown>(`/api/notebooks/${encodeURIComponent(notebookId)}/notes`),
    "note list",
  );
  return {
    notes: requiredList(payload, "notes", "note list").map(normalizeNote),
  };
}

/* -------------------------------------------------------------------------- */
/* Study assistant (agent runs)                                               */
/* -------------------------------------------------------------------------- */

function normalizeRunSummary(raw: unknown, what: string): AgentRunSummary {
  const rec = recordOf(raw, what);
  const resultKind = rec.result_kind;
  return {
    id: requireString(rec, "id", what),
    notebook_id: text(rec, "notebook_id"),
    conversation_id: nullableText(rec, "conversation_id"),
    status: requireString(rec, "status", what) as AgentRunStatus,
    result_kind:
      typeof resultKind === "string" ? (resultKind as AgentResultKind) : null,
    model: nullableText(rec, "model"),
    prompt_version: nullableText(rec, "prompt_version"),
    started_at: text(rec, "started_at"),
    finished_at: nullableText(rec, "finished_at"),
    step_count: count(rec, "step_count"),
    tool_call_count: count(rec, "tool_call_count"),
    input_tokens: count(rec, "input_tokens"),
    output_tokens: count(rec, "output_tokens"),
    latency_ms: nullableCount(rec, "latency_ms"),
    cost_usd: nullableCount(rec, "cost_usd"),
    error_code: nullableText(rec, "error_code"),
  };
}

function normalizeStep(raw: unknown, index: number, what: string): AgentRunStep {
  const rec = recordOf(raw, what);
  return {
    id: requireString(rec, "id", what),
    step_index: count(rec, "step_index", index),
    kind: text(rec, "kind", "model"),
    tool_call_id: nullableText(rec, "tool_call_id"),
    latency_ms: nullableCount(rec, "latency_ms"),
    input_tokens: nullableCount(rec, "input_tokens"),
    output_tokens: nullableCount(rec, "output_tokens"),
    payload: rec.payload ?? null,
    created_at: text(rec, "created_at"),
  };
}

function normalizeToolCall(raw: unknown, index: number, what: string): AgentToolCall {
  const rec = recordOf(raw, what);
  return {
    id: requireString(rec, "id", what),
    step_index: count(rec, "step_index", index),
    tool_name: requireString(rec, "tool_name", what),
    arguments: rec.arguments ?? {},
    status: text(rec, "status", "ok"),
    result_summary: rec.result_summary ?? null,
    error_code: nullableText(rec, "error_code"),
    side_effect: rec.side_effect ?? null,
    latency_ms: nullableCount(rec, "latency_ms"),
    created_at: text(rec, "created_at"),
  };
}

export async function listAgentRuns(notebookId: string, limit = 20): Promise<AgentRunSummary[]> {
  const payload = asRecord(
    await request<unknown>(
      `/api/notebooks/${encodeURIComponent(notebookId)}/agent/runs?limit=${encodeURIComponent(String(limit))}`,
    ),
    "agent run list",
  );
  return requiredList(payload, "runs", "agent run list").map((run) =>
    normalizeRunSummary(run, "agent run list"),
  );
}

export async function getAgentRun(notebookId: string, runId: string): Promise<AgentRunDetail> {
  const what = "agent run trace";
  const payload = asRecord(
    await request<unknown>(
      `/api/notebooks/${encodeURIComponent(notebookId)}/agent/runs/${encodeURIComponent(runId)}`,
    ),
    what,
  );
  const runRec = recordOf(payload.run, what);
  const summary = normalizeRunSummary(runRec, what);
  const steps = requiredList(payload, "steps", what).map((step, index) =>
    normalizeStep(step, index, what),
  );
  const toolCalls = requiredList(payload, "tool_calls", what).map((call, index) =>
    normalizeToolCall(call, index, what),
  );
  return {
    ...summary,
    error_message: nullableText(runRec, "error_message"),
    steps,
    tool_calls: toolCalls,
  };
}

export async function agentChat(
  notebookId: string,
  message: string,
  conversationId?: string,
): Promise<AgentChatResponse> {
  const what = "assistant response";
  const body: { message: string; conversation_id?: string } = { message };
  if (conversationId) {
    body.conversation_id = conversationId;
  }
  const payload = recordOf(
    await request<unknown>(`/api/notebooks/${encodeURIComponent(notebookId)}/agent/chat`, {
      method: "POST",
      body,
      timeoutMs: LONG_TIMEOUT_MS,
    }),
    what,
  );
  return {
    conversation_id: requireString(payload, "conversation_id", what),
    run_id: requireString(payload, "run_id", what),
    status: requireString(payload, "status", what) as AgentRunStatus,
    result_kind:
      typeof payload.result_kind === "string"
        ? (payload.result_kind as AgentResultKind)
        : null,
    user_message: normalizeMessage(payload.user_message, what),
    assistant_message: normalizeMessage(payload.assistant_message, what),
    run: normalizeRunSummary(payload.run, what),
  };
}

/* -------------------------------------------------------------------------- */
/* M3: observability summary (GET /api/observability/summary)                 */
/* -------------------------------------------------------------------------- */

function costFields(rec: Record<string, unknown>): ObservabilityCost {
  return {
    estimated_cost_usd: nullableCount(rec, "estimated_cost_usd"),
    cost_available: flag(rec, "cost_available"),
  };
}

function normalizeObservabilityRequests(raw: unknown, what: string): ObservabilityRequests {
  const rec = recordOf(raw, what);
  return {
    total: count(rec, "total"),
    errors: count(rec, "errors"),
    error_rate: count(rec, "error_rate"),
    avg_latency_ms: nullableCount(rec, "avg_latency_ms"),
  };
}

function normalizeObservabilityProvider(raw: unknown, what: string): ObservabilityProvider {
  const rec = recordOf(raw, what);
  return {
    name: text(rec, "name", "unknown"),
    chat_model: text(rec, "chat_model", "unknown"),
    embedding_model: text(rec, "embedding_model", "unknown"),
  };
}

function normalizeObservabilityProviderUsage(
  raw: unknown,
  what: string,
): ObservabilityProviderUsage {
  const rec = recordOf(raw, what);
  return {
    calls: count(rec, "calls"),
    input_tokens: count(rec, "input_tokens"),
    output_tokens: count(rec, "output_tokens"),
    total_tokens: count(rec, "total_tokens"),
    ...costFields(rec),
  };
}

function normalizeObservabilityAgent(raw: unknown, what: string): ObservabilityAgent {
  const rec = recordOf(raw, what);
  return {
    runs: count(rec, "runs"),
    completed: count(rec, "completed"),
    refused: count(rec, "refused"),
    budget_exceeded: count(rec, "budget_exceeded"),
    invalid_output: count(rec, "invalid_output"),
    error: count(rec, "error"),
    input_tokens: count(rec, "input_tokens"),
    output_tokens: count(rec, "output_tokens"),
    avg_latency_ms: nullableCount(rec, "avg_latency_ms"),
    ...costFields(rec),
  };
}

function normalizeObservabilityRetrieval(raw: unknown, what: string): ObservabilityRetrieval {
  const rec = recordOf(raw, what);
  return {
    runs: count(rec, "runs"),
    avg_latency_ms: nullableCount(rec, "avg_latency_ms"),
  };
}

function normalizeObservabilityLimits(raw: unknown, what: string): ObservabilityLimits {
  const rec = recordOf(raw, what);
  return {
    daily_request_limit: count(rec, "daily_request_limit"),
    daily_token_limit: count(rec, "daily_token_limit"),
    spend_cap_usd: count(rec, "spend_cap_usd"),
    rate_limit_requests_per_minute: count(rec, "rate_limit_requests_per_minute"),
    rate_limit_heavy_per_minute: count(rec, "rate_limit_heavy_per_minute"),
  };
}

function normalizeObservabilityToday(raw: unknown, what: string): ObservabilityToday {
  const rec = recordOf(raw, what);
  return {
    provider_calls: count(rec, "provider_calls"),
    total_tokens: count(rec, "total_tokens"),
    limits: normalizeObservabilityLimits(rec.limits, what),
    ...costFields(rec),
  };
}

function normalizeObservabilityErrorItem(raw: unknown, what: string): ObservabilityErrorItem {
  const rec = recordOf(raw, what);
  return {
    created_at: text(rec, "created_at"),
    route: text(rec, "route", "unknown route"),
    status: count(rec, "status"),
    error_code: nullableText(rec, "error_code"),
    message: nullableText(rec, "message"),
  };
}

function normalizeObservabilityRunItem(raw: unknown, what: string): ObservabilityRunItem {
  const rec = recordOf(raw, what);
  return {
    id: requireString(rec, "id", what),
    status: text(rec, "status", "unknown"),
    result_kind: nullableText(rec, "result_kind"),
    model: text(rec, "model", "unknown"),
    latency_ms: count(rec, "latency_ms"),
    input_tokens: count(rec, "input_tokens"),
    output_tokens: count(rec, "output_tokens"),
    cost_usd: nullableCount(rec, "cost_usd"),
    created_at: text(rec, "created_at"),
    // Additive M3 fields: present when the run belongs to a notebook.
    notebook_id: nullableText(rec, "notebook_id"),
    notebook_title: nullableText(rec, "notebook_title"),
  };
}

function normalizeObservabilityRetrievalItem(
  raw: unknown,
  what: string,
): ObservabilityRetrievalItem {
  const rec = recordOf(raw, what);
  return {
    id: requireString(rec, "id", what),
    conversation_id: text(rec, "conversation_id"),
    query_preview: text(rec, "query_preview"),
    latency_ms: count(rec, "latency_ms"),
    created_at: text(rec, "created_at"),
    notebook_id: nullableText(rec, "notebook_id"),
    notebook_title: nullableText(rec, "notebook_title"),
  };
}

/**
 * Fetch the M3 observability summary. `hours` is clamped to the API's accepted
 * 1..168 range so a hand-edited URL cannot produce a 422 page error.
 * Throws ApiError(404) when observability is disabled on the API.
 */
export async function getObservabilitySummary(hours = 24): Promise<ObservabilitySummary> {
  const what = "observability summary";
  const windowHours = Number.isFinite(hours)
    ? Math.min(168, Math.max(1, Math.round(hours)))
    : 24;
  const payload = recordOf(
    await request<unknown>(
      `/api/observability/summary?hours=${encodeURIComponent(String(windowHours))}`,
    ),
    what,
  );
  const authRec =
    payload.auth && typeof payload.auth === "object" && !Array.isArray(payload.auth)
      ? (payload.auth as Record<string, unknown>)
      : {};
  return {
    window_hours: count(payload, "window_hours", windowHours),
    generated_at: text(payload, "generated_at"),
    auth: { enabled: flag(authRec, "enabled") },
    provider: normalizeObservabilityProvider(payload.provider, what),
    requests: normalizeObservabilityRequests(payload.requests, what),
    provider_usage: normalizeObservabilityProviderUsage(payload.provider_usage, what),
    agent: normalizeObservabilityAgent(payload.agent, what),
    retrieval: normalizeObservabilityRetrieval(payload.retrieval, what),
    today: normalizeObservabilityToday(payload.today, what),
    recent_errors: requiredList(payload, "recent_errors", what).map((item) =>
      normalizeObservabilityErrorItem(item, what),
    ),
    recent_runs: requiredList(payload, "recent_runs", what).map((item) =>
      normalizeObservabilityRunItem(item, what),
    ),
    recent_retrievals: requiredList(payload, "recent_retrievals", what).map((item) =>
      normalizeObservabilityRetrievalItem(item, what),
    ),
  };
}
