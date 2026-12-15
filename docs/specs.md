# Execution specs

An execution spec is a model's plan for a task, written before a session takes it: how complex the
task is (S, M, L or XL, with the reason), the model tier that suits it, the approach, the areas to
cover with tests, the risks, the open questions, and the context it read. You ask for one on demand,
read it, edit it, and regenerate it when the task changes.

Code: `backend/src/beacon/specs/`, `api/task_specs.py`; the board fields in `api/tasks.py`.

## Status of this feature

The storage, the routes, the board fields and the job are in place. **The generation itself is not
yet**: the `task_spec_generate` job runs, marks the spec `running`, and then fails it with
`generation is not implemented yet`. The model call plugs into one function,
`specs/jobs.py: generate()`. Delivering the spec to the session that takes the task comes after
that.

## Drafts and task specs

A spec is one row per generation in `task_specs`.

- **A task's spec.** `POST /api/tasks/{task_id}/spec/generate` `{model, replace_edits}` queues a
  generation from the task's title, brief and acceptance criteria. When it is done it becomes the
  task's **current** spec; the earlier generations stay as history. A failed generation leaves the
  current spec as it was.
- **A draft.** The New task dialog generates before the task exists: `POST /api/task-specs`
  `{project_id, title, brief, acceptance?, model}`. Creating the task with `spec_id` attaches the
  draft as the task's current spec. Only a draft that is done, generated for the same project, by
  the same principal, and less than 7 days old can be attached; anything else refuses the whole
  create (409, code `spec_not_attachable`). Drafts nobody attached are deleted after 7 days.

Both answer 202 with the queued spec. The panel follows it through the task's `task` frame, or,
for a draft, a `task_spec` frame `{spec_id, status}`, and reads it with
`GET /api/task-specs/{spec_id}`.

The database holds two lines: one current spec per task, and at most one generation of a task
queued or running at a time (partial unique indexes). A second request while one is open is 409,
code `spec_generating`.

## What the API shows

`SpecOut` is the stored row plus:

- `state`: what the panel's pill says: `generating` (queued or running), `generated`, `edited`
  (generated, then changed by you) or `failed` (`error` says why);
- `stale`: the task's title, brief or acceptance changed since the generation read them;
- `suggested_model`: the model configured for the spec's tier.

`GET /api/tasks/{task_id}` carries `spec` (the current spec, else the newest generation, so the
first one shows while it runs or after it failed) and `spec_regeneration` (a newer generation than
the current spec: a Regenerate queued, running or failed). Each task in `GET /api/tasks` carries
`spec_complexity` (the current spec's, None for "no spec yet") and `spec_status` (the newest
generation's), read in one grouped query for the whole list.

## Editing and regenerating

`PUT /api/task-specs/{spec_id}` replaces the complexity, its reason, the approach, the tests, the
risks and the open questions; the sources stay what the generation read. The tier follows the new
complexity. Only a done spec that is its task's current one (or a draft) can be edited (409,
`spec_not_editable`), and not while a new generation of the task is open (409, `spec_generating`:
the new spec would drop the edit).

A Regenerate over your edits needs your confirmation: without `replace_edits: true` it is refused
(409, `spec_edited`). The edited spec stays current until the new one is done.

`DELETE /api/tasks/{task_id}/spec` removes the task's spec with all its generations, including an
open one (its job then finds nothing to do).

Other refusals: AI off (409, `ai_off`); a model that is not one of the offered models (422,
`unknown_model`); an archived project (409, `project_archived`).

## Model tiers

The complexity decides the tier: S is `fast`, M `standard`, L and XL `strong`.
`BEACON_AI_TIER_MODELS` names the model of each tier, as `fast=…,standard=…,strong=…` (any subset).
Defaults: `fast` is the fast model (`BEACON_AI_FAST_MODEL`, else `BEACON_AI_MODEL`), `standard`
is `BEACON_AI_MODEL`, `strong` is unset. Every name must be one of the offered models
(`BEACON_AI_MODEL`, `BEACON_AI_MODELS`, or the fast model); a typo, an unknown tier or a tier named
twice stops the server at start. `GET /api/ai/status` shows the result as `tier_models`.

## Lost generations

One attempt per generation, no retry, at most 300 s. A generation the worker lost (killed, timed
out) stays open until 15 minutes have passed since it started; then the task's next request, or
the hourly `task_spec_housekeeping` job, fails it. A late finisher cannot undo that: the job writes
only to a spec that is still `running`.

## Safety

- **Spec text is untrusted.** It is model output over agent-written data (briefs, ledger entries,
  KB pages, repository code). The panel renders it as text or Markdown **without links**, and every
  stored string is capped (`specs/content.py`: at most 20 entries of 1000 characters per section,
  a 500-character reason, 50 sources, a 500-character error).
- **Only you write specs.** Every route needs the panel login; a machine token or a session gets
  401, and the service refuses any principal but the human one (so the orchestrator cannot write
  the plan a session will follow).
- **Audit.** `task.spec_generate`, `task.spec_edit`, `task.spec_attach` and `task.spec_delete`,
  stamped with you; the payload holds the model and the size of each section, never the text.
