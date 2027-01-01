import type { ReactNode } from "react";
import type { SessionSummary, TaskSummary } from "../../api/client";
import { useFilteredSessions } from "../../sessionQueries";
import { STATUS_ORDER, listName, needsYou, type SessionCounts } from "../../sessions";
import { BellIcon, PulseIcon } from "../icons";
import { EmptyState, SectionCount, SectionHeader, SegmentedTabs, Skeleton } from "../ui";
import { FilteredListError } from "./FilteredListError";
import { ReviewBand } from "./NeedsYouCard";
import { SessionCard } from "./SessionCard";
import { useUrlChoice } from "./useUrlChoice";

type Filter = "needs" | "working" | "all";

/**
 * The sessions page on a phone: three tabs and a list of cards, under the KPI strip. "Needs you"
 * (the page's first screen) shows what needs you, then what is working now; "Working" and "All"
 * are one list. A tap on a card opens the session; Ack and Reply are on the card, 44 px high.
 */
export function MobileSessions({
  sessions,
  stats,
  machine,
  tasks,
  now,
}: {
  sessions: SessionSummary[];
  /** The counts of the sessions shown: the fleet's, or the machine filter's. */
  stats: SessionCounts | undefined;
  /** The machine the sessions are filtered to, if any. */
  machine: string | null;
  /** session_id -> the task it holds. */
  tasks: Map<string, TaskSummary>;
  now: number;
}) {
  const [filter, setFilter] = useUrlChoice<Filter>("show", ["needs", "working", "all"], "needs");
  const needs = needsYou(sessions);
  const total = stats ? STATUS_ORDER.reduce((sum, status) => sum + stats.by_status[status], 0) : sessions.length;
  // The page's list is the newest page of sessions: when the server has more, Working asks for itself.
  const capped = total > sessions.length;
  const workingFilter = { status: "working", machine: machine ?? undefined } as const;
  const wantWorking = capped && filter !== "all";
  const remoteWorking = useFilteredSessions(workingFilter, wantWorking);
  const working = capped && remoteWorking.data ? remoteWorking.data : sessions.filter((s) => s.status === "working");
  const allFilter = { machine: machine ?? undefined };
  const wantAll = capped && machine !== null && filter === "all";
  const remoteAll = useFilteredSessions(allFilter, wantAll);
  const all = capped && remoteAll.data ? remoteAll.data : sessions;
  // A list the server is still reading, or could not read, must not show the page's partial one as
  // if it were complete: the section says so (the same words as the monitor's).
  const workingState = {
    loading: wantWorking && remoteWorking.isPending ? `Loading the ${listName(workingFilter)}` : undefined,
    error: wantWorking && remoteWorking.error && (
      <FilteredListError filter={workingFilter} remote={remoteWorking} partial={working.length > 0} />
    ),
  };
  const allState = {
    loading: wantAll && remoteAll.isPending ? `Loading the ${listName(allFilter)}` : undefined,
    error: wantAll && remoteAll.error && <FilteredListError filter={allFilter} remote={remoteAll} partial={all.length > 0} />,
  };
  const counts = {
    needs: stats?.alerting ?? needs.length,
    working: stats?.by_status.working ?? working.length,
    all: total,
  };

  return (
    <>
      <SegmentedTabs
        fill
        label="Show sessions"
        value={filter}
        onChange={(value) => setFilter(value as Filter)}
        items={[
          { value: "needs", label: "Needs you", count: counts.needs, tone: "accent" },
          { value: "working", label: "Working", count: counts.working, tone: "working" },
          { value: "all", label: "All", count: counts.all },
        ]}
      />
      {filter === "needs" && (
        <>
          <Section title="Needs you" icon={<BellIcon />} tone="accent" note="longest wait first" sessions={needs} tasks={tasks} now={now}>
            <EmptyState size="sm" tone="done" title="Nothing needs you">
              A session that finishes its prompt, waits or fails shows up here until you Ack it.
            </EmptyState>
          </Section>
          <ReviewBand short />
        </>
      )}
      {filter !== "all" && (
        <Section
          title="Working now"
          icon={<PulseIcon />}
          tone="working"
          count={counts.working}
          state={workingState}
          sessions={working}
          tasks={tasks}
          now={now}
        >
          <EmptyState size="sm" title="No session is working right now">
            A session that starts a turn shows up here.
          </EmptyState>
        </Section>
      )}
      {filter === "all" && (
        <Section title="All sessions" icon={<PulseIcon />} tone="sessions" count={counts.all} state={allState} sessions={all} tasks={tasks} now={now}>
          {machine === null ? (
            <EmptyState size="sm" title="No sessions yet">
              Connect a machine and start Claude Code or omp: its sessions appear here.
            </EmptyState>
          ) : (
            <EmptyState size="sm" title={`No sessions on ${machine}`}>
              A session on this machine shows here once it reports from a project&rsquo;s repository.
            </EmptyState>
          )}
        </Section>
      )}
    </>
  );
}

function Section({
  title,
  icon,
  tone,
  note,
  count,
  state,
  sessions,
  tasks,
  now,
  children,
}: {
  title: string;
  icon: ReactNode;
  tone: "accent" | "working" | "sessions";
  /** A muted word at the end of the heading ("longest wait first"). */
  note?: string;
  count?: number;
  /** For a list the server reads: what to say while it loads, and the error when it cannot be read. */
  state?: { loading: string | undefined; error: ReactNode };
  sessions: SessionSummary[];
  tasks: Map<string, TaskSummary>;
  now: number;
  /** Shown when `sessions` is empty. */
  children: ReactNode;
}) {
  return (
    <div className="sess-phone-section" data-focus-home tabIndex={-1}>
      <SectionHeader
        size="sm"
        tone={tone}
        icon={icon}
        title={title}
        end={note ? <span className="sess-phone-note">{note}</span> : count !== undefined ? <SectionCount size="sm">{count}</SectionCount> : undefined}
      />
      {state?.error}
      {state?.loading ? (
        <Skeleton kind="card" count={2} label={state.loading} />
      ) : sessions.length === 0 ? (
        // An unread list is not an empty one: the error above says what happened.
        !state?.error && children
      ) : (
        <ul className="sess-card-list">
          {sessions.map((s) => (
            <li key={s.session_id}>
              <SessionCard session={s} task={tasks.get(s.session_id)} now={now} size="lg" />
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
