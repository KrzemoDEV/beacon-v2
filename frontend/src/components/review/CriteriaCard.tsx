import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useId, useState } from "react";
import { ApiError, api, type Criterion } from "../../api/client";
import { taskKey } from "../../tasks";
import { ago } from "../../sessions";
import { CheckSquareIcon } from "../icons";
import { Card, SectionHeader } from "../ui";
import { InlineText } from "./ReviewText";

/**
 * The task's acceptance criteria, for the owner to check against this pull request: the session may
 * have ticked a criterion (it says it is met), only the owner's check counts. A criterion whose text
 * was edited since this page was read is refused (409 `criteria_changed`) and the list is read
 * again, so a box never ticks something other than what it shows.
 */
export function CriteriaCard({
  taskId,
  criteria,
  merged,
  phone,
}: {
  taskId: string;
  criteria: Criterion[];
  merged: boolean;
  phone: boolean;
}) {
  const queryClient = useQueryClient();
  const titleId = useId();
  const [stale, setStale] = useState(false);
  const toggle = useMutation({
    mutationFn: ({ criterion, checked }: { criterion: Criterion; checked: boolean }) =>
      api.checkCriterion(taskId, criterion.n, { checked, text_sha: criterion.text_sha }),
    onSuccess: (task) => {
      setStale(false);
      queryClient.setQueryData(taskKey(taskId), task);
    },
    onError: async (error) => {
      if (error instanceof ApiError && error.code === "criteria_changed") {
        setStale(true);
        await queryClient.invalidateQueries({ queryKey: taskKey(taskId), exact: true });
      }
    },
  });
  const ticked = criteria.filter((c) => c.owner_checked_at !== null).length;
  const failed = toggle.error instanceof ApiError && toggle.error.code === "criteria_changed" ? null : toggle.error;

  return (
    <Card as="section" aria-labelledby={titleId} flush className="rc-card">
      <SectionHeader
        id={titleId}
        tone="done"
        title="Acceptance criteria"
        caption={merged ? "Ticked when you reviewed it" : "From the task: tick what this PR meets"}
        icon={<CheckSquareIcon />}
        end={
          <span className="rc-mono rc-quiet rc-nowrap">
            {ticked} of {criteria.length}
          </span>
        }
        size={phone ? "sm" : "md"}
      />
      <ul className="rc-criteria">
        {criteria.map((criterion) => {
          const checked = criterion.owner_checked_at !== null;
          return (
            <li key={`${criterion.n}-${criterion.text_sha}`} className="rc-criterion" data-checked={checked || undefined}>
              <label>
                <input
                  type="checkbox"
                  className="rc-check"
                  checked={checked}
                  aria-disabled={toggle.isPending || undefined}
                  onChange={(event) => {
                    // aria-disabled keeps the focus where it is, so a click while saving is ignored here.
                    if (!toggle.isPending) toggle.mutate({ criterion, checked: event.target.checked });
                  }}
                />
                <span>
                  <InlineText text={criterion.text} />
                  {criterion.session_checked_at !== null && !checked && (
                    <span className="rc-quiet rc-session-tick">
                      {" "}
                      The session says it is met · <time dateTime={criterion.session_checked_at}>{ago(criterion.session_checked_at)} ago</time>
                    </span>
                  )}
                </span>
              </label>
            </li>
          );
        })}
      </ul>
      {stale && (
        <p role="alert" className="rc-error">
          A criterion changed since you opened this page. The list is read again: check the box you meant.
        </p>
      )}
      {failed && (
        <p role="alert" className="rc-error">
          {failed.message}
        </p>
      )}
    </Card>
  );
}
