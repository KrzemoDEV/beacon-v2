import { Link } from "react-router";
import type { AgentAction, MachineSummary } from "../../api/client";
import { actionLabel, actionOutcome } from "../../machines";
import { useAgentActions } from "../../queries";
import { ago } from "../../sessions";
import { useIsMobile } from "../../useIsMobile";
import { ActorTag } from "../audit/ActorTag";
import { ListIcon } from "../icons";
import { sessionPath } from "../sessions/SessionBits";
import { PageError } from "../shell/PageError";
import { Button, EmptyState, ResponsiveOverlay, Skeleton, StatusPill } from "../ui";

/**
 * "Recent agent actions" on a machine card: what Beacon asked this machine's agent to do and how it
 * ended, in a popover (a sheet on a phone). Read-only. The list is asked for when it is opened, so
 * the page does not send one request per machine.
 */
export function AgentActions({ machine, now }: { machine: MachineSummary; now: number }) {
  const phone = useIsMobile();
  return (
    <ResponsiveOverlay
      title={`Agent actions on ${machine.name}`}
      width={440}
      trigger={(props) => (
        <Button
          {...props}
          variant="link"
          size={phone ? "lg" : "sm"}
          icon={<ListIcon />}
          aria-label={`Recent agent actions on ${machine.name}`}
        >
          Recent agent actions
        </Button>
      )}
    >
      {() => <ActionList machineId={machine.machine_id} now={now} />}
    </ResponsiveOverlay>
  );
}

/** Mounted only while the overlay is open: mounting is what starts the request. */
function ActionList({ machineId, now }: { machineId: string; now: number }) {
  const query = useAgentActions(machineId);
  const actions = query.data;
  return (
    <div className="mach-actions">
      {query.error && (
        <PageError title="Could not load agent actions" error={query.error} onRetry={() => void query.refetch()}>
          {actions ? "The list below is from the last time it loaded." : undefined}
        </PageError>
      )}
      {query.isPending && <Skeleton count={3} label="Loading agent actions" />}
      {actions?.length === 0 && (
        <EmptyState tone="machines" size="sm" icon={<ListIcon />} title="No agent actions yet">
          Start a session on this machine from a project or a task, or approve one in the chat, and it is listed
          here.
        </EmptyState>
      )}
      {actions && actions.length > 0 && (
        <ul className="mach-actions-list">
          {actions.map((action) => (
            <ActionRow key={action.action_id} action={action} now={now} />
          ))}
        </ul>
      )}
    </div>
  );
}

function ActionRow({ action, now }: { action: AgentAction; now: number }) {
  const outcome = actionOutcome(action);
  // A start names its session before it runs: until it has worked there is no such page to open.
  const hasPage = action.kind !== "start_session" || action.state === "succeeded";
  return (
    <li className="mach-action">
      <div className="mach-action-head">
        <span className="mach-action-kind">{actionLabel(action.kind)}</span>
        <StatusPill size="sm" tone={outcome.tone} label={outcome.label} />
        <time className="mach-action-time" dateTime={action.created_at}>
          {ago(action.created_at, now)} ago
        </time>
      </div>
      <div className="mach-action-facts">
        <span className="visually-hidden">Sent by </span>
        <ActorTag kind={action.actor_kind} id={action.actor_id} />
        {action.session_id && (
          <span className="mach-action-session">
            session{" "}
            {hasPage ? (
              <Link to={sessionPath(action.session_id)}>{action.session_id}</Link>
            ) : (
              <span>{action.session_id}</span>
            )}
          </span>
        )}
      </div>
      {/* The agent's own words: text only. */}
      {outcome.error && <p className="mach-action-error">{outcome.error}</p>}
      {outcome.note && <p className="mach-action-note">{outcome.note}</p>}
    </li>
  );
}
