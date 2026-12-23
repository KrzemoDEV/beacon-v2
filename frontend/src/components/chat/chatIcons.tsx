import type { ReactNode } from "react";

/**
 * Glyphs only the chat uses (the shared set is components/icons.tsx). Same rules as there:
 * decorative, `aria-hidden`, sized with the font, coloured by the text.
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

/** Send: a paper plane. */
export function SendIcon() {
  return (
    <Svg>
      <path d="m22 2-7 20-4-9-9-4Z" />
      <path d="M22 2 11 13" />
    </Svg>
  );
}

/** Stop: a filled square. */
export function StopIcon() {
  return (
    <Svg>
      <rect x="6" y="6" width="12" height="12" rx="2" fill="currentColor" />
    </Svg>
  );
}

/** Start a session: a play triangle. */
export function PlayIcon() {
  return (
    <Svg>
      <path d="m6 3 14 9-14 9Z" />
    </Svg>
  );
}

/** The model: a chip. */
export function ModelIcon() {
  return (
    <Svg>
      <rect x="5" y="5" width="14" height="14" rx="2" />
      <rect x="9" y="9" width="6" height="6" />
      <path d="M9 2v3M15 2v3M9 19v3M15 19v3M2 9h3M2 15h3M19 9h3M19 15h3" />
    </Svg>
  );
}
