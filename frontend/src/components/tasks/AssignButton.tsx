import { useRef } from "react";
import type { TaskSummary } from "../../api/client";
import { AssignDialog } from "../AssignDialog";
import { PlayIcon } from "../sessions/icons";
import { Button, type ButtonVariant } from "../ui";
import { useKeepFocusWhenRemoved } from "../useKeepFocus";

/**
 * "Assign": the button and its dialog. A queued task leaves the state this button belongs to the
 * moment it is assigned, so the button goes away with it; the focus then moves to the card or page
 * it was on (this component is what unmounts, so it is where that is noticed).
 */
export function AssignButton({
  task,
  size,
  variant = "secondary",
  label,
  onAssigned,
}: {
  task: Pick<TaskSummary, "task_id" | "title" | "machine" | "project_id">;
  size: "md" | "lg";
  variant?: ButtonVariant;
  /** The button's accessible name when "Assign" alone does not say which task (a card on a board). */
  label?: string;
  onAssigned?: () => void;
}) {
  const button = useRef<HTMLButtonElement>(null);
  useKeepFocusWhenRemoved(button);
  return (
    <AssignDialog
      task={task}
      onAssigned={onAssigned}
      trigger={(props) => (
        <Button {...props} ref={button} variant={variant} size={size} icon={<PlayIcon />} aria-label={label}>
          Assign
        </Button>
      )}
    />
  );
}
