import { useMutation, useQueryClient } from "@tanstack/react-query";
import type { TaskDetail } from "../../api/client";
import { taskApi, type SpecEdit } from "../../api/tasks";
import { useAiStatus } from "../../chat";
import { taskKey, useRefreshTasks } from "../../tasks";
import { SpecPanel } from "./SpecPanel";

/**
 * The execution spec on a task's page: the task's current spec (else its newest generation, so the
 * first one shows while it runs or after it failed), a regeneration in flight, and what went to the
 * session. Generating is asynchronous: the answer is the queued spec, the `task` frame of the stream
 * brings the finished one. A task that is over and never had a spec shows nothing.
 */
export function TaskSpecBlock({ task, sent }: { task: TaskDetail; sent: "whole" | "pointer" | null }) {
  const queryClient = useQueryClient();
  const refresh = useRefreshTasks();
  const ai = useAiStatus().data;
  const reread = () => queryClient.invalidateQueries({ queryKey: taskKey(task.task_id), exact: true });

  const generate = useMutation({
    mutationFn: ({ model, replace }: { model: string; replace: boolean }) => taskApi.generateSpec(task.task_id, model, replace),
    onSuccess: refresh,
    // A refusal such as "already generating" means the page is behind: read it again.
    onError: reread,
  });
  const save = useMutation({
    mutationFn: ({ edit, specId }: { edit: SpecEdit; specId: string }) => taskApi.editSpec(specId, edit),
    onSuccess: refresh,
    onError: reread,
  });
  const remove = useMutation({
    mutationFn: () => taskApi.deleteSpec(task.task_id),
    onSuccess: refresh,
  });

  const over = task.status === "done" || task.status === "failed" || task.status === "cancelled";
  if (task.spec === null && over) return null;

  return (
    <SpecPanel
      spec={task.spec}
      regeneration={task.spec_regeneration}
      ai={ai}
      stale={task.spec?.stale ?? false}
      sent={sent}
      asking={generate.isPending}
      askError={generate.error}
      onGenerate={(model, replace) => generate.mutate({ model, replace })}
      onSave={(edit, specId) => save.mutateAsync({ edit, specId })}
      saving={save.isPending}
      saveError={save.error}
      onRemove={() => remove.mutateAsync()}
      removing={remove.isPending}
    />
  );
}
