import { useQueryClient } from "@tanstack/react-query";
import { useOutletContext, useSearchParams } from "react-router";
import { ArchivedSessions } from "../components/sessions/ArchivedSessions";
import { MobileSessions } from "../components/sessions/MobileSessions";
import { NeedsYouCard } from "../components/sessions/NeedsYouCard";
import { MachineFilterChip } from "../components/sessions/MachineFilterChip";
import { SessionMonitor } from "../components/sessions/SessionMonitor";
import { SummaryStrip } from "../components/sessions/SummaryStrip";
import { useMachineFilter } from "../components/sessions/useMachineFilter";
import { PageError } from "../components/shell";
import { Card, Skeleton, Switch } from "../components/ui";
import type { PanelContext } from "../PanelLayout";
import { useProjects, useSessions } from "../queries";
import { sortSessionLists, useSessionStats } from "../sessionQueries";
import { countsFor } from "../sessions";
import { tasksBySession, useNow, useTasks } from "../tasks";
import { useIsMobile } from "../useIsMobile";

const CLOCK_MS = 5_000;

/**
 * The sessions board: what needs you, how everything is going (the KPI strip), and every session,
 * all of them or, with `?machine=`, one machine's.
 * The page's title, the Live and "need you" badges are the shell's. The stream and the cache
 * updates live in PanelLayout; this page only shows what is in the ["sessions"] cache entry.
 */
export function BoardView() {
  const { pointerOverTable } = useOutletContext<PanelContext>();
  const queryClient = useQueryClient();
  const query = useSessions();
  const stats = useSessionStats();
  const sessions = query.data ?? [];
  // `?machine=` narrows the lists and their counts to one machine; the KPI strip stays the fleet's.
  const [machine, clearMachine] = useMachineFilter();
  const shown = machine === null ? sessions : sessions.filter((s) => s.machine === machine);
  const counts = countsFor(stats.data, machine);
  // project_id -> slug, for the project links. The same ["projects"] entry the
  // Projects page uses; until it loads rows just show the reporter's text.
  const slugs = new Map(useProjects().data?.map((p) => [p.project_id, p.slug]));
  // session_id -> the task it holds, for the task chip.
  const held = tasksBySession(useTasks().data ?? []);
  const now = useNow(CLOCK_MS);
  const mobile = useIsMobile();
  // `?archived=1` shows the archived sessions under the live ones (they are in no other list).
  const [params, setParams] = useSearchParams();
  const showArchived = params.get("archived") === "1";
  function setShowArchived(on: boolean) {
    setParams(
      (current) => {
        const next = new URLSearchParams(current);
        if (on) next.set("archived", "1");
        else next.delete("archived");
        return next;
      },
      { replace: true },
    );
  }

  // A row must not move away from under a click: while the pointer is over the table the cache
  // keeps its order, and this catches up on it when the pointer leaves.
  function onPointerOver(over: boolean) {
    pointerOverTable.current = over;
    if (!over) sortSessionLists(queryClient);
  }

  return (
    <div className="sess-board" data-focus-home tabIndex={-1}>
      {query.error && (
        <PageError
          title="Could not load sessions"
          error={query.error}
          onRetry={() => void query.refetch()}
          tone={query.data ? "waiting" : "error"}
        >
          {query.data && "What is shown may be old."}
        </PageError>
      )}
      {!query.data ? (
        !query.error && <BoardSkeleton />
      ) : (
        <>
          <SummaryStrip sessions={sessions} now={now} />
          {machine !== null && <MachineFilterChip machine={machine} onRemove={clearMachine} />}
          {mobile ? (
            <MobileSessions sessions={shown} stats={counts} machine={machine} tasks={held} now={now} />
          ) : (
            <>
              <NeedsYouCard sessions={shown} tasks={held} now={now} />
              <SessionMonitor
                sessions={shown}
                stats={counts}
                machine={machine}
                onShowAllMachines={clearMachine}
                tasks={held}
                slugs={slugs}
                now={now}
                onPointerOver={onPointerOver}
              />
            </>
          )}
          <div className="sess-archived-toggle">
            <Switch checked={showArchived} onChange={setShowArchived} size={mobile ? "lg" : "md"}>
              Show archived
            </Switch>
          </div>
          {showArchived && <ArchivedSessions now={now} />}
        </>
      )}
    </div>
  );
}

/** The board's shape while the sessions load: the tiles, then a card of rows. */
function BoardSkeleton() {
  return (
    <>
      <Skeleton kind="tile" count={5} label="Loading the sessions summary" className="sess-kpis" />
      <Card>
        <Skeleton kind="row" count={4} label="Loading sessions" announce />
      </Card>
    </>
  );
}
