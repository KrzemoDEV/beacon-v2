import { Link } from "react-router";
import { STATUS_LABEL, ago } from "../../sessions";
import { useArchivedSessions, useUnarchiveSession } from "../../sessionQueries";
import { PageError } from "../shell";
import { Button, Card, EmptyState, Skeleton, StatusPill } from "../ui";
import { CloseSessionButton } from "./CloseSessionButton";
import { sessionPath, whereLabel } from "./SessionBits";

/**
 * The archived sessions (the board's "Show archived"): where each ran, when it last reported, a
 * link to its page, Unarchive, and Close for one Beacon started that may still run on its machine.
 * Archived sessions are in no other list nor count.
 */
export function ArchivedSessions({ now }: { now: number }) {
  const query = useArchivedSessions(true);
  const unarchive = useUnarchiveSession();
  const sessions = query.data ?? [];
  return (
    <Card
      as="section"
      aria-labelledby="sess-archived-title"
      className="sess-archived"
    >
      <h2 id="sess-archived-title">Archived sessions</h2>
      {query.error && (
        <PageError
          title="Could not load the archived sessions"
          error={query.error}
          onRetry={() => void query.refetch()}
        />
      )}
      {!query.data ? (
        !query.error && (
          <Skeleton kind="row" count={3} label="Loading archived sessions" />
        )
      ) : sessions.length === 0 ? (
        <EmptyState title="No archived sessions" />
      ) : (
        <ul className="sess-archived-list">
          {sessions.map((s) => (
            <li key={s.session_id}>
              <Link to={sessionPath(s.session_id)}>{whereLabel(s)}</Link>
              <StatusPill tone={s.status} label={STATUS_LABEL[s.status]} />
              <span>seen {ago(s.last_event_received_at, now)} ago</span>
              {s.started_by_beacon && s.status !== "done" && (
                <CloseSessionButton sessionId={s.session_id} name={whereLabel(s)} />
              )}
              <Button
                size="sm"
                loading={
                  unarchive.isPending && unarchive.variables === s.session_id
                }
                onClick={() => unarchive.mutate(s.session_id)}
                aria-label={`Unarchive ${whereLabel(s)}`}
              >
                Unarchive
              </Button>
            </li>
          ))}
        </ul>
      )}
      {unarchive.error && <p role="alert">{unarchive.error.message}</p>}
    </Card>
  );
}
