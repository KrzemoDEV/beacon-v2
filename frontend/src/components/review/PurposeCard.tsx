import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useId, useState, type ReactNode } from "react";
import { ApiError, api, type Criterion, type ReviewPage, type TaskDetail } from "../../api/client";
import { ago } from "../../sessions";
import { taskKey } from "../../tasks";
import { CheckSquareIcon, ChevronDownIcon } from "../icons";
import { Card, SectionHeader } from "../ui";
import { BodyText, InlineText } from "./ReviewText";

/**
 * What the pull request is for: the goal over the full width, and what must hold for it to be met,
 * in two columns. A task's own criteria are ticked here; without a task they are the brief's guess
 * from the description, and say so. The rules and questions the reviewer was given stay folded. A
 * phone folds guessed criteria too: there is nothing to tick in them.
 */
export function PurposeCard({ page, task, phone }: { page: ReviewPage; task: TaskDetail | undefined; phone: boolean }) {
  const titleId = useId();
  const { brief } = page;
  const content = brief?.content ?? null;
  const own = task?.criteria ?? [];
  const guessed = own.length === 0 && content !== null ? content.criteria : [];
  // A brief that failed is said where the review is: here there would be nothing to read.
  if (content === null && own.length === 0 && brief?.status !== "open") return null;
  const ticked = own.filter((c) => c.owner_checked_at !== null).length;
  let caption = "The model is writing it for the reviewer";
  if (own.length > 0) {
    if (page.pr.state === "merged") caption = "Ticked when you reviewed it";
    else caption = phone ? "From the task" : "From the task: tick what this pull request meets";
  } else if (content !== null) {
    if (!content.guessed) caption = "As the task had it";
    else caption = phone ? "Guessed from the description" : "Guessed from the description: nobody wrote it down";
  }
  const listed = `${guessed.length} ${guessed.length === 1 ? "criterion" : "criteria"}`;
  const count = own.length > 0 ? `${ticked} of ${own.length}` : guessed.length > 0 && !phone ? listed : null;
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
    <Card as="section" aria-labelledby={titleId} flush className="rc-card rc-purpose">
      <SectionHeader
        id={titleId}
        tone="neutral"
        title="What it must do"
        caption={caption}
        icon={<CheckSquareIcon />}
        end={count && <span className="rc-mono rc-quiet rc-nowrap">{count}</span>}
      />
      {content && (
        <div className="rc-goal">
          <BodyText text={content.goal} />
        </div>
      )}
      {brief?.status === "open" && <p className="rc-goal">The goal is being written…</p>}
      {phone && guessed.length > 0 ? (
        <Fold label={content?.guessed ? `${listed}, guessed` : listed}>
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
