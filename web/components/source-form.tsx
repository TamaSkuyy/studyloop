"use client";

import { useRef, useState, useTransition } from "react";
import type { ChangeEvent, FormEvent } from "react";
import { useRouter } from "next/navigation";

import { addSourceAction } from "@/app/actions";
import { FormError, FormNotice } from "@/components/form-message";
import { formatBytes } from "@/lib/format";
import type { AddSourceState, SourceKind } from "@/lib/types";

const MAX_FILE_BYTES = 1024 * 1024;
const MAX_CONTENT_CHARS = 1_000_000;
const ACCEPTED_EXTENSIONS = [".md", ".markdown", ".txt"];
const INITIAL_STATE: AddSourceState = { ok: false, error: "" };

function titleFromFilename(name: string): string {
  const withoutExtension = name.replace(/\.[^.]+$/, "");
  const cleaned = withoutExtension.replace(/[_-]+/g, " ").trim();
  return cleaned || name;
}

/**
 * Add-source form. Text kinds take a title and content (pasted or read from a
 * Markdown/text file in the browser); the URL kind takes a URL and an optional
 * title. Ingestion failures come back on the created source and stay visible.
 */
export function SourceForm({ notebookId }: { notebookId: string }) {
  const router = useRouter();
  const [kind, setKind] = useState<SourceKind>("markdown");
  const [title, setTitle] = useState("");
  const [content, setContent] = useState("");
  const [url, setUrl] = useState("");
  const [loadedFileName, setLoadedFileName] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [pending, startTransition] = useTransition();
  const fileInputRef = useRef<HTMLInputElement>(null);

  function clearFeedback() {
    setError(null);
    setNotice(null);
  }

  function handleKindChange(event: ChangeEvent<HTMLSelectElement>) {
    setKind(event.target.value as SourceKind);
    clearFeedback();
  }

  async function handleFileChange(event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0];
    if (!file) {
      return;
    }
    clearFeedback();

    const lowerName = file.name.toLowerCase();
    if (!ACCEPTED_EXTENSIONS.some((extension) => lowerName.endsWith(extension))) {
      setError("Choose a Markdown (.md, .markdown) or plain text (.txt) file.");
      event.target.value = "";
      return;
    }
    if (file.size > MAX_FILE_BYTES) {
      setError(
        `That file is ${formatBytes(file.size)}. Choose a file of 1 MB or smaller, or paste the text instead.`,
      );
      event.target.value = "";
      return;
    }

    try {
      const text = await file.text();
      setContent(text);
      setTitle((current) => (current.trim() ? current : titleFromFilename(file.name)));
      setLoadedFileName(file.name);
      setNotice(`Loaded ${file.name} (${formatBytes(file.size)}).`);
    } catch {
      setError("Could not read that file. Try again or paste the content instead.");
      event.target.value = "";
    }
  }

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (pending) {
      return;
    }
    clearFeedback();

    const cleanTitle = title.trim();
    const cleanUrl = url.trim();

    if (kind === "url") {
      if (!cleanUrl) {
        setError("Enter a URL to add as a source.");
        return;
      }
    } else {
      if (!cleanTitle) {
        setError("Give the source a title, or load a file to fill it from the filename.");
        return;
      }
      if (!content.trim()) {
        setError("Add source content or load a Markdown or text file.");
        return;
      }
      if (content.length > MAX_CONTENT_CHARS) {
        setError(
          "Source content is too long for the API. Keep it under 1,000,000 characters.",
        );
        return;
      }
    }

    const formData = new FormData();
    formData.set("notebookId", notebookId);
    formData.set("kind", kind);
    formData.set("title", cleanTitle);
    if (kind === "url") {
      formData.set("url", cleanUrl);
    } else {
      formData.set("content", content);
      formData.set("origin", loadedFileName ?? "Pasted in StudyLoop");
    }

    startTransition(async () => {
      try {
        const result = await addSourceAction(INITIAL_STATE, formData);
        if (!result.ok) {
          setError(result.error || "Could not add the source. Try again.");
          return;
        }

        const source = result.source;
        router.refresh();

        if (source.status === "failed") {
          // Keep the fields so the text can be edited and retried; the failed
          // source is already in the refreshed list with its own error.
          setError(
            `Ingestion failed: ${source.error ?? "The source could not be processed."}`,
          );
          return;
        }

        setTitle("");
        setContent("");
        setUrl("");
        setLoadedFileName(null);
        if (fileInputRef.current) {
          fileInputRef.current.value = "";
        }
        setNotice(`Source added: ${source.title}.`);
      } catch {
        setError("Could not add the source. The request did not complete. Try again.");
      }
    });
  }

  return (
    <form
      className="stack-form source-form"
      onSubmit={handleSubmit}
      aria-label="Add a source"
      noValidate
    >
      <div className="field">
        <label htmlFor="source-kind">Source kind</label>
        <select
          id="source-kind"
          name="kind"
          value={kind}
          onChange={handleKindChange}
          disabled={pending}
        >
          <option value="markdown">Markdown</option>
          <option value="text">Plain text</option>
          <option value="url">URL</option>
        </select>
      </div>

      {kind === "url" ? (
        <>
          <div className="field">
            <label htmlFor="source-url">URL</label>
            <input
              id="source-url"
              name="url"
              type="url"
              inputMode="url"
              value={url}
              onChange={(event) => setUrl(event.target.value)}
              placeholder="https://example.com/article"
              autoComplete="off"
              disabled={pending}
              aria-describedby="source-url-hint"
            />
            <p className="field-hint" id="source-url-hint">
              StudyLoop fetches public pages; private or non-HTTP URLs are rejected.
            </p>
          </div>
          <div className="field">
            <label htmlFor="source-title">
              Title <span className="label-optional">(optional)</span>
            </label>
            <input
              id="source-title"
              name="title"
              type="text"
              value={title}
              onChange={(event) => setTitle(event.target.value)}
              maxLength={200}
              placeholder="Defaults to the page title or host"
              autoComplete="off"
              disabled={pending}
            />
          </div>
        </>
      ) : (
        <>
          <div className="field">
            <label htmlFor="source-file">
              Load from file <span className="label-optional">(optional)</span>
            </label>
            <input
              ref={fileInputRef}
              id="source-file"
              name="file"
              type="file"
              accept=".md,.markdown,.txt,text/markdown,text/plain"
              onChange={handleFileChange}
              disabled={pending}
              aria-describedby="source-file-hint"
            />
            <p className="field-hint" id="source-file-hint">
              Markdown (.md, .markdown) or plain text (.txt), up to 1 MB. The file is read in
              this browser and its text fills the content field below.
            </p>
          </div>
          <div className="field">
            <label htmlFor="source-title">Title</label>
            <input
              id="source-title"
              name="title"
              type="text"
              value={title}
              onChange={(event) => setTitle(event.target.value)}
              required
              maxLength={200}
              placeholder="e.g. Lecture 3 notes"
              autoComplete="off"
              disabled={pending}
            />
          </div>
          <div className="field">
            <label htmlFor="source-content">Content</label>
            <textarea
              id="source-content"
              name="content"
              rows={7}
              value={content}
              onChange={(event) => setContent(event.target.value)}
              placeholder="Paste Markdown or plain text here, or load a file above."
              required
              disabled={pending}
              aria-describedby="source-content-hint"
            />
            <p className="field-hint" id="source-content-hint">
              Loaded from a file? You can edit the text before adding it.
            </p>
          </div>
        </>
      )}

      <FormError message={error} />
      {notice ? <FormNotice message={notice} /> : null}

      <div className="form-actions">
        <button className="button button-primary" type="submit" disabled={pending}>
          {pending ? "Adding source…" : "Add source"}
        </button>
      </div>
    </form>
  );
}
