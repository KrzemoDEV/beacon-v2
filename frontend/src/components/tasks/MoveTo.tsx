import { useMutation } from "@tanstack/react-query";
import { useRef, useState } from "react";
import { api, type TaskDetail, type TaskStatus } from "../../api/client";
import { MOVES, taskRef, useRefreshTasks } from "../../tasks";
import { useIsMobile } from "../../useIsMobile";
import { CheckIcon, ChevronDownIcon } from "../icons";
import { Button, ChoiceGroup, ChoiceRow, ResponsiveOverlay, TextArea, taskTone } from "../ui";
import { useKeepFocusWhenRemoved } from "../useKeepFocus";

/** Where a task can be moved by hand, in the order the sheet lists them (assigning has its own dialog). */
const ORDER: TaskStatus[] = ["in_progress", "blocked", "review", "done", "queued", "failed", "cancelled"];

const ROW: Record<TaskStatus, { label: string; description: string }> = {
  queued: { label: "Back to the queue", description: "Release it for the next session" },
  assigned: { label: "Assigned", description: "A session was given it" },
  in_progress: { label: "In progress", description: "A session works on it" },
  blocked: { label: "Blocked", description: "It cannot go on without you or another task" },
  review: { label: "Review", description: "A session says it is done: judge it" },
  done: { label: "Done", description: "Accepted; the attempt ends" },
  failed: { label: "Failed", description: "Give up on this attempt" },
  cancelled: { label: "Cancelled", description: "Nobody should do it" },
};

// A move that ends the work is confirmed with a red button, never the yellow one.
// Going back to the queue takes the task from its session like Release does: the same red confirmation.
const endsWork = (status: TaskStatus | null) => status === "failed" || status === "cancelled" || status === "queued";

function moveLabel(target: TaskStatus): string {
  return target === "queued" ? "Move back to the queue" : `Move to ${ROW[target].label}`;
}

/**
 * "Move to…": the task's status as one action. A popover under the button on a desktop, a sheet on a
 * phone, with every status as a row (what it means, the current one marked "now"), an optional result
 * note (saved as the task's `result`) and one button that says where it goes. Only the moves the
 * server accepts are offered; the server checks again and its refusal is shown in the dialog.
 */
export function MoveTo({ task }: { task: TaskDetail }) {
  // A finished task has nowhere to go: the button leaves with this component, so it is the one that notices.
  if (MOVES[task.status].length === 0) return null;
  return <MoveButton task={task} />;
}

function MoveButton({ task }: { task: TaskDetail }) {
  const phone = useIsMobile();
  const refresh = useRefreshTasks();
  const button = useRef<HTMLButtonElement>(null);
  useKeepFocusWhenRemoved(button);
  const [target, setTarget] = useState<TaskStatus | null>(null);
  const [note, setNote] = useState("");

  const move = useMutation({
    mutationFn: (status: TaskStatus) => api.setTaskStatus(task.task_id, status, note.trim() ? note : undefined),
    onSuccess: async () => {
      await refresh();
      setNote("");
      setTarget(null);
    },
  });

  const allowed = new Set(MOVES[task.status]);
  const rows = ORDER.filter((status) => status === task.status || allowed.has(status));
  // "Assigned" is not a place to move to, but the row that says "now" is still the first.
  if (!rows.includes(task.status)) rows.unshift(task.status);
  // The move ends the overlay when it has gone through: the footer's `close` is the way.
  const primary = (close: () => void) => (
    <Button
      variant={endsWork(target) ? "destructive" : "primary"}
      size={phone ? "lg" : "md"}
      block={phone}
      icon={<CheckIcon />}
      loading={move.isPending}
      aria-disabled={target === null || undefined}
      onClick={() => {
        if (target !== null) move.mutate(target, { onSuccess: close });
      }}
    >
      {target === null ? "Choose where to move it" : moveLabel(target)}
    </Button>
  );

  return (
    <ResponsiveOverlay
      title={`Move ${taskRef(task.task_id)}`}
      hint="Esc closes"
      width={400}
      onOpenChange={(open) => {
        // A refusal and a half-written note belong to one attempt.
        if (!open) {
          move.reset();
          setTarget(null);
          setNote("");
        }
      }}
      footer={({ close }) => <div className="tk-move-footer">{primary(close)}</div>}
      trigger={(props) => (
        <Button
          {...props}
          ref={button}
          size={phone ? "lg" : "md"}
          icon={<ChevronDownIcon className={props["aria-expanded"] ? "flipped" : undefined} />}
        >
          Move to…
        </Button>
      )}
    >
      {() => (
        <MoveBody
          rows={rows}
          current={task.status}
          target={target}
          onTarget={setTarget}
          note={note}
          onNote={setNote}
          error={move.error}
        />
      )}
    </ResponsiveOverlay>
  );
}

function MoveBody({
  rows,
  current,
  target,
  onTarget,
  note,
  onNote,
  error,
}: {
  rows: TaskStatus[];
  current: TaskStatus;
  target: TaskStatus | null;
  onTarget: (status: TaskStatus) => void;
  note: string;
  onNote: (note: string) => void;
  error: Error | null;
}) {
  return (
    <div className="tk-move">
      <ChoiceGroup label="Move to" value={target} onChange={(value) => onTarget(rows.find((s) => s === value) ?? current)}>
        {rows.map((status) => (
          <ChoiceRow
            key={status}
            value={status}
            tone={taskTone(status)}
            label={status === current && status === "queued" ? "Queued" : ROW[status].label}
            mark={status === current ? "now" : undefined}
            description={status === current && status === "queued" ? "Waiting for a session" : ROW[status].description}
            disabled={status === current}
          />
        ))}
      </ChoiceGroup>
      <TextArea
        label="Result note (optional)"
        rows={3}
        maxLength={8000}
        value={note}
        hint="Saved as the task’s result, shown on the task page."
        onChange={onNote}
      />
      {error && (
        <p role="alert" className="tk-error">
          {error.message}
        </p>
      )}
    </div>
  );
}
