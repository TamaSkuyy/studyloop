/**
 * Presentation helpers shared by server and client components.
 * Pure formatting only: no API access, no secrets, no browser globals.
 */

import type { ProviderInfo, SourceKindValue, SourceStatus } from "@/lib/types";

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

/** The demo provider runs without an API key: answers are extractive. */
export function isDemoProvider(provider: ProviderInfo | null | undefined): boolean {
  return provider?.name === "demo";
}

/** Short note for the workspace header provider stamp. */
export function providerHeaderNote(provider: ProviderInfo | null | undefined): string {
  if (!provider) {
    return "";
  }
  if (isDemoProvider(provider)) {
    return "Demo provider · extractive answers · citations validated";
  }
  return `${provider.name} · ${provider.chat_model}`;
}

/** Stamp label for the provider, shown next to the notebook title. */
export function providerStampLabel(provider: ProviderInfo | null | undefined): string {
  if (!provider) {
    return "Provider unknown";
  }
  return isDemoProvider(provider) ? "Demo provider" : provider.name;
}

/** One-line provider note shown under answers once provider info is available. */
export function providerNote(provider: ProviderInfo | null | undefined): string {
  if (!provider) {
    return "";
  }
  if (isDemoProvider(provider)) {
    return "Demo provider (no API key): extractive answers; citations are still validated.";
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
