import type { KillOutcome } from "../../api/sessions";
import { useCloseSession } from "../../sessionQueries";
import { useIsMobile } from "../../useIsMobile";
import { Button, ResponsiveOverlay } from "../ui";

/** What closing did on the session's machine, in the person's words. */
export function closeOutcomeText(kill: KillOutcome): string {
  switch (kill) {
    case "sent":
      return "Closed. Its machine was asked to stop the session and remove its terminal.";
    case "already_ended":
      return "The session had already ended.";
    case "agent_offline":
      return "No machine agent is connected, so the session may still be running there. Try again once it is.";
    case "not_found":
      return "Its machine is not enrolled, so the session may still be running there.";
    case "unsupported":
      return "Its machine agent cannot end this session; end it there by hand.";
    case "skipped":
      return "Nothing was sent: only a session Beacon started can be closed.";
  }
}

/**
 * "Close…" for an archived session Beacon started: its machine's agent stops it and removes its
 * terminal (the tmux session), so the machine has room for a new session again. Confirmed first,
 * then the dialog says what the machine was asked until the person dismisses it.
 */
export function CloseSessionButton({ sessionId, name }: { sessionId: string; name: string }) {
  const phone = useIsMobile();
  const size = phone ? "lg" : "sm";
  const close = useCloseSession();
  return (
    <ResponsiveOverlay
      title={close.data ? `${name} closed` : `Close ${name}?`}
      width={360}
      onOpenChange={(open) => {
        if (!open) close.reset();
      }}
      trigger={(props) => (
        <Button {...props} size={size} variant="danger" aria-label={`Close ${name}`}>
          Close…
        </Button>
      )}
    >
      {({ close: dismiss }) => (
        <div className="tk-confirm">
          {close.data ? (
            <p role="status">{closeOutcomeText(close.data.kill)}</p>
          ) : (
            <p>
              Its machine stops the session and removes its terminal, killing the process if it does not leave on its own. The
              session stays archived.
            </p>
          )}
          {close.error && <p role="alert">{close.error.message}</p>}
          <div className="tk-confirm-actions">
            {close.data ? (
              <Button size={size} onClick={dismiss}>
                Done
              </Button>
            ) : (
              <>
                <Button variant="destructive" size={size} loading={close.isPending} onClick={() => close.mutate(sessionId)}>
                  Close the session
                </Button>
                <Button variant="ghost" size={size} onClick={dismiss}>
                  Keep it
                </Button>
              </>
            )}
          </div>
        </div>
      )}
    </ResponsiveOverlay>
  );
}
