import { Link } from "react-router";
import type { Project } from "../../api/client";
import { useProjectSessions } from "../../queries";
import { ago, messageLine } from "../../sessions";
import { tasksBySession, useTasks } from "../../tasks";
import { ClockIcon, PulseIcon } from "../icons";
import { PageError } from "../shell/PageError";
import { SessionStatusPill } from "../sessions/SessionCard";
import { TaskChip, sessionPath } from "../sessions/SessionBits";
import { EmptyState, SectionCount, Skeleton } from "../ui";
import { OverviewSection } from "./OverviewSection";

/** How many sessions the Overview lists. */
const RECENT = 10;

/**
 * The project's latest sessions, newest first: status and age, the machine, what it last said (under
 * its kind) and the task it holds, with a link to open it. A desktop row is one line; on a phone each
 * session is a card. What a session said is its own text, shown as text only.
 */
export function RecentSessions({ project }: { project: Project }) {
  const query = useProjectSessions(project.slug);
  const tasks = tasksBySession(useTasks().data ?? []);
  const sessions = (query.data ?? []).slice(0, RECENT);
  const archived = project.archived_at !== null;

  return (
    <OverviewSection
      tone="sessions"
      icon={<PulseIcon />}
      title="Recent sessions"
      caption={`The last ${RECENT} in this project, newest first`}
      end={query.data ? <SectionCount size="sm">{sessions.length}</SectionCount> : undefined}
      bare
      className="proj-sessions"
    >
      {query.error && (
        <PageError title="Could not load the sessions" error={query.error} onRetry={() => void query.refetch()}>
          {query.data ? "The list below is from the last time it loaded." : undefined}
        </PageError>
      )}
      {query.isPending && <Skeleton kind="row" count={3} label="Loading the project's sessions" />}
      {query.data && sessions.length === 0 && (
        <EmptyState size="sm" title="No sessions in this project yet">
          {archived
            ? "Archived projects take no new sessions."
            : "A session belongs here when it runs in one of the project's repositories."}
        </EmptyState>
      )}
      {sessions.length > 0 && (
        <ul className="proj-sess-list" aria-label="Recent sessions">
          {sessions.map((s) => {
            const line = messageLine(s);
            const task = tasks.get(s.session_id);
            return (
              <li key={s.session_id} className="proj-sess" data-tone={s.stale ? "idle" : s.status} data-focus-home tabIndex={-1}>
                <div className="proj-sess-state">
                  <SessionStatusPill session={s} />
                  <time className="proj-sess-time" dateTime={s.last_event_received_at}>
                    <ClockIcon />
                    {ago(s.last_event_received_at)}
                    <span className="proj-ago-word"> ago</span>
                  </time>
                </div>
                <div className="proj-sess-where">
                  <span className="proj-sess-machine">{s.machine}</span>
                  {s.project && <span className="proj-sess-project">/ {s.project}</span>}
                </div>
                <div className="proj-sess-what">
                  {line.kind && <span className="proj-sess-kind">{line.kind}</span>}
                  <p className="proj-sess-text" data-mono={line.mono || undefined} title={line.full ?? undefined}>
                    {line.text}
                  </p>
                  {task && <TaskChip task={task} />}
                </div>
                <Link className="proj-sess-open" to={sessionPath(s.session_id)} aria-label={`Open the session on ${s.machine}`}>
                  Open
                </Link>
              </li>
            );
          })}
        </ul>
      )}
    </OverviewSection>
  );
}
