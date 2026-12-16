import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useNavigate } from "react-router";
import { api, type TaskDetail, type TaskSummary } from "../../api/client";
import { deleteRefusal, deleteTaskKey, taskKey, tasksKey, useRefreshTasks } from "../../tasks";
import { useIsMobile } from "../../useIsMobile";
import { XIcon } from "../icons";
import { Button, MenuItem, ResponsiveOverlay } from "../ui";

/**
 * "Delete task…" in the ⋯ menu: a confirmation that says what goes with the task, then the red button.
 * The server refuses while anything still works on the task (a session holds it, a model review runs,
 * a review is on its way to GitHub, another task depends on it); the refusal is shown in the panel's
 * words. Once deleted, the page goes back to the board: there is nothing left to show here.
 */
export function DeleteTaskItem({ task }: { task: TaskDetail }) {
  const size = useIsMobile() ? "lg" : "md";
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const refresh = useRefreshTasks();
  const [open, setOpen] = useState(false);

  const remove = useMutation({
    mutationKey: deleteTaskKey(task.task_id),
    mutationFn: () => api.deleteTask(task.task_id),
    onSuccess: async () => {
      // The task is gone: stop reading it (a read would only answer 404) and take it off the board
      // now, so a card for it is not on screen, clickable, until the board is read again.
      await queryClient.cancelQueries({ queryKey: taskKey(task.task_id) });
      queryClient.setQueryData<TaskSummary[]>(tasksKey, (board) => board?.filter((t) => t.task_id !== task.task_id));
      // Replacing the entry: Back must not return to the page of a task that no longer exists.
      await navigate("/tasks", { replace: true });
      // Dropped, not refetched, for the same reason.
      queryClient.removeQueries({ queryKey: taskKey(task.task_id) });
      await refresh();
    },
  });

  return (
    <ResponsiveOverlay
      title={`Delete ${task.title}?`}
      open={open}
      onOpenChange={(next) => {
        setOpen(next);
        if (!next) remove.reset();
      }}
      align="end"
      width={400}
      trigger={(props) => (
        <MenuItem
          keepOpen
          destructive
          label="Delete task…"
          icon={<XIcon />}
          aria-haspopup={props["aria-haspopup"]}
          aria-expanded={props["aria-expanded"]}
          aria-controls={props["aria-controls"]}
          onSelect={props.onClick}
        />
      )}
    >
      {({ close }) => (
        <div className="tk-confirm">
          <p>
            The task goes from the board with its attempts, tool grants, execution specs and review drafts. The audit
            log keeps a record of it. This cannot be undone.
          </p>
          {remove.error && (
            <p role="alert" className="tk-error">
              {deleteRefusal(remove.error)}
            </p>
          )}
          <div className="tk-confirm-actions">
            <Button variant="destructive" size={size} icon={<XIcon />} loading={remove.isPending} onClick={() => remove.mutate()}>
              Delete task
            </Button>
            <Button variant="ghost" size={size} onClick={() => close()}>
              Keep it
            </Button>
          </div>
        </div>
      )}
    </ResponsiveOverlay>
  );
}
