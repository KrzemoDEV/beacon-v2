import { useRef, useState } from "react";
import { useParams } from "react-router";
import { ApiError, type TaskDetail } from "../api/client";
import { AlertIcon } from "../components/icons";
import { PageError } from "../components/shell";
import { replyTarget, TaskReplyButton, TaskReplyCard, type ReplyTarget } from "../components/tasks/TaskReply";
import { GavelIcon, LinkIcon } from "../components/tasks/icons";
import { judgePath } from "../components/tasks/TaskCard";
import { AttemptsCard, BranchCard, GrantsCard, HeldCard } from "../components/tasks/TaskSideCards";
import { RelatedTasksCard } from "../components/tasks/RelatedTasks";
import { TaskCriteria } from "../components/tasks/TaskCriteria";
import { TaskHeader } from "../components/tasks/TaskHeader";
import { TaskSpecBlock } from "../components/tasks/TaskSpecBlock";
import { BriefCard, ResultCard } from "../components/tasks/TaskTexts";
import { MoveTo } from "../components/tasks/MoveTo";
import { AssignButton } from "../components/tasks/AssignButton";
import { TaskForm } from "../components/TaskForm";
import { SummaryBlock } from "../components/tldr/SummaryBlock";
import { BackLink, Callout, Card, EmptyState, LinkButton, Skeleton } from "../components/ui";
import { useProjects, useSessions } from "../queries";
import { safeHttpUrl } from "../reviews";
import { ago } from "../sessions";
import { useIsDeleting, useNow, useTask, useTaskAssignments, waitingOn } from "../tasks";
import { MIN_SOURCE_CHARS, charsOf, specChars } from "../tldr";
import { useIsMobile } from "../useIsMobile";

/**
 * One task: its head card (the page's `h1`), what it needs from you (blocked, or ready to judge),
 * the result once there is one, the brief, the acceptance criteria with their ticks, the execution
 * spec and a reply to the session, and in the side column who holds it (or what it waits for), the
 * tasks linked to it, its tool grants, its branch and its attempts. The route's handle says the page draws its own heading (routes.tsx), so the
 * shell shows only the kind of page.
 */
export function TaskDetailView() {
  const { taskId = "" } = useParams();
  const query = useTask(taskId);
  const mobile = useIsMobile();
  const back = <BackLink to="/tasks">{mobile ? "Tasks" : "All tasks"}</BackLink>;
  // The 404 of a task that is being deleted from this very page is the delete at work: the page is
  // about to leave, so it neither says "No such task" nor that the refresh failed.
  const deleting = useIsDeleting(taskId);

  if (query.error instanceof ApiError && query.error.status === 404 && !deleting) {
    return (
      <div className="tk-detail">
        {back}
        <h1 className="visually-hidden">Task not found</h1>
        <Card>
          <EmptyState title="No such task" actions={<LinkButton to="/tasks">Open the board</LinkButton>}>
            It may have been removed, or the address is wrong. Pick one from the board.
          </EmptyState>
        </Card>
      </div>
    );
  }
  if (query.error && !query.data) {
    return (
      <div className="tk-detail">
        {back}
        <h1 className="visually-hidden">Task</h1>
        <PageError title="Could not load the task" error={query.error} onRetry={() => void query.refetch()} />
      </div>
    );
  }
  if (!query.data) {
    return (
      <div className="tk-detail">
        {back}
        <h1 className="visually-hidden">Task</h1>
        <Skeleton kind="card" count={3} label="Loading the task" announce />
      </div>
    );
  }
  return (
    <div className="tk-detail" data-focus-home tabIndex={-1}>
      {back}
      {query.error && !deleting && (
        <PageError title="Could not refresh the task" error={query.error} tone="waiting" onRetry={() => void query.refetch()}>
          What is shown may be old.
        </PageError>
      )}
      <Detail task={query.data} mobile={mobile} />
    </div>
  );
}

