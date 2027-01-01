import { Link } from "react-router";
import type { SessionSummary, TaskSummary } from "../../api/client";
import { useLedgerHealth } from "../../ledger";
import { needsYou } from "../../sessions";
import { BellIcon, CheckSquareIcon } from "../icons";
import { EmptyState, SectionCount, SectionHeader } from "../ui";
import { SessionSection } from "./SessionSection";
import { SessionCard } from "./SessionCard";

/**
 * "N ledger proposals wait for your review" and the way to them. The count is the server's: the
 * number the Review page lists.
 */
export function ReviewBand({ short = false }: { short?: boolean }) {
  const proposals = useLedgerHealth().data?.pending_reviews ?? 0;
  if (proposals === 0) return null;
  return (
    <div className="sess-review-band">
      <CheckSquareIcon />
      <span>
        <strong>{proposals}</strong> ledger {proposals === 1 ? "proposal waits" : "proposals wait"}
        {!short && " for your review"}
      </span>
      <Link to="/review">{short ? "Review" : "Open review"} →</Link>
    </div>
  );
}

/**
 * Sessions that finish a prompt, wait or fail and have not been acknowledged, the longest wait first, so
 * the one you have kept waiting longest is on top. The cards sit on the card's own tone.
 */
export function NeedsYouCard({
  sessions,
  tasks,
  now,
}: {
  sessions: SessionSummary[];
  /** session_id -> the task it holds. */
  tasks: Map<string, TaskSummary>;
  now: number;
}) {
  const waiting = needsYou(sessions);
  return (
    <SessionSection
      id="needs-title"
      focusHome
      header={
        <SectionHeader
          id="needs-title"
          tone="accent"
          icon={<BellIcon />}
          title="Needs you"
          caption="Your turn, waiting or error and not acknowledged · longest wait first"
          end={<SectionCount>{waiting.length}</SectionCount>}
        />
      }
      after={<ReviewBand />}
    >
      {waiting.length === 0 ? (
        <EmptyState size="sm" tone="done" title="Nothing needs you">
          A session that finishes its prompt, waits or fails shows up here until you Ack it.
        </EmptyState>
      ) : (
        <ul className="sess-needs-list">
          {waiting.map((s) => (
            <li key={s.session_id}>
              <SessionCard session={s} task={tasks.get(s.session_id)} now={now} on="surface" />
            </li>
          ))}
        </ul>
      )}
    </SessionSection>
  );
}
