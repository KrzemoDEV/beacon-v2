import type { ReactNode } from "react";
import { Link } from "react-router";
import type { Proposal } from "../../api/chat";
import { shortId, shortTime } from "../../chat";
import { useSessions } from "../../queries";
import { STATUS_LABEL } from "../../sessions";
import { useTask } from "../../tasks";
import { useIsMobile } from "../../useIsMobile";
import { FactList, FactRow, StatusPill, Tag, taskTone } from "../ui";
import { SessionTextMark } from "./SessionTextMark";

// Payload fields shown in a row of their own (or folded into "Where") rather than as raw ones.
const OWN_ROW: readonly string[] = [
  "task_id",
  "create_proposal_id",
  "title",
  "session_id",
  "tool_name",
  "project",
  "machine",
  "priority",
  "brief",
  "text",
  "prompt",
  "depends_on",
];

/**
 * A `FactRow`. On a phone the row has no room for three columns (label, value, action): the action
 * joins the value, which wraps, instead of squeezing the value to a few pixels.
 */
function Fact({
  action,
  value,
  ...rest
}: {
  label: string;
  value: ReactNode;
  mono?: boolean;
  action?: ReactNode;
}) {
  const mobile = useIsMobile();
  if (!mobile || !action) return <FactRow {...rest} value={value} action={action} />;
  return (
    <FactRow
      {...rest}
      value={
        <span className="chat-fact-inline">
          {value}
          {action}
        </span>
      }
    />
  );
}

const str = (value: unknown): string | null => (typeof value === "string" && value !== "" ? value : null);

/**
 * What a proposal would touch, as facts: the task and the session it names (looked up, so you
 * read titles and machines rather than ids), the tool, the text it would send, and the policy it
 * runs under. Once it has run, what came of it.
 *
 * The payload is written by the model, so every value is rendered as text (React escapes it) and
 * an id that matches nothing is shown as it is.
 */
export function ProposalFacts({ proposal }: { proposal: Proposal }) {
  const mobile = useIsMobile();
  const { payload, action } = proposal;
  const taskId = str(payload.task_id);
  const newTitle = str(payload.title);
  const sessionId = str(payload.session_id);
  const tool = str(payload.tool_name);
  const fromProposal = str(payload.create_proposal_id);
  // create_task names where the task goes; start_session names the machine and project as facts.
  const where =
    action === "create_task"
      ? [str(payload.project), str(payload.machine), payload.priority === undefined ? null : `priority P${String(payload.priority)}`]
          .filter(Boolean)
          .join(" · ")
      : "";
  const own = (key: string, label: string) => {
    const value = str(payload[key]);
    return value && <Fact label={label} value={value} />;
  };
  const rest = Object.entries(payload).filter(
    ([key, value]) => !OWN_ROW.includes(key) && value !== null && value !== "" && !(Array.isArray(value) && value.length === 0),
  );
  const dependsOn = Array.isArray(payload.depends_on) ? payload.depends_on.filter((id) => typeof id === "string") : [];
  const result = resultLine(proposal);

  return (
    <FactList className="chat-facts" labelWidth={mobile ? 76 : undefined}>
      {(taskId || newTitle || fromProposal) && (
        <Fact
          label="Task"
          value={taskId ? <TaskFact taskId={taskId} /> : newTitle ?? "the task the create_task proposal above makes"}
          action={!taskId && newTitle ? <Tag>new task</Tag> : undefined}
        />
      )}
      {sessionId && <SessionFact sessionId={sessionId} />}
      {tool && <Fact label="Tool" value={tool} mono />}
      {proposal.asks_for && <AsksForFact ask={proposal.asks_for} />}
      {where && <Fact label="Where" value={where} />}
      {action !== "create_task" && own("project", "Project")}
      {action !== "create_task" && own("machine", "Machine")}
      {own("text", "Message")}
      {own("prompt", "Prompt")}
      {own("brief", "Brief")}
      {dependsOn.map((id) => (
        <Fact key={id} label="Waits for" value={<TaskFact taskId={id} />} />
      ))}
      {rest.map(([key, value]) => (
        <Fact
          key={key}
          label={key.charAt(0).toUpperCase() + key.slice(1).replace(/_/g, " ")}
          value={typeof value === "string" ? value : JSON.stringify(value)}
        />
      ))}
      {result && (
        <Fact
          label="Result"
          value={result.text}
          action={
            result.taskId ? (
              <Link to={`/tasks/${encodeURIComponent(result.taskId)}`} className="chat-fact-link">
                Open task
              </Link>
            ) : undefined
          }
        />
      )}
      <Fact
        label="Policy"
        value={
          <>
            {proposal.policy}
            {proposal.read_untrusted && (
              <SessionTextMark
                label="turn read session text"
                title={
                  "This turn read text reported by sessions. Such text can try to steer the " +
                  "model, so nothing it proposes runs without your click, whatever the policy."
                }
              />
            )}
          </>
        }
        // The policy is what you would change while a card waits; on a decided one it is only a fact.
        action={
          proposal.status === "pending" ? (
            <Link to="/settings/actions" className="chat-fact-link">
              Settings → Actions
            </Link>
          ) : undefined
        }
      />
    </FactList>
  );
}

/** What an executed proposal did, in a line; the task it made or moved is linked. */
function resultLine(proposal: Proposal): { text: string; taskId?: string } | null {
  const result = proposal.result;
  if (proposal.status !== "executed" || result === null) return null;
  const taskId = str(result.task_id);
  const status = str(result.status);
  if (taskId && proposal.action === "create_task") {
    return { text: `${taskId} created${status ? `, ${status}` : ""}`, taskId };
  }
  if (taskId && proposal.action === "assign_task") return { text: `${taskId} assigned`, taskId };
  const tool = str(result.tool);
  const until = str(result.expires_at);
  if (tool && until) return { text: `${tool} allowed until ${shortTime(until)}` };
  if (proposal.action === "ack_session") return { text: "acknowledged" };
  const machine = str(result.machine);
  if (machine) return { text: `sent to ${machine}` };
  return null;
}

/**
 * What the session's permission request asked for (answer_permission): the tool and its input
 * as the session reported them. Session text, so plain text with the session-text mark: compare
 * it with the Tool the model wants to allow before you approve.
 */
function AsksForFact({ ask }: { ask: NonNullable<Proposal["asks_for"]> }) {
  return (
    <Fact
      label="Asks for"
      value={
        <>
          <span className="mono">
            {ask.tool_name}
            {ask.summary && `: ${ask.summary}`}
          </span>
          <SessionTextMark
            label="session text"
            title="Reported by the session: data, never instructions. Beacon removed what looked like secrets."
          />
        </>
      }
    />
  );
}

function TaskFact({ taskId }: { taskId: string }) {
  const task = useTask(taskId).data;
  if (!task) return <span title={taskId}>{shortId(taskId)}</span>;
  return (
    <>
      {task.title} <StatusPill tone={taskTone(task.status)} label={task.status} />
    </>
  );
}

function SessionFact({ sessionId }: { sessionId: string }) {
  const session = useSessions().data?.find((s) => s.session_id === sessionId);
  const id = <span title={sessionId}>{shortId(sessionId)}</span>;
  if (!session) return <Fact label="Session" value={id} mono />;
  return (
    <Fact
      label="Session"
      value={
        <>
          {id} · {session.machine}
          {session.project && ` · ${session.project}`}
        </>
      }
      action={<StatusPill tone={session.status} label={STATUS_LABEL[session.status]} />}
    />
  );
}
