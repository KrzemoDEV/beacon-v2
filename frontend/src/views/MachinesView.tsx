import { useMutation } from "@tanstack/react-query";
import { useCallback, useState } from "react";
import { api } from "../api/client";
import { AddMachineModal } from "../components/machines/AddMachineModal";
import { FleetKpis } from "../components/machines/FleetKpis";
import { KbMcpCard } from "../components/machines/KbMcpCard";
import { MachineScroller } from "../components/machines/MachineScroller";
import { RevokedList } from "../components/machines/RevokedList";
import { MonitorIcon, PlusIcon, ShieldIcon } from "../components/icons";
import { PageError } from "../components/shell/PageError";
import { Button, EmptyState, Skeleton } from "../components/ui";
import { TopbarActions } from "../components/TopbarActions";
import { useKbMcpSetup } from "../kb";
import { groupMachines, summarizeFleet } from "../machines";
import { useHealth, useMachines } from "../queries";
import { DEFAULT_STALE_AFTER_S } from "../systemStatus";
import { useIsMobile } from "../useIsMobile";

const INGEST_NOTE = "Machines set up with the shared ingest secret report without enrolling and are not listed here.";

/** Machines: who reports, which agents are connected, and the way to add or revoke one. */
export function MachinesView() {
  const phone = useIsMobile();
  const query = useMachines();
  const staleAfter = useHealth().data?.stale_after_seconds ?? DEFAULT_STALE_AFTER_S;
  const mcpSetup = useKbMcpSetup().data;
  const [adding, setAdding] = useState(false);
  // A revoke moves a card to "Revoked", so the button that was pressed is gone: the list gets the focus.
  const [focusRevoked, setFocusRevoked] = useState(false);
  const revokedFocused = useCallback(() => setFocusRevoked(false), []);

  // One enrollment per open "Add machine" window; closing it drops the command.
  const enroll = useMutation({ mutationFn: (address: string) => api.enroll(address) });
  function openAdd() {
    setAdding(true);
    enroll.mutate("");
  }
  function closeAdd() {
    setAdding(false);
    enroll.reset();
  }

  const now = Date.now();
  const machines = query.data;
  const { enrolled, revoked } = groupMachines(machines ?? [], staleAfter, now);
  const nothingYet = machines !== undefined && machines.length === 0;

  // With no machines the empty state carries the page's one yellow action instead of the header.
  const addButton = (
    <Button
      variant="primary"
      size={phone ? "lg" : "md"}
      icon={<PlusIcon />}
      aria-label="Add machine"
      onClick={openAdd}
    >
      {phone ? "Add" : "Add machine"}
    </Button>
  );

  return (
    <section className="mach-page">
      {!nothingYet && <TopbarActions>{addButton}</TopbarActions>}

      {query.error && (
        <PageError title="Could not load machines" error={query.error} onRetry={() => void query.refetch()}>
          {machines ? "The list below is from the last time it loaded." : undefined}
        </PageError>
      )}

      {query.isPending && (
        <>
          <Skeleton kind="tile" count={4} label="Loading machines" className="mach-kpis" />
          <Skeleton kind="card" count={3} label="Loading enrolled machines" />
        </>
      )}

      {nothingYet && (
        <div className="mach-section">
          <div className="mach-empty">
            <EmptyState tone="machines" icon={<MonitorIcon />} title="No machines enrolled yet" actions={addButton}>
              Add a machine to see its sessions and agent here. {INGEST_NOTE}
            </EmptyState>
          </div>
        </div>
      )}

      {machines && machines.length > 0 && (
        <>
          <FleetKpis fleet={summarizeFleet(enrolled, staleAfter, now)} />
          <div className="mach-section">
            {enrolled.length > 0 ? (
              <MachineScroller
                machines={enrolled}
                staleAfter={staleAfter}
                now={now}
                onRevoked={() => setFocusRevoked(true)}
              />
            ) : (
              <div className="mach-empty">
                <EmptyState tone="machines" size="sm" icon={<MonitorIcon />} title="No enrolled machines">
                  Every machine is revoked. Add a new one to report again.
                </EmptyState>
              </div>
            )}
            {revoked.length > 0 && (
              <RevokedList machines={revoked} now={now} focusRequested={focusRevoked} onFocused={revokedFocused} />
            )}
            <p className="mach-note">
              <ShieldIcon />
              {INGEST_NOTE}
            </p>
          </div>
        </>
      )}

      {mcpSetup && <KbMcpCard setup={mcpSetup} />}

      {adding && (
        <AddMachineModal
          enrollment={enroll.data}
          requestedFor={enroll.variables}
          pending={enroll.isPending}
          error={enroll.error}
          onRequest={(address) => enroll.mutate(address)}
          onClose={closeAdd}
        />
      )}
    </section>
  );
}
