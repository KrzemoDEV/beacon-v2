import type { ReactNode } from "react";

/*
 * The few drawings only the session pages use, in the same style as components/icons.tsx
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

/** Reply: an arrow turning back. */
export function ReplyIcon() {
  return (
    <Svg>
      <path d="M9 14 4 9l5-5" />
      <path d="M4 9h10.5a5.5 5.5 0 0 1 5.5 5.5v0a5.5 5.5 0 0 1-5.5 5.5H11" />
    </Svg>
  );
}

/** Send: a paper plane. */
export function SendIcon() {
  return (
    <Svg>
      <path d="m22 2-7 20-4-9-9-4Z" />
      <path d="M22 2 11 13" />
    </Svg>
  );
}

/** A git branch. */
export function BranchIcon() {
  return (
    <Svg>
      <circle cx="6" cy="5" r="2" />
      <circle cx="6" cy="19" r="2" />
      <circle cx="18" cy="8" r="2" />
      <path d="M6 7v10M18 10a6 6 0 0 1-6 6H8" />
    </Svg>
  );
}

/** An ID: a hash sign. */
export function HashIcon() {
  return (
    <Svg>
      <path d="M4 9h16M4 15h16M10 3 8 21M16 3l-2 18" />
    </Svg>
  );
}

/** Started: a play triangle. */
export function PlayIcon() {
  return (
    <Svg>
      <path d="M7 4v16l13-8Z" />
    </Svg>
  );
}

/** A person: whose prompt opens a turn. */
export function PersonIcon() {
  return (
    <Svg>
      <circle cx="12" cy="8" r="4" />
      <path d="M4 21a8 8 0 0 1 16 0" />
    </Svg>
  );
}
