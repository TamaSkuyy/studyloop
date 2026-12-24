/**
 * Presentation helpers shared by server and client components.
 * Pure formatting only: no API access, no secrets, no browser globals.
 */

import type {
  AgentResultKind,
  AgentRunStatus,
  FlashcardState,
  ProviderInfo,
  SourceKindValue,
  SourceStatus,
} from "@/lib/types";

export type StampTone = "ok" | "warn" | "error" | "neutral";

const DATE_FORMAT = new Intl.DateTimeFormat("en-US", {
  month: "short",
  day: "numeric",
  year: "numeric",
  timeZone: "UTC",
});

/** Format an API timestamp deterministically so server and client markup match. */
export function formatDate(iso: string | null | undefined): string {
  if (!iso) {
    return "—";
  }
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) {
    return "—";
  }
  return DATE_FORMAT.format(date);
}

export function formatBytes(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes < 0) {
    return "0 B";
  }
  if (bytes < 1024) {
    return `${bytes} B`;
  }
  const units = ["KB", "MB", "GB"];
  let value = bytes / 1024;
  let unit = 0;
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024;
    unit += 1;
  }
  const rounded = value >= 10 ? Math.round(value) : Number(value.toFixed(1));
  return `${rounded} ${units[unit]}`;
}

/** The built-in provider runs without an API key: answers are extractive. */
export function isDemoProvider(provider: ProviderInfo | null | undefined): boolean {
  return provider?.name === "demo";
}

/** Short note for the workspace header provider stamp. */
export function providerHeaderNote(provider: ProviderInfo | null | undefined): string {
  if (!provider) {
    return "";
  }
  if (isDemoProvider(provider)) {
    return "Local extractive provider · citations validated";
  }
  return `${provider.name} · ${provider.chat_model}`;
}

/** Stamp label for the provider, shown next to the notebook title. */
export function providerStampLabel(provider: ProviderInfo | null | undefined): string {
  if (!provider) {
    return "Provider unknown";
  }
  return isDemoProvider(provider) ? "Local provider" : provider.name;
}

/** One-line provider note shown under answers once provider info is available. */
export function providerNote(provider: ProviderInfo | null | undefined): string {
  if (!provider) {
    return "";
  }
  if (isDemoProvider(provider)) {
    return "Local provider (no API key): extractive answers; citations are still validated.";
  }
  return `Live model: ${provider.chat_model} (${provider.name})`;
}

const KIND_LABELS: Record<SourceKindValue, string> = {
  markdown: "Markdown",
  md: "Markdown",
  text: "Plain text",
  txt: "Plain text",
  url: "URL",
};

export function kindLabel(kind: SourceKindValue | string): string {
  return KIND_LABELS[kind as SourceKindValue] ?? kind;
}

export function sourceStatus(status: SourceStatus | string): {
  label: string;
  tone: StampTone;
} {
  switch (status) {
    case "ready":
      return { label: "Ready", tone: "ok" };
    case "failed":
      return { label: "Failed", tone: "error" };
    case "processing":
      return { label: "Processing", tone: "warn" };
    case "pending":
      return { label: "Pending", tone: "warn" };
    default:
      return { label: String(status), tone: "neutral" };
  }
}

export function sourceReadiness(readyCount: number, totalCount: number): {
  label: string;
  tone: StampTone;
} {
  if (totalCount <= 0) {
    return { label: "No sources", tone: "neutral" };
  }
  const label = `${readyCount} / ${totalCount} ready`;
  return readyCount >= totalCount ? { label, tone: "ok" } : { label, tone: "warn" };
}

export function chunkLabel(count: number): string {
  return `${count} ${count === 1 ? "chunk" : "chunks"}`;
}

export function sourceLabel(count: number): string {
  return `${count} ${count === 1 ? "source" : "sources"}`;
}

export function notebookLabel(count: number): string {
  return `${count} ${count === 1 ? "notebook" : "notebooks"}`;
}

/* -------------------------------------------------------------------------- */
/* M2: Study workspace presentation helpers                                   */
/* -------------------------------------------------------------------------- */

const TIME_FORMAT = new Intl.DateTimeFormat("en-US", {
  month: "short",
  day: "numeric",
  hour: "2-digit",
  minute: "2-digit",
  hour12: false,
  timeZone: "UTC",
});

const NUMBER_FORMAT = new Intl.NumberFormat("en-US");

/** Timestamp with time of day, deterministic in UTC for SSR/client parity. */
export function formatDateTime(iso: string | null | undefined): string {
  if (!iso) {
    return "—";
  }
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) {
    return "—";
  }
  return `${TIME_FORMAT.format(date)} UTC`;
}

export function formatLatency(ms: number | null | undefined): string {
  if (ms === null || ms === undefined || !Number.isFinite(ms)) {
    return "—";
  }
  if (Math.abs(ms) < 1000) {
    return `${Math.round(ms)} ms`;
  }
  return `${(ms / 1000).toFixed(1)} s`;
}

export function formatInteger(value: number | null | undefined): string {
  if (value === null || value === undefined || !Number.isFinite(value)) {
    return "—";
  }
  return NUMBER_FORMAT.format(Math.round(value));
}

/** "1,234 in / 567 out" token split for run traces. */
export function formatTokenSplit(inputTokens: number, outputTokens: number): string {
  return `${formatInteger(inputTokens)} in / ${formatInteger(outputTokens)} out`;
}

/** Total tokens for compact run summaries. */
export function formatTokenTotal(inputTokens: number, outputTokens: number): string {
  return `${formatInteger(inputTokens + outputTokens)} tokens`;
}

