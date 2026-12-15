import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useId, useMemo, useState } from "react";
import { ApiError, api, type Criterion, type TaskDetail } from "../../api/client";
import { parseMarkdown } from "../../eventText";
import { ago } from "../../sessions";
import { taskKey, useRefreshTasks } from "../../tasks";
import { Inlines, MarkdownText } from "../Markdown";
import { CheckIcon, CheckSquareIcon } from "../icons";
import { Tag } from "../ui";
import { TaskSection } from "./TaskSection";

/**
 * The task's acceptance criteria with their two ticks: the session ticks a criterion when it says it
 * is done, only the owner's check counts ("0 of 3" is what you have checked). A check carries the
 * hash of the text you read, so one made on text that has changed since is refused
 * (`criteria_changed`): the task is read again and you check the new wording.
 *
 * A criteria text that has no checklist is shown as written, with no boxes.
 */
export function TaskCriteria({ task, flat }: { task: TaskDetail; flat: boolean }) {
  const queryClient = useQueryClient();
  const refresh = useRefreshTasks();
  const titleId = useId();
  const [changed, setChanged] = useState(false);
  const toggle = useMutation({
    mutationFn: ({ criterion, checked }: { criterion: Criterion; checked: boolean }) =>
      api.checkCriterion(task.task_id, criterion.n, { checked, text_sha: criterion.text_sha }),
    onSuccess: (updated) => {
      setChanged(false);
      queryClient.setQueryData(taskKey(task.task_id), updated);
      void refresh();
    },
    onError: async (error) => {
      if (error instanceof ApiError && error.code === "criteria_changed") {
        setChanged(true);
        await queryClient.invalidateQueries({ queryKey: taskKey(task.task_id), exact: true });
      }
    },
  });

  if (!task.acceptance?.trim()) return null;
  const refused = toggle.error instanceof ApiError && toggle.error.code === "criteria_changed";
  const checked = task.criteria.filter((c) => c.owner_checked_at !== null).length;

  return (
    <TaskSection
      id={titleId}
      tone="done"
      icon={<CheckSquareIcon />}
      title="Acceptance criteria"
      caption="Ticked by the session when it says done; you check them here or in Review"
      end={task.criteria.length > 0 ? <span className="tk-count">{checked} of {task.criteria.length}</span> : undefined}
      flat={flat}
      className="tk-criteria"
    >
      {task.criteria.length === 0 ? (
        <MarkdownText text={task.acceptance} />
      ) : (
        <ul className="tk-criteria-list">
          {task.criteria.map((criterion) => {
            const done = criterion.owner_checked_at !== null;
            return (
              <li key={`${criterion.n}-${criterion.text_sha}`} data-checked={done || undefined}>
                <label className="tk-criterion">
                  <input
                    type="checkbox"
                    className="tk-check"
                    checked={done}
                    // Not natively disabled: the box keeps the focus while its check is being saved.
                    aria-disabled={toggle.isPending || undefined}
                    onChange={(event) => {
                      if (!toggle.isPending) toggle.mutate({ criterion, checked: event.target.checked });
                    }}
                  />
                  <span className="tk-criterion-body">
                    <span className="tk-criterion-text">
                      <CriterionText text={criterion.text} />
                    </span>
                    {criterion.session_checked_at !== null && (
                      <Tag tone="working" icon={<CheckIcon />}>
                        the session ticked it · <time dateTime={criterion.session_checked_at}>{ago(criterion.session_checked_at)} ago</time>
                      </Tag>
                    )}
                  </span>
                </label>
              </li>
            );
          })}
        </ul>
      )}
      {changed && (
        <p role="alert" className="tk-error">
          The criteria changed since you read them. They are shown again as they are now: check the box once more.
        </p>
      )}
      {toggle.error && !refused && (
        <p role="alert" className="tk-error">
          {toggle.error.message}
        </p>
      )}
    </TaskSection>
  );
}

/** One criterion's words: code and bold as the panel renders them, never a link. */
function CriterionText({ text }: { text: string }) {
  const first = useMemo(() => parseMarkdown(text)[0], [text]);
  return first?.kind === "paragraph" ? <Inlines inlines={first.inlines} /> : <>{text}</>;
}
