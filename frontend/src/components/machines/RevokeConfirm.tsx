import { useMutation, useQueryClient } from "@tanstack/react-query";
import { api, type MachineSummary } from "../../api/client";
import { revokeFacts } from "../../machines";
import { machinesKey } from "../../queries";
import { useIsMobile } from "../../useIsMobile";
import { BanIcon } from "../icons";
import { Button, FactList, FactRow, ResponsiveOverlay } from "../ui";

/**
 * "Revoke…" on a machine card. Revoking cannot be undone, so the button opens a confirmation
 * (a popover on a desktop, a sheet on a phone) that says what stops and what stays, and is
 * confirmed with a destructive button, never a yellow one.
 */
export function RevokeConfirm({
  machine,
  now,
  onRevoked,
}: {
  machine: MachineSummary;
  now: number;
  /** The machine is revoked and the list has been read again; its card is gone by now. */
  onRevoked: () => void;
}) {
  const queryClient = useQueryClient();
  const phone = useIsMobile();
  const facts = revokeFacts(machine, now);

  const revoke = useMutation({
    mutationFn: () => api.revoke(machine.machine_id),
    // The machine moves to the Revoked list: mark the list stale and re-read it.
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: machinesKey });
      // This runs after the card has unmounted, so only the parent can say where the focus goes.
      onRevoked();
    },
  });

  return (
    <ResponsiveOverlay
      title={`Revoke ${machine.name}?`}
      width={380}
      // A refusal belongs to one attempt: it must not greet the next opening.
      onOpenChange={(open) => {
        if (!open) revoke.reset();
      }}
      trigger={(props) => (
        <Button
          {...props}
          variant="ghost"
          size={phone ? "lg" : "sm"}
          icon={<BanIcon />}
          aria-label={`Revoke ${machine.name}…`}
        >
          Revoke…
        </Button>
      )}
    >
      {({ close }) => (
        <div className="mach-revoke">
          <p className="mach-revoke-text">
            Beacon stops accepting <b>{machine.name}</b>&rsquo;s token at once: its hooks can no longer report
            and its agent can no longer start or stop sessions. Its sessions stay in the history; its ledger
            entries stay unless you quarantine them. To use it again, add it as a new machine.
          </p>
          <FactList>
            <FactRow label="Last report" mono value={facts.lastReport} />
            <FactRow label="Agent" value={facts.agent} />
            <FactRow label="Sessions" value={facts.sessions} />
          </FactList>
          {revoke.error && (
            <p role="alert" className="mach-error">
              {revoke.error.message}
            </p>
          )}
          <div className="mach-revoke-actions">
            <Button
              variant="destructive"
              size={phone ? "lg" : "md"}
              icon={<BanIcon />}
              loading={revoke.isPending}
              onClick={() => revoke.mutate()}
            >
              Revoke {machine.name}
            </Button>
            <Button variant="ghost" size={phone ? "lg" : "md"} onClick={close}>
              Cancel
            </Button>
          </div>
        </div>
      )}
    </ResponsiveOverlay>
  );
}
