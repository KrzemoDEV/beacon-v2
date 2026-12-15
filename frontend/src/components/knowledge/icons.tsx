import type { ReactNode } from "react";

// The glyphs only the project's KB and Knowledge tabs draw, in the style of components/icons.tsx
// (1em, current colour, decorative); kept here so the shared icon file stays untouched.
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

/** Two chain links: link a KB folder, open a page in the KB. */
export function LinkIcon() {
  return (
    <Svg>
      <path d="M10 13a5 5 0 0 0 7.07 0l3-3a5 5 0 0 0-7.07-7.07l-1.5 1.5M14 11a5 5 0 0 0-7.07 0l-3 3a5 5 0 0 0 7.07 7.07l1.5-1.5" />
    </Svg>
  );
}

/** A gavel: a decision (the ADR pages). */
export function GavelIcon() {
  return (
    <Svg>
      <path d="m14 13-8.5 8.5a2.12 2.12 0 0 1-3-3L11 10M16 16l6-6M8 8l6-6M9 7l8 8M21 11l-8-8" />
    </Svg>
  );
}

/** An eye: preview what would be sent. */
export function EyeIcon() {
  return (
    <Svg>
      <path d="M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7S2 12 2 12z" />
      <circle cx="12" cy="12" r="3" />
    </Svg>
  );
}

/** A funnel: the filters on a phone. */
export function FunnelIcon() {
  return (
    <Svg>
      <path d="M3 5h18l-7 8v6l-4 2v-8z" />
    </Svg>
  );
}

/** A processor: the memory chunks. */
export function ChipIcon() {
  return (
    <Svg>
      <rect x="6" y="6" width="12" height="12" rx="2" />
      <path d="M9.5 9.5h5v5h-5zM9 2v3M15 2v3M9 19v3M15 19v3M2 9h3M2 15h3M19 9h3M19 15h3" />
    </Svg>
  );
}

/** A broken chain: unlink the folder. */
export function UnlinkIcon() {
  return (
    <Svg>
      <path d="m18.84 12.25 1.72-1.71a5 5 0 0 0-7.07-7.07l-1.72 1.71M5.17 11.75l-1.71 1.71a5 5 0 0 0 7.07 7.07l1.71-1.71M8 2v3M2 8h3M16 22v-3M22 16h-3" />
    </Svg>
  );
}
