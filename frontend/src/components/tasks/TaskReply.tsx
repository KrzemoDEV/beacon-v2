import { useId } from "react";
import { Link } from "react-router";
import type { SessionStatus, SessionSummary, TaskDetail } from "../../api/client";
import type { ReplyBlocked } from "../../api/sessions";
import { blockedReason } from "../../sessionMessages";
import { shortId } from "../../tasks";
import { ReplyCard } from "../sessions/ReplyCard";
import { ReplySheet } from "../sessions/ReplySheet";
import { ReplyIcon } from "../sessions/icons";
import { sessionPath, whereLabel } from "../sessions/SessionBits";
import { Button } from "../ui";

/** Who a reply from a task's page goes to. */
export type ReplyTarget = {
  sessionId: string;
  /** The session holds the task now (else it is the session of the latest attempt). */
  live: boolean;
  status: SessionStatus | undefined;
  tool: string;
  /**
   * Why a reply would be refused, as the session's list item says (`reply_blocked`), so Reply is
   * off before anything is sent. None when it would be accepted, or when the session is not in the
   * list the page holds (the server's refusal then says it).
   */
  blocked: ReplyBlocked | null;
  /** "studio · billing-api": names the phone's sheet. */
  where: string;
};

/**
 * The session a reply goes to: the one that holds the task, or once the work is reported (review,
 * done, failed) the session of the latest attempt, which the API lists newest first. A task nobody
 * ever held has none.
 */
export function replyTarget(task: Pick<TaskDetail, "assignment">, sessions: SessionSummary[], latestAttempt: string | undefined): ReplyTarget | null {
  const live = task.assignment?.session_id;
  const sessionId = live ?? latestAttempt;
  if (!sessionId) return null;
  const session = sessions.find((s) => s.session_id === sessionId);
  return {
    sessionId,
    live: live !== undefined,
    status: session?.status,
    tool: session?.tool ?? "",
    blocked: session?.reply_blocked ?? null,
    where: session ? whereLabel(session) : shortId(sessionId),
  };
}

/** The desktop's Reply card, with a line that says which session it goes to. */
export function TaskReplyCard({ target }: { target: ReplyTarget }) {
  const id = shortId(target.sessionId);
  return (
    <ReplyCard
      sessionId={target.sessionId}
      status={target.status}
      tool={target.tool}
      blocked={target.blocked}
      context={
        target.live ? (
          <>Goes to {id}, the session holding the task.</>
        ) : (
          <>
            Goes to the session of the latest attempt: <Link to={sessionPath(target.sessionId)}>{id}</Link>.
          </>
        )
      }
    />
  );
}

/**
 * The phone's Reply button: it opens the composer as a sheet, so the page stays in view. When the
 * session cannot be replied to, the button is unavailable and the reason is its description.
 */
export function TaskReplyButton({ target }: { target: ReplyTarget }) {
  const reasonId = useId();
  return (
    <>
      <ReplySheet
        sessionId={target.sessionId}
        where={target.where}
        status={target.status ?? "idle"}
        tool={target.tool}
        blocked={target.blocked}
        reasonId={reasonId}
      >
        {(props) => (
          <Button {...props} size="lg" icon={<ReplyIcon />}>
            Reply
          </Button>
        )}
      </ReplySheet>
      {target.blocked && (
        <span id={reasonId} className="visually-hidden">
          {blockedReason(target.blocked, target.tool)}
        </span>
      )}
    </>
  );
}
