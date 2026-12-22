import Link from "next/link";

/**
 * Notebook workspace section tabs (M2). Plain links so every tab has a
 * bookmarkable URL and works without client-side JavaScript. The Library tab
 * keeps the M1 sources + Ask workspace; the other tabs add the study loop.
 */

export const STUDY_TABS = [
  { key: "library", label: "Library" },
  { key: "quizzes", label: "Quizzes" },
  { key: "review", label: "Review" },
  { key: "progress", label: "Progress" },
  { key: "assistant", label: "Assistant" },
] as const;

export type StudyTab = (typeof STUDY_TABS)[number]["key"];

export function asStudyTab(value: string | null | undefined): StudyTab {
  const match = STUDY_TABS.find((tab) => tab.key === value);
  return match ? match.key : "library";
}

export function notebookTabHref(notebookId: string, tab: StudyTab): string {
  const base = `/notebooks/${encodeURIComponent(notebookId)}`;
  return tab === "library" ? base : `${base}?tab=${tab}`;
}

export function StudyTabs({
  notebookId,
  active,
}: {
  notebookId: string;
  active: StudyTab;
}) {
  return (
    <nav className="study-tabs" aria-label="Notebook sections">
      {STUDY_TABS.map((tab) => (
        <Link
          key={tab.key}
          href={notebookTabHref(notebookId, tab.key)}
          className="study-tab"
          aria-current={tab.key === active ? "page" : undefined}
        >
          {tab.label}
        </Link>
      ))}
    </nav>
  );
}
