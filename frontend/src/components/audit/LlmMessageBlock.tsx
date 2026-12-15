import { useId, useState } from "react";
import type { LlmMessage } from "../../api/llm";
import { messageMeta } from "../../llmFormat";
import { Lamp, type Tone } from "../ui";

// A role is a lamp and a word. A role the panel has no hue for (a "developer" or "function"
// message) reads under its own word, in grey.
const ROLE_TONE: Record<string, Tone> = {
  system: "idle",
  user: "chat",
  tool: "working",
  assistant: "done",
};

// What "long" is on a phone: more than the three lines a collapsed message shows.
const LONG_CHARS = 140;
const LONG_LINES = 3;

function isLong(text: string): boolean {
  return text.length > LONG_CHARS || text.split("\n").length > LONG_LINES;
}

/**
 * One message of a call, prompt or answer: its role, a line about its size and the text.
 *
 * The text is untrusted (a client of the model proxy or a model wrote it): it is a React text
 * node in a `pre-wrap` paragraph, never Markdown and never a link. With `collapsible` (the
 * phone) a long message is cut to three lines until "Show the whole message" is pressed.
 */
export function LlmMessageBlock({
  message,
  collapsible = false,
}: {
  message: LlmMessage;
  collapsible?: boolean;
}) {
  const [open, setOpen] = useState(false);
  const textId = useId();
  const tone = ROLE_TONE[message.role] ?? "idle";
  const cut = collapsible && !open && isLong(message.text);

  return (
    <div className="audit-message" data-role={Object.hasOwn(ROLE_TONE, message.role) ? message.role : "other"}>
      <div className="audit-message-head">
        <span className="audit-message-role">
          <Lamp tone={tone} />
          {message.role}
        </span>
        <span className="audit-message-meta">{messageMeta(message.text)}</span>
      </div>
      <p id={textId} className="audit-message-text" data-cut={cut || undefined}>
        {message.text}
      </p>
      {collapsible && isLong(message.text) && (
        <button
          type="button"
          className="audit-message-more"
          aria-expanded={open}
          aria-controls={textId}
          onClick={() => setOpen(!open)}
        >
          {open ? "Show less" : "Show the whole message"}
        </button>
      )}
      {/* The server clips each message at 8,000 characters. */}
      {message.truncated && (
        <p className="audit-message-note">Shortened to 8,000 characters · the full text is in Phoenix</p>
      )}
    </div>
  );
}
