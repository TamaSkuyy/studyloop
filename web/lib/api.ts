/**
 * Server-side StudyLoop API client.
 *
 * Reads API_URL and is imported only by server components and server actions.
 * Never import this module (as a value) from a "use client" module: browser
 * code talks to Next.js server actions, which talk to the API. Provider keys
 * live in the API environment and never reach this tier or the browser.
 *
 * M3: attaches `Authorization: Bearer <session token>` from the HttpOnly
 * cookie and forwards an incoming `X-Forwarded-For` (only when the API trusts
 * proxy headers, per its `TRUST_PROXY_HEADERS`), and maps 401/429 to friendly,
 * non-technical messages. Tokens are never logged or echoed.
 */

import { headers } from "next/headers";

import { getSessionToken } from "@/lib/session-cookie";
import type {
  AddSourceInput,
  ChatResponse,
  Meta,
  NotebookDetail,
  NotebookSummary,
  Source,
} from "@/lib/types";

export const API_URL = (process.env.API_URL ?? "http://127.0.0.1:8100").replace(/\/+$/, "");

/** Metadata reads, list/create, and notebook detail. */
const READ_TIMEOUT_MS = 10_000;
/** Synchronous ingestion, grounded chat, and M2 generation/grading/agent runs. */
export const LONG_TIMEOUT_MS = 120_000;

const MAX_ERROR_MESSAGE_LENGTH = 600;

export class ApiError extends Error {
  /** HTTP status from the API, or 0 when no response arrived (network/timeout). */
  readonly status: number;
  /** Parsed `Retry-After` seconds on a 429, when the API supplied one. */
  readonly retryAfterSeconds: number | null;

  constructor(message: string, status: number, retryAfterSeconds: number | null = null) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.retryAfterSeconds = retryAfterSeconds;
  }
}

type RequestOptions = {
  method?: "GET" | "POST";
  body?: unknown;
  timeoutMs?: number;
  /** Attach the session bearer token (default true). Login passes false. */
  auth?: boolean;
};

function trimMessage(text: string): string {
  const clean = text.trim();
  return clean.length > MAX_ERROR_MESSAGE_LENGTH
    ? `${clean.slice(0, MAX_ERROR_MESSAGE_LENGTH - 1)}…`
    : clean;
}

/**
 * Normalize an API error payload into a readable message.
 * Handles FastAPI's `{detail: "..."}` and validation arrays (`[{msg: "..."}]`)
 * without ever surfacing stack traces, request headers, or credentials.
 */
function errorMessage(
  payload: unknown,
  status: number,
  retryAfterSeconds: number | null = null,
): string {
  // M3: auth/rate-limit failures get plain-language guidance first. The login
  // action overrides these with code-specific copy for /api/auth/login.
  if (status === 401) {
    return "Your session is missing or has expired. Sign in again to continue.";
  }
  if (status === 429) {
    return retryAfterSeconds !== null && retryAfterSeconds > 0
      ? `Too many requests right now. Try again in ${retryAfterSeconds} seconds.`
      : "Too many requests right now. Wait a moment and try again.";
  }

  const detail =
    payload && typeof payload === "object" && !Array.isArray(payload)
      ? (payload as { detail?: unknown }).detail
      : undefined;

  if (typeof detail === "string" && detail.trim()) {
    return trimMessage(detail);
  }
  if (Array.isArray(detail)) {
    const first: unknown = detail[0];
    if (first && typeof first === "object" && !Array.isArray(first)) {
      const msg = (first as { msg?: unknown }).msg;
      if (typeof msg === "string" && msg.trim()) {
        return trimMessage(msg);
      }
    }
    if (typeof first === "string" && first.trim()) {
      return trimMessage(first);
    }
  }
  if (detail && typeof detail === "object" && !Array.isArray(detail)) {
    const msg = (detail as { message?: unknown }).message;
    if (typeof msg === "string" && msg.trim()) {
      return trimMessage(msg);
    }
  }

  switch (status) {
    case 404:
      return "The requested item was not found.";
    case 413:
      return "The source is too large for the API to accept.";
    case 422:
      return "The API rejected the request as invalid.";
    case 502:
    case 503:
    case 504:
      return `The API could not complete the request (HTTP ${status}). Check the provider configuration and the API logs, then retry.`;
    default:
      if (status >= 500) {
        return `The API failed to handle the request (HTTP ${status}).`;
      }
      return `The API returned an error (HTTP ${status}).`;
  }
}

function retryAfterFrom(response: Response): number | null {
  const raw = response.headers.get("retry-after");
  if (!raw) {
    return null;
  }
  const seconds = Number(raw);
  if (!Number.isFinite(seconds) || seconds <= 0) {
    return null;
  }
  return Math.ceil(seconds);
}

