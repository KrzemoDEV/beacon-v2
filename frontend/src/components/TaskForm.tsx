import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { ApiError, api, type TaskDetail, type TaskPatch, type TaskSpec } from "../api/client";
import { taskApi, type SpecEdit } from "../api/tasks";
import { useAiStatus } from "../chat";
import { useMachines, useProjects } from "../queries";
import { taskSpecKey, useDraftSpec } from "../taskSpecs";
import { priorityHint, priorityLevel, taskRef, useRefreshTasks, useRelatedTasks, useTasks, type Priority } from "../tasks";
import { SpecPanel } from "./tasks/SpecPanel";
import { DependsOnField } from "./tasks/DependsOnField";
import { ToolChips } from "./tasks/ToolChips";
import { useDiscardConfirm } from "./project/DiscardSheet";
import { FullscreenModal, MarkdownEditor, MarkdownHelp, NumberStepper, SegmentedTabs, Select, TextField, TitleInput } from "./ui";
import { PlusIcon } from "./icons";

const PRIORITIES: Priority[] = [0, 1, 2, 3];
const PRIORITY_TONE = { 0: "neutral", 1: "waiting", 2: "waiting", 3: "error" } as const;

/**
 * Create a task, or edit one (`task` given), in a full-screen window: the title, the brief and the
 * acceptance criteria as Markdown, the execution spec (new tasks: write it before the task exists),
 * and the assignment in a side column (a card on a phone). Editing a held task changes its next
 * attempt only: the session already has its brief. Ctrl/⌘+Enter saves, Esc cancels (asking first
 * when something was written).
 */
