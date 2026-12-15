import { useEffect, useState, type RefObject } from "react";
import type { TaskDetail } from "../../api/client";
import { ago } from "../../sessions";
import { shortId, taskRef } from "../../tasks";
import { useIsMobile } from "../../useIsMobile";
import { ClockIcon, CopyIcon, MonitorIcon, PencilIcon } from "../icons";
import { HashIcon } from "../sessions/icons";
import { Button, DetailHeader, Menu, MenuItem, MetaItem, Tag, taskTone, useMenuClose } from "../ui";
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
 * while it is queued (the one yellow action), Move to…, Edit and the ⋯ menu with Copy ID and Delete
 * task…. On a phone only the ⋯ menu stays here; Move to… is under the card with Reply.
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
          <MetaItem icon={<HashIcon />} mono>
            <span title={task.task_id}>{taskRef(task.task_id)}</span>
          </MetaItem>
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
            <CopyIdItem taskId={task.task_id} />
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

/** Copy ID: the menu stays open a moment so the answer ("Copied") is seen, then closes and returns the focus. */
function CopyIdItem({ taskId }: { taskId: string }) {
  const close = useMenuClose();
  const [state, setState] = useState<"idle" | "copied" | "failed">("idle");
  useEffect(() => {
    if (state !== "copied") return;
    const timer = window.setTimeout(close, 700);
    return () => window.clearTimeout(timer);
  }, [state, close]);
  return (
    <MenuItem
      keepOpen
      icon={<CopyIcon />}
      label={state === "copied" ? "Copied" : state === "failed" ? "The browser blocked the clipboard" : "Copy ID"}
      onSelect={() => {
        // Outside a secure context `navigator.clipboard` is undefined: the same outcome as a refusal.
        void Promise.resolve()
          .then(() => navigator.clipboard.writeText(taskId))
          .then(
            () => setState("copied"),
            () => setState("failed"),
          );
      }}
    />
  );
}
