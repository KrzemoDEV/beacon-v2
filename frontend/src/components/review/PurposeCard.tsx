import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useId, useState, type ReactNode } from "react";
import { ApiError, api, type Criterion, type ReviewPage, type TaskDetail } from "../../api/client";
import { sentence } from "../../reviews";
import { ago } from "../../sessions";
import { taskKey } from "../../tasks";
import { CheckSquareIcon, ChevronDownIcon } from "../icons";
import { Card, SectionHeader } from "../ui";
import { BodyText, InlineText } from "./ReviewText";

/**
 * What the pull request is for, before anything about its code: the goal, and what must hold for
 * it to be met. A task's own criteria are ticked here; without a task they are the brief's guess
 * from the description, and say so. The rules and questions the reviewer was given stay folded. A
 * phone folds the criteria too, so the findings are on the first screen.
 */
export function PurposeCard({ page, task, phone }: { page: ReviewPage; task: TaskDetail | undefined; phone: boolean }) {
  const titleId = useId();
  const { brief } = page;
  const content = brief?.content ?? null;
  const own = task?.criteria ?? [];
  const guessed = own.length === 0 && content !== null ? content.criteria : [];
  if (!brief && own.length === 0) return null;
  const ticked = own.filter((c) => c.owner_checked_at !== null).length;
  const caption =
    own.length > 0
      ? page.pr.state === "merged"
        ? "Ticked when you reviewed it"
        : "From the task: tick what this pull request meets"
      : guessed.length > 0
        ? content?.guessed
          ? "Criteria guessed from the description: nobody wrote them down"
          : "Criteria as the task had them"
        : undefined;
  const count = own.length > 0 ? `${ticked} of ${own.length}` : null;
  const criteria: ReactNode =
    own.length > 0 && task ? (
      <TaskTicks taskId={task.task_id} criteria={own} />
    ) : (
      guessed.length > 0 && (
        <ul className="rc-guessed">
          {guessed.map((text, i) => (
            <li key={i}>
              <InlineText text={text} />
            </li>
          ))}
        </ul>
      )
    );

  const told = content && content.rules.length + content.questions.length > 0 && (
    <Fold label="What the reviewer was told to look at">
      {content.questions.length > 0 && (
        <ul className="rc-guessed">
          {content.questions.map((text, i) => (
            <li key={i}>
              <InlineText text={text} />
            </li>
          ))}
        </ul>
      )}
      {content.rules.map((rule, i) => (
        <blockquote key={i} className="rc-rule">
          {rule.quote} <cite>{rule.file}</cite>
        </blockquote>
      ))}
    </Fold>
  );

  return (
    <Card as="section" aria-labelledby={titleId} flush className="rc-card">
      <SectionHeader
        id={titleId}
        tone="done"
        title="What it must do"
        // A phone's folded line says the same.
        caption={phone ? undefined : caption}
        icon={<CheckSquareIcon />}
        end={count && <span className="rc-mono rc-quiet rc-nowrap">{count}</span>}
      />
      {content && (
        <div className="rc-goal">
          <BodyText text={content.goal} />
        </div>
      )}
      {brief?.status === "open" && <p className="rc-quiet">The goal is being written for the reviewer…</p>}
      {brief?.status === "failed" && (
        <p className="rc-quiet">No goal: the reviewer goes without a brief. {sentence(brief.error ?? "")}</p>
      )}
      {phone && criteria ? (
        <Fold label={count ? `Criteria · ${count} ticked` : `${guessed.length} criteria, guessed`}>
          {criteria}
          {told}
        </Fold>
      ) : (
        <>
          {criteria}
          {told}
        </>
      )}
    </Card>
  );
}

/** A closed line that opens: what the decision seldom needs. */
export function Fold({ label, children }: { label: string; children: ReactNode }) {
  return (
    <details className="rc-more">
      <summary>
        <ChevronDownIcon />
        {label}
      </summary>
      <div className="rc-folded">{children}</div>
    </details>
  );
}

/**
 * The task's acceptance criteria, for the owner to check against this pull request: the session may
 * have ticked a criterion (it says it is met), only the owner's check counts. A criterion whose text
 * was edited since this page was read is refused (409 `criteria_changed`) and the list is read
 * again, so a box never ticks something other than what it shows.
 */
function TaskTicks({ taskId, criteria }: { taskId: string; criteria: Criterion[] }) {
  const queryClient = useQueryClient();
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
  const failed = toggle.error instanceof ApiError && toggle.error.code === "criteria_changed" ? null : toggle.error;

  return (
    <div className="rc-ticks">
      <ul className="rc-criteria" aria-label="Acceptance criteria">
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
    </div>
  );
}
