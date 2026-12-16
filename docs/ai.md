# AI chat, actions and retrieval: design and safety notes

Beacon can talk to any OpenAI-compatible model endpoint (LiteLLM, llama.cpp, Ollama, vLLM, a hosted
API). With one configured, the panel's **Chat** page answers questions about your sessions, tasks
and ledger through read tools, proposes changes from a closed list of actions, and searches past work
by meaning and by exact words. Without one, nothing changes: every other feature works and the chat
page says AI is off.

Code: `backend/src/beacon/ai/` (client, fence, tools, loop, actions, policy, executor, handlers,
alerts, summaries), `backend/src/beacon/retrieval/` (chunking, embedding backlog, hybrid search),
`api/chat.py`, `api/proposals.py`, `api/action_policies.py`, `api/ai_status.py`; the panel's
`views/ChatView.tsx`, `components/chat/`, `components/ProposalCard.tsx` and
`views/ActionPoliciesPanel.tsx`.

## Off unless configured (fail closed)

| Setting | Effect |
|---|---|
| no `BEACON_AI_BASE_URL` | No model traffic at all. `GET /api/ai/status` answers `{"configured": false}`, a chat message returns one `unconfigured` status frame and stores nothing, the AI jobs are not scheduled. |
| `BEACON_AI_BASE_URL` + `BEACON_AI_MODEL` | The chat, read tools, proposals, alert one-liners and chat summaries. |
| `+ BEACON_AI_EMBED_MODEL` | History is chunked and embedded; the `search_history` tool is offered. |
| `+ BEACON_KB_SEARCH_URL` | The `search_kb` tool is offered: KB pages marked `visibility: shared`, of every linked project, only (see [`kb.md`](kb.md)). |

There is **no fallback between models**: a model that is down shows "orchestrator offline" in the
chat (`max_retries=0`, so a retry cannot hide it), and Beacon never quietly asks another model.

`GET /api/ai/status` asks the endpoint (`GET /models`, 2 s timeout) at most every 15 s and says
when in `checked_at`; `?fresh=true` (the panel's "Check again") asks again unless the last check
is under 2 s old.

A conversation can switch to any model of `BEACON_AI_MODELS` (the default first). The picker shows
one line about each, from `BEACON_AI_MODEL_NOTES`: `model=description` entries separated by `;`
(a description may hold commas), for example
`BEACON_AI_MODEL_NOTES="qwen3-32b=Local, private; gpt-5=Strongest, for hard questions"`. Without a
note the default model says it is the default and the fast model says what it does; any other says
nothing. A note for a model that is not offered, a description longer than 120 characters, or one
with a control character stops the server at start. `GET /api/ai/status` returns them as
`model_descriptions` (model → line or `null`).

Every request names its purpose in the OpenAI `user` field: `beacon.chat` (the chat),
`beacon.alert` (alert one-liners), `beacon.summary` (chat summaries), `beacon.kb-index` (embedding
the backlog), `beacon.search` (embedding a search query), `beacon.spec` (an execution spec, see
[`specs.md`](specs.md)) and, on the review model's endpoint, `beacon.review`. They are fixed words,
never a person or session text; the LLM calls tab shows them as the caller (see
[`observability.md`](observability.md)).

**Never point Beacon at an "abliterated" (refusal-removed) model.** The chat reads text that coding
agents and repositories produced; a model trained to refuse nothing is the easiest one to steer with
it.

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
| `create_task` | Queues a task on the board (never sets `permitted_tools`). |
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

`POST /api/chat/conversations/{id}/messages` streams server-sent events (`status`, `delta`,
`tool_call`, `tool_result`, `proposal`, `done`, `error`). One turn per conversation at a time (a
Postgres advisory lock; a second request gets 409). At most 8 model rounds and 3 proposals per turn.
After 3 s without a first token the panel shows "loading model…"; after 120 s the model is offline.
Every message is stored as it is written; an answer cut short (closed tab, restart) is kept as
`interrupted`. A tool message keeps the one-line `preview` its `tool_result` event sent and
`tool_ok`, so a reloaded conversation shows the same summary. A tool call's name is the model's
output: one longer than 128 characters (the limit of tool names, as in a task's tool grants) is
cut, with `…`, before it is stored, streamed or echoed; the cut name matches no tool, so the call is
refused.

`GET /api/chat/conversations/{id}` says `answering: true` while a turn holds that lock, in any
tab or process (also the follow-up turn after an Approve click); the panel then shows the answer as
streaming and reads the conversation every 2 s until it is done. Every conversation carries
`pending_proposals`: its proposals still `pending` and not yet past `expires_at`.

History is trimmed to the model's context (`BEACON_AI_CONTEXT_TOKENS`, estimated at 3 characters per
token and calibrated from the endpoint's reported usage). When older messages no longer fit, or a
conversation has been idle for 30 minutes, the worker's `chat_summarize` job has the fast model fold
all but the last 12 messages into a summary.

## Embeddings and `search_history`

`embed_enqueue` (every 5 min) cuts transcripts, tasks, `shared` ledger entries (never `private`
ones), chat summaries and the KB pages their owner marked `visibility: shared` into windows of at
most 1,200 characters with 150 of overlap (650 for a KB page, which is handed over whole) and
queues them; the same text is stored once. `embed_backlog` (every minute) embeds 32 at a time with
`FOR UPDATE SKIP LOCKED`; when the embedder fails the job is retried with backoff and the rows wait.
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
  quarantined, it is `private`, or its KB page is no longer shared.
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
