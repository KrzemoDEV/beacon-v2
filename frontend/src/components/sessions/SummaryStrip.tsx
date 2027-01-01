import { Link } from "react-router";
import type { SessionSummary } from "../../api/client";
import { useHealth, useMachines, useProjects } from "../../queries";
import { useSessionStats } from "../../sessionQueries";
import {
  STATUS_LABEL,
  STATUS_ORDER,
  ago,
  needsYou,
  projectRows,
  type ProjectRow,
  quietestMachine,
  statusSegments,
  taskBars,
  tasksInFlight,
} from "../../sessions";
import { DEFAULT_STALE_AFTER_S, machineCounts } from "../../systemStatus";
import { useTaskCounts } from "../../tasks";
import { useIsMobile } from "../../useIsMobile";
import { BellIcon, BoardIcon, FolderIcon, MonitorIcon, PulseIcon } from "../icons";
import { failureSentence } from "../shell";
import { KpiTile, Legend, LegendRow, Skeleton, StackedBar, StatusPill } from "../ui";
import { TaskBars } from "./TaskBars";

/** How many projects the "Projects" tile lists before it points at the Projects page. */
const PROJECTS_SHOWN = 3;

/**
 * Five tiles: who needs you, the sessions by status, the tasks by status, the projects the
 * sessions work for, the machines that report. The sessions' numbers are the server's true counts
 * (`/api/sessions/stats`), not a count of the capped list; `sessions` only says which of the ones
 * that need you finished, wait or failed. On a phone the strip scrolls sideways and the Sessions
 * tile becomes "Working".
 */
export function SummaryStrip({ sessions, now }: { sessions: SessionSummary[]; now: number }) {
  const mobile = useIsMobile();
  return (
    // A strip that scrolls sideways on a phone is reachable from the keyboard: it is a tab stop.
    <section className="sess-kpis" aria-label="Summary" {...(mobile ? { tabIndex: 0 } : {})}>
      <NeedsYouTile sessions={sessions} mobile={mobile} />
      <SessionsTile mobile={mobile} />
      <TasksTile />
      <ProjectsTile />
      <MachinesTile now={now} />
    </section>
  );
}

/** A tile whose numbers have not arrived, or could not: its place is kept. */
function TilePlaceholder({
  label,
  loadingLabel,
  error,
}: {
  label: string;
  loadingLabel: string;
  error: Error | null;
}) {
  if (!error) return <Skeleton kind="tile" label={loadingLabel} />;
  return (
    <KpiTile
      label={label}
      value="–"
      meta={<span role="alert">Could not load: {failureSentence(error)}</span>}
    />
  );
}

const NEEDS = ["ready", "waiting", "error", "done"] as const;

function NeedsYouTile({ sessions, mobile }: { sessions: SessionSummary[]; mobile: boolean }) {
  const stats = useSessionStats();
  if (!stats.data) {
    return <TilePlaceholder label="Needs you" loadingLabel="Loading the sessions summary" error={stats.error} />;
  }
  const waiting = needsYou(sessions);
  const total = STATUS_ORDER.reduce((sum, status) => sum + stats.data.by_status[status], 0);
  return (
    <KpiTile
      tone="accent"
      label="Needs you"
      value={stats.data.alerting}
      unit={mobile ? undefined : `of ${total} sessions`}
      icon={<BellIcon />}
      meta={
        stats.data.alerting === 0 ? (
          <p className="sess-kpi-note">Nothing is waiting for you.</p>
        ) : (
          <>
            <div className="sess-kpi-pills">
              {NEEDS.map((status) => {
                const count = waiting.filter((s) => s.status === status).length;
                return (
                  count > 0 && (
                    <StatusPill
                      key={status}
                      tone={status}
                      label={`${count} ${STATUS_LABEL[status]}`}
                      solid={status === "ready"}
                    />
                  )
                );
              })}
            </div>
            {!mobile && stats.data.oldest_alert_at && (
              <p className="sess-kpi-note">
                Oldest waits <strong>{ago(stats.data.oldest_alert_at)}</strong>
              </p>
            )}
          </>
        )
      }
    />
  );
}

