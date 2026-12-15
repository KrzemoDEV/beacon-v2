import type { ReactNode } from "react";

/*
 * The few drawings only the code review page uses, in the same style as components/icons.tsx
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

/** A pull request: two nodes joined, one arrowing in. */
export function PullRequestIcon() {
  return (
    <Svg>
      <circle cx="6" cy="5" r="2" />
      <circle cx="6" cy="19" r="2" />
      <circle cx="18" cy="19" r="2" />
      <path d="M6 7v10M18 17V9a3 3 0 0 0-3-3h-3" />
      <path d="m14 3-2 3 2 3" />
    </Svg>
  );
}

/** A link: Open on GitHub. */
export function LinkIcon() {
  return (
    <Svg>
      <path d="M10 13a5 5 0 0 0 7 0l3-3a5 5 0 0 0-7-7l-1 1" />
      <path d="M14 11a5 5 0 0 0-7 0l-3 3a5 5 0 0 0 7 7l1-1" />
    </Svg>
  );
}

/** Code: angle brackets (Open in diff, Show in diff). */
export function CodeIcon() {
  return (
    <Svg>
      <path d="m8 7-5 5 5 5M16 7l5 5-5 5" />
    </Svg>
  );
}

/** A chevron pointing up (the verdict bar opens a sheet). */
export function ChevronUpIcon() {
  return (
    <Svg>
      <path d="m18 15-6-6-6 6" />
    </Svg>
  );
}
