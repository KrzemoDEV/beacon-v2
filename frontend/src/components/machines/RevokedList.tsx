import { useEffect, useRef } from "react";
import type { MachineSummary } from "../../api/client";
import { ago } from "../../sessions";
import { useIsMobile } from "../../useIsMobile";
import { BanIcon } from "../icons";
import { SectionCount, SectionHeader, StatusPill } from "../ui";
import { MachineMenu } from "./MachineMenu";
import { useQuarantined } from "./useQuarantined";

function RevokedRow({ machine, now }: { machine: MachineSummary; now: number }) {
  const quarantined = useQuarantined(machine.machine_id);
  return (
    <li className="mach-revoked-row">
      <span className="mach-revoked-pill">
        <StatusPill tone="idle" label="revoked" />
      </span>
      <div className="mach-revoked-id">
        <span className="mach-revoked-name">{machine.name}</span>
        <span className="mach-revoked-meta">
          <bdi>{machine.hostname ?? "no hostname"}</bdi>
          {machine.revoked_at && (
            <>
              {" · revoked "}
              <time dateTime={machine.revoked_at}>{ago(machine.revoked_at, now)} ago</time>
            </>
          )}
          {quarantined && " · ledger quarantined"}
        </span>
      </div>
      <span className="mach-revoked-seen">
        {machine.last_seen_at ? (
          <>
            last report <time dateTime={machine.last_seen_at}>{ago(machine.last_seen_at, now)} ago</time>
          </>
        ) : (
          "never reported"
        )}
      </span>
      <MachineMenu machineId={machine.machine_id} name={machine.name} />
    </li>
  );
}

/**
 * Revoked machines, grey: one dim row each, under their own heading. Their tokens are no longer
 * accepted. After a revoke the focus lands here (`focusRequested`), where the machine went, since
 * the button that was pressed is gone with its card.
 */
export function RevokedList({
  machines,
  now,
  focusRequested,
  onFocused,
}: {
  machines: MachineSummary[];
  now: number;
  focusRequested: boolean;
  onFocused: () => void;
}) {
  const phone = useIsMobile();
  const section = useRef<HTMLElement>(null);
  useEffect(() => {
    if (!focusRequested) return;
    section.current?.focus();
    onFocused();
  }, [focusRequested, onFocused]);

  return (
    // -1: focusable by script only; the section is named by its heading.
    <section ref={section} tabIndex={-1} className="mach-revoked" aria-labelledby="mach-revoked-title">
      {phone ? (
        <div className="mach-head">
          <SectionHeader
            id="mach-revoked-title"
            tone="neutral"
            size="sm"
            icon={<BanIcon />}
            title="Revoked"
            caption="Tokens no longer accepted"
            end={<SectionCount size="sm">{machines.length}</SectionCount>}
            level={2}
          />
        </div>
      ) : (
        <h3 id="mach-revoked-title" className="mach-kicker">
          Revoked · {machines.length}
        </h3>
      )}
      <ul className="mach-revoked-list">
        {machines.map((machine) => (
          <RevokedRow key={machine.machine_id} machine={machine} now={now} />
        ))}
      </ul>
    </section>
  );
}
