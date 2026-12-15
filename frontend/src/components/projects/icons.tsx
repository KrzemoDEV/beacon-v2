/*
 * The one drawing only the Projects page uses (a git branch: the unassigned repositories), in the
 * style of components/icons.tsx: decorative (`aria-hidden`), 1em, the text colour.
 */
export function BranchIcon() {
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
      <circle cx="6" cy="19" r="2" />
      <circle cx="18" cy="6" r="2" />
      <path d="M6 5v12M18 8c0 6-6 4-12 9" />
    </svg>
  );
}
