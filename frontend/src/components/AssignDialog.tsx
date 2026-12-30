import { useMutation, useQuery } from "@tanstack/react-query";
import { useId, useState, type ReactNode } from "react";
import { api, type TaskSummary } from "../api/client";
import { useMachines, useSessions } from "../queries";
import { taskStartTargets, TOOL_LABEL, type StartTool } from "../sessionStart";
import {
  assignableSessions,
  shortId,
  tasksBySession,
  useRefreshTasks,
  useTasks,
} from "../tasks";
import { useIsMobile } from "../useIsMobile";
import {
  Button,
  EmptyState,
  ResponsiveOverlay,
  Select,
  StatusPill,
  type OverlayTriggerProps,
} from "./ui";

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
  task: AssignableTask;
  trigger: (props: OverlayTriggerProps) => ReactNode;
  onAssigned?: () => void;
}) {
  return (
    <ResponsiveOverlay
      title={`Assign “${task.title}”`}
      width={420}
      trigger={trigger}
    >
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

export type AssignableTask = Pick<
  TaskSummary,
  "task_id" | "title" | "machine" | "project_id"
> &
  Partial<Pick<TaskSummary, "pending_start" | "waiting_for">>;

function Picks({
  task,
  onAssigned,
}: {
  task: AssignableTask;
  onAssigned: () => void;
}) {
  return (
    <div className="tk-assign">
      <Sessions task={task} onAssigned={onAssigned} />
      <NewSession task={task} onStarted={onAssigned} />
    </div>
  );
}

function Sessions({
  task,
  onAssigned,
}: {
  task: AssignableTask;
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
        No open session matches this task&rsquo;s machine and project. Start a
        new one below, or edit the task.
      </EmptyState>
    );
  }
  return (
    <>
      <ul className="tk-picks">
        {sessions.map((s) => {
          const holding = held.get(s.session_id);
          return (
            <li key={s.session_id} className="tk-pick">
              <div className="tk-pick-text">
                <span className="tk-pick-head">
                  <StatusPill tone={s.status} size="sm" />
                  <b>{s.machine}</b>
                  {s.project && (
                    <span className="tk-pick-project">· {s.project}</span>
                  )}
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
    </>
  );
}

/** "New session": start one for the task on a machine; the task is leased to it when it reports. */
function NewSession({
  task,
  onStarted,
}: {
  task: AssignableTask;
  onStarted: () => void;
}) {
  const titleId = useId();
  const refresh = useRefreshTasks();
  const machines = useMachines().data ?? [];
  const folders = useQuery({
    queryKey: ["tasks", task.task_id, "start-machines"],
    queryFn: () => api.taskStartMachines(task.task_id),
    enabled: Boolean(task.project_id) && !task.pending_start,
  });
  const targets = taskStartTargets(machines, folders.data ?? []);
  const [chosen, setChosen] = useState<string | null>(null);
  const [toolChoice, setToolChoice] = useState<StartTool | null>(null);
  const target = targets.find((t) => t.name === chosen) ?? targets[0];
  const tool =
    target && toolChoice && target.tools.includes(toolChoice)
      ? toolChoice
      : target?.tools[0];
  const start = useMutation({
    mutationFn: () =>
      api.startTaskSession(task.task_id, {
        machine: target!.name,
        tool: tool!,
      }),
    onSuccess: async () => {
      await refresh();
      onStarted();
    },
  });

  let body: ReactNode;
  if (task.pending_start) {
    body = (
      <p className="tk-pick-note" role="status">
        Starting a session on {task.pending_start.machine}&hellip; The task goes
        to it when it first reports.
      </p>
    );
  } else if (!task.project_id) {
    body = (
      <p className="tk-pick-note">
        The task has no project, so Beacon does not know where to start a
        session.
      </p>
    );
  } else if (folders.isPending) {
    body = null;
  } else if (!target || !tool) {
    body = (
      <p className="tk-pick-note">
        No machine can start one: it needs a connected, up-to-date agent and a
        folder of this project that Beacon has seen a session in
        {task.machine ? ` (on ${task.machine}, where the task is pinned)` : ""}.
      </p>
    );
  } else {
    body = (
      <form
        className="tk-new-session"
        onSubmit={(event) => {
          event.preventDefault();
          if (!start.isPending) start.mutate();
        }}
      >
        <Select
          label="Machine"
          value={target.name}
          onChange={setChosen}
          options={targets.map((t) => ({ value: t.name, label: t.name }))}
          block
          stacked
        />
        <Select
          label="Tool"
          value={tool}
          onChange={(value) => setToolChoice(value as StartTool)}
          options={target.tools.map((t) => ({
            value: t,
            label: TOOL_LABEL[t],
          }))}
          block
          stacked
        />
        <Button type="submit" variant="secondary" loading={start.isPending}>
          Start {TOOL_LABEL[tool]} for this task
        </Button>
        {start.error && (
          <p role="alert" className="tk-error">
            {start.error.message}
          </p>
        )}
      </form>
    );
  }
  return (
    <section className="tk-assign-new" aria-labelledby={titleId}>
      <h3 id={titleId} className="tk-assign-title">
        New session
      </h3>
      {body}
    </section>
  );
}
