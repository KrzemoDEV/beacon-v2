import { Link } from "react-router";
import type { TaskSummary } from "../../api/client";
import { statusLabel, taskRef } from "../../tasks";
import { LinkIcon } from "./icons";

type Waiting = TaskSummary["waiting_for"];

function TaskLink({ id }: { id: string }) {
  return (
    <Link className="tk-inline-link" to={`/tasks/${encodeURIComponent(id)}`}>
      {taskRef(id)}
    </Link>
  );
}

/** The line that names what a queued task waits for: on its card (`title`), and on its page (`status`). */
export function WaitsFor({ waiting, show }: { waiting: Waiting; show: "title" | "status" }) {
  const [only] = waiting;
  if (!only) return null;
  return (
    <p className="tk-note">
      <LinkIcon />
      <span>
        {waiting.length === 1 ? "Waits for " : `Waits for ${waiting.length} tasks: `}
        {waiting.map((task, i) => (
          <span key={task.task_id}>
            {i > 0 && ", "}
            <TaskLink id={task.task_id} />
            {show === "status" && ` (${statusLabel(task.status)})`}
          </span>
        ))}
        {show === "title" && waiting.length === 1 && <> · {only.title}</>}
        {show === "status" && `. No session can take it until ${waiting.length === 1 ? "that is" : "all of them are"} done.`}
      </span>
    </p>
  );
}
