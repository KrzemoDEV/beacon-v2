import { useEffect, useState } from "react";
import { useIsMobile } from "../useIsMobile";
import { CheckIcon, CopyIcon } from "./icons";
import { Button } from "./ui/Button";

/** How long the "Copied" note stays after a copy. */
const COPIED_MS = 2_000;

type CopyState = "idle" | "copied" | "failed";

/**
 * Copies `value` (an ID, a path) to the clipboard, so it can be pasted into an
 * agent's chat or a terminal instead of being picked out of the address bar.
 *
 * The button's name is `text` plus `what` ("Copy" + "session ID"); `what` is
 * read by a screen reader only, because the value itself sits next to the
 * button. Without `what` the name is `text` alone (a button that says what it
 * copies in its own words: "Copy command"). The name never changes: the result is
 * a separate status line, so a screen reader announces it and a test finds the
 * button by one name.
 *
 * `prominent` is the full button (primary, 36 px; 44 px and the width of its
 * container on a phone) for the one thing a page asks you to copy; the default is
 * the quiet small ghost button that sits beside a value.
 *
 * `iconOnly` draws just the copy icon (a check for two seconds after a copy), for a value in a
 * dense row (the slug of a project); the name is still "Copy" + `what` and the 44 px target on a phone
 * is kept. "Copied" is then said to a screen reader only.
 *
 * The Clipboard API exists only on https or localhost, and a browser may
 * refuse it: then the button says so and shows the value, selected with one
 * click, to copy by hand.
 */
export function CopyButton({
  value,
  what,
  text = "Copy",
  prominent = false,
  iconOnly = false,
}: {
  value: string;
  what?: string;
  text?: string;
  prominent?: boolean;
  iconOnly?: boolean;
}) {
  const [state, setState] = useState<CopyState>("idle");
  // A quiet button is small; on a phone every one is the 44 px target.
  const phone = useIsMobile();
  const size = phone ? "lg" : prominent ? "md" : "sm";

  // "Copied" is a moment, not a state of the page: the timer takes it away.
  useEffect(() => {
    if (state !== "copied") return;
    const timer = window.setTimeout(() => setState("idle"), COPIED_MS);
    return () => window.clearTimeout(timer);
  }, [state]);

  async function copy() {
    try {
      // Outside a secure context `navigator.clipboard` is undefined and this
      // line throws: the same outcome as a refusal.
      await navigator.clipboard.writeText(value);
      setState("copied");
    } catch {
      setState("failed");
    }
  }

  return (
    <span className="copy">
      {iconOnly ? (
        <Button
          variant="ghost"
          size={size}
          iconOnly
          aria-label={what ? `${text} ${what}` : text}
          icon={state === "copied" ? <CheckIcon /> : <CopyIcon />}
          onClick={() => void copy()}
        />
      ) : (
        <Button
          variant={prominent ? "primary" : "ghost"}
          size={size}
          block={prominent && phone}
          icon={<CopyIcon />}
          onClick={() => void copy()}
        >
          {text}
          {what && <span className="visually-hidden"> {what}</span>}
        </Button>
      )}
      {/* Always in the page, so the screen reader announces the text when it appears. */}
      <span role="status" className={iconOnly ? "visually-hidden" : "copy-note"}>
        {state === "copied" &&
          (iconOnly ? (
            "Copied"
          ) : (
            <>
              <CheckIcon />
              Copied
            </>
          ))}
      </span>
      {state === "failed" && (
        <span role="alert" className="copy-failed">
          The browser blocked the clipboard. Copy it by hand: <code className="copy-value">{value}</code>
        </span>
      )}
    </span>
  );
}

/**
 * An ID in full with its copy button and a small label ("SESSION ID"), for the
 * head of the page the ID belongs to.
 */
export function IdLine({ label, value }: { label: string; value: string }) {
  return (
    <div className="id-line">
      <span className="kicker">{label}</span>
      <code className="copy-value">{value}</code>
      <CopyButton value={value} what={label.charAt(0).toLowerCase() + label.slice(1)} />
    </div>
  );
}
