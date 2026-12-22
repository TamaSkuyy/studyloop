import Link from "next/link";

/**
 * Brand masthead: carmine seal, serif wordmark, and the milestone stamp.
 * The wordmark links home so every page has one obvious way back to the library.
 */
export function Masthead({
  milestone = "M1 · Grounded Retrieval",
}: {
  milestone?: string;
}) {
  return (
    <header className="topbar">
      <Link className="brand" href="/" aria-label="StudyLoop home">
        <span className="brand-mark" aria-hidden="true">
          <svg viewBox="0 0 32 32" width="28" height="28">
            <rect className="brand-seal" width="32" height="32" rx="5" />
            <text className="brand-serif" x="16" y="22.5" textAnchor="middle">
              S
            </text>
          </svg>
        </span>
        <span className="brand-name">StudyLoop</span>
      </Link>
      <span className="milestone">{milestone}</span>
    </header>
  );
}
