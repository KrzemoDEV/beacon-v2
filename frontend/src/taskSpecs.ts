// One execution spec lives under ["task-spec", specId]. The layout invalidates it when a
// `task_spec` frame names that spec (a draft finished writing, failed or was edited), so
// the Tasks views read their spec with this key and need no polling of their own.
export const taskSpecsKey = ["task-spec"] as const;
export const taskSpecKey = (specId: string) => ["task-spec", specId] as const;
