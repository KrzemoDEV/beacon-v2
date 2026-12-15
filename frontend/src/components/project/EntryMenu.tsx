import { useMutation } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { type LedgerEntry, ledgerApi } from "../../api/ledger";
import { useIsMobile } from "../../useIsMobile";
import { Button, Menu, MenuItem, ResponsiveOverlay, TextField, useMenuClose } from "../ui";
import { CopyMenuItem } from "./CopyMenuItem";
import { refusalText } from "./refusal";
import { useRefreshProjectLedger } from "./refresh";

/**
 * "Retract…" in the entry's menu. A retraction cannot be undone (the entry drops out of digests,
 * search and checkpoints; a new entry is the way to say it again), so it asks first, in a popover
 * (a sheet on a phone) with a destructive button and an optional reason. The menu closes after the
 * request has gone through; a refusal stays in the confirmation with its reason.
 */
function RetractItem({ slug, entry }: { slug: string; entry: Pick<LedgerEntry, "id" | "seq"> }) {
  const closeMenu = useMenuClose();
  const size = useIsMobile() ? "lg" : "sm";
  const refresh = useRefreshProjectLedger();
  const [confirming, setConfirming] = useState(false);
  const [reason, setReason] = useState("");
  // The menu closes in an effect, after the confirmation has unmounted: a modal sheet would still
  // hold the page inert, the menu's button included, and the focus could not return to it.
  const [finished, setFinished] = useState(false);
  useEffect(() => {
    if (finished) closeMenu();
  }, [finished, closeMenu]);

  const retract = useMutation({
    mutationFn: () => ledgerApi.retract(slug, entry.id, reason.trim()),
    onSuccess: async () => {
      await refresh();
      setConfirming(false);
      setFinished(true);
    },
  });

  function dismiss() {
    // Already retracted, or archived meanwhile: what is on screen is out of date. Read it again only now,
    // or the entry would lose its Retract item, and the confirmation with it, before the refusal is read.
    if (retract.error) void refresh();
    retract.reset();
    setReason("");
    setConfirming(false);
  }

  return (
    <ResponsiveOverlay
      title={`Retract #${entry.seq}?`}
      open={confirming}
      onOpenChange={(open) => (open ? setConfirming(true) : dismiss())}
      align="end"
      width={380}
      footer={
        <div className="proj-confirm-actions">
          <Button size={size} onClick={dismiss}>
            Cancel
          </Button>
          <Button variant="destructive" size={size} loading={retract.isPending} onClick={() => retract.mutate()}>
            Retract #{entry.seq}
          </Button>
        </div>
      }
      trigger={(props) => (
        <MenuItem
          keepOpen
          destructive
          label="Retract…"
          aria-haspopup={props["aria-haspopup"]}
          aria-expanded={props["aria-expanded"]}
          aria-controls={props["aria-controls"]}
          onSelect={props.onClick}
        />
      )}
    >
      {() => (
        <div className="proj-confirm">
          <p>
            Appends a retraction: #{entry.seq} drops out of digests, search and checkpoints. The entry stays in the
            ledger, and a retraction cannot be retracted.
          </p>
          <TextField
            label="Why (kept in the ledger)"
            value={reason}
            maxLength={500}
            onChange={setReason}
            error={
              retract.error
                ? refusalText(retract.error, {
                    entry_retracted: `#${entry.seq} is already retracted.`,
                    project_archived: "This project is archived: its ledger is read-only.",
                    secret_detected: "The reason looks like it holds a secret. Take it out and try again.",
                  })
                : undefined
            }
          />
        </div>
      )}
    </ResponsiveOverlay>
  );
}

/** The ⋯ menu of an entry: Copy ID, and Retract while the entry can still be retracted. */
export function EntryMenu({
  slug,
  entry,
  canRetract,
}: {
  slug: string;
  entry: Pick<LedgerEntry, "id" | "seq">;
  canRetract: boolean;
}) {
  const phone = useIsMobile();
  return (
    <Menu label={`More actions for #${entry.seq}`} size={phone ? "lg" : "md"}>
      <CopyMenuItem label="Copy ID" value={entry.id} />
      {canRetract && <RetractItem slug={slug} entry={entry} />}
    </Menu>
  );
}
