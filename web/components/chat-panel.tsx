"use client";

import { useEffect, useRef, useState, useTransition } from "react";
import type { FormEvent, KeyboardEvent } from "react";

import { askAction } from "@/app/actions";
import { AnswerContent } from "@/components/answer-content";
import { FormError } from "@/components/form-message";
import { providerNote } from "@/lib/format";
import type { AskState, ChatResponse, ProviderInfo } from "@/lib/types";

type Turn = {
  key: string;
  question: string;
  response: ChatResponse;
};

const INITIAL_STATE: AskState = { ok: false, error: "" };

/**
 * Grounded chat client. Keeps the thread and conversation id in component
 * state, calls the ask server action, and renders validated citations only.
 */
export function ChatPanel({
  notebookId,
  provider: initialProvider,
}: {
  notebookId: string;
  provider: ProviderInfo | null;
}) {
  const [turns, setTurns] = useState<Turn[]>([]);
  const [question, setQuestion] = useState("");
  const [conversationId, setConversationId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [status, setStatus] = useState("");
  const [pending, startTransition] = useTransition();
  const formRef = useRef<HTMLFormElement>(null);
  const lastTurnRef = useRef<HTMLElement>(null);

  const questionId = "ask-question";
  const hintId = "ask-question-hint";

  const latestProvider =
    turns.length > 0 ? turns[turns.length - 1].response.provider : initialProvider;
  const note = providerNote(latestProvider);

  useEffect(() => {
    if (turns.length > 0) {
      lastTurnRef.current?.scrollIntoView({ block: "nearest" });
    }
  }, [turns.length]);

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const trimmed = question.trim();
    if (!trimmed || pending) {
      return;
    }

    const formData = new FormData();
    formData.set("notebookId", notebookId);
    formData.set("query", trimmed);
    if (conversationId) {
      formData.set("conversationId", conversationId);
    }

    setError(null);
    setStatus("Asking…");

    startTransition(async () => {
      try {
        const result = await askAction(INITIAL_STATE, formData);
        if (!result.ok) {
          setError(result.error || "Could not get an answer. Try again.");
          setStatus("The question could not be answered.");
          return;
        }

        const assistant = result.assistant_message;
        setConversationId(result.conversation_id);
        setTurns((current) => [
          ...current,
          {
            key: `${result.conversation_id}:${assistant.id}`,
            question: result.user_message.content.trim() || trimmed,
            response: result,
          },
        ]);
        setQuestion("");
        if (assistant.insufficient_evidence) {
          setStatus("Answer ready: insufficient evidence to answer the question. No citations.");
        } else {
          const count = assistant.citations.length;
          setStatus(`Answer ready with ${count} ${count === 1 ? "citation" : "citations"}.`);
        }
      } catch {
        setError("Could not get an answer. The request did not complete. Try again.");
        setStatus("The question could not be answered.");
      }
    });
  }

  function handleKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
      event.preventDefault();
      formRef.current?.requestSubmit();
    }
  }

  function startNewConversation() {
    setTurns([]);
    setConversationId(null);
    setError(null);
    setQuestion("");
    setStatus("Started a new conversation.");
  }

  const canAsk = !pending && question.trim().length > 0;

  return (
    <div className="chat-panel" aria-busy={pending}>
      {note ? <p className="provider-note">{note}</p> : null}

      {turns.length > 0 ? (
        <div className="chat-toolbar">
          <p className="chat-toolbar-label">
            {turns.length} {turns.length === 1 ? "exchange" : "exchanges"} in this conversation
          </p>
          <button
            type="button"
            className="button button-quiet button-small"
            onClick={startNewConversation}
            disabled={pending}
          >
            New conversation
          </button>
        </div>
      ) : null}

      <div className="chat-thread" aria-label="Conversation">
        {turns.length === 0 ? (
          <div className="empty-state chat-empty">
            <p className="empty-body">
              Ask a question about your sources. Answers cite the exact chunks used; if the
              sources do not contain the answer, StudyLoop refuses.
            </p>
          </div>
        ) : (
          turns.map((turn, index) => (
            <article
              key={turn.key}
              className="turn"
              ref={index === turns.length - 1 ? lastTurnRef : undefined}
            >
              <div className="turn-question">
                <p className="turn-role">You asked</p>
                <p className="turn-question-text">{turn.question}</p>
              </div>
              <div className="turn-answer">
                <p className="turn-role">StudyLoop</p>
                <AnswerContent turnIndex={index} message={turn.response.assistant_message} />
                <p className="turn-meta">
                  <span>
                    {turn.response.retrieval.retrieved_count}{" "}
                    {turn.response.retrieval.retrieved_count === 1 ? "chunk" : "chunks"} retrieved
                    {" · "}
                    {turn.response.retrieval.mode}
                  </span>
                  <span className="meta-sep" aria-hidden="true">
                    ·
                  </span>
                  <span>
                    {turn.response.provider.name === "demo"
                      ? "Local provider"
                      : turn.response.provider.chat_model}
                  </span>
                </p>
              </div>
            </article>
          ))
        )}
      </div>

      <form
        ref={formRef}
        className="ask-form"
        onSubmit={handleSubmit}
        aria-label="Ask a question"
      >
        <div className="field">
          <label htmlFor={questionId}>Your question</label>
          <textarea
            id={questionId}
            name="query"
            rows={2}
            value={question}
            onChange={(event) => setQuestion(event.target.value)}
            onKeyDown={handleKeyDown}
            placeholder="e.g. What does the study say about retrieval practice?"
            disabled={pending}
            aria-describedby={hintId}
          />
          <p className="field-hint" id={hintId}>
            Enter asks · Shift+Enter adds a line. Answers use only the sources in this notebook.
          </p>
        </div>

        <FormError message={error} />

        <div className="form-actions ask-actions">
          <button className="button button-primary" type="submit" disabled={!canAsk}>
            {pending ? "Asking…" : "Ask"}
          </button>
          <p className="chat-status" role="status" aria-live="polite">
            {status}
          </p>
        </div>
      </form>
    </div>
  );
}
