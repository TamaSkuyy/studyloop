"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useRef, useState, useTransition } from "react";
import type { FormEvent, KeyboardEvent } from "react";

import { agentChatAction } from "@/app/study-actions";
import { AnswerContent } from "@/components/answer-content";
import { FormError } from "@/components/form-message";
import { Stamp } from "@/components/stamp";
import {
  agentStatus,
  assistantProviderNote,
  formatLatency,
  formatTokenTotal,
  resultKindLabel,
} from "@/lib/format";
import type { AgentChatResponse, AgentChatState, ProviderInfo } from "@/lib/types";

const INITIAL_STATE: AgentChatState = { ok: false, error: "" };

const SUGGESTIONS = [
  "Quiz me on this notebook",
  "What should I review?",
  "Plan a 20-minute session",
  "Make flashcards from my sources",
  "Write a note on the key ideas",
] as const;

type Turn = {
  key: string;
  question: string;
  response: AgentChatResponse;
};

/**
 * Study-assistant chat client. Each message runs one server-side agent run;
 * the thread renders the assistant message (with inline citations resolved to
 * the run's validated citations), a status badge, and a trace link. Nothing
 * here rates flashcards or changes mastery — the agent's tools do that through
 * the API, and the UI only displays what the API recorded.
 */
export function AgentChat({
  notebookId,
  provider,
}: {
  notebookId: string;
  provider: ProviderInfo | null;
}) {
  const router = useRouter();
  const [turns, setTurns] = useState<Turn[]>([]);
  const [message, setMessage] = useState("");
  const [conversationId, setConversationId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [status, setStatus] = useState("");
  const [pending, startTransition] = useTransition();
  const formRef = useRef<HTMLFormElement>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const lastTurnRef = useRef<HTMLElement>(null);

  const base = `/notebooks/${encodeURIComponent(notebookId)}?tab=assistant`;
  const inputId = "agent-message";
  const hintId = "agent-message-hint";
  const note = assistantProviderNote(provider);

  useEffect(() => {
    if (turns.length > 0) {
      lastTurnRef.current?.scrollIntoView({ block: "nearest" });
    }
  }, [turns.length]);

  function submitMessage(raw: string) {
    const trimmed = raw.trim();
    if (!trimmed || pending) {
      return;
    }
    const formData = new FormData();
    formData.set("notebookId", notebookId);
    formData.set("message", trimmed);
    if (conversationId) {
      formData.set("conversationId", conversationId);
    }

    setError(null);
    setStatus("The study assistant is working…");

    startTransition(async () => {
      try {
        const outcome = await agentChatAction(INITIAL_STATE, formData);
        if (!outcome.ok) {
          setError(outcome.error || "The study assistant did not respond. Try again.");
          setStatus("The request could not be completed.");
          return;
        }
        const response = outcome.response;
        const badge = agentStatus(response.status);
        setTurns((current) => [
          ...current,
          {
            key: response.run_id,
            question: response.user_message.content.trim() || trimmed,
            response,
          },
        ]);
        setConversationId(response.conversation_id);
        setMessage("");
        setStatus(`${badge.label}: ${resultKindLabel(response.result_kind)}. Run recorded.`);
        // Open the recorded run's trace below the assistant while keeping the
        // thread state in this client component.
        router.replace(
          `${base}&run=${encodeURIComponent(response.run_id)}#run-trace`,
          { scroll: false },
        );
      } catch {
        setError("The study assistant did not respond. The request did not complete. Try again.");
        setStatus("The request could not be completed.");
      }
    });
  }

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    submitMessage(message);
  }

  function handleKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
      event.preventDefault();
      formRef.current?.requestSubmit();
    }
  }

  function useSuggestion(suggestion: string) {
    setMessage(suggestion);
    setError(null);
    inputRef.current?.focus();
  }

  function startNewConversation() {
    setTurns([]);
    setConversationId(null);
    setError(null);
    setMessage("");
    setStatus("Started a new conversation.");
    router.replace(base, { scroll: false });
    inputRef.current?.focus();
  }

  const canSend = !pending && message.trim().length > 0;

  return (
    <div className="chat-panel agent-chat" aria-busy={pending}>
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

      <div className="chat-thread" aria-label="Study assistant conversation">
        {turns.length === 0 ? (
          <div className="empty-state chat-empty">
            <p className="empty-title">Ask about your sources, or direct your study</p>
            <p className="empty-body">
              The assistant can answer from your ready sources, create a quiz, make flashcards,
              write a note, or plan a review session. Each reply is one recorded run whose steps
              and tool calls you can inspect.
            </p>
            <p className="empty-body">
              It never rates flashcards or invents mastery: flashcard ratings and quiz attempts
              are recorded only when you submit them.
            </p>
          </div>
        ) : (
          turns.map((turn, index) => {
            const badge = agentStatus(turn.response.status);
            const run = turn.response.run;
            const traceHref = `${base}&run=${encodeURIComponent(run.id)}#run-trace`;
            return (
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
                  <p className="turn-role">StudyLoop assistant</p>
                  <AnswerContent
                    turnIndex={index}
                    message={turn.response.assistant_message}
                  />
                  <div className="run-badges">
                    <Stamp tone={badge.tone}>{badge.label}</Stamp>
                    <span className="run-kind">{resultKindLabel(turn.response.result_kind)}</span>
                    {run.error_code ? (
                      <code className="run-error-code">{run.error_code}</code>
                    ) : null}
                  </div>
                  {turn.response.result_kind === "study_action" ? (
                    <p className="turn-note">
                      Study action recorded. Check Quizzes, Review, or Progress for the change; the
                      run trace shows each tool call and its side effect.
                    </p>
                  ) : null}
                  <p className="turn-meta run-meta">
                    <span>
                      Run <code title={run.id}>{run.id.slice(0, 8)}…</code>
                    </span>
                    <span className="meta-sep" aria-hidden="true">
                      ·
                    </span>
                    <span>
                      {run.step_count} {run.step_count === 1 ? "step" : "steps"} ·{" "}
                      {run.tool_call_count}{" "}
                      {run.tool_call_count === 1 ? "tool call" : "tool calls"}
                    </span>
                    <span className="meta-sep" aria-hidden="true">
                      ·
                    </span>
                    <span>
                      {formatTokenTotal(run.input_tokens, run.output_tokens)} ·{" "}
                      {formatLatency(run.latency_ms)}
                    </span>
                    <span className="meta-sep" aria-hidden="true">
                      ·
                    </span>
                    <Link className="inline-link" href={traceHref}>
                      View run trace
                    </Link>
                  </p>
                </div>
              </article>
            );
          })
        )}
      </div>

      <div className="prompt-chips" role="group" aria-label="Suggested prompts">
        <span className="prompt-chips-label">Try</span>
        {SUGGESTIONS.map((suggestion) => (
          <button
            key={suggestion}
            type="button"
            className="prompt-chip"
            onClick={() => useSuggestion(suggestion)}
            disabled={pending}
          >
            {suggestion}
          </button>
        ))}
      </div>

      <form
        ref={formRef}
        className="ask-form"
        onSubmit={handleSubmit}
        aria-label="Message the study assistant"
      >
        <div className="field">
          <label htmlFor={inputId}>Message the study assistant</label>
          <textarea
            ref={inputRef}
            id={inputId}
            name="message"
            rows={3}
            value={message}
            onChange={(event) => setMessage(event.target.value)}
            onKeyDown={handleKeyDown}
            readOnly={pending}
            placeholder="Ask about your sources, or ask StudyLoop to create a quiz, make flashcards, plan a review, or write a note…"
            aria-describedby={hintId}
          />
          <p className="field-hint" id={hintId}>
            Enter sends · Shift+Enter adds a line. Requests can create quizzes, flashcards, notes,
            and review plans; answers are grounded in this notebook&apos;s sources.
          </p>
        </div>

        <FormError message={error} />

        <div className="form-actions ask-actions">
          <button className="button button-primary" type="submit" disabled={!canSend}>
            {pending ? "Working…" : "Send"}
          </button>
          <p className="chat-status" role="status" aria-live="polite">
            {status}
          </p>
        </div>
      </form>
    </div>
  );
}
