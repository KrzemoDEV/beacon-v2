import { useQueryClient } from "@tanstack/react-query";
import { useOutletContext } from "react-router";
import type { SessionSummary } from "../api/client";
import { MobileSessions } from "../components/sessions/MobileSessions";
import { NeedsYouCard } from "../components/sessions/NeedsYouCard";
import { SessionMonitor } from "../components/sessions/SessionMonitor";
import { SummaryStrip } from "../components/sessions/SummaryStrip";
import { PageError } from "../components/shell";
import { Card, Skeleton } from "../components/ui";
import type { PanelContext } from "../PanelLayout";
import { sessionsKey, useProjects, useSessions } from "../queries";
import { useServerCountsFollowList, useSessionStats } from "../sessionQueries";
import { sortSessions } from "../sessions";
import { tasksBySession, useNow, useTasks } from "../tasks";
import { useIsMobile } from "../useIsMobile";

const CLOCK_MS = 5_000;

/**
 * The sessions board: what needs you, how everything is going (the KPI strip), and every session.
 * The page's title, the Live and "need you" badges are the shell's. The stream and the cache
 * updates live in PanelLayout; this page only shows what is in the ["sessions"] cache entry.
 */
export function BoardView() {
  const { pointerOverTable } = useOutletContext<PanelContext>();
  const queryClient = useQueryClient();
  const query = useSessions();
  const stats = useSessionStats();
  useServerCountsFollowList();
  const sessions = query.data ?? [];
  // project_id -> slug, for the project links. The same ["projects"] entry the
  // Projects page uses; until it loads rows just show the reporter's text.
  const slugs = new Map(useProjects().data?.map((p) => [p.project_id, p.slug]));
  // session_id -> the task it holds, for the task chip.
  const held = tasksBySession(useTasks().data ?? []);
  const now = useNow(CLOCK_MS);
  const mobile = useIsMobile();

  // A row must not move away from under a click: while the pointer is over the table the cache
  // keeps its order, and this catches up on it when the pointer leaves.
  function onPointerOver(over: boolean) {
    pointerOverTable.current = over;
    if (!over) {
      queryClient.setQueryData<SessionSummary[]>(
        sessionsKey,
        (current) => current && sortSessions(current),
      );
    }
  }

  return (
    <div className="sess-board">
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
          {mobile ? (
            <MobileSessions sessions={sessions} stats={stats.data} tasks={held} now={now} />
          ) : (
            <>
              <NeedsYouCard sessions={sessions} tasks={held} now={now} />
              <SessionMonitor
                sessions={sessions}
                stats={stats.data}
                tasks={held}
                slugs={slugs}
                now={now}
                onPointerOver={onPointerOver}
              />
            </>
          )}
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