/**
 * Run cost in USD only when the API reports one; otherwise the honest
 * "cost unavailable" phrase (spec §9). `cost_usd` is null when no price table
 * is configured, never a silently invented zero.
 */
export function formatCost(costUsd: number | null | undefined): string {
  if (costUsd === null || costUsd === undefined || !Number.isFinite(costUsd)) {
    return "cost unavailable — no price table";
  }
  return `$${costUsd >= 0.01 ? costUsd.toFixed(4) : costUsd.toFixed(6)}`;
}

/**
 * Configured USD caps/limits (daily spend cap, price table). Distinct from
 * `formatCost`, which reports measured spend and never invents a zero.
 */
export function formatUsdAmount(amountUsd: number | null | undefined): string {
  if (amountUsd === null || amountUsd === undefined || !Number.isFinite(amountUsd)) {
    return "—";
  }
  return `$${amountUsd >= 0.01 ? amountUsd.toFixed(2) : amountUsd.toFixed(4)}`;
}

/** Human window label for the observability dashboard (hours → "24 hours" / "7 days"). */
export function formatWindowHours(hours: number): string {
  if (!Number.isFinite(hours) || hours <= 0) {
    return "24 hours";
  }
  if (hours === 24) {
    return "24 hours";
  }
  if (hours % 24 === 0) {
    const days = Math.round(hours / 24);
    return `${days} ${days === 1 ? "day" : "days"}`;
  }
  return `${Math.round(hours)} hours`;
}

/** Clamp a 0..1 ratio to a whole-number percentage label. */
export function percentLabel(ratio: number | null | undefined): string {
  if (ratio === null || ratio === undefined || !Number.isFinite(ratio)) {
    return "Not assessed yet";
  }
  const clamped = Math.min(1, Math.max(0, ratio));
  return `${Math.round(clamped * 100)}%`;
}

/** Map a 0..1 ratio to a 0..100 integer for meters and progress bars. */
export function percentValue(ratio: number | null | undefined): number {
  if (ratio === null || ratio === undefined || !Number.isFinite(ratio)) {
    return 0;
  }
  return Math.round(Math.min(1, Math.max(0, ratio)) * 100);
}

export type DifficultyValue = "easy" | "medium" | "hard";

export function difficultyLabel(difficulty: string): string {
  switch (difficulty) {
    case "easy":
      return "Easy";
    case "medium":
      return "Medium";
    case "hard":
      return "Hard";
    default:
      return difficulty;
  }
}

export function questionKindLabel(kind: string): string {
  if (kind === "mcq") {
    return "Multiple choice";
  }
  if (kind === "short" || kind === "short_answer") {
    return "Short answer";
  }
  return kind;
}

/** Human label for how an attempt was graded (answer key, exact match, model). */
export function gradedByLabel(gradedBy: string): string {
  switch (gradedBy) {
    case "mcq":
      return "Answer key";
    case "exact":
      return "Exact match";
    case "model":
      return "Model grading";
    case "rubric":
      return "Rubric grading";
    default:
      return gradedBy || "Graded";
  }
}

/** "via assistant" marker for attempts produced by an agent tool call. */
export function attemptSourceLabel(source: string): string {
  if (source === "agent") {
    return "via study assistant";
  }
  return "";
}

/**
 * FSRS learner-state label. Storage states are 1 Learning / 2 Review /
 * 3 Relearning; a state-1 card the learner has never rated is shown as "New".
 */
export function cardStateLabel(state: FlashcardState, reps = 0): string {
  if (state === "new") {
    return "New";
  }
  if (state === 1 || state === "1" || state === "learning") {
    return reps === 0 ? "New" : "Learning";
  }
  if (state === 2 || state === "2" || state === "review") {
    return "Review";
  }
  if (state === 3 || state === "3" || state === "relearning") {
    return "Relearning";
  }
  return `State ${String(state)}`;
}

/** "in 3 days" / "in 1 day" / "due again today" for review feedback. */
export function formatInterval(days: number | null | undefined): string {
  if (days === null || days === undefined || !Number.isFinite(days)) {
    return "on the next schedule";
  }
  const rounded = Math.max(0, Math.round(days));
  if (rounded <= 0) {
    return "due again today";
  }
  return rounded === 1 ? "in 1 day" : `in ${rounded} days`;
}

export function agentStatus(status: AgentRunStatus): { label: string; tone: StampTone } {
  switch (status) {
    case "completed":
      return { label: "Completed", tone: "ok" };
    case "refused":
      return { label: "Refused", tone: "warn" };
    case "budget_exceeded":
      return { label: "Budget exceeded", tone: "warn" };
    case "invalid_output":
      return { label: "Invalid output", tone: "error" };
    case "error":
      return { label: "Error", tone: "error" };
    case "running":
      return { label: "Running", tone: "neutral" };
    default:
      return { label: String(status), tone: "neutral" };
  }
}

export function resultKindLabel(kind: AgentResultKind | null | undefined): string {
  switch (kind) {
    case "grounded_answer":
      return "Grounded answer";
    case "study_action":
      return "Study action";
    case "study_status":
      return "Study status";
    case "insufficient_evidence":
      return "Insufficient evidence";
    default:
      return kind ? String(kind) : "No result kind";
  }
}

/** Provider note for the study assistant (the local provider runs a deterministic policy). */
export function assistantProviderNote(provider: ProviderInfo | null | undefined): string {
  if (!provider) {
    return "";
  }
  if (isDemoProvider(provider)) {
    return "Local provider (no API key): the study assistant runs a deterministic policy through the same tools, trace, and citation checks as a live model.";
  }
  return `Live model: ${provider.chat_model} (${provider.name}). Every tool call and grading path is traced.`;
}
