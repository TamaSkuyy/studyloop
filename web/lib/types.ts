/**
 * StudyLoop M1 API contract types.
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
