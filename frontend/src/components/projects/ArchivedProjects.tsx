import { useId, useState } from "react";
import type { Project } from "../../api/client";
import { ChevronDownIcon, ChevronRightIcon } from "../icons";
import { ProjectRow } from "./ProjectRow";

/** Archived projects folded into one line; "Show" unfolds them as rows. */
export function ArchivedProjects({ projects }: { projects: readonly Project[] }) {
  const [open, setOpen] = useState(false);
  const listId = useId();
  if (projects.length === 0) return null;
  const names = projects.length <= 2 ? ` (${projects.map((p) => p.name).join(", ")})` : "";
  return (
    <section className="pj-archived" aria-label="Archived projects">
      <button
        type="button"
        className="pj-archived-toggle"
        aria-expanded={open}
        aria-controls={listId}
        onClick={() => setOpen(!open)}
      >
        {open ? <ChevronDownIcon /> : <ChevronRightIcon />}
        <span className="pj-archived-text">
          <b>Archived</b> · {projects.length} {projects.length === 1 ? "project" : "projects"}
          <span className="pj-archived-names">{names}</span>
        </span>
        <span className="pj-archived-action">{open ? "Hide" : "Show"}</span>
      </button>
      {open && (
        <ul id={listId} className="pj-list">
          {projects.map((p) => (
            <ProjectRow key={p.project_id} project={p} />
          ))}
        </ul>
      )}
    </section>
  );
}
