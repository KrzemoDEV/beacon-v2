import { Link } from "react-router";
import type { SessionSummary, TaskSummary } from "../../api/client";
import { ago, messageLine } from "../../sessions";
import { ClockIcon } from "../icons";
import { LinkButton, StatusPill } from "../ui";
import { ReplyIcon } from "./icons";
import { AckButton, CopyIdButton, QuarantinedTag, TaskChip, sessionPath, whereLabel } from "./SessionBits";

/** The status of a session as a pill: a stale session says so, whatever it last reported. */
export function SessionStatusPill({ session }: { session: Pick<SessionSummary, "status" | "stale"> }) {
  return session.stale ? (
    <StatusPill tone="stale" label="stale" />
  ) : (
    <StatusPill tone={session.status} />
  );
}

/**
 * One session as a card, for the Needs you list and for every list on a phone: the status and how
 * long ago, `machine / project` (the link that opens the session), the last message under its
 * kind, then the task and the actions. A session that needs you gets Ack (the one yellow button)
 * and, when it waits, a way to Reply; the card's own link covers the card.
 */
export function SessionCard({
  session: s,
  task,
  now,
  on = "ground",
  size = "md",
}: {
  session: SessionSummary;
  task: TaskSummary | undefined;
  now: number;
  /** The tone the card sits on: "surface" inside a card of its own (Needs you). */
  on?: "ground" | "surface";
  /** `lg` for a phone: 44 px targets. */
  size?: "md" | "lg";
}) {
  const line = messageLine(s);
  const where = whereLabel(s);
  const button = size === "lg" ? "lg" : "md";
  return (
    <article className="sess-card" data-tone={s.stale ? "idle" : s.status} data-on={on} data-dim={s.stale || undefined} data-focus-home tabIndex={-1}>
      <div className="sess-card-top">
        <span className="sess-card-flags">
          <SessionStatusPill session={s} />
          <QuarantinedTag sessionId={s.session_id} />
        </span>
        <time className="sess-card-time" dateTime={s.last_event_received_at}>
          <ClockIcon />
          {ago(s.last_event_received_at, now)}
          <span className="visually-hidden"> ago</span>
        </time>
      </div>
      <h3 className="sess-card-title">
        <Link className="sess-link" to={sessionPath(s.session_id)}>
          {s.machine}
        </Link>
        {s.project && (
          <>
            <span className="sess-card-sep" aria-hidden="true">
              /
            </span>
            <span className="sess-card-project">{s.project}</span>
          </>
        )}
      </h3>
      <div className="sess-card-msg">
        {line.kind && <span className="sess-kind">{line.kind}</span>}
        <p className="sess-card-text" data-mono={line.mono || undefined} title={line.full ?? undefined}>
          {line.text}
        </p>
      </div>
      <div className="sess-card-foot">
        <div className="sess-card-task">
          {task && <TaskChip task={task} />}
        </div>
        {s.alerting && (
          <div className="sess-card-actions">
            {s.status === "waiting" ? (
              <LinkButton to={sessionPath(s.session_id)} size={button} icon={<ReplyIcon />} aria-label={`Reply to ${where}`}>
                Reply
              </LinkButton>
            ) : (
              <CopyIdButton sessionId={s.session_id} where={where} size={button} />
            )}
            <AckButton session={s} size={button} />
          </div>
        )}
      </div>
    </article>
  );
}
