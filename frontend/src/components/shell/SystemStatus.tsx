import type { ReactNode } from "react";
import { useAiStatus } from "../../chat";
import { useHealth, useMachines } from "../../queries";
import {
  DEFAULT_STALE_AFTER_S,
  aiLine,
  databaseLine,
  machinesLine,
  offlineMachines,
  workerLine,
  type Tone as HealthTone,
} from "../../systemStatus";
import { Lamp, type StatusTone } from "../ui";
import type { Connection } from "./usePanelStream";

const CONNECTION_WORD: Record<Connection, { tone: HealthTone; text: string }> = {
  live: { tone: "ok", text: "live" },
  connecting: { tone: "unknown", text: "connecting" },
  reconnecting: { tone: "warn", text: "reconnecting" },
};

// A row's tone is a lamp colour and the colour of its word; the word is always there too, so the
// state never rests on colour alone. "Unknown" is a hollow lamp.
const LAMP: Record<HealthTone, StatusTone> = { ok: "done", warn: "waiting", bad: "error", unknown: "idle" };

/** One line of the system status: the label on the left, a lamp and a word on the right. */
export function StatusRow({
  tone,
  label,
  children,
}: {
  tone: HealthTone;
  label: string;
  children: ReactNode;
}) {
  return (
    <li className="app-status-row" data-tone={tone}>
      <span className="app-status-label">{label}</span>
      <span className="app-status-value">
        <Lamp tone={LAMP[tone]} hollow={tone === "unknown"} />
        {children}
      </span>
    </li>
  );
}

/**
 * Is the panel live, is the backend healthy, how many machines report, can the orchestrator reach
 * its model: the foot of the sidebar and a card in the phone's More sheet. Every line has a state
 * for "still asking" and "could not ask"; none of them throws. `detailed` (the sheet has the
 * room) names the machines that are not reporting.
 */
export function SystemStatus({
  connection,
  detailed = false,
}: {
  connection: Connection;
  detailed?: boolean;
}) {
  const health = useHealth();
  const machines = useMachines();
  const ai = useAiStatus();
  const now = Date.now();

  const staleAfter = health.data?.stale_after_seconds ?? DEFAULT_STALE_AFTER_S;
  const fleet = machinesLine(machines, staleAfter, now);
  const quiet = detailed && machines.data ? offlineMachines(machines.data, staleAfter, now) : [];
  const fleetText =
    quiet.length === 0
      ? fleet.text
      : `${fleet.text} · ${quiet[0].name} off${quiet.length > 1 ? ` +${quiet.length - 1}` : ""}`;

  return (
    <section className="app-status" aria-labelledby="app-status-title">
      <h2 id="app-status-title" className="app-status-title">
        System status
      </h2>
      <ul className="app-status-rows">
        <StatusRow tone={CONNECTION_WORD[connection].tone} label="Live updates">
          {CONNECTION_WORD[connection].text}
        </StatusRow>
        <StatusRow tone={databaseLine(health).tone} label="Database">
          {databaseLine(health).text}
        </StatusRow>
        <StatusRow tone={workerLine(health, now).tone} label="Worker">
          {workerLine(health, now).text}
        </StatusRow>
        <StatusRow tone={fleet.tone} label="Machines">
          {fleetText}
        </StatusRow>
        <StatusRow tone={aiLine(ai).tone} label="AI endpoint">
          {aiLine(ai).text}
        </StatusRow>
      </ul>
      <p className="app-status-version">
        {health.data ? `Beacon ${health.data.version}` : "Beacon, version unknown"}
      </p>
    </section>
  );
}
