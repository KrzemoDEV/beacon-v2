import { Link } from "react-router";
import type { SessionStatus, SessionSummary, TaskSummary } from "../../api/client";
import { useFilteredSessions } from "../../sessionQueries";
import { STATUS_ORDER, ago, messageLine, type SessionCounts } from "../../sessions";
import { useUrlChoice } from "./useUrlChoice";
import { PulseIcon } from "../icons";
import { Button, EmptyState, LinkButton, SectionHeader, SegmentedTabs, type SegmentedItem } from "../ui";
import { SessionSection } from "./SessionSection";
import {
  AckButton,
  CopyIdButton,
  QuarantinedTag,
  SessionMenu,
  TaskChip,
  sessionPath,
  whereLabel,
} from "./SessionBits";
import { SessionStatusPill, WaitingTag } from "./SessionCard";

type Tab = "all" | SessionStatus;

const TAB_LABELS: Record<SessionStatus, string> = {
  working: "Working",
  waiting: "Waiting",
  error: "Error",
  idle: "Idle",
  done: "Done",
};

/** The tabs: All, then one per status, each with the server's true count when it is known. */
function tabItems(stats: SessionCounts | undefined): SegmentedItem[] {
  const total = stats ? STATUS_ORDER.reduce((sum, status) => sum + stats.by_status[status], 0) : undefined;
  return [
    { value: "all", label: "All", count: total },
    ...STATUS_ORDER.map((status) => ({
      value: status,
      label: TAB_LABELS[status],
      tone: status,
      count: stats?.by_status[status],
    })),
  ];
}

/**
 * The session monitor: one row per session, newest activity first (the order of the cache, which
 * the layout keeps), under tabs that filter by status. While the pointer is over the table the
 * layout holds the order still, so a row never moves under a click.
 *
 * A tab filters the list the page already holds. When the server has more sessions than that list
 * (it is capped at the newest page) the tab asks the server for that status instead, so Done and
 * Idle reach past the newest sessions. The same for a machine filter: `sessions` and `stats` are
 * already that machine's, and the server is asked for its list when the page's holds fewer than the
 * counts say.
 */
export function SessionMonitor({
  sessions,
  stats,
  machine,
  onShowAllMachines,
  tasks,
  slugs,
  now,
  onPointerOver,
}: {
  sessions: SessionSummary[];
  /** The counts of the sessions shown: the fleet's, or the machine filter's. */
  stats: SessionCounts | undefined;
  /** The machine the sessions are filtered to, if any. */
  machine: string | null;
  /** Removes the machine filter. */
  onShowAllMachines: () => void;
  /** session_id -> the task it holds. */
  tasks: Map<string, TaskSummary>;
  /** project_id -> slug, for the project links. */
  slugs: Map<string, string>;
  now: number;
  /** Called with true when the pointer enters the table and false when it leaves. */
  onPointerOver: (over: boolean) => void;
}) {
  const [tab, setTab] = useUrlChoice<Tab>("status", ["all", ...STATUS_ORDER], "all");
  const total = stats ? STATUS_ORDER.reduce((sum, status) => sum + stats.by_status[status], 0) : 0;
  const capped = total > sessions.length;
  const status = tab === "all" ? undefined : tab;
  const remote = useFilteredSessions({ status, machine: machine ?? undefined }, capped && (status !== undefined || machine !== null));
  const local = status === undefined ? sessions : sessions.filter((s) => s.status === status);
  const shown = capped && remote.data ? remote.data : local;

  return (
    <SessionSection
      id="monitor-title"
      header={
        <SectionHeader
          id="monitor-title"
          tone="sessions"
          icon={<PulseIcon />}
          title="Session monitor"
          caption="Newest activity first · updates live · message text is reported by the sessions"
        />
      }
      after={
        shown.length === 0 ? (
          <div className="sess-body">
            <MonitorEmpty
              tab={tab}
              machine={machine}
              anySessions={sessions.length > 0 || total > 0}
              onShowAll={() => setTab("all")}
              onShowAllMachines={onShowAllMachines}
            />
          </div>
        ) : (
          <div
            className="sess-table-wrap"
            onMouseEnter={() => onPointerOver(true)}
            onMouseLeave={() => onPointerOver(false)}
          >
            <table className="sess-table">
              <caption className="visually-hidden">Sessions, newest activity first</caption>
              <thead>
                <tr>
                  <th scope="col">State · seen</th>
                  <th scope="col">Machine · project</th>
                  <th scope="col">Last message · task</th>
                  <th scope="col">
                    <span className="visually-hidden">Actions</span>
                  </th>
                </tr>
              </thead>
              <tbody>
                {shown.map((s) => (
                  <SessionRow
                    key={s.session_id}
                    session={s}
                    task={tasks.get(s.session_id)}
                    slug={s.project_id ? slugs.get(s.project_id) : undefined}
                    now={now}
                  />
                ))}
              </tbody>
            </table>
          </div>
        )
      }
    >
      <div className="sess-monitor-bar">
        <SegmentedTabs label="Sessions by status" items={tabItems(stats)} value={tab} onChange={(value) => setTab(value as Tab)} />
        <span className="sess-monitor-hint">A row opens its session</span>
      </div>
    </SessionSection>
  );
}

