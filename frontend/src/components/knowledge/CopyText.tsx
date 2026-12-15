import { CopyButton } from "../CopyButton";
import { hasControlChars } from "../sessions/SafeCopy";

/**
 * A Copy button for a text block that came from agents or the KB (the digest, a built prompt).
 * Such text is multi-line by design, so a line break is allowed; any other control character is
 * what a terminal would act on, and the copy is refused with a note instead (as `SafeCopyButton`
 * does for a single-line value).
 *
 * `label` is the button's visible word; `what` is read after it by a screen reader only, unless
 * the label already says what is copied (`what` left out).
 */
export function CopyText({ text, label = "Copy", what }: { text: string; label?: string; what?: string }) {
  if (hasControlChars(text.replace(/\n/g, ""))) {
    return (
      <span className="pk-unsafe" role="note">
        Contains control characters: not copyable
      </span>
    );
  }
  return <CopyButton value={text} text={label} what={what} />;
}
