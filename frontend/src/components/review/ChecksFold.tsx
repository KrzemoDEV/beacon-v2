import type { CheckState, Ci } from "../../api/client";
import { readableText, safeHttpUrl } from "../../reviews";
import { ChevronDownIcon } from "../icons";
import { CiIcon } from "../pulls/CiIcon";

// The order of the summary: what needs attention first.
const STATES: CheckState[] = ["failed", "running", "queued", "passed", "skipped"];

/**
 * The checks of the head commit, folded to one line of status icons with a count each; open, every
 * check with its link. What GitHub did not let Beacon read is said, and never counted as passed.
 * Check names are other people's text.
 */
export function ChecksFold({ ci }: { ci: Ci }) {
  if (ci.state === "none") return null;
  const unread = ci.unread.some((source) => source !== "required_checks");
  const counts = STATES.map((state) => ({ state, count: ci.checks.filter((c) => c.state === state).length })).filter((c) => c.count > 0);

  return (
    <details className="rc-checks">
      <summary>
        <span className="rc-checks-title">Checks</span>
        {counts.map(({ state, count }) => (
          <span key={state} className="rc-checks-count">
            <CiIcon state={state} label={`${count} ${state}`} />
            <span aria-hidden="true">{count}</span>
          </span>
        ))}
        {unread && <CiIcon state="unknown" label="CI state unknown" />}
        <ChevronDownIcon />
      </summary>
      {unread && (
        <p className="rc-hint">
          The CI state is unknown: GitHub did not let Beacon read every check. Check the GitHub App&apos;s Checks and Commit statuses
          permissions.
        </p>
      )}
      {ci.unread.includes("required_checks") && <p className="rc-hint">Which checks are required could not be read.</p>}
      {ci.checks.length > 0 && (
        <ul className="rc-checks-list" aria-label="Checks of the head commit">
          {ci.checks.map((check, i) => {
            const name = readableText(check.name);
            const href = safeHttpUrl(check.url);
            return (
              <li key={i}>
                <CiIcon state={check.state} label={check.state} />
                <span className="rc-checks-name">
                  <bdi>{name}</bdi>
                  {check.required && <span className="rc-quiet">required</span>}
                </span>
                {href && (
                  <a href={href} target="_blank" rel="noreferrer" aria-label={`${name} on GitHub`}>
                    GitHub ↗
                  </a>
                )}
              </li>
            );
          })}
        </ul>
      )}
    </details>
  );
}
