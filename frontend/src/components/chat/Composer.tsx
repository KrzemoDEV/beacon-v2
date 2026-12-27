import { type FormEvent, type KeyboardEvent, type MouseEvent, type ReactNode, type Ref, useId, useLayoutEffect, useRef } from "react";
import { useIsMobile } from "../../useIsMobile";
import { Button } from "../ui";
import { SendIcon, StopIcon } from "./chatIcons";
import type { TurnPhase } from "./useTurn";

/** Why the box is off, in the words it shows inside the box and under it. */
export type ComposerOff = { placeholder: string; hint: string };

/** How long after a send a click is taken for the rest of a double click on Send, not for a Stop. */
const DOUBLE_CLICK_MS = 500;

const PHASE_HINTS = {
  sending: "The answer keeps running if you leave",
  queued: "Starts by itself, also without this tab",
  answering: "The answer keeps running if you leave",
  stopping: "Closing the request to the model",
};

/**
 * The message box. It does not own the draft (a suggestion on the empty chat fills it) and does not
 * send anything itself: sending, and refusing to send while a turn runs, is the conversation's job.
 *
 * A desktop shows a field over a bar (the model picker in `tools`, the shortcut hint, Send); a
 * phone one growing field and a round Send, and Enter starts a new line there, as its keyboard
 * has no Shift. While a turn is open Stop takes the place of Send (Cancel, while it is queued); the
 * next message can be written meanwhile. `off` turns the box off with the reason in place of the placeholder: the model is
 * offline, so a message could not be answered.
 */
export function Composer({
  value,
  onChange,
  onSend,
  onStop,
  phase,
  off,
  blocked = false,
  tools,
  inputRef,
}: {
  value: string;
  onChange: (value: string) => void;
  onSend: (text: string) => void;
  onStop: () => void;
  /** Where the open turn stands. One turn at a time: until it is null nothing more is sent. */
  phase: TurnPhase;
  off: ComposerOff | null;
  /** Not sendable yet (the AI status is still unknown), but the draft can be written. */
  blocked?: boolean;
  tools?: ReactNode;
  inputRef?: Ref<HTMLTextAreaElement>;
}) {
  const mobile = useIsMobile();
  const helpId = useId();
  const text = value.trim();
  const hint = phase ? PHASE_HINTS[phase] : off ? off.hint : "Enter sends · Shift+Enter starts a new line";

  const form = useRef<HTMLFormElement>(null);
  // Event times: when the last message was sent, and whether Stop was pressed since.
  const sentAt = useRef(-Infinity);
  const stopped = useRef(false);

  // Send, off while the box is empty, takes Stop's place when the turn ends: a focus left on it (or
  // on nothing: Safari does not focus a clicked button) goes to the box, not to the top of the page.
  const idle = phase === null;
  useLayoutEffect(() => {
    if (!idle) return;
    const focused = document.activeElement;
    const onButton = focused instanceof HTMLButtonElement && focused.type === "submit";
    if ((onButton && form.current?.contains(focused)) || (stopped.current && focused === document.body)) {
      form.current?.querySelector("textarea")?.focus();
    }
    stopped.current = false;
  }, [idle]);

  function submit(e: FormEvent) {
    e.preventDefault();
    if (!text || phase || off || blocked) return;
    sentAt.current = e.timeStamp;
    onChange("");
    onSend(text);
  }

  function onKeyDown(e: KeyboardEvent<HTMLTextAreaElement>) {
    // Enter sends, Shift+Enter is a new line. Enter that confirms an IME
    // composition (Japanese, Chinese, Korean) must not send half a word.
    if (e.key === "Enter" && !e.shiftKey && !mobile && !e.nativeEvent.isComposing) submit(e);
  }

  function stop(e: MouseEvent) {
    if (e.timeStamp - sentAt.current < DOUBLE_CLICK_MS) return;
    stopped.current = true;
    onStop();
  }

  const sending = phase === "sending";
  const sendLabel = sending ? "Sending…" : "Send";
  const stopLabel = phase === "queued" ? "Cancel" : "Stop";
  // Yellow only when there is something to send: an empty box shows the outlined button, which reads
  // as inactive without the washed-out yellow a disabled primary button gets.
  const sendVariant = text && !off && !blocked ? "primary" : "secondary";
  return (
    <form ref={form} className="chat-composer" data-off={off || phase === "stopping" ? true : undefined} onSubmit={submit}>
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
          {phase && !sending ? (
            mobile ? (
              <Button
                size="lg"
                iconOnly
                shape="round"
                aria-label={stopLabel}
                icon={<StopIcon />}
                loading={phase === "stopping"}
                onClick={stop}
              />
            ) : (
              <Button loading={phase === "stopping"} onClick={stop}>
                {stopLabel}
              </Button>
            )
          ) : mobile ? (
            <Button
              type="submit"
              variant={sendVariant}
              size="lg"
              iconOnly
              shape="round"
              aria-label={sendLabel}
              icon={<SendIcon />}
              loading={sending}
              disabled={(!text && !sending) || off !== null || blocked}
            />
          ) : (
            <Button
              type="submit"
              variant={sendVariant}
              icon={<SendIcon />}
              loading={sending}
              disabled={(!text && !sending) || off !== null || blocked}
            >
              {sendLabel}
            </Button>
          )}
        </div>
      </div>
    </form>
  );
}
