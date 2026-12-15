import { Link, type To } from "react-router";

/** The way back from a detail page to its list ("Sessions", "Tasks"). Its name reads "Back to Sessions". */
export function BackLink({ to, children }: { to: To; children: string }) {
  return (
    <Link to={to} className="ui-back-link">
      <svg
        viewBox="0 0 24 24"
        width="16"
        height="16"
        fill="none"
        stroke="currentColor"
        strokeWidth={2}
        strokeLinecap="round"
        strokeLinejoin="round"
        aria-hidden="true"
        focusable="false"
      >
        <path d="m15 18-6-6 6-6" />
      </svg>
      <span className="visually-hidden">Back to </span>
      {children}
    </Link>
  );
}
