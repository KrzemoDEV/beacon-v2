import { useMutation } from "@tanstack/react-query";
import { useId, useRef, type ReactNode } from "react";
import { Link } from "react-router";
import { api, type RelatedTask, type RelatedTasks, type TaskDetail } from "../../api/client";
import { columnOf, relatedCaption, statusLabel, taskRef, useRefreshTasks, useRelatedTasks } from "../../tasks";
import { useIsMobile } from "../../useIsMobile";
import { PlusIcon, XIcon } from "../icons";
import { Button, Callout, Skeleton, taskTone } from "../ui";
import { useKeepFocusWhenRemoved } from "../useKeepFocus";
import { DependencyPicker } from "./DependencyPicker";
import { LinkIcon } from "./icons";
import { TaskSection } from "./TaskSection";

/**
 * Every task linked to this one, in the order the work runs: what must be done first, this task, what
 * waits for it, then the tasks linked by who filed them. A task further along the chain says through
 * which one; only a direct dependency can be removed here, and "Add dependency" chooses more.
 */
export function RelatedTasksCard({ task, flat }: { task: TaskDetail; flat: boolean }) {
  const titleId = useId();
  const phone = useIsMobile();
  const refresh = useRefreshTasks();
  const query = useRelatedTasks(task.task_id);
  const update = {
    mutationFn: (dependsOn: string[]) => api.updateTask(task.task_id, { depends_on: dependsOn }),
    onSuccess: () => refresh(),
  };
  // Two mutations: a refusal is shown where it was asked for, in the picker or on the card.
  const save = useMutation(update);
  const remove = useMutation(update);
  // Each sends the whole list, so the next edit waits until the list on screen is the new one.
  const busy = save.isPending || remove.isPending;
  const related = query.data;
  // The order of a finished task is history.
  const editable = columnOf(task.status) !== "closed" && related !== undefined;

  const add = editable && (
    <DependencyPicker
      taskId={task.task_id}
      projectId={task.project_id}
      chosen={task.depends_on}
      known={related.before}
      after={new Set(related.after.map((t) => t.task_id))}
      saveLabel="Save"
      saving={save.isPending}
      error={save.error}
      onOpen={() => save.reset()}
      onSave={(ids, close) => save.mutate(ids, { onSuccess: close })}
      trigger={(props) => (
        <Button {...props} aria-disabled={busy || undefined} variant={flat ? "secondary" : "ghost"} size={phone ? "lg" : "sm"} block={flat} icon={<PlusIcon />} aria-label="Add dependency">
          {/* The side column has no room for the whole name beside the title. */}
          {flat ? "Add dependency" : "Add"}
        </Button>
      )}
    />
  );

  return (
    <TaskSection
      id={titleId}
      tone="tasks"
      icon={<LinkIcon />}
      title="Related tasks"
      caption={related && relatedCaption(related)}
      end={flat ? undefined : add}
      flat={flat}
    >
      {related ? (
        <Groups
          task={task}
          related={related}
          onRemove={editable ? (id) => remove.mutate(task.depends_on.filter((other) => other !== id)) : null}
          removing={busy}
        />
      ) : query.error ? (
        <Callout tone="error" title="Could not load the related tasks" actions={<Button onClick={() => void query.refetch()}>Try again</Button>}>
          {query.error.message}
        </Callout>
      ) : (
        <Skeleton kind="row" count={2} label="Loading the related tasks" />
      )}
      {remove.error && (
        <p role="alert" className="tk-error">
          {remove.error.message}
        </p>
      )}
      {flat && add}
    </TaskSection>
  );
}

function Groups({
  task,
  related,
  onRemove,
  removing,
}: {
  task: TaskDetail;
  related: RelatedTasks;
  onRemove: ((taskId: string) => void) | null;
  removing: boolean;
}) {
  const { before, after, filed_from: origin, filed } = related;
  const chained = before.length + after.length > 0;
  return (
    // Where the focus goes when a removed row takes its button with it, also the last one.
    <div className="tk-rel" data-focus-home tabIndex={-1}>
      {!chained && !origin && filed.length === 0 && (
        <p className="tk-side-text">Nothing comes before or after this task. Add a dependency to run it after another one.</p>
      )}
      {before.length > 0 && (
        <Group title="Before this task" chain>
          {before.map((other) => (
            <Row
              key={other.task_id}
              task={other}
              end={
                onRemove &&
                task.depends_on.includes(other.task_id) && (
                  <RemoveButton title={other.title} busy={removing} onRemove={() => onRemove(other.task_id)} />
                )
              }
            />
          ))}
        </Group>
      )}
      {chained && (
        <div className="tk-rel-row ui-hue" data-tone={taskTone(task.status)} data-current>
          <span className="tk-rel-lamp" aria-hidden="true" />
          <span className="tk-rel-text">
            <span className="tk-rel-title">{task.title}</span>
            <Meta task={task} note="this task" />
          </span>
        </div>
      )}
      {after.length > 0 && (
        <Group title="After this task" chain>
          {after.map((other) => (
            <Row key={other.task_id} task={other} />
          ))}
        </Group>
      )}
      {origin && (
        <Group title="Filed while working on">
          <Row task={origin} />
        </Group>
      )}
      {filed.length > 0 && (
        <Group title="Filed from this task">
          {filed.map((other) => (
            <Row key={other.task_id} task={other} />
          ))}
        </Group>
      )}
      {related.truncated && <p className="tk-field-hint">Only the nearest 100 tasks of each group are listed.</p>}
    </div>
  );
}

function Group({ title, chain, children }: { title: string; chain?: boolean; children: ReactNode }) {
  const id = useId();
  return (
    <div className="tk-rel-group">
      <h3 id={id} className="tk-kicker">
        {title}
      </h3>
      <ul className="tk-rel-list" aria-labelledby={id} data-chain={chain || undefined}>
        {children}
      </ul>
    </div>
  );
}

function Row({ task, end }: { task: RelatedTask; end?: ReactNode }) {
  return (
    <li className="tk-rel-row ui-hue" data-tone={taskTone(task.status)}>
      <span className="tk-rel-lamp" aria-hidden="true" />
      <span className="tk-rel-text">
        <Link className="tk-rel-title" to={`/tasks/${encodeURIComponent(task.task_id)}`}>
          {task.title}
        </Link>
        <Meta task={task} note={task.through === null ? undefined : `through ${taskRef(task.through)}`} />
      </span>
      {end}
    </li>
  );
}

function Meta({ task, note }: { task: Pick<RelatedTask, "task_id" | "status">; note?: string }) {
  return (
    <span className="tk-rel-meta">
      <span className="tk-rel-status">{statusLabel(task.status)}</span>
      <span className="tk-mono">{taskRef(task.task_id)}</span>
      {note && <span>{note}</span>}
    </span>
  );
}

function RemoveButton({ title, busy, onRemove }: { title: string; busy: boolean; onRemove: () => void }) {
  const phone = useIsMobile();
  const button = useRef<HTMLButtonElement>(null);
  useKeepFocusWhenRemoved(button);
  return (
    <Button
      ref={button}
      variant="ghost"
      size={phone ? "lg" : "sm"}
      iconOnly
      icon={<XIcon />}
      aria-label={`Do not wait for ${title}`}
      aria-disabled={busy || undefined}
      onClick={onRemove}
    />
  );
}
