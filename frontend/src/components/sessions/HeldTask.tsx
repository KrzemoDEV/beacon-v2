import type { TaskSummary } from "../../api/client";
import { span } from "../../sessions";
import { statusLabel } from "../../tasks";
import { BoardIcon } from "../icons";
import { SectionHeader, StatusPill, taskTone } from "../ui";
import { SessionSection } from "./SessionSection";
import { TaskChip } from "./SessionBits";

/** "lease ends in 10 min", "lease expired"; nothing for a task with no lease expiry. */
function leaseText(expires: string | null | undefined, now: number): string | null {
  if (!expires) return null;
  const seconds = Math.round((Date.parse(expires) - now) / 1000);
  return seconds <= 0 ? "lease expired" : `lease ends in ${span(seconds)}`;
}

/**
 * The task this session holds: a link to it, how it is going (a task status, never merged with the
 * session's own), when the lease ends and which attempt this is. `compact` (a phone) leaves out
 * the section header, as the design does.
 */
export function HeldTask({ task, now, compact }: { task: TaskSummary; now: number; compact: boolean }) {
  const lease = leaseText(task.assignment?.lease_expires_at, now);
  return (
    <SessionSection
      label="Task"
      className="sess-task"
      header={!compact && <SectionHeader tone="tasks" icon={<BoardIcon />} title="Task" caption="Held by this session" />}
    >
      <TaskChip task={task} />
      <div className="sess-task-meta">
        <StatusPill tone={taskTone(task.status)} label={statusLabel(task.status)} />
        {lease && <span>{lease}</span>}
        <span>
          attempt <strong>{task.attempts}</strong> of {task.max_attempts}
        </span>
      </div>
    </SessionSection>
  );
}
