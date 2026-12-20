import { useEffect, useState, type RefObject } from "react";
import type { TaskDetail } from "../../api/client";
import { ago } from "../../sessions";
import { shortId, taskRef } from "../../tasks";
import { useIsMobile } from "../../useIsMobile";
import { ClockIcon, MonitorIcon, PencilIcon } from "../icons";
import { HashIcon } from "../sessions/icons";
import { Button, DetailHeader, Menu, MenuItem, MetaItem, Tag, taskTone } from "../ui";
import { FlagIcon } from "./icons";
import { MoveTo } from "./MoveTo";
import { AssignButton } from "./AssignButton";
import { DeleteTaskItem } from "./DeleteTask";
import { SpecTag, TaskPill } from "./TaskBits";
import { priorityLevel } from "../../tasks";

/** "you" for a task a person made, else who: a session (by its short ID), or the kind that made it. */
function madeBy(task: Pick<TaskDetail, "created_by_kind" | "created_by_id">): string {
  if (task.created_by_kind === "human") return "you";
  if (task.created_by_kind === "session") return `session ${shortId(task.created_by_id)}`;
  return task.created_by_kind;
}

/**
 * The task's head card and the page's `h1`: its status, priority and spec, the title with its
 * project, a meta line (ID, machine, attempt, when and by whom it was made) and the actions: Assign
 * while it is queued (the one yellow action), Move to…, Edit and the ⋯ menu with Delete
 * task…. On a phone only the ⋯ menu stays here; Move to… is under the card with Reply.
 * The ID in the meta line copies the full ID.
 */
export function TaskHeader({
  task,
  slug,
  now,
  onEdit,
  editButton,
}: {
  task: TaskDetail;
  slug: string | undefined;
  now: number;
  onEdit: () => void;
  /** Where the focus goes back to when the edit window closes. */
  editButton: RefObject<HTMLButtonElement | null>;
}) {
  const phone = useIsMobile();
  const level = priorityLevel(task.priority);

  return (
    <DetailHeader
      tone={taskTone(task.status)}
      title={task.title}
      subtitle={slug}
      status={<TaskPill status={task.status} />}
      flags={
        <>
          <Tag mono tone={level === 3 ? "error" : level === 2 ? "waiting" : "neutral"}>
            P{level}
          </Tag>
          <SpecTag complexity={task.spec_complexity} status={task.spec_status} />
        </>
      }
      meta={
        <>
          <TaskIdCopy taskId={task.task_id} />
          {task.machine && <MetaItem icon={<MonitorIcon />}>{task.machine}</MetaItem>}
          <MetaItem icon={<FlagIcon />}>
            attempt {task.attempts} of {task.max_attempts}
          </MetaItem>
          <MetaItem icon={<ClockIcon />}>
            <time dateTime={task.created_at} title={new Date(task.created_at).toLocaleString()}>
              created {ago(task.created_at, now)} ago
            </time>{" "}
            by {madeBy(task)}
          </MetaItem>
        </>
      }
      actions={
        <>
          {task.status === "queued" && !phone && <AssignButton task={task} size="md" variant="primary" />}
          {!phone && <MoveTo task={task} />}
          {!phone && (
            <Button ref={editButton} variant="ghost" icon={<PencilIcon />} onClick={onEdit}>
              Edit
            </Button>
          )}
          <Menu label={`More actions for ${task.title}`} size={phone ? "lg" : "md"}>
            {phone && <EditItem onEdit={onEdit} />}
            <DeleteTaskItem task={task} />
          </Menu>
        </>
      }
    />
  );
}

function EditItem({ onEdit }: { onEdit: () => void }) {
  return <MenuItem label="Edit task" icon={<PencilIcon />} onSelect={onEdit} />;
}

/** How long the "Copied" note stays after a copy. */
const COPIED_MS = 2_000;

/**
 * The short reference of the task, a button that copies its full ID (the one the API and the
 * agents use). The result is said to a screen reader ("Copied"); if the browser refuses the
 * clipboard the full ID is shown to copy by hand.
 */
function TaskIdCopy({ taskId }: { taskId: string }) {
  const [state, setState] = useState<"idle" | "copied" | "failed">("idle");
  useEffect(() => {
    if (state !== "copied") return;
    const timer = window.setTimeout(() => setState("idle"), COPIED_MS);
    return () => window.clearTimeout(timer);
  }, [state]);

  async function copy() {
    try {
      // Outside a secure context `navigator.clipboard` is undefined and this line throws: a refusal.
      await navigator.clipboard.writeText(taskId);
      setState("copied");
    } catch {
      setState("failed");
    }
  }

  return (
    <>
      <MetaItem icon={<HashIcon />} mono>
        <button type="button" className="tk-id" title={taskId} aria-label="Copy task ID" onClick={() => void copy()}>
          {taskRef(taskId)}
        </button>
      </MetaItem>
      <span role="status" className="visually-hidden">
        {state === "copied" && "Copied"}
      </span>
      {state === "failed" && (
        <p role="alert" className="tk-error">
          The browser blocked the clipboard. Copy it by hand: <code>{taskId}</code>
        </p>
      )}
    </>
  );
}