function SessionsTile({ mobile }: { mobile: boolean }) {
  const stats = useSessionStats();
  if (!stats.data) {
    return (
      <TilePlaceholder
        label={mobile ? "Working" : "Sessions"}
        loadingLabel="Loading the sessions summary"
        error={stats.error}
      />
    );
  }
  const counts = stats.data.by_status;
  const total = STATUS_ORDER.reduce((sum, status) => sum + counts[status], 0);
  const segments = statusSegments(counts);
  return (
    <KpiTile
      tone="sessions"
      label={mobile ? "Working" : "Sessions"}
      value={mobile ? counts.working : total}
      unit={mobile ? `of ${total}` : undefined}
      icon={<PulseIcon />}
      meta={
        <>
          <div className="sess-kpi-bar">
            <StackedBar label="Sessions by status" segments={segments} />
          </div>
          {!mobile && (
            <Legend>
              {segments
                .filter((segment) => segment.count > 0)
                .map((segment) => (
                  <LegendRow key={segment.label} tone={segment.tone} label={segment.label} count={segment.count} />
                ))}
            </Legend>
          )}
        </>
      }
    />
  );
}

function TasksTile() {
  const counts = useTaskCounts();
  if (!counts.data) {
    return <TilePlaceholder label="Tasks by status" loadingLabel="Loading the task counts" error={counts.error} />;
  }
  return (
    <KpiTile
      tone="tasks"
      label="Tasks by status"
      value={tasksInFlight(counts.data.by_status)}
      unit="in flight"
      icon={<BoardIcon />}
      meta={<TaskBars bars={taskBars(counts.data.by_status)} />}
    />
  );
}

function ProjectsTile() {
  const stats = useSessionStats();
  const projects = useProjects();
  if (!stats.data) {
    return <TilePlaceholder label="Projects" loadingLabel="Loading the sessions summary" error={stats.error} />;
  }
  const rows = projectRows(stats.data, projects.data);
  const sessions = rows.reduce((sum, row) => sum + row.total, 0);
  return (
    <KpiTile
      tone="projects"
      label="Projects"
      value={rows.length}
      unit={`active · ${sessions} ${sessions === 1 ? "session" : "sessions"}`}
      icon={<FolderIcon />}
      meta={<ProjectBars rows={rows} />}
    />
  );
}

function ProjectBars({ rows }: { rows: ProjectRow[] }) {
  if (rows.length === 0) return <p className="sess-kpi-note">No session belongs to a project yet.</p>;
  const hidden = rows.length - PROJECTS_SHOWN;
  return (
    <>
      <ul className="sess-project-bars">
        {rows.slice(0, PROJECTS_SHOWN).map((row) => (
          <li key={row.projectId}>
            <span className="sess-project-name">{row.name}</span>
            <StackedBar label={`Sessions of ${row.name}`} segments={row.segments} />
            <span className="sess-project-count">{row.total}</span>
          </li>
        ))}
      </ul>
      {hidden > 0 && (
        <p className="sess-kpi-note">
          and {hidden} more · <Link to="/projects">Projects</Link>
        </p>
      )}
    </>
  );
}

function MachinesTile({ now }: { now: number }) {
  const machines = useMachines();
  const health = useHealth();
  if (!machines.data) {
    return <TilePlaceholder label="Machines" loadingLabel="Loading the machines" error={machines.error} />;
  }
  // The same threshold the sidebar's machine count uses.
  const staleAfter = health.data?.stale_after_seconds ?? DEFAULT_STALE_AFTER_S;
  const { reporting, total } = machineCounts(machines.data, staleAfter, now);
  if (total === 0) {
    return (
      <KpiTile
        tone="machines"
        label="Machines"
        value={0}
        icon={<MonitorIcon />}
        meta={
          <p className="sess-kpi-note">
            No machine is enrolled. <Link to="/machines">Add a machine</Link>
          </p>
        }
      />
    );
  }
  const quietest = quietestMachine(machines.data);
  const quiet = quietest && reporting < total ? quietest : null;
  return (
    <KpiTile
      tone="machines"
      label="Machines"
      value={reporting}
      unit={`/ ${total}`}
      icon={<MonitorIcon />}
      meta={
        <>
          <div className="sess-kpi-bar">
            <StackedBar
              label="Machines reporting"
              segments={[
                { label: "reporting", count: reporting, tone: "machines" },
                { label: "not reporting", count: total - reporting, tone: "idle" },
              ]}
            />
          </div>
          <p className="sess-kpi-note">
            <span className="sess-block">reporting</span>
            {quiet && (
              <span className="sess-nobreak">
                <strong>{quiet.name}</strong> {quiet.lastSeenAt ? `off ${ago(quiet.lastSeenAt, now)}` : "never seen"}
              </span>
            )}
          </p>
        </>
      }
    />
  );
}
