import type { ReactNode } from "react";
import { useIsMobile } from "../../useIsMobile";
import { AlertIcon, RefreshIcon } from "../icons";
import { Button, Callout } from "../ui";
import { failureLine, failureSentence } from "./failure";

/**
 * A page or section that could not load, in place of its content (guide: States, Error): what
 * failed in words, what still works (`children`), the technical line to copy into a bug report
 * ("GET /api/sessions · 503 Service Unavailable") and Retry. Red when the content is broken, amber
 * (`tone="waiting"`) when only something the page can do without is down. Data the page already
 * shows stays on screen next to it. It is announced (`role="alert"`) because it appears after
 * a request failed.
 */
export function PageError({
  title,
  error,
  onRetry,
  tone = "error",
  children,
}: {
  /** What failed, as a title: "Could not load sessions". */
  title: string;
  error: unknown;
  onRetry?: () => void;
  tone?: "error" | "waiting";
  /** What still works and what to do meanwhile. */
  children?: ReactNode;
}) {
  const phone = useIsMobile();
  return (
    <Callout
      tone={tone}
      title={title}
      icon={<AlertIcon />}
      alert
      extra={<code className="app-error-line">{failureLine(error)}</code>}
      actions={
        onRetry && (
          <Button variant="secondary" size={phone ? "lg" : "sm"} icon={<RefreshIcon />} onClick={onRetry}>
            Retry
          </Button>
        )
      }
    >
      {failureSentence(error)}
      {children && <> {children}</>}
    </Callout>
  );
}