/**
 * Read the incoming request's `X-Forwarded-For`, if any, so the API's
 * per-client rate limits see the real client when the web tier is behind a
 * proxy. The API ignores the header unless `TRUST_PROXY_HEADERS=true`.
 */
async function incomingForwardedFor(): Promise<string | null> {
  try {
    const store = await headers();
    const raw = store.get("x-forwarded-for");
    if (!raw) {
      return null;
    }
    const cleaned = raw.replace(/[\r\n]+/g, " ").trim();
    return cleaned.length > 0 ? cleaned : null;
  } catch {
    // Called outside a request scope: no forwarding header is available.
    return null;
  }
}

export async function request<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const { method = "GET", body, timeoutMs = READ_TIMEOUT_MS, auth = true } = options;

  const token = auth ? await getSessionToken() : null;
  const forwardedFor = await incomingForwardedFor();
  const requestHeaders: Record<string, string> = {
    Accept: "application/json",
    ...(body === undefined ? {} : { "Content-Type": "application/json" }),
    ...(token ? { Authorization: `Bearer ${token}` } : {}),
    ...(forwardedFor ? { "X-Forwarded-For": forwardedFor } : {}),
  };

  let response: Response;
  try {
    response = await fetch(`${API_URL}${path}`, {
      method,
      cache: "no-store",
      headers: requestHeaders,
      body: body === undefined ? undefined : JSON.stringify(body),
      signal: AbortSignal.timeout(timeoutMs),
    });
  } catch (error) {
    const name = error instanceof Error ? error.name : "";
    if (name === "TimeoutError" || name === "AbortError") {
      throw new ApiError(
        `The API did not respond within ${Math.round(timeoutMs / 1000)} seconds.`,
        0,
      );
    }
    throw new ApiError(
      "Could not reach the API service. Check that it is running, then try again.",
      0,
    );
  }

  const raw = await response.text().catch(() => "");
  let payload: unknown = undefined;
  if (raw.length > 0) {
    try {
      payload = JSON.parse(raw);
    } catch {
      payload = undefined;
    }
  }

  if (!response.ok) {
    const retryAfterSeconds = response.status === 429 ? retryAfterFrom(response) : null;
    throw new ApiError(
      errorMessage(payload, response.status, retryAfterSeconds),
      response.status,
      retryAfterSeconds,
    );
  }
  if (payload === undefined || payload === null) {
    throw new ApiError("The API returned an unexpected response.", 502);
  }
  return payload as T;
}

export function asRecord(payload: unknown, what: string): Record<string, unknown> {
  if (!payload || typeof payload !== "object" || Array.isArray(payload)) {
    throw new ApiError(`The API returned an unexpected ${what} response.`, 502);
  }
  return payload as Record<string, unknown>;
}

export async function getMeta(): Promise<Meta> {
  const payload = asRecord(await request<unknown>("/api/meta"), "meta");
  return payload as unknown as Meta;
}

export async function listNotebooks(): Promise<NotebookSummary[]> {
  const payload = asRecord(await request<unknown>("/api/notebooks"), "notebook list");
  if (!Array.isArray(payload.notebooks)) {
    throw new ApiError("The API returned an unexpected notebook list.", 502);
  }
  return payload.notebooks as NotebookSummary[];
}

export async function createNotebook(title: string): Promise<NotebookSummary> {
  const payload = asRecord(
    await request<unknown>("/api/notebooks", { method: "POST", body: { title } }),
    "notebook",
  );
  return payload as unknown as NotebookSummary;
}

export async function getNotebook(id: string): Promise<NotebookDetail> {
  const payload = asRecord(
    await request<unknown>(`/api/notebooks/${encodeURIComponent(id)}`),
    "notebook",
  );
  if (!Array.isArray(payload.sources)) {
    throw new ApiError("The API returned an unexpected notebook response.", 502);
  }
  return payload as unknown as NotebookDetail;
}

export async function addSource(notebookId: string, input: AddSourceInput): Promise<Source> {
  const payload = asRecord(
    await request<unknown>(`/api/notebooks/${encodeURIComponent(notebookId)}/sources`, {
      method: "POST",
      body: input,
      timeoutMs: LONG_TIMEOUT_MS,
    }),
    "source",
  );
  return payload as unknown as Source;
}

export async function askQuestion(
  notebookId: string,
  query: string,
  conversationId?: string,
): Promise<ChatResponse> {
  const body: { query: string; conversation_id?: string } = { query };
  if (conversationId) {
    body.conversation_id = conversationId;
  }
  const payload = asRecord(
    await request<unknown>(`/api/notebooks/${encodeURIComponent(notebookId)}/chat`, {
      method: "POST",
      body,
      timeoutMs: LONG_TIMEOUT_MS,
    }),
    "chat",
  );
  return payload as unknown as ChatResponse;
}
