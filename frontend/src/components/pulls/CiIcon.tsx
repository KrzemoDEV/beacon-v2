import type { ReactNode } from "react";
import type { CheckState, CiState } from "../../api/client";
import type { StatusTone } from "../ui/tones";

export type CiMark = CheckState | CiState;

// A shape for every state: the hue is never the only difference.
const MARKS: Record<CiMark, { tone: StatusTone; shape: ReactNode }> = {
  failed: { tone: "error", shape: <path d="m9 9 6 6M15 9l-6 6" /> },
  running: { tone: "working", shape: null },
  pending: { tone: "working", shape: null },
  queued: { tone: "idle", shape: <path d="M12 7v5l3 2" /> },
  passed: { tone: "done", shape: <path d="m8 12 3 3 5-6" /> },
  skipped: { tone: "idle", shape: <path d="M6 18 18 6" /> },
  none: { tone: "idle", shape: <path d="M8 12h8" /> },
  unknown: { tone: "idle", shape: <path d="M9.5 9a2.5 2.5 0 1 1 3.4 2.3c-.6.3-.9.8-.9 1.5v.4M12 17h.01" /> },
};

/** The state of a check, or of a commit's checks, as an icon with a name of its own. */
export function CiIcon({ state, label }: { state: CiMark; label: string }) {
  const { tone, shape } = MARKS[state];
  const spinning = state === "running" || state === "pending";
  return (
    <span className="ci-icon ui-hue" data-tone={tone} role="img" aria-label={label} title={label}>
      <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" strokeWidth={2} strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" focusable="false">
        {/* An open circle reads as "going on". */}
        {spinning ? <path d="M21 12a9 9 0 1 1-9-9" /> : <circle cx="12" cy="12" r="9" />}
        {shape}
      </svg>
    </span>
  );
}
