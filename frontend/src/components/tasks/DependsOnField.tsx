import { taskRef } from "../../tasks";
import { useIsMobile } from "../../useIsMobile";
import { PlusIcon, XIcon } from "../icons";
import { Button } from "../ui";
import { DependencyPicker, type KnownTask } from "./DependencyPicker";

/** "Depends on" in the New / Edit task window: the tasks to wait for as removable chips, and the picker to add more. */
export function DependsOnField({
  taskId,
  projectId,
  value,
  known,
  after,
  onChange,
}: {
  taskId: string | undefined;
  projectId: string | null;
  value: readonly string[];
  known: readonly KnownTask[];
  after: ReadonlySet<string>;
  onChange: (taskIds: string[]) => void;
}) {
  const phone = useIsMobile();
  const titles = new Map(known.map((task) => [task.task_id, task.title]));
  return (
    <fieldset className="tk-tools-field">
      <legend className="tk-field-label">Depends on</legend>
      <div className="tk-chips">
        {value.map((id) => (
          <span key={id} className="tk-chip" title={titles.get(id)}>
            {taskRef(id)}
            {titles.has(id) && <span className="visually-hidden"> {titles.get(id)}</span>}
            <button
              type="button"
              className="tk-chip-remove"
              aria-label={`Do not wait for ${titles.get(id) ?? taskRef(id)}`}
              onClick={() => onChange(value.filter((other) => other !== id))}
            >
              <XIcon />
            </button>
          </span>
        ))}
        <DependencyPicker
          taskId={taskId}
          projectId={projectId}
          chosen={value}
          known={known}
          after={after}
          saveLabel="Done"
          onSave={(ids, close) => {
            onChange(ids);
            close();
          }}
          trigger={(props) => (
            <Button {...props} variant="ghost" size={phone ? "lg" : "sm"} icon={<PlusIcon />}>
              Add task
            </Button>
          )}
        />
      </div>
      <p className="tk-field-hint">No session can take the task until all of these are done.</p>
    </fieldset>
  );
}
