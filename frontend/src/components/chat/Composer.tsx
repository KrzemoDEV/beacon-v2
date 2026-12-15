import { type FormEvent, type KeyboardEvent, type ReactNode, type Ref, useId } from "react";
import { useIsMobile } from "../../useIsMobile";
import { Button } from "../ui";
import { SendIcon } from "./chatIcons";

/** Why the box is off, in the words it shows inside the box and under it. */
export type ComposerOff = { placeholder: string; hint: string };

/**
 * The message box. It does not own the draft (a suggestion on the empty chat fills it) and does not
 * send anything itself: sending, and refusing to send while a turn runs, is the conversation's job.
 *
 * A desktop shows a field over a bar (the model picker in `tools`, the shortcut hint, Send); a
 * phone one growing field and a round Send, and Enter starts a new line there, as its keyboard
 * has no Shift. `off` turns the box off with the reason in place of the placeholder: the model is
 * offline, so a message could not be answered.
 */
export function Composer({
  value,
  onChange,
  onSend,
  busy,
  off,
  blocked = false,
  tools,
  inputRef,
}: {
  value: string;
  onChange: (value: string) => void;
  onSend: (text: string) => void;
  /** A turn is running: one turn at a time, so nothing more is sent. */
  busy: boolean;
  off: ComposerOff | null;
  /** Not sendable yet (the AI status is still unknown), but the draft can be written. */
  blocked?: boolean;
  tools?: ReactNode;
  inputRef?: Ref<HTMLTextAreaElement>;
}) {
  const mobile = useIsMobile();
  const helpId = useId();
  const text = value.trim();
  const hint = off ? off.hint : "Enter sends · Shift+Enter starts a new line";

  function submit(e: FormEvent) {
    e.preventDefault();
    if (!text || busy || off || blocked) return;
    onChange("");
    onSend(text);
  }

  function onKeyDown(e: KeyboardEvent<HTMLTextAreaElement>) {
    // Enter sends, Shift+Enter is a new line. Enter that confirms an IME
    // composition (Japanese, Chinese, Korean) must not send half a word.
    if (e.key === "Enter" && !e.shiftKey && !mobile && !e.nativeEvent.isComposing) submit(e);
  }

  const sendLabel = busy ? "Answering…" : "Send";
  // Yellow only when there is something to send: an empty box shows the outlined button, which reads
  // as inactive without the washed-out yellow a disabled primary button gets.
  const sendVariant = text && !off && !blocked ? "primary" : "secondary";
  return (
    <form className="chat-composer" data-off={off ? true : undefined} onSubmit={submit}>
      <div className="chat-composer-box">
        <textarea
          ref={inputRef}
          className="chat-composer-field"
          aria-label="Message"
          aria-describedby={mobile ? undefined : helpId}
          value={value}
          placeholder={off ? off.placeholder : "Message the orchestrator"}
          disabled={off !== null}
          onChange={(e) => onChange(e.target.value)}
          onKeyDown={onKeyDown}
          rows={1}
          maxLength={8000}
        />
        <div className="chat-composer-bar">
          {!mobile && tools}
          {!mobile && (
            <p id={helpId} className="chat-composer-hint">
              {hint}
            </p>
          )}
          {mobile ? (
            <Button
              type="submit"
              variant={sendVariant}
              size="lg"
              iconOnly
              shape="round"
              aria-label={sendLabel}
              icon={<SendIcon />}
              loading={busy}
              disabled={!text || off !== null || blocked}
            />
          ) : (
            <Button
              type="submit"
              variant={sendVariant}
              icon={<SendIcon />}
              loading={busy}
              disabled={!text || off !== null || blocked}
            >
              {sendLabel}
            </Button>
          )}
        </div>
      </div>
    </form>
  );
}
