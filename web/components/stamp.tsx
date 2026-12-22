import type { ReactNode } from "react";

import type { StampTone } from "@/lib/format";

/**
 * Rectangular status stamp (2px radius, mono uppercase, square dot).
 * The label is always rendered as text: color is never the only signal.
 */
export function Stamp({ tone, children }: { tone: StampTone; children: ReactNode }) {
  return (
    <span className={`stamp stamp-${tone}`}>
      <span className="stamp-dot" aria-hidden="true" />
      {children}
    </span>
  );
}
