import { useQueryClient } from "@tanstack/react-query";
import { useEffect } from "react";
import { useParams } from "react-router";
import { ApiError, type SessionDetail } from "../api/client";
import { ActivityCard } from "../components/sessions/ActivityCard";
import { HeldTask } from "../components/sessions/HeldTask";
import { NowCallout } from "../components/sessions/NowCallout";
import { RepliesSection, ReplyCard } from "../components/sessions/ReplyCard";
import { SessionHeader } from "../components/sessions/SessionHeader";
import { whereLabel } from "../components/sessions/SessionBits";
import { Workspace } from "../components/sessions/Workspace";
import { PageError } from "../components/shell";
import { BackLink, Card, EmptyState, LinkButton, Skeleton } from "../components/ui";
import { useProjects, useSessions } from "../queries";
import { refreshNewestEvents, sessionKey, useSession } from "../sessionQueries";
import { tasksBySession, useNow, useTasks } from "../tasks";
import { useIsMobile } from "../useIsMobile";

const CLOCK_MS = 5_000;
/** A burst of stream frames asks for one re-read of the page. */
const REFRESH_DEBOUNCE_MS = 1_000;

/**
 * One session: the head card (the page's `h1`), what it needs from you, what it did (grouped by
 * turns), the replies, the task it holds and where it works. The route's handle says the page
 * draws its own heading (routes.tsx), so the shell shows only the kind of page.
 */
export function SessionDetailView() {
  const { sessionId = "" } = useParams();
  const query = useSession(sessionId);
  const mobile = useIsMobile();
  const back = <BackLink to="/sessions">{mobile ? "Sessions" : "All sessions"}</BackLink>;

  if (query.error instanceof ApiError && query.error.status === 404) {
    return (
      <div className="sess-detail">
        {back}
        <h1 className="visually-hidden">Session not found</h1>
        <Card>
          <EmptyState
            title="No such session"
            actions={<LinkButton to="/sessions">Open the board</LinkButton>}
          >
            It may have been removed, or the address is wrong. Pick one from the board.
          </EmptyState>
        </Card>
      </div>
    );
  }
  if (query.error && !query.data) {
    return (
      <div className="sess-detail">
        {back}
        <h1 className="visually-hidden">Session</h1>
        <PageError title="Could not load the session" error={query.error} onRetry={() => void query.refetch()} />
      </div>
    );
  }
  if (!query.data) {
    return (
      <div className="sess-detail">
        {back}
        <h1 className="visually-hidden">Session</h1>
        <Skeleton kind="card" count={3} label="Loading the session" announce />
      </div>
    );
  }
  return (
    <div className="sess-detail" data-focus-home tabIndex={-1}>
      {back}
      {query.error && (
        <PageError title="Could not refresh the session" error={query.error} tone="waiting" onRetry={() => void query.refetch()}>
          What is shown may be old.
        </PageError>
      )}
      <Detail session={query.data} mobile={mobile} />
    </div>
  );
}

function Detail({ session: s, mobile }: { session: SessionDetail; mobile: boolean }) {
  const queryClient = useQueryClient();
  const now = useNow(CLOCK_MS);

  const slug = useProjects().data?.find((p) => p.project_id === s.project_id)?.slug;
  const task = tasksBySession(useTasks().data ?? []).get(s.session_id);

  // The stream writes a changed session into the ["sessions"] list only (it carries no events).
  // When the list knows a newer event than this page has, re-read the page and the newest events
  // (not the older pages "Show older turns" loaded). The status and the alert can also change
  // without an event: an Ack elsewhere, or Beacon seeing that a session did not go on. A burst of
  // frames makes one read.
  const listed = useSessions().data?.find((x) => x.session_id === s.session_id);
  const listedAt = listed ? Date.parse(listed.last_event_received_at) : 0;
  const shownAt = Date.parse(s.last_event_received_at);
  const listedState = listed && `${listed.status} ${listed.alerting}`;
  const shownState = `${s.status} ${s.alerting}`;
  useEffect(() => {
    if (listedAt < shownAt || (listedAt === shownAt && listedState === shownState)) return;
    const timer = window.setTimeout(() => {
      void queryClient.invalidateQueries({ queryKey: sessionKey(s.session_id), exact: true });
      void refreshNewestEvents(queryClient, s.session_id);
    }, REFRESH_DEBOUNCE_MS);
    return () => window.clearTimeout(timer);
  }, [listedAt, shownAt, listedState, shownState, s.session_id, queryClient]);

  const header = <SessionHeader session={s} now={now} mobile={mobile} />;
  const callout = <NowCallout session={s} now={now} mobile={mobile} />;

  if (mobile) {
    // The phone's order: what to do first, then the history, the replies and the facts.
    return (
      <>
        {header}
        {callout}
        {task && <HeldTask task={task} now={now} compact />}
        <ActivityCard session={s} />
        <RepliesSection
          sessionId={s.session_id}
          where={whereLabel(s)}
          status={s.status}
          tool={s.tool}
          blocked={s.reply_blocked}
          // The callout has the Reply button; a working session has no callout, so the section does.
          withReplyButton={s.status === "working" && !s.stale}
        />
        <Workspace session={s} slug={slug} now={now} flat />
      </>
    );
  }
  // A question is read and answered in the wide column, above the turns: its text can be long.
  const asking = s.status === "waiting" && s.question !== null;
  return (
    <>
      {header}
      <div className="sess-detail-grid">
        <div className="sess-detail-main">
          {asking && callout}
          <ActivityCard session={s} />
        </div>
        <div className="sess-detail-side">
          {!asking && callout}
          <ReplyCard sessionId={s.session_id} status={s.status} tool={s.tool} blocked={s.reply_blocked} />
          {task && <HeldTask task={task} now={now} compact={false} />}
          <Workspace session={s} slug={slug} now={now} />
        </div>
      </div>
    </>
  );
}