function Detail({ task, mobile }: { task: TaskDetail; mobile: boolean }) {
  const now = useNow();
  const [editing, setEditing] = useState(false);
  const editButton = useRef<HTMLButtonElement>(null);
  const slug = useProjects().data?.find((p) => p.project_id === task.project_id)?.slug;
  const sessions = useSessions().data ?? [];
  const attempts = useTaskAssignments(task.task_id).data ?? [];
  const session = sessions.find((s) => s.session_id === task.assignment?.session_id);
  const reply = replyTarget(task, sessions, attempts[0]?.session_id);
  const sent = task.assignment?.spec_sent ?? attempts[0]?.spec_sent ?? null;
  const prUrl = safeHttpUrl(task.pr_url);
  const flat = mobile;

  const callout =
    task.status === "blocked" ? (
      <Callout tone="waiting" icon={<AlertIcon />} title="Blocked" level={2}>
        {task.result_excerpt ? (
          <>
            <span>The session says:</span>
            <blockquote className="tk-callout-why">{task.result_excerpt}</blockquote>
          </>
        ) : (
          <span>The session cannot go on without you or another task.</span>
        )}
        <span> Read the result, then reply to the session or move the task.</span>
      </Callout>
    ) : task.status === "review" ? (
      <Callout
        tone="accent"
        icon={<GavelIcon />}
        title="Judge it"
        level={2}
        actions={
          <>
            <LinkButton to={judgePath(task)} variant="primary" size={mobile ? "lg" : "md"} icon={<GavelIcon />}>
              Judge it
            </LinkButton>
            {prUrl && (
              <LinkButton href={prUrl} target="_blank" variant="ghost" size={mobile ? "lg" : "md"} icon={<LinkIcon />}>
                Open PR
              </LinkButton>
            )}
          </>
        }
      >
        A session reported this task done · <time dateTime={task.updated_at}>{ago(task.updated_at, now)} ago</time>. Read the result, then judge the work.
      </Callout>
    ) : null;

  const summary = (
    <SummaryBlock
      kind="task"
      source={task.task_id}
      chars={charsOf(task.brief, task.acceptance, task.result)}
      place="page"
      level={2}
      title="Summary of the task"
      action="Summarize task"
      hint={`The brief, the criteria and the result, in Polish and English.${task.spec?.status === "done" && specChars(task.spec) >= MIN_SOURCE_CHARS ? " The spec below has its own summary." : ""}`}
    />
  );
  const main = (
    <>
      {callout}
      <ResultCard task={task} flat={flat} />
      <BriefCard task={task} flat={flat} />
      <TaskCriteria task={task} flat={flat} />
      {mobile && <RelatedTasksCard task={task} flat />}
      <TaskSpecBlock task={task} sent={sent} />
      {!mobile && reply && <TaskReplyCard target={reply} />}
    </>
  );
  const side = (
    <>
      <HeldCard task={task} session={session} now={now} flat={flat} />
      <RelatedTasksCard task={task} flat={flat} />
      <GrantsCard task={task} now={now} flat={flat} />
      <BranchCard task={task} flat={flat} />
      <AttemptsCard task={task} attempts={attempts} now={now} flat={flat} />
    </>
  );

  return (
    <>
      <TaskHeader task={task} slug={slug} now={now} onEdit={() => setEditing(true)} editButton={editButton} />
      {mobile ? (
        <>
          <PhoneActions task={task} replyTo={reply} />
          {summary}
          {(task.assignment || waitingOn(task).length > 0) && <HeldCard task={task} session={session} now={now} flat />}
          {main}
          <GrantsCard task={task} now={now} flat />
          <BranchCard task={task} flat />
          <AttemptsCard task={task} attempts={attempts} now={now} flat />
        </>
      ) : (
        <>
          {summary}
          <div className="tk-detail-grid">
            <div className="tk-detail-main">{main}</div>
            <div className="tk-detail-side">{side}</div>
          </div>
        </>
      )}
      {editing && (
        <TaskForm
          task={task}
          onDone={() => {
            setEditing(false);
            // On a desktop the Edit button is the opener; on a phone Edit is an item of the ⋯ menu, and the
            // window gives the focus back to that menu's button (the item went with the menu).
            editButton.current?.focus();
          }}
          onCancel={() => setEditing(false)}
        />
      )}
    </>
  );
}

/** The phone's two buttons under the head card: Move to… with Reply, or Assign first while the task is queued. */
function PhoneActions({ task, replyTo }: { task: TaskDetail; replyTo: ReplyTarget | null }) {
  return (
    <div className="tk-phone-actions">
      {task.status === "queued" && <AssignButton task={task} size="lg" variant="primary" />}
      <MoveTo task={task} />
      {replyTo && <TaskReplyButton target={replyTo} />}
    </div>
  );
}

