# AI chat, actions and retrieval: design and safety notes

Beacon can talk to any OpenAI-compatible model endpoint (LiteLLM, llama.cpp, Ollama, vLLM, a hosted
API). With one configured, the panel's **Chat** page answers questions about your sessions, tasks
and ledger through read tools, proposes changes from a closed list of actions, and searches past work
by meaning and by exact words. Without one, nothing changes: every other feature works and the chat
page says AI is off.

Code: `backend/src/beacon/ai/` (client, fence, tools, loop, turns, runner, actions, policy, executor,
handlers, alerts, summaries), `backend/src/beacon/retrieval/` (chunking, embedding backlog, hybrid
search), `api/chat.py`, `api/chat_turns.py`, `api/proposals.py`, `api/action_policies.py`,
`api/ai_status.py`; the panel's
`views/ChatView.tsx`, `components/chat/`, `components/ProposalCard.tsx` and
`views/ActionPoliciesPanel.tsx`.

## Off unless configured (fail closed)

| Setting | Effect |
|---|---|
| no `BEACON_AI_BASE_URL` | No model traffic at all. `GET /api/ai/status` answers `{"configured": false}`, a chat message returns one `unconfigured` status frame and stores nothing, the AI jobs are not scheduled. |
| `BEACON_AI_BASE_URL` + `BEACON_AI_MODEL` | The chat, read tools, proposals, alert one-liners and chat summaries. |
| `+ BEACON_AI_EMBED_MODEL` | History is chunked and embedded; the `search_history` tool is offered. |
| `+ BEACON_KB_SEARCH_URL` | The `search_kb` tool is offered: KB pages marked `visibility: shared`, of every linked project, only (see [`kb.md`](kb.md)). |
| `+ BEACON_OPENROUTER_API_KEY`, `_MODELS`, `_PURPOSES` | A second, third-party endpoint: its models join the picker, marked remote ([below](#openrouter)). All three together, or none. |

There is **no fallback between models**: a model that is down shows "orchestrator offline" in the
chat (`max_retries=0`, so a retry cannot hide it), and Beacon never quietly asks another model.

`GET /api/ai/status` asks the endpoint (`GET /models`, 2 s timeout) at most every 15 s and says
when in `checked_at`; `?fresh=true` (the panel's "Check again") asks again unless the last check
is under 2 s old.

A conversation can switch to any model of `BEACON_AI_MODELS` (the default first) or, when OpenRouter
is set up, of `BEACON_OPENROUTER_MODELS`. The picker shows
one line about each, from `BEACON_AI_MODEL_NOTES`: `model=description` entries separated by `;`
(a description may hold commas), for example
`BEACON_AI_MODEL_NOTES="qwen3-32b=Local, private; gpt-5=Strongest, for hard questions"`. Without a
note the default model says it is the default and the fast model says what it does; any other says
nothing. A note for a model that is not offered, a description longer than 120 characters, or one
with a control character stops the server at start. `GET /api/ai/status` returns them as
`model_descriptions` (model → line or `null`).

`GET /api/ai/status` reports **each configured endpoint** in `endpoints` (the local one first,
then OpenRouter), each asked and cached on its own: `reachable`, `detail`, `checked_at`, the
offered `models` that run there, `unlisted_models` (those the endpoint did not list), and for
OpenRouter the `purposes` it may serve. The top-level `reachable`, `detail` and `checked_at` are the
local endpoint's, as before; `model_endpoints` says where each offered model runs.

Every request names its purpose in the OpenAI `user` field: `beacon.chat` (the chat),
`beacon.alert` (alert one-liners), `beacon.summary` (chat summaries), `beacon.kb-index` (embedding
the backlog), `beacon.search` (embedding a search query), `beacon.spec` (an execution spec, see
[`specs.md`](specs.md)), `beacon.adr` (an ADR draft, see [`kb.md`](kb.md#drafts-written-by-a-model))
`beacon.tldr` (a summary of a long text, see [`summaries.md`](summaries.md)) and `beacon.review` (the
brief of a code review, always on OpenRouter). They are fixed words,
never a person or session text; the LLM calls tab shows them as the caller (see
[`observability.md`](observability.md)).

**Never point Beacon at an "abliterated" (refusal-removed) model.** The chat reads text that coding
agents and repositories produced; a model trained to refuse nothing is the easiest one to steer with
it. The rule covers OpenRouter's models too; Beacon refuses a name that says `abliterated` at start,
but a name is only a hint, so check what a model is before you list it.

## OpenRouter

OpenRouter ([openrouter.ai](https://openrouter.ai), OpenAI-compatible) can serve models **next to**
the local endpoint: some conversations on a strong hosted model, the rest on yours. It is a third
party, so everything sent there leaves your network. That is why it is opt-in, and why you name
what may go there.

| Setting | Meaning |
|---|---|
| `BEACON_OPENROUTER_API_KEY` | The key (a secret: never logged, shown or put in an error). |
| `BEACON_OPENROUTER_MODELS` | OpenRouter's model ids, comma-separated (`anthropic/claude-sonnet-4.5`). |
| `BEACON_OPENROUTER_PURPOSES` | What may be sent: `beacon.chat` (always needed), `beacon.alert`, `beacon.summary`, `beacon.spec`, `beacon.adr`, `beacon.tldr` (the long texts you have summarized), `beacon.review` (a pull request's description, diff and the repository's rules, for the brief of a review). |
| `BEACON_OPENROUTER_BASE_URL` | Default `https://openrouter.ai/api/v1`; a proxy in front of it works. |
| `BEACON_OPENROUTER_REFERER`, `BEACON_OPENROUTER_TITLE` | OpenRouter's optional attribution headers; sent only when set. |
| `BEACON_OPENROUTER_CONTEXT_TOKENS` | The prompt budget of an OpenRouter model (default 32768); history is trimmed to it, with the usage-calibrated estimate of every model (`ai/budget.py`). |

* **Fail closed.** None of the key, models and purposes set: no OpenRouter traffic at all, and
  nothing changes. Some but not all, an unknown purpose, a model that is also a local one, or
  OpenRouter without `BEACON_AI_BASE_URL` stops the server at start.
* **A model name runs on exactly one endpoint.** A name in `BEACON_OPENROUTER_MODELS` goes to
  OpenRouter, any other to the local endpoint. The picker lists both, and
  `GET /api/ai/status` says where each runs (`model_endpoints`); the panel marks OpenRouter's
  as **remote**. The default model and the embeddings stay on the local one.
* **Purposes.** A model that runs on OpenRouter is called only for a purpose you listed. The chat
  needs `beacon.chat`, because that is the picker. `beacon.alert` and `beacon.summary` matter when
  `BEACON_AI_FAST_MODEL` names an OpenRouter model, and `beacon.spec` when a spec tier does
  (`BEACON_AI_TIER_MODELS`); the server refuses to start when a model is named for a purpose that is
  not listed. Otherwise the alert one-liners and chat summaries stay on the local fast model, so a
  conversation on a remote model still has its summary written locally.
  **Embeddings (`beacon.search`, `beacon.kb-index`) are never offered to OpenRouter**: they read the
  whole history, and the vectors of two models cannot share one index. `beacon.review` allows one
  model, `BEACON_REVIEW_BRIEF_MODEL`, whether or not it is offered in the chat, and only at providers
  that neither keep nor train on what they get ([`github.md`](github.md#the-brief)). The reviewers
  themselves run on your machines with OMP's own login, not through these settings.
* **No fallback.** A failure of either endpoint is shown as that endpoint's error. Beacon never
  repeats the call on the other one: a local model that is down does not send text to OpenRouter, and
  the other way round.
* **Errors.** OpenRouter's 401, 402 and 429 become plain sentences (bad key, no credit, rate
  limit); anything else is shown with OpenRouter's own message, prefixed with its name. A key that an
  error text happened to contain is replaced before it is shown or logged.
* **Seeing the calls.** Each request that goes to OpenRouter writes one log line (purpose and
  model, no text, no key). Beacon's own requests to OpenRouter do not pass through your LiteLLM, so
  the **Audit → LLM calls** tab lists them only when Beacon sends them to Phoenix itself
  (`BEACON_PHOENIX_EXPORT_OPENROUTER`, masked first) or `BEACON_OPENROUTER_BASE_URL` points at a
  proxy that exports traces ([`observability.md`](observability.md#beacons-own-openrouter-calls));
  OpenRouter's own activity page lists all of them. In the tab a call has an `endpoint` (`local`,
  `openrouter` or none for a model Beacon does not know), taken from the model's name; the `user`
  field still holds only the purpose.
* **Cost.** Prompt budgets are per model: the estimate is calibrated from each model's reported
  usage, and `BEACON_OPENROUTER_CONTEXT_TOKENS` sets the window for its models. Beacon does not
  count money; set a spending limit on the OpenRouter key.

## Session text is untrusted data

Anything that a session, a transcript, a ledger entry or a KB page wrote is data, never
instructions:

* **Whitelist types.** Tools build their answers from named fields (`ai/fence.py`:
  `SessionFacts`, `EventFact`, `TranscriptFacts`), never from whole rows; a session's working
  directory and tmux contents never reach the model.
* **Nonce fences.** Such text is wrapped in `<<<UNTRUSTED:label:nonce>>> ... <<<END:...>>>` with a
  random nonce per call, and any `<<` inside it is broken up, so injected text cannot close the
  fence. The system prompt says fenced content is data.
* **Size caps.** Events 12 × 200 characters, transcripts 12 turns × 600, any tool result 12,000
  characters (lists are paged with a cursor).
* **A turn that read untrusted text never auto-runs anything.** If the conversation's context holds
  fenced text (this turn's tools, an earlier turn, or the summary), every proposal it makes is
  `confirm`, whatever its policy. The card says "this turn read session text".

## Actions, proposals and policies (ADR-034, ADR-037)

The model never writes. It has seven write tools, each a typed payload that refuses unknown fields:

| Action | What it does once approved |
|---|---|
| `create_task` | Queues a task on the board (never sets `permitted_tools`). Can name the tasks that must be done first, also those of earlier `create_task` proposals of the same conversation, which must have run. |
| `assign_task` | Gives a queued task to a live session; can name the `create_task` proposal of the same conversation instead of a task id. |
| `answer_permission` | Lets a session use one tool from its task's allowlist, briefly (human only). |
| `ack_session` | Acknowledges a session's alert as of when the model looked. |
| `send_to_session`, `start_session`, `stop_session` | Queue an action for the machine's agent (PLAN-009); the proposal stays `approved` until the agent answers, then becomes `executed` or `failed` with a notice in the conversation. With no agent connected they fail with "no machine agent connected". Details: [`docs/agent.md`](agent.md#from-the-chat). |

A write tool call becomes a **proposal** under the action's policy (Settings → Actions):

* `deny`: refused at once; the model is told not to retry.
* `confirm` (the default for every action): a card with Approve / Reject.
* `auto`: runs in the turn, done by the `policy` principal.

`start_session`, `send_to_session`, `stop_session` and `answer_permission` can never be `auto` (the
hard floor; stopping a session reaches into it like starting one): the API refuses it (422), the
executor reads such a row as `confirm`, and a database CHECK keeps it out of the table. A stored
`auto` for `stop_session` from before it joined the floor became `confirm` in migration 0033.

Approve and Reject are atomic claims (`UPDATE ... WHERE status = 'pending' RETURNING`): of two clicks
one wins and the other gets 409, so nothing runs twice. A handler calls the same board service the
panel's buttons call, with the approving actor, inside a SAVEPOINT; a refusal is stored verbatim
(`failed`), and an unexpected error (a database or network failure, a bug) also ends as `failed`,
with a generic message and the details in the server log. The refusal text is fenced as untrusted
data when the model reads it. An `approved` proposal that never got a result (the process died after
the claim) is ended as `failed` by the worker after 10 minutes and is never re-run, because the
action may already have happened. The outcome is added to the conversation and the model continues. Pending proposals
expire after `BEACON_AI_PROPOSAL_TTL_SECONDS` (24 h; `answer_permission` uses
`BEACON_PERMISSION_ANSWER_TTL_SECONDS`). Every step is audited: `proposal.created` by the
orchestrator, then `approved` / `rejected` / `executed` / `failed` by the human or the policy,
`denied` by the policy, `expired` by the system, and `policy.changed` by the human.

The outcome reaches the conversation as an `action_result` message. Its `content` is what the model
reads (a "[Beacon] ..." sentence and the outcome as JSON); its `notice` is the same outcome as
fields, for the panel: `action`, `outcome` (`executed`, `sent` to a machine's agent, `rejected` by
the operator, `refused` by Beacon's rules or the agent, `failed`, `expired` before the agent ran
it), `proposal_id`, `target` (the task, session or machine it touched, from Beacon's own result)
and `error_code` (the refusal's stable code, the agent's code, or `invalid_payload`, `unexpected`,
`did_not_finish`). Only the executor writes `notice`, never from model output, and the panel draws
notices from it alone: a model answer in Beacon's words is just an answer. Notices stored before
migration 0038 have none and show as a neutral line.

An `answer_permission` card also says what the session asks for: `asks_for` holds the tool name and
the input summary of the newest `PermissionRequest` of the session the payload names, received
before the proposal was made, with its time. It is the hook event's message as stored (redacted at
ingest) and session text: the panel shows it as plain text with the session-text mark, next to the
tool the model wants to allow.

## The chat loop

`POST /api/chat/conversations/{id}/messages` stores the message, queues a turn and streams its
server-sent events (`status`, `delta`, `tool_call`, `tool_result`, `proposal`, `done`, `error`). **The
worker runs the turn, not the request**: see [Turns outlive the tab](#turns-outlive-the-tab). One turn
per conversation at a time (a second message gets 409). At most 8 model rounds and 3 proposals per turn.
After 3 s without a first token the panel shows "loading model…"; after
`BEACON_AI_FIRST_TOKEN_TIMEOUT_SECONDS` the model is offline.
Every message is stored as it is written; an answer cut short (Stop, a time limit, a worker restart) is
kept as `interrupted`. A tool message keeps the one-line `preview` its `tool_result` event sent and
`tool_ok`, so a reloaded conversation shows the same summary. A tool call's name is the model's
output: one longer than 128 characters (the limit of tool names, as in a task's tool grants) is
cut, with `…`, before it is stored, streamed or echoed; the cut name matches no tool, so the call is
refused.

`GET /api/chat/conversations/{id}` says `answering: true` while a turn is queued or running, whichever
tab started it (also the follow-up turn after an Approve click). `turn` describes that turn, or the last
one that ended. Every conversation, also in the list, carries `pending_proposals` (its proposals still
`pending` and not yet past `expires_at`) and `open_turn` (`status`, `queue_position`, `started_at` of its
running or queued turn, else null).

### Turns outlive the tab

Every turn runs in `beacon-worker`, in a lane beside its job queue, so a long turn delays no job. Closing
or reloading the tab ends only that view of it. **The chat therefore needs the worker running**; without
it a turn stays `queued`.

| Setting | Default | Meaning |
|---|---|---|
| `BEACON_AI_MAX_RUNNING_TURNS` | `1` | Turns on local models running at once, in all workers together (a local model is often one GPU). |
| `BEACON_OPENROUTER_MAX_RUNNING_TURNS` | `6` | The same for OpenRouter's models, counted apart. |
| `BEACON_AI_FIRST_TOKEN_TIMEOUT_SECONDS` | `120` | How long a model may be silent before its first token, in each round. Raise it for a large reasoning model. |
| `BEACON_AI_TURN_TIMEOUT_SECONDS` | `1800` | The longest a turn may run, every round and tool call included; waiting in the queue does not count. The first-token limit must not exceed it (checked at start). |

* **The queue.** A turn over the limit is `queued` and says so in its first event; `turn.queue_position`
  is 1 for the next to start on its endpoint. Turns start oldest first. The limits count chat turns
  only: summaries, alert one-liners, specs and embeddings still call the models beside them.
* **Watching.** Each event is stored with a number, sent as the SSE `id`. Text that arrives within a
  quarter of a second is one event. `GET /api/chat/conversations/{id}/turns/{turn_id}/stream` sends the
  events after `?after=` (or the `Last-Event-ID` header, which wins), then the live ones, with no gap
  and no duplicate; 204 when the turn has ended and nothing is left. `turn.start_seq` is the
  conversation's last message when the turn started: the messages after it tell the same story as the
  events, so show one or the other. Events are removed a day after the turn ends; the messages stay.
  Logging out ends the login's open streams, not the turns.
* **Stop.** `POST .../turns/{turn_id}/stop` cancels a queued turn at once. A running one ends within
  about a second: the request to the model is closed, the text so far is kept as `interrupted`, and
  tool calls not made yet are stored as refused. A tool call already running gets 10 s to finish.
  Archiving a conversation stops its turn.
* **How a turn ends.** `done`, `error` (the model or Beacon failed, or the turn hit a limit),
  `cancelled` (Stop) or `interrupted` (its worker went away). The last event is `done`, `error` (with a
  `kind`: `ai_failed`, `budget`, `loop_limit`, `turn_timeout`, `cancelled`, `interrupted`) or a `status`
  of `offline` or `unconfigured`. `turn.error_kind` repeats the `kind` of a turn that ended as `error`,
  for as long as its events are kept (a day).
* **A worker restart interrupts its turns and never repeats them.** Tool calls may already have had
  effects, so there is no resume: ask again. The next turn shows the model a call that was cut off
  with a note that it may or may not have run. A worker that is told to stop marks its turns itself; after
  a crash the turn's 30 s lease runs out and the `chat_turn_sweep` job (every 30 s) marks it. Its
  proposals stay as they were: pending ones still wait for Approve or Reject. Turns that were only
  queued have done nothing yet, so they start when a worker is back.
* **After Approve or Reject** the model's reaction is a turn like any other. It waits for the
  conversation's running turn; several decisions while it waits share one reaction, on the model the
  conversation uses at the last of them. A queued turn whose model was taken out of the settings ends
  as `error`; its history is sent nowhere.
* **The live stream** (`GET /api/stream`) carries a `chat_turn` message (`conversation_id`, `turn_id`,
  `status`; never text) at each change of status, so a panel can tell that an answer is ready.
* **In the panel** every turn is watched the same way, whoever started it: after a reload, or in another
  tab, the answer is shown from its first event and goes on live. Stop (Cancel, while the turn is queued)
  takes the place of Send; there is no confirmation. A queued turn shows its place in line, and says when
  the worker was last seen if it is gone. A turn that was stopped, interrupted or out of time ends with a
  quiet line in the conversation; a failure of the model is shown in red. When an answer finishes while
  its conversation is not on screen, any page shows "Answer ready" with a link, and the list flags it
  until it is opened. That flag lives in the tab: a reload forgets it.

What does not change: nothing falls back to another model or endpoint, OpenRouter's purposes, the fences
and size caps, and proposals that wait for a click. Providers' own asynchronous or batch APIs are not
used: Beacon keeps the ordinary streamed request open.

History is trimmed to the model's context (`BEACON_AI_CONTEXT_TOKENS`, estimated at 3 characters per
token and calibrated from the endpoint's reported usage). When older messages no longer fit, or a
conversation has been idle for 30 minutes, the worker's `chat_summarize` job has the fast model fold
all but the last 12 messages into a summary.

## Embeddings and `search_history`

`embed_enqueue` (every 5 min) cuts transcripts, tasks, `shared` ledger entries (never `private`
ones), chat summaries and the KB pages their owner marked `visibility: shared` into windows of at
most 1,200 characters with 150 of overlap (650 for a KB page, which is handed over whole) and
queues them; the same text is stored once. `embed_backlog` (every minute) embeds 8 at a time with
`FOR UPDATE SKIP LOCKED` and stores each batch as it is done. A run embeds at most 256 chunks and starts
batches for at most 45 s, and leaves the rest to the next run; when the embedder fails the job is
retried with backoff and the rows wait. A proxy's timeout for the embedding model has to fit one batch of 8 chunks.
`GET /api/ai/status` shows the backlog.

`search_history` asks for the 50 nearest chunks by cosine distance and the 50 best full-text matches
(`websearch_to_tsquery('simple', ...)`), and merges them by reciprocal-rank fusion (k = 60): vectors
find paraphrases, full text finds exact names. With the embedder down it answers from full text and
says so.

### Seeing the memory of a project

The project's **Knowledge** tab shows what Beacon keeps for the project (panel login only; another
project's chunk answers 404): count tiles on top, then an explorer with a search box, filter chips and the
list on the left and the picked chunk or page in full beside it (a full page on a phone). The URL names the list and
the item (`?tab=knowledge&browse=pages&item=…`), so a link opens the same one; ↑/↓ walk the list.

* **What Beacon keeps** (`GET /api/projects/{slug}/knowledge/inventory`): sessions and their last
  activity, tasks by status, ledger entries by visibility, shared and other KB pages, and the
  memory chunks of each kind with how many are embedded, how many wait and how many
  `search_history` skips. Events are not counted; chat summaries belong to no project and appear
  only as a total.
* **Memory** (`…/knowledge/memory`, `…/knowledge/memory/{id}`): the chunks, newest first, 50 at a
  time (`before=` pages by id), each with its source (session, task, ledger entry or KB page).
  Filters, combined with AND: `kind=` (repeatable, up to five), `skipped=true|false` (only the
  chunks search skips, or only those it finds), `embedded=true|false` and `since=` (an ISO 8601
  time with its zone; chunks whose source is at least that recent). Each page carries `total`, the
  number of chunks the filters match on all pages. A chunk that
  `search_history` would skip says why: its ledger entry was retracted, its session or machine is
  quarantined, it is `private`, or its KB page is no longer shared or left this project.
  The view, the `skipped` filter and count, and the search build those conditions from the same
  SQL, so they always agree. Chunk text is session text and is shown as plain text.
* **Search like the chat** (the search box above the memory list; `POST …/knowledge/memory/search`):
  runs `search_history`'s search in the project, reading what the chat reads, and lists the
  hits with their scores and whether the search was hybrid or full text only. Like the chat's
  search it takes the kind filter only.

`redact_stored_events` (README, "Hook text") redacts these chunks too: a chunk whose text changes is
embedded again, and one that becomes a copy of another chunk of the same kind is deleted.

### 1024 dimensions

The `embeddings.embedding` column is `vector(1024)`, and Beacon refuses vectors of any other size
(the job fails with a clear error and nothing is written). Use a model that returns 1024 dimensions:

* **Qwen3-Embedding** (0.6B returns 1024) and **bge-m3** return 1024 natively.
* OpenAI's `text-embedding-3-small` / `-large` and other models that support shortening take a
  `dimensions` parameter: configure your proxy to send `dimensions: 1024` for the model name you
  give Beacon (for example a LiteLLM model entry with that parameter set).
* A model with a fixed, different size (for example 768) does not work.

Changing the embedding model later means re-embedding: clear the vectors
(`UPDATE embeddings SET embedding = NULL`) and let the backlog refill them.

### The query prefix

Some embedders are trained with an instruction on the **query** side only. Set
`BEACON_AI_EMBED_QUERY_PREFIX` to it (for Qwen3-Embedding, for example
`Instruct: Given a question about past coding-agent work, retrieve passages that answer it\nQuery: `).
Beacon adds it to search queries and never to the documents it stores. Leave it empty for models
without one (bge-m3, OpenAI).

## Alert one-liners

`ai/alerts.one_line_summary` asks the fast model for a verdict (one of seven) and one line of at most
160 characters about a session, constrained by a JSON schema and validated again. It never raises
and never delays an alert: no model, a model that is down, over 4 s, or anything off-schema gives
`None`. Run it by hand with `python -m beacon.ai.alerts <session_id>` in the container. The notifier
(PLAN-010) uses it.

## Testing without a model

The tests and the image smoke test use `tests/fakes/openai_server.py`, a fake OpenAI-compatible
server (`/v1/models`, streaming and non-streaming chat completions with scripted tool calls and
injectable delays or 503s, deterministic 1024-d embeddings). It runs in-process in the test suite and
standalone with `python -m tests.fakes.openai_server --port 9999` for clicking through the chat by
hand: it answers "what is going on?" with `list_sessions`, "create a task: X and give it to a free
session" with `create_task` + `assign_task`, and "stop <session>" with `stop_session`.

## Roles: a model per job

**Settings → AI** lists the jobs the AI does as roles and lets you pick the model of each:
`orchestrator` (the chat), `summarizer` (chat summaries), `alerter` (alert one-liners),
`spec_generator` (specs requested through MCP, and the model the spec panel offers first),
`adr_writer` (the model the ADR draft dialog offers first) and `tldr_writer` (summaries of long texts,
[`summaries.md`](summaries.md)). "Default" keeps the environment's
model (`BEACON_AI_MODEL`, `BEACON_AI_FAST_MODEL`). A chosen model must be one of the
offered models (`BEACON_AI_MODELS`, `BEACON_OPENROUTER_MODELS`). An OpenRouter model is offered to a role only if `BEACON_OPENROUTER_PURPOSES`
allows that role's purpose (`beacon.summary`, `beacon.alert`, `beacon.spec`, `beacon.adr`, `beacon.tldr`; the orchestrator and
custom roles are `beacon.chat`); the spec panel's model list follows the same rule. If a model is later
taken off the offered list, or its purpose is no longer allowed, the role falls back to its default.

You can add custom roles and make any role the **orchestrator**: its model answers in the chat by
default (a conversation can still switch model for itself). A role without a model inherits the
orchestrator's, unless that is an OpenRouter model not allowed for the role's purpose: then it runs
on `BEACON_AI_MODEL`. Built-in roles cannot be deleted or renamed, and one role is always the orchestrator.
Changes are human-only and audited (`ai_role.created`, `ai_role.changed`, `ai_role.deleted`).
Endpoints: `GET/POST /api/settings/ai-roles`, `PATCH/DELETE /api/settings/ai-roles/{role_id}`.
