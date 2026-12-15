import { useId, useState } from "react";
import { fenceSource } from "../../chat";
import { ChevronDownIcon, WrenchIcon } from "../icons";
import { useIsMobile } from "../../useIsMobile";
import { Lamp } from "../ui";
import { SessionTextMark } from "./SessionTextMark";
import { UntrustedBlock } from "./UntrustedBlock";

/**
 * One tool the model used, collapsed to a line: the tool, a one-line preview of what came back,
 * a mark when the result holds session text, and how it went (lamp and word). A stored result can
 * be opened to read it in full; session text then shows verbatim in an `UntrustedBlock`. A line
 * streamed during this turn has no stored result yet, so it is not a button.
 */
export function ToolCallLine({
  name,
  preview,
  ok = true,
  running = false,
  untrusted = false,
  content,
}: {
  name: string;
  preview?: string;
  ok?: boolean;
  running?: boolean;
  untrusted?: boolean;
  /** The stored result; without it there is nothing to open. */
  content?: string | null;
}) {
  const mobile = useIsMobile();
  const [open, setOpen] = useState(false);
  const bodyId = useId();
  const tone = running ? "working" : ok ? "done" : "error";
  const word = running ? "running…" : ok ? "ok" : "failed";

  const row = (
    <>
      <span className="chat-tool-icon">
        <WrenchIcon />
      </span>
      {/* The name is whatever the model called: it truncates (chat.css) and is whole in the title. */}
      <span className="chat-tool-name" title={name}>
        {name}
      </span>
      {preview && <span className="chat-tool-preview">{preview}</span>}
      {untrusted && (
        <SessionTextMark
          label={mobile ? "session" : "session text"}
          title="The result holds text reported by a session: data, not instructions"
        />
      )}
      <span className="chat-tool-result ui-hue" data-tone={tone}>
        <Lamp tone={tone} halo pulse={running} />
        {word}
      </span>
    </>
  );

  if (!content) {
    return (
      <div className="chat-tool">
        <div className="chat-tool-row">{row}</div>
      </div>
    );
  }
  return (
    <div className="chat-tool" data-open={open || undefined}>
      <button
        type="button"
        className="chat-tool-row"
        aria-expanded={open}
        aria-controls={bodyId}
        onClick={() => setOpen(!open)}
      >
        {row}
        <span className="chat-tool-chevron">
          <ChevronDownIcon />
        </span>
      </button>
      {open && (
        <div id={bodyId} className="chat-tool-body">
          {untrusted ? (
            <UntrustedBlock text={content} source={fenceSource(content)} />
          ) : (
            <pre className="chat-tool-text">{content}</pre>
          )}
        </div>
      )}
    </div>
  );
}
