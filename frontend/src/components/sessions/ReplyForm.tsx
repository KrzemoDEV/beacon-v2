import { useId, useRef, type FormEvent, type KeyboardEvent } from "react";
import type { SessionStatus } from "../../api/client";
import { MAX_REPLY_CHARS, REMAINING_SHOWN_AT, deliveryHint, type ReplyDraft } from "../../sessionMessages";
import { Button } from "../ui";
import { SendIcon } from "./icons";

function characters(count: number): string {
  return `${count} character${count === 1 ? "" : "s"}`;
}

/**
 * The field to write a reply in, and under it how and when the reply arrives (the words follow the
 * session's status), what is left of the limit, and what the server said if it refused. A reply
 * cannot be typed into a terminal: it waits and rides on the session's next hook, so the hint says
 * so instead of promising an instant answer.
 *
 * `blocked` is why Reply is off (a sentence); the field is then disabled and says why. With
 * `formId` the Send button is not drawn here: the caller's own button (a sheet's footer) submits
 * the form by that id.
 */
export function ReplyForm({
  draft,
  status,
  tool,
  blocked,
  formId,
}: {
  draft: ReplyDraft;
  status?: SessionStatus;
  /** The session's agent ("omp"): it changes how the reply arrives. */
  tool?: string;
  blocked: string | null;
  formId?: string;
}) {
  const textarea = useRef<HTMLTextAreaElement>(null);
  const textId = useId();
  const noteId = useId();
  const countId = useId();

  function submit(event?: FormEvent) {
    event?.preventDefault();
    draft.submit();
    // A click on Send leaves the focus on a button that may be disabled now (the draft is empty):
    // put it back where the person writes.
    textarea.current?.focus();
  }

  function onKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    // Plain Enter is a new line (a reply can be several paragraphs); Ctrl or Cmd with it sends.
    // Enter that confirms an IME composition is left alone.
    if (event.key === "Enter" && (event.ctrlKey || event.metaKey) && !event.nativeEvent.isComposing) {
      submit();
    }
  }

  return (
    <form id={formId} className="sess-reply-form" onSubmit={submit}>
      <div className="ui-field" data-invalid={draft.over || undefined}>
        <label htmlFor={textId} className="ui-field-label">
          Your reply
        </label>
        <textarea
          id={textId}
          ref={textarea}
          className="ui-field-input sess-textarea"
          rows={3}
          value={draft.draft}
          disabled={blocked !== null}
          aria-describedby={`${noteId} ${countId}`}
          aria-invalid={draft.over || undefined}
          onChange={(event) => draft.edit(event.target.value)}
          onKeyDown={onKeyDown}
        />
        <span id={noteId} className="ui-field-note">
          {blocked ?? deliveryHint(status, tool)}
        </span>
      </div>
      <div className="sess-reply-actions">
        {formId === undefined && (
          <>
            <Button
              type="submit"
              variant="primary"
              icon={<SendIcon />}
              loading={draft.sending}
              disabled={!draft.canSend && !draft.sending}
            >
              Send reply
            </Button>
            <span className="sess-reply-shortcut">Ctrl or ⌘ + Enter</span>
          </>
        )}
        <span id={countId} className="sess-reply-count" data-over={draft.over || undefined}>
          {draft.over
            ? `${characters(-draft.remaining)} over the ${MAX_REPLY_CHARS} limit`
            : draft.remaining <= REMAINING_SHOWN_AT
              ? `${characters(draft.remaining)} left`
              : null}
        </span>
      </div>
      {draft.refusal && <p role="alert" className="sess-reply-error">{draft.refusal}</p>}
      {/* Always in the page, so the screen reader announces the text when it appears. */}
      <p role="status" className="visually-hidden">
        {draft.sent ? "Reply queued. It waits for the session's next hook." : ""}
      </p>
    </form>
  );
}
