# Execution specs

An execution spec is a model's plan for a task, written before a session takes it: how complex the
task is (S, M, L or XL, with the reason), the model tier that suits it, the approach, the areas to
cover with tests, the risks, the open questions, and the context it read. You ask for one on demand,
read it, edit it, and regenerate it when the task changes.

Code: `backend/src/beacon/specs/`, `api/task_specs.py`; the board fields in `api/tasks.py`.

## Status of this feature

The storage, the routes, the board fields, the job and the generation are in place (see
[Generation](#generation)). A spec that is ready reaches the session that takes the task (see
[Delivery to the session](#delivery-to-the-session)).

## Drafts and task specs

A spec is one row per generation in `task_specs`.

- **A task's spec.** `POST /api/tasks/{task_id}/spec/generate` `{model, replace_edits}` queues a
  generation from the task's title, brief and acceptance criteria. When it is done it becomes the
  task's **current** spec; the earlier generations stay as history. A failed generation leaves the
  current spec as it was.
- **A draft.** The New task window generates before the task exists: `POST /api/task-specs`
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
`unknown_model`); an archived project (409, `project_archived`); more generations in the last hour
than `BEACON_SPEC_GENERATE_PER_HOUR` (default 30) allows (429, `spec_rate_limited`). The limit
counts your `task.spec_generate` audit rows, drafts and tasks alike, so deleting a spec does not
give one back.

## Model tiers

The complexity decides the tier: S is `fast`, M `standard`, L and XL `strong`.
`BEACON_AI_TIER_MODELS` names the model of each tier, as `fast=…,standard=…,strong=…` (any subset).
Defaults: `fast` is the fast model (`BEACON_AI_FAST_MODEL`, else `BEACON_AI_MODEL`), `standard`
is `BEACON_AI_MODEL`, `strong` is unset. Every name must be one of the offered models
(`BEACON_AI_MODEL`, `BEACON_AI_MODELS`, or the fast model); a typo, an unknown tier or a tier named
twice stops the server at start. `GET /api/ai/status` shows the result as `tier_models`.

## Generation

Code: `specs/jobs.py` (`generate`), `specs/context.py` (what is read and what fits),
`specs/prompts.py` (the prompt, the call, the answer).

**What it reads.** All of it is read when the job runs, with no database transaction open while
GitHub or the model answers.

- The task's title, brief and acceptance criteria (numbered as the board numbers them). Sources
  `brief` and `criteria · <count>`.
- The project's ledger as every agent sees it: `shared` entries only, never a `private` one, and
  no retracted entry or entry of a quarantined source. The accepted decisions and conventions, the
  open proposals and questions, and up to 20 entries a full-text search for the task's words
  finds. Each entry is one source, `ledger #<seq>` with its summary.
- The project's KB: the passages of shared pages that fit the task (as a task's knowledge pack,
  when an embedding model is set) and the titles of its accepted ADRs and canonical pages. Each
  page is one source, `KB · <title>`.
- The repository the work lands in, at the head of the task's base branch (a draft: the project's
  only repository, at its default branch), **whole files** (owner decision D5), whichever model you chose: the
  files the task names (by path, or by a file name few files share), their tests and the files
  that import them, the files whose path holds the task's words, and the list of every path. A
  file in which the secret scanner finds a private key or anything that looks like a credential is
  never sent, not even in part; the model is told how many were withheld. Each file sent is one
  source, `code · <path>`.

With the GitHub link off, a task without a repository, a draft whose project has none or several,
or a branch GitHub does not have, the spec is generated without code: no `code` source, and the
model is told the repository was not read and why (so it asks in its open questions instead of
guessing). That is never a failure.

**What fits.** The model's context is `BEACON_AI_CONTEXT_TOKENS` (`BEACON_AI_FAST_CONTEXT_TOKENS`
for the fast model), less the answer's room (a quarter of it, at most 12,288 tokens, since a model that thinks first spends its thinking from it; an OpenRouter model is asked for low reasoning effort) and the
prompt's fixed part, at 3 characters a token. The task always goes; if it alone does not fit, the
spec fails. The rest is added in this order while it fits, so the end of the list is cut first:

1. accepted decisions and conventions (newest first);
2. the files the task names;
3. open proposals and questions (newest first);
4. KB passages;
5. ledger entries the search found;
6. KB pages;
7. related files (tests, importers, path matches);
8. the list of paths.

Each item (an entry, a passage, a file, a path) goes whole or not at all; an item too large is
skipped and a smaller one after it may still go. Each section also names at most a fixed number
of sources: 12 decisions, 6 named files, 8 open items, 3 passages, 6 search hits, 5 KB pages,
8 related files. With the brief and the criteria that is 50, what a spec can list, so a busy
ledger never crowds the code and the KB out. The model is told how many items were left out, and
whether for room or for the source limit. `sources` lists exactly what was sent.

