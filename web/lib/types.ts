/**
 * StudyLoop M1 + M2 API contract types.
 *
 * Shared by the server-side API client, server actions, and client
 * components. Keep this module free of runtime code so it is safe to import
 * from both environments.
 */

/** Kinds accepted by POST /api/notebooks/{id}/sources. */
export type SourceKind = "markdown" | "text" | "url";

/**
 * Kinds the API stores and returns. The API maps markdown → "md" and
 * text → "txt"; tolerate the request spellings too so the UI stays stable.
 */
export type SourceKindValue = SourceKind | "md" | "txt";

export type SourceStatus = "pending" | "processing" | "ready" | "failed";

export type ProviderInfo = {
  name: string;
  chat_model: string;
  embedding_model: string;
  embedding_dimensions: number;
};

export type RetrievalMeta = {
  mode: string;
  vector_k: number;
  lexical_k: number;
  rrf_k: number;
  evidence_k: number;
};

export type Meta = {
  version: string;
  provider: ProviderInfo;
  retrieval: RetrievalMeta;
  prompt_version: string;
};

export type NotebookSummary = {
  id: string;
  title: string;
  created_at: string;
  updated_at: string;
  source_count: number;
  ready_source_count: number;
};

export type Source = {
  id: string;
  notebook_id: string;
  kind: SourceKindValue;
  title: string;
  origin: string | null;
  status: SourceStatus;
  error: string | null;
  chunk_count: number;
  created_at: string;
  updated_at: string;
};

export type NotebookDetail = NotebookSummary & {
  sources: Source[];
};

export type AddSourceInput =
  | { kind: "markdown" | "text"; title: string; content: string; origin?: string }
  | { kind: "url"; url: string; title?: string };

export type Citation = {
  evidence_id: string;
  chunk_id: string;
  source_id: string;
  source_title: string;
  heading: string | null;
  ordinal: number;
  snippet: string;
};

export type ChatMessage = {
  id: string;
  role: "user" | "assistant";
  content: string;
  citations: Citation[];
  insufficient_evidence: boolean;
  created_at: string;
  model: string | null;
  prompt_version: string | null;
  latency_ms: number | null;
  /** M2: present on agent messages; absent on M1 chat messages. */
  usage?: TokenUsage | null;
  kind?: string | null;
  agent_run_id?: string | null;
};

export type RetrievedChunk = {
  evidence_id: string;
  chunk_id: string;
  source_id: string;
  source_title: string;
  heading: string | null;
  ordinal: number;
  score: number;
  vector_rank: number | null;
  lexical_rank: number | null;
};

export type RetrievalResult = {
  mode: string;
  retrieved_count: number;
  chunks: RetrievedChunk[];
  config: { vector_k: number; lexical_k: number; rrf_k: number };
};

export type ChatResponse = {
  conversation_id: string;
  user_message: ChatMessage;
  assistant_message: ChatMessage;
  retrieval: RetrievalResult;
  provider: ProviderInfo;
};

/* Server-action state shapes (serializable across the action boundary). */

export type CreateNotebookState = { error: string | null };

export type AddSourceState =
  | { ok: true; source: Source }
  | { ok: false; error?: string };

export type AskState = ({ ok: true } & ChatResponse) | { ok: false; error: string };

/* ==========================================================================
 * M2: Study workspace (quizzes, FSRS review, progress, notes, assistant)
 * Shapes follow the M2 contract (spec §5, §6, §8). Keep runtime code out of
 * this module so client and server can both import it.
 * ========================================================================== */

export type Difficulty = "easy" | "medium" | "hard";

export type TokenUsage = {
  input_tokens: number;
  output_tokens: number;
};

export type QuizOption = {
  key: string;
  text: string;
};

export type QuizQuestionKind = "mcq" | "short" | string;

export type QuizQuestion = {
  id: string;
  ordinal: number;
  kind: QuizQuestionKind;
  prompt: string;
  options: QuizOption[];
  concept_id: string | null;
  concept_name: string | null;
  evidence_chunk_ids: string[];
};

export type QuizSummary = {
  id: string;
  title: string;
  difficulty: string;
  question_count: number;
  created_at: string;
};

export type QuizDetail = QuizSummary & {
  notebook_id: string;
  rejected_count: number;
  questions: QuizQuestion[];
};

