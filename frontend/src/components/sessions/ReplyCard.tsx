import { useId, type ReactNode } from "react";
import type { SessionStatus } from "../../api/client";
import type { ReplyBlocked } from "../../api/sessions";
import { blockedReason, useReplyDraft, useSessionMessages } from "../../sessionMessages";
import { Button, SectionCount, SectionHeader } from "../ui";
import { SessionSection } from "./SessionSection";
import { ReplyIcon } from "./icons";
import { ReplyForm } from "./ReplyForm";
import { ReplyList } from "./ReplyList";
import { ReplySheet } from "./ReplySheet";

/**
 * Reply to a session from the panel, and see what happened to the replies already sent: the
 * field, how the reply arrives, then the replies with their status. `status` (when the page knows
 * it) only changes the wording; `blocked` (`SessionDetail.reply_blocked`) switches the field off
 * with the reason; `context` is a line saying which session this is, for a page that is not the
 * session's own (a task's).
 */
export function ReplyCard({
  sessionId,
  status,
  tool = "",
  blocked = null,
  context,
}: {
  sessionId: string;
  status?: SessionStatus;
  tool?: string;
  blocked?: ReplyBlocked | null;
  context?: ReactNode;
}) {
  const headingId = useId();
  const draft = useReplyDraft(sessionId, tool);
  return (
    <SessionSection
      id={headingId}
      className="reply-card"
      header={
        <SectionHeader
          id={headingId}
          tone="sessions"
          icon={<ReplyIcon />}
          title="Reply"
          caption="The session reads it with its next turn"
        />
      }
    >
      {context && <p className="sess-reply-context">{context}</p>}
      <ReplyForm draft={draft} status={status} tool={tool} blocked={blocked && blockedReason(blocked, tool)} />
      <ReplyList sessionId={sessionId} tool={tool} heading />
    </SessionSection>
  );
}

/**
 * The phone's replies: "Replies sent" with a count and, when the page has no callout to carry it,
 * the Reply button that opens the composer sheet. Writing is in the sheet, so the list stays in
 * view.
 */
export function RepliesSection({
  sessionId,
  where,
  status,
  tool,
  blocked,
  withReplyButton,
}: {
  sessionId: string;
  /** "studio · billing-api": names the sheet. */
  where: string;
  status: SessionStatus;
  tool: string;
  blocked: ReplyBlocked | null;
  /** True when no callout above carries a Reply button. */
  withReplyButton: boolean;
}) {
  const count = useSessionMessages(sessionId).data?.length;
  return (
    <SessionSection
      id="replies-title"
      flat
      header={
        <SectionHeader
          id="replies-title"
          tone="sessions"
          icon={<ReplyIcon />}
          title="Replies sent"
          end={
            <>
              {count !== undefined && <SectionCount size="sm">{count}</SectionCount>}
              {withReplyButton && (
                <ReplySheet sessionId={sessionId} where={where} status={status} tool={tool} blocked={blocked}>
                  {(props) => (
                    <Button {...props} size="lg" icon={<ReplyIcon />}>
                      Reply
                    </Button>
                  )}
                </ReplySheet>
              )}
            </>
          }
        />
      }
    >
      {blocked && <p className="sess-reply-blocked">{blockedReason(blocked, tool)}</p>}
      <ReplyList sessionId={sessionId} tool={tool} />
    </SessionSection>
  );
}