export function TaskForm({
  task,
  onDone,
  onCancel,
}: {
  task?: TaskDetail;
  onDone: (task: TaskDetail) => void;
  onCancel: () => void;
}) {
  const queryClient = useQueryClient();
  const refresh = useRefreshTasks();
  const projects = (useProjects().data ?? []).filter((p) => p.archived_at === null || p.project_id === task?.project_id);
  const machines = (useMachines().data ?? []).filter((m) => m.revoked_at === null);
  const allTasks = useTasks().data ?? [];
  const related = useRelatedTasks(task?.task_id ?? null).data;
  const after = new Set(related?.after.map((t) => t.task_id));
  const ai = useAiStatus().data;

  const [title, setTitle] = useState(task?.title ?? "");
  const [brief, setBrief] = useState(task?.brief ?? "");
  const [acceptance, setAcceptance] = useState(task?.acceptance ?? "");
  const [projectId, setProjectId] = useState(task?.project_id ?? "");
  const [repo, setRepo] = useState(task?.repo ?? "");
  const [baseBranch, setBaseBranch] = useState(task?.base_branch ?? "");
  const [machine, setMachine] = useState(task?.machine ?? "");
  const [priority, setPriority] = useState<Priority>(priorityLevel(task?.priority ?? 0));
  // A task made elsewhere may have a priority outside P0 to P3: it keeps it until the person chooses one.
  const [priorityTouched, setPriorityTouched] = useState(false);
  const [maxAttempts, setMaxAttempts] = useState(task?.max_attempts ?? 3);
  const [dependsOn, setDependsOn] = useState<string[]>(task?.depends_on ?? []);
  const [tools, setTools] = useState<string[]>(task?.permitted_tools ?? []);

  // The branch fields belong to a project that has repositories, and (as on the server) can be set
  // only while the task is queued.
  const project = projects.find((p) => p.project_id === projectId);
  const repos = project?.repos ?? [];
  const branchFields = repos.length > 0 && (task === undefined || task.status === "queued");
  const chosenRepo = repos.includes(repo) ? repo : repos[0];

  // --- The spec written before the task exists (new tasks only) ---
  const [draftId, setDraftId] = useState<string | null>(null);
  // What the draft was written from: a change since makes it stale, as the server's `stale` does for a task.
  const [writtenFrom, setWrittenFrom] = useState<string | null>(null);
  const [attachRefused, setAttachRefused] = useState<string | null>(null);
  const inputs = JSON.stringify([projectId, title, brief, acceptance]);
  const draft = useDraftSpec(draftId).data ?? null;
  const askDraft = useMutation({
    mutationFn: (model: string) =>
      taskApi.createDraft({ project_id: projectId, title, brief, acceptance: acceptance.trim() ? acceptance : null, model }),
    onSuccess: (spec) => {
      queryClient.setQueryData(taskSpecKey(spec.spec_id), spec);
      setDraftId(spec.spec_id);
      setWrittenFrom(inputs);
      setAttachRefused(null);
    },
  });
  const editDraft = useMutation({
    mutationFn: (edit: SpecEdit) => taskApi.editSpec(draftId ?? "", edit),
    onSuccess: (spec) => queryClient.setQueryData(taskSpecKey(spec.spec_id), spec),
  });
  const needsForSpec = !projectId ? "Choose a project, then write a title and a brief: the model reads them." : !title.trim() || !brief.trim() ? "Write a title and a brief first: the model reads them." : null;

  const save = useMutation({
    mutationFn: () => {
      // Empty optional fields are sent as null: "no constraint".
      const fields: TaskPatch = {
        title,
        brief,
        acceptance: acceptance.trim() ? acceptance : null,
        project_id: projectId || null,
        machine: machine || null,
        max_attempts: maxAttempts,
        depends_on: dependsOn,
        permitted_tools: tools.length > 0 ? tools : null,
      };
      if (branchFields) {
        // A single repository is picked by the server; several need a choice.
        fields.repo = repos.length > 1 ? chosenRepo : null;
        fields.base_branch = baseBranch.trim() || null;
      }
      if (task) return api.updateTask(task.task_id, priorityTouched ? { ...fields, priority } : fields);
      const body: TaskSpec = { ...fields, title, brief, depends_on: dependsOn, max_attempts: maxAttempts, priority, spec_id: draft?.status === "done" ? draft.spec_id : null };
      return api.createTask(body);
    },
    onSuccess: async (saved) => {
      await refresh();
      onDone(saved);
    },
    onError: (error) => {
      // The draft can no longer be attached (too old, another project): drop it, so Create goes ahead without.
      if (error instanceof ApiError && error.code === "spec_not_attachable") {
        setAttachRefused(error.message);
        setDraftId(null);
        setWrittenFrom(null);
      }
    },
  });

  const [initial] = useState(() => inputsOf(task));
  const now = JSON.stringify([title, brief, acceptance, projectId, repo, baseBranch, machine, priority, maxAttempts, dependsOn, tools]);
  const dirty = now !== initial || draftId !== null;
  const discard = useDiscardConfirm(task ? "What you changed is not saved anywhere else." : "What you wrote is not saved anywhere else.");

  const projectOptions = [
    { value: "", label: "Any project" },
    ...projects.map((p) => ({ value: p.project_id, label: p.slug, meta: p.name })),
  ];
  const machineNames = machines.map((m) => m.name);
  if (machine && !machineNames.includes(machine)) machineNames.push(machine);
  // Titles for the chips and the picker: the board's, and those of an old dependency it no longer lists.
  const knownTasks = [...(related?.before ?? []), ...allTasks];

  const assignment = (
    <section className="tk-assignment" aria-labelledby="tk-assignment-title">
      <h2 id="tk-assignment-title" className="tk-kicker">
        Assignment
      </h2>
      <Select label="Project" value={projectId} onChange={setProjectId} options={projectOptions} stacked />
      {branchFields && (
        <>
          <Select
            label="Repository"
            value={chosenRepo ?? ""}
            onChange={setRepo}
            options={repos.map((r) => ({ value: r, label: r }))}
            stacked
          />
          {repos.length === 1 && <p className="tk-field-hint">{project?.slug} has one repository.</p>}
          <TextField
            label="Base branch"
            value={baseBranch}
            onChange={setBaseBranch}
            maxLength={200}
            placeholder="default branch"
            hint="The task's branch starts from here. Empty: the repository's default branch."
          />
        </>
      )}
      <Select
        label="Machine"
        value={machine}
        onChange={setMachine}
        options={[{ value: "", label: "any machine" }, ...machineNames.map((name) => ({ value: name, label: name }))]}
        stacked
      />
      <p className="tk-field-hint">The task waits for a session on this machine.</p>
      <div className="tk-field">
        <SegmentedTabs
          label="Priority"
          fill
          value={String(priority)}
          onChange={(value) => {
            setPriority(priorityLevel(Number(value)));
            setPriorityTouched(true);
          }}
          items={PRIORITIES.map((level) => ({ value: String(level), label: `P${level}`, tone: PRIORITY_TONE[level] === "neutral" ? undefined : PRIORITY_TONE[level] }))}
        />
        <p className="tk-field-hint">{priorityHint(priority)}</p>
      </div>
      <NumberStepper label="Max attempts" value={maxAttempts} onChange={setMaxAttempts} min={1} max={20} suffix="attempts before it fails" />
      <DependsOnField
        taskId={task?.task_id}
        projectId={projectId || null}
        value={dependsOn}
        known={knownTasks}
        after={after}
        onChange={setDependsOn}
      />
      <ToolChips tools={tools} onChange={setTools} />
    </section>
  );

  return (
    <>
      <FullscreenModal
        open
        title={task ? "Edit task" : "New task"}
        subtitle={task ? taskRef(task.task_id) : `${project?.slug ?? "any project"} · queued until a session takes it`}
        onCancel={onCancel}
        dirty={dirty}
        confirmDiscard={discard.confirmDiscard}
        shortcutHint={task ? "Ctrl / ⌘ + Enter saves" : "Ctrl / ⌘ + Enter creates"}
        primary={{
          label: task ? "Save" : "Create task",
          shortLabel: task ? "Save" : "Create",
          icon: task ? undefined : <PlusIcon />,
          disabled: !title.trim() || !brief.trim(),
          loading: save.isPending,
          onClick: () => save.mutate(),
        }}
        aside={
          <>
            {assignment}
            <MarkdownHelp />
          </>
        }
      >
        <form
          className="tk-form"
          aria-label={task ? "Edit task" : "New task"}
          onSubmit={(event) => {
            event.preventDefault();
            // Enter in the title is the same request as Ctrl/⌘+Enter: not while incomplete, not twice.
            if (!title.trim() || !brief.trim() || save.isPending) return;
            save.mutate();
          }}
        >
          <TitleInput
            label="Title"
            value={title}
            onChange={setTitle}
            maxLength={200}
            required
            hint="What should the session do? One line, shown on the board."
          />
          <MarkdownEditor label="Brief" value={brief} onChange={setBrief} maxLength={6000} required rows={9} />
          <MarkdownEditor
            label="Acceptance criteria"
            value={acceptance}
            onChange={setAcceptance}
            maxLength={2000}
            rows={5}
            foot="One checkbox per criterion; the session ticks each one when it says done, you check them in Review."
          />
          {task === undefined ? (
            <SpecPanel
              spec={draft}
              ai={ai}
              blockedReason={needsForSpec}
              stale={draft?.status === "done" && writtenFrom !== null && writtenFrom !== inputs}
              asking={askDraft.isPending}
              askError={askDraft.error}
              onGenerate={(model) => askDraft.mutate(model)}
              onSave={(edit) => editDraft.mutateAsync(edit)}
              saving={editDraft.isPending}
              saveError={editDraft.error}
            />
          ) : (
            <p className="tk-field-hint">The execution spec is on the task&rsquo;s page: write or regenerate it there.</p>
          )}
          {attachRefused && (
            <p role="alert" className="tk-error">
              {attachRefused} The spec was left out: create the task without it, or write a new one.
            </p>
          )}
          {save.error && !(save.error instanceof ApiError && save.error.code === "spec_not_attachable") && (
            <p role="alert" className="tk-error">
              {save.error.message}
            </p>
          )}
        </form>
      </FullscreenModal>
      {discard.sheet}
    </>
  );
}

/** The fields as they were when the form opened, in the shape `dirty` compares. */
function inputsOf(task: TaskDetail | undefined): string {
  return JSON.stringify([
    task?.title ?? "",
    task?.brief ?? "",
    task?.acceptance ?? "",
    task?.project_id ?? "",
    task?.repo ?? "",
    task?.base_branch ?? "",
    task?.machine ?? "",
    priorityLevel(task?.priority ?? 0),
    task?.max_attempts ?? 3,
    task?.depends_on ?? [],
    task?.permitted_tools ?? [],
  ]);
}
