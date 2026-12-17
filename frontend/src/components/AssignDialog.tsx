import { useMutation } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { api, type TaskSummary } from "../api/client";
import { useSessions } from "../queries";
import { assignableSessions, shortId, tasksBySession, useRefreshTasks, useTasks } from "../tasks";
import { useIsMobile } from "../useIsMobile";
import { Button, EmptyState, ResponsiveOverlay, StatusPill, type OverlayTriggerProps } from "./ui";

/**
 * Pick the session to lease a queued task to: a popover under the button on a desktop, a sheet on a
 * phone. Only sessions that have not ended, on the task's machine and in its project, are listed
 * (a stale one too, marked as such); one
 * already holding a task is shown but unavailable (a session holds one task at a time). A refusal
 * from the server is shown in the dialog, which stays open.
 *
 * `onAssigned` runs once the task has been assigned and the board has been read again: the button
 * that opened the dialog may be gone by then (the card moved to Active).
 */
export function AssignDialog({
  task,
  trigger,
  onAssigned,
}: {
  task: Pick<TaskSummary, "task_id" | "title" | "machine" | "project_id">;
  trigger: (props: OverlayTriggerProps) => ReactNode;
  onAssigned?: () => void;
}) {
  return (
    <ResponsiveOverlay title={`Assign “${task.title}”`} width={420} trigger={trigger}>
      {({ close }) => (
        <Picks
          task={task}
          onAssigned={() => {
            close();
            onAssigned?.();
          }}
        />
      )}
    </ResponsiveOverlay>
  );
}

function Picks({
  task,
  onAssigned,
}: {
  task: Pick<TaskSummary, "task_id" | "machine" | "project_id">;
  onAssigned: () => void;
}) {
  const phone = useIsMobile();
  const refresh = useRefreshTasks();
  const sessions = assignableSessions(task, useSessions().data ?? []);
  const held = tasksBySession(useTasks().data ?? []);
  const assign = useMutation({
    mutationFn: (sessionId: string) => api.assignTask(task.task_id, sessionId),
    onSuccess: async () => {
      await refresh();
      onAssigned();
    },
  });

  if (sessions.length === 0) {
    return (
      <EmptyState size="sm" title="No session to give it to">
        No open session matches this task&rsquo;s machine and project. Start one, or edit the task.
      </EmptyState>
    );
  }
  return (
    <div className="tk-assign">
      <ul className="tk-picks">
        {sessions.map((s) => {
          const holding = held.get(s.session_id);
          return (
            <li key={s.session_id} className="tk-pick">
              <div className="tk-pick-text">
                <span className="tk-pick-head">
                  <StatusPill tone={s.status} size="sm" />
                  <b>{s.machine}</b>
                  {s.project && <span className="tk-pick-project">· {s.project}</span>}
                </span>
                <span className="tk-mono" title={s.session_id}>
                  {shortId(s.session_id)}
                </span>
                <span className="tk-pick-note">
                  {holding
                    ? `holds “${holding.title}”`
                    : s.stale
                      ? "quiet for a while: the brief reaches it when it next reports"
                      : s.status === "idle"
                        ? "idle: the brief reaches it when its next turn ends"
                        : "the brief reaches it when its current turn ends"}
                </span>
              </div>
              <Button
                size={phone ? "lg" : "sm"}
                variant="secondary"
                aria-label={`Assign to ${s.machine} ${shortId(s.session_id)}`}
                // Not natively disabled: a session that holds a task keeps its reason reachable.
                aria-disabled={holding !== undefined || undefined}
                loading={assign.isPending && assign.variables === s.session_id}
                onClick={() => {
                  if (!assign.isPending) assign.mutate(s.session_id);
                }}
              >
                Assign
              </Button>
            </li>
          );
        })}
      </ul>
      {assign.error && (
        <p role="alert" className="tk-error">
          {assign.error.message}
        </p>
      )}
    </div>
  );
}
