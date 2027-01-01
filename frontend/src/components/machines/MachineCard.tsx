import { Link } from "react-router";
import type { MachineSummary } from "../../api/client";
import { machineState, statePill } from "../../machines";
import { ago, machineSessionsPath } from "../../sessions";
import { useIsMobile } from "../../useIsMobile";
import { ClockIcon, LockIcon, PulseIcon, ShieldIcon, TerminalIcon } from "../icons";
import { StatusPill, Tag } from "../ui";
import { AgentActions } from "./AgentActions";
import { AgentRow } from "./AgentRow";
import { MachineMenu } from "./MachineMenu";
import { useQuarantined } from "./useQuarantined";
import { RevokeConfirm } from "./RevokeConfirm";

function plural(n: number, word: string): string {
  return `${n} ${word}${n === 1 ? "" : "s"}`;
}

/**
 * One enrolled machine: its state (lamp bar on the left, pill with the word), when it last
 * reported, its name and platform, the agent row with the switch, the agent's recent actions,
 * the tools its sessions used, and the quiet actions at the bottom.
 */
export function MachineCard({
  machine,
  staleAfter,
  now,
  onRevoked,
}: {
  machine: MachineSummary;
  staleAfter: number;
  now: number;
  onRevoked: () => void;
}) {
  const phone = useIsMobile();
  const quarantined = useQuarantined(machine.machine_id);
  const state = machineState(machine, staleAfter, now);
  const pill = statePill(machine, state, now);
  const platform = [machine.os, machine.arch].filter(Boolean).join(" ");
  const sessions = Object.values(machine.sessions.by_status).reduce((sum, n) => sum + n, 0);

  return (
    <article className="mach-card" data-tone={pill.tone} aria-label={machine.name}>
      <header className="mach-card-head">
        <StatusPill tone={pill.tone} label={pill.label} />
        <span className="mach-seen">
          <ClockIcon />
          {machine.last_seen_at ? (
            <time dateTime={machine.last_seen_at}>{ago(machine.last_seen_at, now)} ago</time>
          ) : (
            "never"
          )}
          <span className="visually-hidden"> (last report)</span>
        </span>
      </header>
      <div className="mach-id">
        <h3 className="mach-name">{machine.name}</h3>
        {/* Text the machine reports about itself: each part is isolated so a direction mark in one cannot reorder the other. */}
        <span className="mach-host">
          <bdi>{machine.hostname ?? "no hostname"}</bdi>
          {platform && (
            <>
              {" · "}
              <bdi>{platform}</bdi>
            </>
          )}
        </span>
      </div>
      <div className="mach-body">
        <AgentRow machine={machine} now={now} />
        <div className="mach-actions-open">
          <AgentActions machine={machine} now={now} />
        </div>
        <ul className="mach-tags" aria-label="Tools and facts">
          {machine.tools.map((tool) => (
            <li key={tool}>
              <Tag icon={<TerminalIcon />}>{tool}</Tag>
            </li>
          ))}
          {machine.sessions.stale > 0 && (
            <li>
              <Tag icon={<PulseIcon />}>{plural(machine.sessions.stale, "stale session")}</Tag>
            </li>
          )}
          {quarantined && (
            <li>
              <Tag tone="waiting" icon={<ShieldIcon />}>
                ledger quarantined
              </Tag>
            </li>
          )}
          {!phone && (
            <li>
              <Tag icon={<LockIcon />}>enrolled {ago(machine.enrolled_at, now)} ago</Tag>
            </li>
          )}
        </ul>
      </div>
      <footer className="mach-foot">
        {sessions > 0 ? (
          <Link className="mach-sessions" to={machineSessionsPath(machine.name)}>
            <PulseIcon />
            <span className="mach-sessions-text">
              Sessions · {sessions}
              {/* The count is every session the machine reported; the board it opens lists only those in a project. */}
              <span className="mach-sessions-note"> incl. unlinked</span>
            </span>
          </Link>
        ) : (
          <span className="mach-sessions">
            <PulseIcon />
            Sessions · {sessions}
          </span>
        )}
        <span className="mach-spacer" />
        <RevokeConfirm machine={machine} now={now} onRevoked={onRevoked} />
        <MachineMenu machineId={machine.machine_id} name={machine.name} />
      </footer>
    </article>
  );
}
