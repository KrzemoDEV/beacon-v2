import type { ReactNode } from "react";

/*
 * The few drawings only the Tasks pages use, in the same style as components/icons.tsx
 * (decorative: `aria-hidden`, 1em, the text colour).
 */
function Svg({ children }: { children: ReactNode }) {
  return (
    <svg
      className="icon"
      viewBox="0 0 24 24"
      width="1em"
      height="1em"
      fill="none"
      stroke="currentColor"
      strokeWidth={2}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      focusable="false"
    >
      {children}
    </svg>
  );
}

/** Attempts: a flag. */
export function FlagIcon() {
  return (
    <Svg>
      <path d="M5 21V4M5 4h11l-2 4 2 4H5" />
    </Svg>
  );
}

/** A pull request: two nodes joined by a branch. */
export function PullRequestIcon() {
  return (
    <Svg>
      <circle cx="6" cy="6" r="2.5" />
      <circle cx="6" cy="18" r="2.5" />
      <circle cx="18" cy="18" r="2.5" />
      <path d="M6 8.5v7M18 15.5V10a3 3 0 0 0-3-3h-3m2.5-2.5L12 7l2.5 2.5" />
    </Svg>
  );
}

/** A link: a dependency, "Open PR". */
export function LinkIcon() {
  return (
    <Svg>
      <path d="M10 14a4 4 0 0 0 5.7 0l3-3a4 4 0 0 0-5.7-5.7l-1 1M14 10a4 4 0 0 0-5.7 0l-3 3a4 4 0 0 0 5.7 5.7l1-1" />
    </Svg>
  );
}

/** Judge it: a gavel. */
export function GavelIcon() {
  return (
    <Svg>
      <path d="m14 13-7.5 7.5a2.1 2.1 0 0 1-3-3L11 10M16 16l6-6M8 8l6-6M9 7l8 8M21 11l-8-8" />
    </Svg>
  );
}

/** The approach: numbered steps. */
export function StepsIcon() {
  return (
    <Svg>
      <path d="M10 6h11M10 12h11M10 18h11M4 4v4M3 18h3l-3 3h3M3 11h2.5a.5.5 0 0 1 0 2H3v1" />
    </Svg>
  );
}

/** Areas to cover with tests: a flask. */
export function FlaskIcon() {
  return (
    <Svg>
      <path d="M9 3h6M10 3v6L4.5 18.5A2 2 0 0 0 6.2 21.5h11.6a2 2 0 0 0 1.7-3L14 9V3M7.5 15h9" />
    </Svg>
  );
}

/** Open questions: a question mark in a circle. */
export function HelpIcon() {
  return (
    <Svg>
      <circle cx="12" cy="12" r="9" />
      <path d="M9.5 9.5a2.5 2.5 0 1 1 3.5 2.3c-.7.4-1 .9-1 1.7M12 17h.01" />
    </Svg>
  );
}

/** Context used: stacked sheets. */
export function ContextIcon() {
  return (
    <Svg>
      <path d="M4 7h16M4 12h16M4 17h10" />
    </Svg>
  );
}

/** A code file in the spec's sources. */
export function CodeIcon() {
  return (
    <Svg>
      <path d="m8 8-5 4 5 4M16 8l5 4-5 4" />
    </Svg>
  );
}

/** A KB page: an open book. */
export function BookIcon() {
  return (
    <Svg>
      <path d="M2 5.5A2.5 2.5 0 0 1 4.5 3H11v16H4.5A2.5 2.5 0 0 0 2 21.5zM22 5.5A2.5 2.5 0 0 0 19.5 3H13v16h6.5A2.5 2.5 0 0 1 22 21.5z" />
    </Svg>
  );
}

/** A ledger entry: a page with lines. */
export function LedgerIcon() {
  return (
    <Svg>
      <path d="M6 3h9l4 4v14H6zM14 3v5h5M9 13h7M9 17h7" />
    </Svg>
  );
}

/** Complexity of a spec. */
export function GaugeIcon() {
  return (
    <Svg>
      <path d="M4 18a8 8 0 1 1 16 0M12 18l4-6" />
    </Svg>
  );
}

/** The attempts of a task: a counter-clockwise arrow. */
export function HistoryIcon() {
  return (
    <Svg>
      <path d="M3 12a9 9 0 1 0 3-6.7L3 8M3 3v5h5M12 7v5l3 2" />
    </Svg>
  );
}