export type GradeResult = {
  attempt_id: string;
  question_id: string;
  user_answer: string;
  correct: boolean;
  score: number;
  feedback: string;
  graded_by: string;
  source: string;
  evidence_chunk_ids: string[];
  /** Resolved citations when the API provides them; empty otherwise. */
  evidence: Citation[];
  concept_id: string | null;
  concept_name: string | null;
  mastery_before: number | null;
  mastery_after: number | null;
  /** Raw correct option (index or letter) as returned by the API. */
  correct_option: string | null;
  correct_option_text: string | null;
  reference_answer: string | null;
  explanation: string;
  model: string | null;
  usage: TokenUsage | null;
  created_at: string;
};

/** FSRS learner rating posted to the review endpoint: 1 Again … 4 Easy. */
export type ReviewRating = 1 | 2 | 3 | 4;

/** FSRS state: integer 1 Learning / 2 Review / 3 Relearning, or a label. */
export type FlashcardState = number | string;

export type Flashcard = {
  id: string;
  notebook_id: string;
  concept_id: string | null;
  concept_name: string | null;
  front: string;
  back: string;
  evidence_chunk_ids: string[];
  state: FlashcardState;
  step: number | null;
  stability: number | null;
  difficulty: number | null;
  due_at: string;
  last_review_at: string | null;
  reps: number;
  lapses: number;
  created_at: string;
  due: boolean;
};

export type FlashcardList = {
  cards: Flashcard[];
  due_count: number;
  total_count: number;
};

export type ReviewResult = {
  flashcard: Flashcard;
  interval_days: number;
  due_count: number;
  total_count: number;
};

export type ConceptProgress = {
  concept_id: string;
  name: string;
  /** 0..1 */
  mastery: number;
  attempt_count: number;
  correct_count: number;
  last_attempt_at: string | null;
  due_cards: number;
};

export type AttemptSummary = {
  attempt_id: string;
  question_id: string;
  quiz_id: string;
  quiz_title: string;
  question_prompt: string;
  user_answer: string;
  correct: boolean;
  score: number;
  graded_by: string;
  source: string;
  created_at: string;
};

export type ProgressResponse = {
  due_cards: number;
  total_cards: number;
  quiz_count: number;
  attempt_count: number;
  correct_count: number;
  /** 0..1, or null when nothing has been attempted yet. */
  accuracy: number | null;
  concepts: ConceptProgress[];
  recent_attempts: AttemptSummary[];
};

export type NoteCitation = {
  chunk_id: string;
  source_id: string;
  source_title: string;
  heading: string | null;
  ordinal: number;
  snippet: string;
};

export type Note = {
  id: string;
  content: string;
  evidence_chunk_ids: string[];
  citations: NoteCitation[];
  created_by: string;
  run_id: string | null;
  created_at: string;
};

export type NotesResponse = {
  notes: Note[];
};

export type AgentRunStatus = "completed" | "refused" | "budget_exceeded" | "invalid_output" | "error" | string;

export type AgentResultKind =
  | "grounded_answer"
  | "study_action"
  | "study_status"
  | "insufficient_evidence"
  | string;

export type AgentRunSummary = {
  id: string;
  notebook_id: string;
  conversation_id: string | null;
  status: AgentRunStatus;
  result_kind: AgentResultKind | null;
  model: string | null;
  prompt_version: string | null;
  started_at: string;
  finished_at: string | null;
  step_count: number;
  tool_call_count: number;
  input_tokens: number;
  output_tokens: number;
  latency_ms: number | null;
  /** null when no price table is configured. */
  cost_usd: number | null;
  error_code: string | null;
};

export type AgentRunStep = {
  id: string;
  step_index: number;
  kind: string;
  tool_call_id: string | null;
  latency_ms: number | null;
  input_tokens: number | null;
  output_tokens: number | null;
  payload: unknown;
  created_at: string;
};

export type AgentToolCall = {
  id: string;
  step_index: number;
  tool_name: string;
  arguments: unknown;
  status: string;
  result_summary: unknown;
  error_code: string | null;
  side_effect: unknown;
  latency_ms: number | null;
  created_at: string;
};

export type AgentRunDetail = AgentRunSummary & {
  error_message: string | null;
  steps: AgentRunStep[];
  tool_calls: AgentToolCall[];
};

export type AgentRunsResponse = {
  runs: AgentRunSummary[];
};

export type AgentChatResponse = {
  conversation_id: string;
  run_id: string;
  status: AgentRunStatus;
  result_kind: AgentResultKind | null;
  user_message: ChatMessage;
  assistant_message: ChatMessage;
  run: AgentRunSummary;
};

/* M2 server-action state shapes. */

export type GenerateState = { error: string | null };

export type GradeState = { ok: true; result: GradeResult } | { ok: false; error: string };

export type ReviewState = { ok: true; result: ReviewResult } | { ok: false; error: string };

export type AgentChatState = { ok: true; response: AgentChatResponse } | { ok: false; error: string };