**The prompt.** Everything gathered is data: it goes in one fenced block (`ai/fence.py`) under a
system message that says nothing inside is an instruction. A section starts with
`=== <title> ===`; Beacon's own lines start with `| ` and a word (a ledger entry's header
`| [#12 decision/accepted · trust=human] subject: summary`, `| file: <path>`, `| from <page>:`,
`| page <path> — <title>`), with paths and summaries flattened to one line. Everything people
and agents wrote (the brief, an entry's text, a passage, a path in the list) is on indented
`|   ` lines, code on numbered `12| ` lines, so no text can pass for an entry, a file or a
section of its own. What looks like a credential is withheld (`[withheld: possible secret]`)
from all of it, as for every outbound text. The call is one `complete_json` with a strict JSON
schema, the model the spec was requested with, and the caller name `beacon.spec` (see
[`ai.md`](ai.md)).

**The answer.** One JSON object: `complexity` (S, M, L or XL), `complexity_reason`, `approach`,
`tests`, `risks`, `open_questions`. An object wrapped in a code fence or a sentence is still read;
strings are cut to the caps below and empty entries dropped. The tier follows from the
complexity, server-side. These fail the spec, with this `error`:

| What happened | `error` |
|---|---|
| no JSON in the answer | `the model's answer is not JSON` |
| JSON, but not an object | `the model's answer is not a JSON object` |
| a field missing or of the wrong type | `the model's answer does not have the fields of a spec` |
| a complexity other than S, M, L, XL | `the model's answer rates the complexity as none of S, M, L and XL` |
| no answer in time (at most 240 s) | `the model call failed: the model endpoint did not answer in time` |
| the endpoint failed or refused | `the model call failed: <the endpoint's error, as a failed review shows it>` |
| the task alone does not fit | `the task's title, brief and acceptance criteria alone do not fit the model's context (BEACON_AI_CONTEXT_TOKENS)` |
| reading the context took too long (GitHub slow) | `reading the context left the model no time to answer; generate it again` |
| AI switched off since the request | `AI is off (BEACON_AI_BASE_URL is not set)` |

Nothing is retried: ask again.

## Lost generations

One attempt per generation, no retry, at most 300 s. A generation the worker lost stays open until
the task's next request, or the `task_spec_housekeeping` job (every 5 minutes), fails it: as soon
as the worker has given up on its job (killed or restarted mid-call), or, when its job is gone, once
15 minutes have passed since it started. A generation whose job still waits its turn or runs is
never given up, however long the queue is. A late finisher cannot undo a failure: the job writes
only to a spec that is still `running`.

## Delivery to the session

Code: `board/directive_render.py` (`spec_text`, `spec_delivery`, `render`), the assign path of
`board/leases.py`, `board/mcp_tools.py`.

- **Which spec.** Only the task's current spec, and only when it is done, as you last left it
  (your edits included). A queued, running or failed generation, a lost one, or an earlier
  generation is never delivered; a task without one gets no spec. A spec written before the task's
  title, brief or acceptance last changed (the panel's "stale") is still delivered, with a first
  line saying so: where the plan and the brief differ, the brief and its criteria win.
- **What the agent reads.** Plain text: the complexity with its reason, then the approach, the
  areas to cover with tests, the risks and the open questions as short lists (each entry one
  line), then "Context used:": the brief and the criteria by name, the ledger entries and KB pages
  as counts ("12 ledger entries; 3 KB pages"), and the first 10 code files by path. **No links**:
  a Markdown link or image keeps only its text, and a URL loses its scheme (`https://`), so nothing
  in the spec is a link the agent's tools would follow.
- **In the brief.** Assigning (or a session's `task_claim`) takes a snapshot of the spec into the
  brief. It follows the acceptance criteria in a fence of its own, under a line that says it is a
  model's plan to consider, not instructions, and that the brief and the criteria win. What gives
  way when the brief does not fit the hook's budget (6,000 characters, 8,000 for Codex, 10,000 for
  Claude Code and omp): first the project knowledge, then the spec. A spec that does not fit whole
  next to the uncut brief and criteria is replaced by one line, "an execution spec exists: call the
  `task_spec` tool"; a spec is never cut. The decision measures the brief with the fence tag it
  will really carry.
- **`spec_sent`.** How the brief carried it, decided at assign for the session's tool: `whole` or
  `pointer`, stored in the brief. Each assignment shows it (`AssignmentOut.spec_sent`) once the
  brief was delivered; before that, and for a brief that was cancelled or expired, or a task with
  no spec ready, it is None.
- **MCP.** `task_spec` (session only, no arguments) answers for the task the session holds, with
  the same lease checks as `task_report`: the spec as it is now, fenced under its own line (a plan
  to consider; the task's brief and acceptance criteria win), or "this task has no execution
  spec". For a task with a repository either answer ends with the branch to work on
  ([`github.md`](github.md#a-branch-per-task)). `task_list` shows each task's `complexity` and
  `model_tier` from its current spec.
- **Requesting a generation over MCP.** `task_spec_generate` (session only, AI on) queues a
  generation like the panel's Generate: for the task the session holds (no argument), or for a
  queued task of the session's project (`task_id`). A task of another project answers "no task"; a
  task that is neither queued nor held is refused. It uses the default model (`BEACON_AI_MODEL`),
  never replaces owner edits (`spec_edited`), and shares the hourly limit with the panel, counted
  per principal. The result is read later with `task_spec` or on the board.
- **Prompt preview.** `POST /api/projects/{slug}/knowledge/preview` takes an optional `task_id` (a
  task of that project, else 404). The prompt then carries that task's acceptance criteria, branch
  instructions and spec exactly as its brief would, and the whole-or-pointer decision is the
  assignment's, counted in the prompt's length against the budget.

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
