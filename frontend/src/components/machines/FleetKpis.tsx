import { nameList, type Fleet } from "../../machines";
import { useIsMobile } from "../../useIsMobile";
import { MonitorIcon, PlugIcon, PulseIcon, TerminalIcon } from "../icons";
import { KpiTile, StackedBar } from "../ui";

/** "studio 2 · build-box 1" for the Managed sessions tile. */
function managedLine(fleet: Fleet): string {
  if (fleet.agentsConnected === 0) return "no agent connected";
  return fleet.managed.by.length === 0
    ? "none started by Beacon"
    : fleet.managed.by.map((m) => `${m.name} ${m.count}`).join(" · ");
}

/** What is wrong with the machines that do not report: silent too long, or never heard from. */
function quietLine(fleet: Fleet, max: number): string {
  const parts = [
    fleet.stale.length > 0 && `stale · ${nameList(fleet.stale, max)}`,
    fleet.noReport.length > 0 && `no report yet · ${nameList(fleet.noReport, max)}`,
  ].filter(Boolean);
  return parts.length > 0 ? parts.join(" · ") : "all reporting";
}

function agentsLine(fleet: Fleet): string {
  const parts = [
    fleet.agentsOffline.length > 0 && `${nameList(fleet.agentsOffline)} offline`,
    fleet.agentsNone.length > 0 && `${nameList(fleet.agentsNone)} none`,
  ].filter(Boolean);
  return parts.length > 0 ? parts.join(" · ") : "all connected";
}

/** The four headline numbers over the enrolled machines. A row on a desktop, a strip that scrolls on a phone. */
export function FleetKpis({ fleet }: { fleet: Fleet }) {
  const phone = useIsMobile();
  const quiet = fleet.total - fleet.reporting;
  return (
    <div
      className="mach-kpis"
      // A strip that scrolls sideways must be reachable by keyboard too.
      {...(phone ? { role: "group", "aria-label": "Fleet summary", tabIndex: 0 } : {})}
    >
      <KpiTile
        tone="machines"
        label="Reporting"
        value={fleet.reporting}
        unit={`/ ${fleet.total}`}
        icon={<MonitorIcon />}
        meta={
          <>
            <StackedBar
              label="Machines"
              segments={[
                { label: "reporting", count: fleet.reporting, tone: "done" },
                { label: "not reporting", count: quiet, tone: "idle" },
              ]}
            />
            <span className="mach-kpi-line">{quietLine(fleet, phone ? 1 : 2)}</span>
          </>
        }
      />
      <KpiTile
        tone="done"
        label={phone ? "Agents" : "Agents connected"}
        value={fleet.agentsConnected}
        unit={`/ ${fleet.total}`}
        icon={<PlugIcon />}
        meta={agentsLine(fleet)}
      />
      <KpiTile
        tone="working"
        label={phone ? "Managed" : "Managed sessions"}
        value={fleet.managed.total}
        unit="running"
        icon={<PulseIcon />}
        meta={managedLine(fleet)}
      />
      <KpiTile
        tone="neutral"
        label="Tools"
        value={fleet.tools.length}
        unit={fleet.tools.length === 1 ? "kind" : "kinds"}
        icon={<TerminalIcon />}
        meta={
          fleet.tools.length === 0
            ? "no session has reported yet"
            : fleet.tools.map((t) => `${t.tool} ${t.machines}`).join(" · ")
        }
      />
    </div>
  );
}
