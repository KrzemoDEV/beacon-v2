import type { StatusTone } from "../ui";
import { shortTime } from "../../chat";

/**
 * A quiet line in the log for something that happened outside the model's own words (a proposal
 * approved and run, rejected, failed): a lamp, a sentence and the time. The lamp is only the
 * colour; the sentence is the meaning.
 */
export function ChatNotice({ tone, text, at }: { tone: StatusTone; text: string; at: string }) {
  return (
    <p className="chat-notice ui-hue" data-tone={tone}>
      <span className="chat-notice-lamp" aria-hidden="true" />
      <span>{text}</span>
      <time dateTime={at} className="chat-notice-time">
        {shortTime(at)}
      </time>
    </p>
  );
}
