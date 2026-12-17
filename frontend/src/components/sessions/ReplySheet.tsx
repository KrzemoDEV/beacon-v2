import { useId, useState, type ReactNode } from "react";
import type { SessionStatus } from "../../api/client";
import type { ReplyBlocked } from "../../api/sessions";
import { blockedReason, useReplyDraft } from "../../sessionMessages";
import { BottomSheet, Button } from "../ui";
import { SendIcon } from "./icons";
import { ReplyForm } from "./ReplyForm";

/** What the opener of the sheet (a Reply button) spreads on itself. */
export type ReplyOpenerProps = {
  onClick: () => void;
  "aria-haspopup": "dialog";
  "aria-expanded": boolean;
  /**
   * Reply is off for this session: the button is unavailable (not natively disabled, so it can
   * still be focused) and its description is the reason (`reasonId`).
   */
  "aria-disabled": true | undefined;
  "aria-describedby": string | undefined;
};

/**
 * The phone's composer: a bottom sheet with the field and one full-width Send in its footer. The
 * draft lives here, outside the sheet, so closing the sheet by accident does not lose what was
 * typed. A sent reply closes the sheet and the focus returns to the button that opened it.
 *
 * `reasonId` is the id of the sentence on the page that says why Reply is off (`blocked`): the
 * opener is described by it.
 */
export function ReplySheet({
  sessionId,
  where,
  status,
  tool,
  blocked,
  reasonId,
  children,
}: {
  sessionId: string;
  where: string;
  status: SessionStatus;
  tool: string;
  blocked: ReplyBlocked | null;
  reasonId?: string;
  /** The opener: `{(props) => <Button {...props}>Reply</Button>}`. */
  children: (props: ReplyOpenerProps) => ReactNode;
}) {
  const [open, setOpen] = useState(false);
  const formId = useId();
  const draft = useReplyDraft(sessionId, tool, () => setOpen(false));
  return (
    <>
      {children({
        onClick: () => setOpen(true),
        "aria-haspopup": "dialog",
        "aria-expanded": open,
        "aria-disabled": blocked !== null ? true : undefined,
        "aria-describedby": blocked !== null ? reasonId : undefined,
      })}
      <BottomSheet
        open={open}
        onClose={() => setOpen(false)}
        title={`Reply to ${where}`}
        footer={
          <Button
            type="submit"
            form={formId}
            variant="primary"
            size="lg"
            className="sess-sheet-send"
            icon={<SendIcon />}
            loading={draft.sending}
            disabled={!draft.canSend && !draft.sending}
          >
            Send reply
          </Button>
        }
      >
        <ReplyForm draft={draft} status={status} tool={tool} blocked={blocked && blockedReason(blocked, tool)} formId={formId} />
      </BottomSheet>
    </>
  );
}
