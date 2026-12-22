"use server";

import { redirect } from "next/navigation";

import { ApiError, addSource, askQuestion, createNotebook } from "@/lib/api";
import type {
  AddSourceInput,
  AddSourceState,
  AskState,
  CreateNotebookState,
  NotebookSummary,
  Source,
} from "@/lib/types";

function readField(formData: FormData, name: string): string {
  const value = formData.get(name);
  return typeof value === "string" ? value : "";
}

function unexpectedError(action: string, error: unknown): void {
  // Log only the message: server logs must never carry secrets or full bodies.
  const message = error instanceof Error ? error.message : "unknown error";
  console.error(`${action} failed unexpectedly: ${message}`);
}

export async function createNotebookAction(
  _prevState: CreateNotebookState,
  formData: FormData,
): Promise<CreateNotebookState> {
  const title = readField(formData, "title").trim();
  if (!title) {
    return { error: "Enter a notebook title." };
  }

  let created: NotebookSummary;
  try {
    created = await createNotebook(title);
  } catch (error) {
    if (error instanceof ApiError) {
      return { error: error.message };
    }
    unexpectedError("createNotebookAction", error);
    return { error: "Could not create the notebook. Try again." };
  }

  // redirect() throws a control-flow signal: keep it outside the try/catch.
  redirect(`/notebooks/${encodeURIComponent(created.id)}`);
}

export async function addSourceAction(
  _prevState: AddSourceState,
  formData: FormData,
): Promise<AddSourceState> {
  const notebookId = readField(formData, "notebookId").trim();
  const kind = readField(formData, "kind").trim();
  const title = readField(formData, "title").trim();

  if (!notebookId) {
    return { ok: false, error: "Notebook not found. Reload the page and try again." };
  }

  let input: AddSourceInput;
  if (kind === "url") {
    const url = readField(formData, "url").trim();
    if (!url) {
      return { ok: false, error: "Enter a URL to add as a source." };
    }
    input = title ? { kind: "url", url, title } : { kind: "url", url };
  } else if (kind === "markdown" || kind === "text") {
    const content = readField(formData, "content");
    const origin = readField(formData, "origin").trim();
    if (!title) {
      return { ok: false, error: "Give the source a title." };
    }
    if (!content.trim()) {
      return { ok: false, error: "Add source content or load a Markdown or text file." };
    }
    input = origin ? { kind, title, content, origin } : { kind, title, content };
  } else {
    return { ok: false, error: "Choose a source kind: Markdown, plain text, or URL." };
  }

  let source: Source;
  try {
    source = await addSource(notebookId, input);
  } catch (error) {
    if (error instanceof ApiError) {
      return { ok: false, error: error.message };
    }
    unexpectedError("addSourceAction", error);
    return { ok: false, error: "Could not add the source. Try again." };
  }

  return { ok: true, source };
}

export async function askAction(_prevState: AskState, formData: FormData): Promise<AskState> {
  const notebookId = readField(formData, "notebookId").trim();
  const query = readField(formData, "query").trim();
  const conversationId = readField(formData, "conversationId").trim();

  if (!notebookId) {
    return { ok: false, error: "Notebook not found. Reload the page and try again." };
  }
  if (!query) {
    return { ok: false, error: "Enter a question to ask about your sources." };
  }

  try {
    const response = await askQuestion(notebookId, query, conversationId || undefined);
    return { ok: true, ...response };
  } catch (error) {
    if (error instanceof ApiError) {
      return { ok: false, error: error.message };
    }
    unexpectedError("askAction", error);
    return {
      ok: false,
      error: "Could not get an answer from the API. Try again in a moment.",
    };
  }
}
