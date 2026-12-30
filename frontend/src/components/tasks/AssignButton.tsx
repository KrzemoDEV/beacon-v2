import { useId, useRef } from "react";
import { taskRef } from "../../tasks";
import { AssignDialog, type AssignableTask } from "../AssignDialog";
import { PlayIcon } from "../sessions/icons";
import { Button, type ButtonVariant } from "../ui";
import { useKeepFocusWhenRemoved } from "../useKeepFocus";

/**
 * "Assign": the button and its dialog. A queued task leaves the state this button belongs to the
 * moment it is assigned, so the button goes away with it; the focus then moves to the card or page
 * it was on (this component is what unmounts, so it is where that is noticed).
 *
 * While the task waits for others the server would refuse, so the button is off: still focusable, and
 * described by what it waits for.
 */
export function AssignButton({
  task,
  size,
  variant = "secondary",
  label,
  onAssigned,
}: {
  task: AssignableTask;
  size: "md" | "lg";
  variant?: ButtonVariant;
  /** The button's accessible name when "Assign" alone does not say which task (a card on a board). */
  label?: string;
  onAssigned?: () => void;
}) {
  const button = useRef<HTMLButtonElement>(null);
  useKeepFocusWhenRemoved(button);
  const whyId = useId();
  const waiting = task.waiting_for ?? [];
  const off = waiting.length > 0;
  return (
    <AssignDialog
      task={task}
      onAssigned={onAssigned}
      trigger={(props) => (
        <>
          <Button
            {...props}
            ref={button}
            variant={off ? "secondary" : variant}
            size={size}
            icon={<PlayIcon />}
            aria-label={label}
            aria-disabled={off || undefined}
            aria-describedby={off ? whyId : undefined}
          >
            Assign
          </Button>
          {off && (
            <span id={whyId} hidden>
              Waits for {waiting.map((t) => taskRef(t.task_id)).join(", ")}
            </span>
          )}
        </>
      )}
    />
  );
}
