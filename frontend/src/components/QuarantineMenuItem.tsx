import { useMutation } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { ledgerApi } from "../api/ledger";
import { liveQuarantine, useQuarantines, useRefreshLedger } from "../ledger";
import { useIsMobile } from "../useIsMobile";
import { Button, MenuItem, ResponsiveOverlay, useMenuClose } from "./ui";

/**
 * "Quarantine ledger" / "Lift quarantine" for a ⋯ `Menu`: it hides a machine's or a session's
 * ledger entries (in every project) from digests, search and checkpoints, or shows them again.
 * The entries stay (the ledger is append-only); the panel marks the source as quarantined.
 * Which of the two the item is comes from the quarantine list, so every ⋯ menu agrees.
 *
 * Both items are `MenuItem keepOpen`: a menu's children are gone once it closes, and with them
 * the confirmation and any error. Quarantining asks first, in a popover (a sheet on a phone) with a
 * destructive button; lifting is reversible and runs at once. When the request has gone through
 * the item closes the menu itself (`useMenuClose`), which returns the focus to the menu's button;
 * a refusal stays in the menu, or in the confirmation, with its reason.
 */
export function QuarantineMenuItem({
  sourceKind,
  sourceId,
  name,
}: {
  sourceKind: "session" | "machine";
  sourceId: string;
  /** What the person calls the source ("studio · billing-api", a machine's name). */
  name: string;
}) {
  const closeMenu = useMenuClose();
  // The confirmation is a sheet on a phone: its buttons are the 44 px size.
  const size = useIsMobile() ? "lg" : "sm";
  const refresh = useRefreshLedger();
  const live = liveQuarantine(useQuarantines().data, sourceKind, sourceId);
  const [confirming, setConfirming] = useState(false);
  // Set when a request went through. The menu closes in an effect, after the confirmation has
  // unmounted: a confirmation that is a modal sheet would still hold the rest of the page inert,
  // the menu's button included, and the focus could not return to it.
  const [finished, setFinished] = useState(false);
  useEffect(() => {
    if (finished) closeMenu();
  }, [finished, closeMenu]);

  const quarantine = useMutation({
    mutationFn: () =>
      ledgerApi.quarantine({ source_kind: sourceKind, source_id: sourceId, reason: "from the panel" }),
    onSuccess: async () => {
      await refresh();
      setConfirming(false);
      setFinished(true);
    },
  });
  const lift = useMutation({
    mutationFn: (quarantineId: string) => ledgerApi.lift(quarantineId),
    onSuccess: async () => {
      await refresh();
      setFinished(true);
    },
  });

  if (live) {
    return (
      <>
        <MenuItem
          keepOpen
          disabled={lift.isPending}
          label={lift.isPending ? "Lifting quarantine…" : "Lift quarantine"}
          onSelect={() => lift.mutate(live.quarantine_id)}
        />
        {lift.error && (
          <p role="alert" className="quarantine-error">
            {lift.error.message}
          </p>
        )}
      </>
    );
  }

  return (
    <ResponsiveOverlay
      title={`Quarantine ${name}?`}
      open={confirming}
      onOpenChange={(open) => {
        setConfirming(open);
        if (!open) quarantine.reset();
      }}
      align="end"
      footer={
        <div className="quarantine-actions">
          <Button size={size} onClick={() => setConfirming(false)}>
            Cancel
          </Button>
          <Button
            variant="destructive"
            size={size}
            loading={quarantine.isPending}
            onClick={() => quarantine.mutate()}
          >
            Quarantine ledger
          </Button>
        </div>
      }
      trigger={(props) => (
        <MenuItem
          keepOpen
          destructive
          label="Quarantine ledger…"
          aria-haspopup={props["aria-haspopup"]}
          aria-expanded={props["aria-expanded"]}
          aria-controls={props["aria-controls"]}
          onSelect={props.onClick}
        />
      )}
    >
      {() => (
        <>
          <p>
            Its ledger entries stay, but drop out of digests, search and checkpoints in every
            project. Lift the quarantine to show them again.
          </p>
          {quarantine.error && <p role="alert">{quarantine.error.message}</p>}
        </>
      )}
    </ResponsiveOverlay>
  );
}
