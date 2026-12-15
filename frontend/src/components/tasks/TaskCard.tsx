import { Link } from "react-router";
import type { SessionSummary, TaskSummary } from "../../api/client";
import { ago } from "../../sessions";
import { HELD, taskRef } from "../../tasks";
import { safeHttpUrl } from "../../reviews";
import { useIsMobile } from "../../useIsMobile";
import { CheckIcon, ClockIcon, XIcon } from "../icons";
import { LinkButton, taskTone } from "../ui";
import { GavelIcon, LinkIcon } from "./icons";
import { AssignButton } from "./AssignButton";
import { LeaseBar, TaskPill, TaskRef, TaskTags } from "./TaskBits";

/** Where a review is judged: the code review page when there is a branch to read, else the task's own page. */
export function judgePath(task: Pick<TaskSummary, "task_id" | "work_branch" | "pr_number">): string {
  const base = `/tasks/${encodeURIComponent(task.task_id)}`;
  return task.work_branch !== null || task.pr_number !== null ? `${base}/review` : base;
}

/**
 * One task on the board. What it shows follows its status: a queued card says what it waits for and
 * can be assigned, a held one shows its lease, a blocked one the failure that blocks it, a review
 * one is judged from here, a closed one is only its tags. The title is the link; the whole card is
 * its target, so a card opens its task.
 */
export function TaskCard({
  task,
  now,
  session,
  slug,
  waitingOn,
  onAssigned,
}: {
  task: TaskSummary;
  now: number;
  session: SessionSummary | undefined;
  slug: string | undefined;
  waitingOn: { id: string; title: string | null } | null;
  onAssigned: () => void;
}) {
  const phone = useIsMobile();
  const lease = HELD.has(task.status) ? task.assignment : null;
  const tools = task.permitted_tools ?? [];
  const prUrl = safeHttpUrl(task.pr_url);
  // A blocked task says why: the failure its session or a human wrote (text only, never markup).
  const why = task.status === "blocked" ? (task.result_excerpt ?? session?.last_message ?? null) : null;

  return (
    <article
      className="tk-card"
      data-tone={taskTone(task.status)}
      data-dim={task.status === "cancelled" || undefined}
      aria-label={task.title}
      data-focus-home
      tabIndex={-1}
    >
      <div className="tk-card-top">
        <TaskPill status={task.status} size="sm" />
        <TaskRef taskId={task.task_id} />
        <time className="tk-age" dateTime={task.updated_at} title={new Date(task.updated_at).toLocaleString()}>
          {ago(task.updated_at, now)}
          <span className="visually-hidden"> ago</span>
        </time>
      </div>
      <h3 className="tk-card-title">
        <Link className="tk-card-link" to={`/tasks/${encodeURIComponent(task.task_id)}`}>
          {task.title}
        </Link>
      </h3>
      <TaskTags task={task} slug={slug} />

      {waitingOn && (
        <p className="tk-note">
          <LinkIcon />
          <span>
            Waits for{" "}
            <Link className="tk-inline-link" to={`/tasks/${encodeURIComponent(waitingOn.id)}`}>
              {taskRef(waitingOn.id)}
            </Link>
            {waitingOn.title && <> · {waitingOn.title}</>}
          </span>
        </p>
      )}

      {lease && <LeaseBar lease={lease} session={session} now={now} />}
      {lease && tools.length > 0 && (
        <ul className="tk-tools" aria-label="Permitted tools">
          {tools.map((tool) => (
            <li key={tool} className="tk-tool">
              {tool}
            </li>
          ))}
        </ul>
      )}
      {why && (
        <p className="tk-note tk-why" data-tone="error">
          <XIcon />
          <span>
            <span className="visually-hidden">Why it is blocked: </span>
            {why}
          </span>
        </p>
      )}
      {lease?.brief_pending && (
        <p className="tk-note">
          <ClockIcon />
          <span>Brief not delivered yet: it arrives when the session&rsquo;s current turn ends.</span>
        </p>
      )}

      {task.status === "queued" && (
        <div className="tk-card-actions">
          <AssignButton task={task} size={phone ? "lg" : "md"} label={`Assign ${task.title}`} onAssigned={onAssigned} />
        </div>
      )}
      {task.status === "review" && (
        <>
          <p className="tk-note">
            <CheckIcon />
            <span>
              Reported done by a session · <time dateTime={task.updated_at}>{ago(task.updated_at, now)} ago</time>
            </span>
          </p>
          <div className="tk-card-actions">
            <LinkButton to={judgePath(task)} variant="primary" size={phone ? "lg" : "md"} icon={<GavelIcon />}>
              Judge it
            </LinkButton>
            {prUrl && (
              <LinkButton href={prUrl} target="_blank" variant="ghost" size={phone ? "lg" : "md"} icon={<LinkIcon />}>
                Open PR
              </LinkButton>
            )}
          </div>
        </>
      )}
    </article>
  );
}