function MonitorEmpty({
  tab,
  machine,
  anySessions,
  onShowAll,
  onShowAllMachines,
}: {
  tab: Tab;
  machine: string | null;
  anySessions: boolean;
  onShowAll: () => void;
  onShowAllMachines: () => void;
}) {
  if (!anySessions && machine !== null) {
    return (
      <EmptyState
        size="sm"
        live
        title={`No sessions on ${machine}`}
        actions={
          <Button size="sm" onClick={onShowAllMachines}>
            Show all machines
          </Button>
        }
      >
        A session on this machine shows here once it reports from a project&rsquo;s repository.
      </EmptyState>
    );
  }
  if (!anySessions) {
    return (
      <EmptyState
        title="No sessions yet"
        icon={<PulseIcon />}
        tone="sessions"
        actions={
          <LinkButton to="/machines" size="sm">
            Add a machine
          </LinkButton>
        }
      >
        Connect a machine and start Claude Code or omp: its sessions appear here.
      </EmptyState>
    );
  }
  return (
    <EmptyState
      size="sm"
      live
      title={tab === "all" ? "No sessions" : `No ${tab} sessions`}
      actions={
        <Button size="sm" onClick={onShowAll}>
          Show all sessions
        </Button>
      }
    >
      Sessions show here when they are {tab === "all" ? "reporting" : tab}.
    </EmptyState>
  );
}

function SessionRow({
  session: s,
  task,
  slug,
  now,
}: {
  session: SessionSummary;
  task: TaskSummary | undefined;
  slug: string | undefined;
  now: number;
}) {
  const line = messageLine(s);
  const where = whereLabel(s);
  return (
    <tr className="sess-row" data-tone={s.stale ? "idle" : s.status} data-dim={s.stale || undefined} data-focus-home tabIndex={-1}>
      <td className="sess-cell-state">
        <SessionStatusPill session={s} />
        <time className="sess-seen" dateTime={s.last_event_received_at}>
          {ago(s.last_event_received_at, now)} ago
        </time>
      </td>
      <td className="sess-cell-where" title={s.cwd ?? undefined}>
        {/* The link covers the whole row (see .sess-link in sessions.css). */}
        <Link className="sess-link" to={sessionPath(s.session_id)} aria-label={`${s.machine}, open session`}>
          {s.machine}
        </Link>
        <span className="sess-project">
          {slug ? <Link to={`/projects/${encodeURIComponent(slug)}`}>{s.project ?? slug}</Link> : (s.project ?? "—")}
        </span>
      </td>
      <td className="sess-cell-what">
        <div className="sess-what">
          {line.kind && <span className="sess-kind">{line.kind}</span>}
          <span className="sess-what-text" data-mono={line.mono || undefined} title={line.full ?? undefined}>
            {line.text}
          </span>
        </div>
        {(task || s.project_id || (s.waiting_for !== null && !s.stale)) && (
          <div className="sess-what-extra">
            <WaitingTag session={s} />
            {task && <TaskChip task={task} />}
            <QuarantinedTag sessionId={s.session_id} />
          </div>
        )}
      </td>
      <td className="sess-cell-actions">
        <div className="sess-actions">
          {s.alerting && <AckButton session={s} variant="secondary" size="sm" />}
          <CopyIdButton sessionId={s.session_id} where={where} size="sm" />
          <SessionMenu session={s} />
        </div>
      </td>
    </tr>
  );
}
