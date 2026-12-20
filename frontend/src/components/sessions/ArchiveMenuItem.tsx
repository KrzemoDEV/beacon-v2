import { useEffect, useState } from "react";
import type { KillOutcome } from "../../api/sessions";
import { useArchiveSession, useUnarchiveSession } from "../../sessionQueries";
import { useIsMobile } from "../../useIsMobile";
import { Button, MenuItem, ResponsiveOverlay, useMenuClose } from "../ui";

/** What archiving did on the session's machine, in the person's words. */
export function killOutcomeText(kill: KillOutcome | null): string {
  switch (kill) {
    case "sent":
      return "Archived. Its machine was asked to end the session.";
    case "already_ended":
      return "Archived. The session had already ended.";
    case "agent_offline":
      return "Archived. No machine agent is connected, so the session may still be running there.";
    case "not_found":
      return "Archived. Its machine is not enrolled, so the session may still be running there.";
    case "unsupported":
      return "Archived. Its machine agent cannot end this session; end it there by hand.";
    case "skipped":
      return "Archived. A session a person started is left running; end it there by hand.";
    case null:
      return "Already archived.";
  }
}

/**
 * "Archive…" / "Unarchive" for a session's ⋯ menu. Archiving asks first (it ends the session on its
 * machine and gives its task back), then shows what happened on the machine in the confirmation
 * until the person closes it; the archive itself always goes through. Unarchiving is reversible and
 * runs at once. The pattern is `QuarantineMenuItem`'s: `keepOpen` items, the menu closed in an effect
 * once the confirmation has gone.
 */
export function ArchiveMenuItem({
  sessionId,
  name,
  archived,
}: {
  sessionId: string;
  /** What the person calls the session ("studio · billing-api"). */
  name: string;
  archived: boolean;
}) {
  const closeMenu = useMenuClose();
  const size = useIsMobile() ? "lg" : "sm";
  const archive = useArchiveSession();
  const unarchive = useUnarchiveSession();
  const [confirming, setConfirming] = useState(false);
  const [finished, setFinished] = useState(false);
  useEffect(() => {
    if (finished) closeMenu();
  }, [finished, closeMenu]);

  if (archived && !archive.isSuccess) {
    return (
      <>
        <MenuItem
          keepOpen
          disabled={unarchive.isPending}
          label={unarchive.isPending ? "Unarchiving…" : "Unarchive"}
          onSelect={() =>
            unarchive.mutate(sessionId, { onSuccess: () => setFinished(true) })
          }
        />
        {unarchive.error && (
          <p role="alert" className="quarantine-error">
            {unarchive.error.message}
          </p>
        )}
      </>
    );
  }

  const done = archive.data;
  return (
    <ResponsiveOverlay
      title={done ? `${name} archived` : `Archive ${name}?`}
      open={confirming}
      onOpenChange={(open) => {
        setConfirming(open);
        if (!open) {
          if (archive.isSuccess) setFinished(true);
          archive.reset();
        }
      }}
      align="end"
      footer={
        <div className="quarantine-actions">
          {done ? (
            <Button
              size={size}
              onClick={() => {
                setConfirming(false);
                archive.reset();
                setFinished(true);
              }}
            >
              Close
            </Button>
          ) : (
            <>
              <Button size={size} onClick={() => setConfirming(false)}>
                Cancel
              </Button>
              <Button
                variant="destructive"
                size={size}
                loading={archive.isPending}
                onClick={() => archive.mutate(sessionId)}
              >
                Archive session
              </Button>
            </>
          )}
        </div>
      }
      trigger={(props) => (
        <MenuItem
          keepOpen
          destructive
          label="Archive…"
          aria-haspopup={props["aria-haspopup"]}
          aria-expanded={props["aria-expanded"]}
          aria-controls={props["aria-controls"]}
          onSelect={props.onClick}
        />
      )}
    >
      {() =>
        done ? (
          <p role="status">{killOutcomeText(done.kill)}</p>
        ) : (
          <>
            <p>
              It leaves the session lists and counts, the task it holds goes
              back to the queue, and its machine is asked to end it. A new event
              from the session brings it back.
            </p>
            {archive.error && <p role="alert">{archive.error.message}</p>}
          </>
        )
      }
    </ResponsiveOverlay>
  );
}
