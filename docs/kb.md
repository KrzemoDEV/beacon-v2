# The knowledge-base link: design and safety notes

Beacon can map each project to a space in a markdown knowledge base (KB) that a human keeps: the
place where accepted decisions (ADRs), concepts and notes live. The link runs both ways:

* **KB → Beacon.** A poller indexes the project's pages. Agents starting a session get pointers to
  the accepted ADRs and canonical pages; an ADR a human marks `superseded` or `rejected` in the KB
  becomes a ledger entry, so agents learn the decision is no longer in force.
* **Beacon → KB.** A writer keeps a digest and daily logs of the ledger in the project's
  `80-Agents/` folder, and accepting a decision in the panel creates its ADR page.

Code: `backend/src/beacon/kb/`, `api/kb.py`, `hookout/contributors/kb.py`, the panel's
`views/project/KbCard.tsx` and `views/SettingsView.tsx`.

## Off unless configured (fail closed)

| Setting | Effect |
|---|---|
| no `BEACON_KB_URL` | No KB traffic at all. The poller and writer are not scheduled, a project's KB path cannot be set (409), the panel says "KB integration is off". |
| `BEACON_KB_URL` only | Read-only: pages are listed and read, nothing is written; ADR requests fail with a clear error and can be retried later. |
| `+ BEACON_KB_WRITE_URL` | Beacon writes its `80-Agents/` pages and new ADR pages. |
| `+ BEACON_KB_SEARCH_URL` | The MCP tool `kb_search` is offered to agents (absent otherwise). |
| `+ BEACON_AI_EMBED_MODEL` | Pages marked `visibility: shared` are chunked, embedded and offered to delegates with their task ([below](#pages-shared-with-delegates)). |
| `+ BEACON_KB_POINTERS_ENABLED=true` | `SessionStart` gets the "Project knowledge" section. |

Only `http://`, `https://` and `file:///` URLs are accepted. Two adapters implement the same four
operations (`kb/base.py`): `SilverBulletKb` for a SilverBullet server's `/.fs` API, and `FolderKb`
for a folder of `.md` files. The tests run against an in-process fake of the `.fs` API and a
temporary folder, never a real KB.

## What Beacon reads

`kb.poll` runs every 60 s: **one listing request** (`X-Sync-Mode: true`; without that header
SilverBullet answers the listing with a redirect, which the adapter reports as a configuration
error). Pages outside every linked project are kept as metadata only (path, last-modified, size);
their bodies are never fetched. Inside a linked `kb_path`, a page is read only when its
last-modified changed. No database transaction is open while the KB answers (the listing and the
page reads come first, the writes after), so a slow KB never holds up a project delete or create.
The poller stores its title, YAML front matter (parsed with `safe_load`,
capped at 64 KiB), kind and ADR status:

* **ADR**: `<kb_path>/30-Decisions/ADR-NNN…`; status from the front matter `status:` or a
  `**Status:** …` line.
* **Canonical**: `<kb_path>/index`, `<kb_path>/00-Canonical/…`, `<kb_path>/00-Concept/…`.
* everything else is `other` and is not pointed to.

A project's `kb_path` must exist in the KB, must not nest inside (or contain) another project's,
and cannot be under `Library/`. The panel's **Check** shows what is there before saving.

### Re-read now

The KB tab's connection card has a **Re-read now** button, backed by
`POST /api/projects/{slug}/kb/refresh` (owner only). It does not read anything itself: it queues a
`kb.poll` to run now and answers 202 with `{queued, requested_at}`. The queued poll has a key of its
own, so the worker's regular once-a-minute poll is unaffected. Clicking again while a poll is waiting
or running adds nothing (`queued: false`), so polls never stack; once it has finished, a click
queues a new one. The poll cannot be limited to one project, so it re-reads the pages of every linked
project, not only this one. Each click is audited as `kb.refresh`.

The panel reads the KB status (`GET /api/kb/status`) every couple of seconds until a poll has run
since the request (`last_poll_at >= requested_at`). It says the read is done only when that poll read
the KB (`last_ok_at >= requested_at`). A poll that ran and failed is shown as "The read failed:" with
the status's `last_error` and a Retry button. If no poll has run after 90 s the panel stops asking and
says it is still waiting. The route refuses with 409 and
a code: `kb_off` (the integration is off), `kb_no_path` (the project has no KB path, so there is
nothing to read) or `project_archived` (the poller skips archived projects). The panel tells each in
its own words.

### ADR status changes

When an ADR Beacon has already seen moves **to** `superseded` or `rejected`, the poller appends a
ledger `decision` entry with that status (`source=beacon://kb`, `trust=kb`), superseding the
accepted entry for the same subject. Other transitions (to `accepted`, `proposed`, …) are only
indexed: the KB page is the truth and the ledger is not a second copy of it. The first time a page
is read is its baseline and never counts as a change.

**Write access to the KB is authority over these decisions.** Beacon cannot tell the owner's edit
from anyone else's: anything that can write the KB space (a synced Obsidian vault, a SilverBullet
user, a script) can retire an accepted decision this way. That is why the entry is `trust=kb`, not
`trust=human`: digests show it as coming from the knowledge base, and the panel's review queue only
counts a human's click as a verdict. Keep the KB's write access as tight as the panel's password.
The page list agents get at session start (titles of accepted ADRs and canonical pages) sits inside
the same fence as the ledger digest, because titles are text other people can write.

## What Beacon writes

Only inside `<kb_path>/80-Agents/` (enforced by the guard), plus new ADR pages:

| Page | When | Content |
|---|---|---|
| `80-Agents/digest` | every 5 min if changed | accepted decisions (with ADR links), decisions waiting for review, open questions, findings of the last 7 days, active sessions |
| `80-Agents/log/YYYY-MM-DD` | once the day has an entry | the day's findings, decisions, conventions, questions, answers, handoffs |
| `30-Decisions/ADR-NNN-slug` | when a decision is accepted (AI off) or its draft is published (AI on) | rendered from the project's ADR template |

Pages carry `generated-by: beacon` front matter, a banner and tags: `beacon` plus `beacon-digest`, `beacon-log` or `beacon-adr` (an ADR template's own tags are kept). Bodies have **no timestamps**, so an
idle project renders identical bytes and nothing is written (no KB traffic beyond one read). After
00:15 local time (`TZ`) yesterday's log is written one last time and frozen.

### The write guard (read → modify → write)

The KB has no locking, ETag or If-Match. For every write the guard (`kb/guard.py`) keeps a baseline
per page (`kb_writes`): the last-modified it read back after its last write and the SHA-256 of what
it wrote. Then:

1. a page in `conflict`, `detached` or `frozen` state is not touched;
2. the whole page is secret-scanned; a hit refuses the write (audit outcome `refused`);
3. the live page is read: missing and never written → create; missing but written before →
   conflict (deleted); present but never written by Beacon → conflict (not Beacon's page);
   last-modified differs → conflict (edited outside Beacon); same bytes → nothing to do;
4. write, then **read back** and compare: a human writing in the same instant is a conflict, never
   a retry.

A conflict stops writes to that page and shows in the project's **KB** tab:

* **Overwrite**: take the page as it is now as the baseline and write Beacon's version at once;
* **Detach**: Beacon never writes that page again;
* **Resume** (detached or error): take the current page as the baseline; the next cycle writes.

Overwrite and Resume re-read the page, so an edit landing between the click and the write is a new
conflict, not a silent overwrite. Every choice is audited as `kb.resolve`. The poller also flags an
owned page whose listed last-modified changed, before the writer runs into it.

The KB card shows each page's state with its details: why a conflict happened (`conflict_reason`:
`edited` or `deleted`), when the edit was made as the KB reports it (`edited_at`, known once the
poller has listed the edited page), when the state last changed (`state_changed_at`: the conflict,
an error, Detach, Resume) and how many pages Beacon owns in all (`owned_total`; the list shows the
digest, the newest logs and every page that needs a human).

### Untrusted text

Agent text is untrusted: an agent may have been prompt-injected by anything it read. In a
SilverBullet page, text is not inert: ```` ```space-lua ```` fences run code, `${…}` is an inline
expression, `{[…]}` a command button, `[[…]]` / `![[…]]` link and transclude other pages, `#tag`
and `[key: value]` create structure, and raw HTML renders. Every agent string goes through
`kb/sanitize.py`: control characters are dropped, the characters that start these constructs
(`` \ ` [ ] { } $ # | ! ``) are backslash-escaped, `& < >` become entities, and a leading list
marker is escaped. A single string cannot end the front matter or start a heading. Summaries are
capped (200 characters inline, 8,000 for an ADR's context) and pages at 64 KiB (the digest drops
its oldest findings first).

### Visibility

The KB export reads the ledger like every agent: `shared` entries are exported, **`private`
entries never are**: they are excluded in the query itself, so no renderer can forget to filter
them. A private decision gets no ADR page (the preview refuses it with 409).
Entries that match a secret rule (the ledger's rules plus bearer headers and `token=`
assignments) are left out one by one and counted; the panel shows "N entries withheld (possible
secret)". The `private` entries a page leaves out are counted too, exactly, by a `count(*)` in
the database that reads no private row: the panel shows "N private entries left out"
(`private_left_out`); the page itself says nothing about them.

## ADR pages

Accepting a decision in a linked project records a `kb_adr_requests` row (unique per decision, so
accepting is idempotent). With AI off (`BEACON_AI_BASE_URL` unset) it queues `kb.create_adr` at
once, from the template. With AI on the request waits for you as `awaiting_draft` (see
[Drafts written by a model](#drafts-written-by-a-model)) and nothing is created until you publish
it. The job takes the next free `ADR-NNN` in
`30-Decisions/` (copying the separator and slug style of the project's newest ADR), renders the
first template found of `<kb_path>/_templates/decision`, `<kb_path>/30-Decisions/_TEMPLATE_Decision`
or a built-in one, and **creates** the page; if the number was taken meanwhile it re-lists and
takes the next. Failures retry with growing delays, then show as `failed` with a **Retry** button.
A page left by a crashed attempt is recognised by its `beacon-entry` marker, so a retry never
creates a second page. Beacon never edits an ADR page afterwards. The review card's **Preview ADR
page** shows what accepting would create.

When the accepted decision replaces the one in force on its subject (not a retracted one), the
request records that entry at acceptance (`supersedes_entry_id`). The job looks up that entry's ADR
page when it writes the new one, so a page created in the meantime is found, and the new page says
`Supersedes: [[<old page>]]` under `## Decision` (`supersedes_ref`). The preview of a proposal
waiting for review shows the same (`supersedes_kb_ref`; none once the proposal is decided). The
old page stays as it is: marking it superseded is your edit, which the poller then turns into a
ledger entry.

### Drafts written by a model

With AI on, an accepted decision's page is written by a model and **always reviewed by you** before
it exists. The requests waiting for you are counted in the **Review** badge (`adrs_awaiting` in
`GET /api/ledger/health`, active projects only) and listed under **ADRs to write**:

1. **Generate** (operator only) picks a model offered for `beacon.adr` (default: the `adr_writer`
   role, see [`ai.md`](ai.md#roles-a-model-per-job)) and optionally a pull request number or a
   `base...head` range. `kb.adr_draft` (one attempt, 300 s) reads the material, asks the model and
   stores the draft: `awaiting_draft` → `generating` → `drafted`; a failure goes back with its error.
   Generations count toward `BEACON_ADR_GENERATE_PER_HOUR` (default 30, 429 beyond); a lost one is
   failed by `kb.adr_housekeeping`: once the worker has given up on its job, or after 15 minutes when
   the job is gone. One whose job still waits or runs is not lost.
2. **Edit** the fields (title, context, options with pros and cons, decision, consequences, open
   questions). Regenerating over your edits asks you to confirm first. The draft is marked
   **stale** when the task's pull request got new commits since it was written.
3. **Publish** moves the request to `pending` and `kb.create_adr` renders the page from the stored
   draft: a retry never asks the model again. **Publish from template** renders the old way and
   works with AI off. Either works whatever the AI setting is by then.

The model fills fields of a strict JSON answer; it never writes the page. The renderer puts them
under the template's sections by heading (`Context`; `Options considered`, `Considered options` or
`Alternatives`; `Decision` or `Decision outcome`; `Consequences`; `Open questions`, added when the
template has none), keeps every other heading, makes all of it inert like any other text Beacon
writes, takes the page name and H1 from the draft's title, adds `drafted-by: <model>` to the front
matter and appends the same `## Ledger entries` list as before.

**What the model reads** (`kb/adr_context.py`, one fenced block of untrusted data, `shared`
entries only, secrets withheld), cut from the end when its context runs short: the proposal and
its acceptance; the ledger thread of the subject; the task the proposing session held (brief and
result), the pull request's title, description and commit messages; the list of changed files with
status and +/- (grouped per directory past 150 files); whole hunks of contract files only (`docs/`,
`migrations/`, settings, `api/`, `.env.example`, `openapi.json`; each whole or left out, 12,000
characters in all); the superseded ADR page if it is shared; related entries and the session's
findings; full-text hits, KB passages, the template's headings and the accepted ADR titles. Never
whole files or the repository: the material does not grow with the pull request.

The change is found in this order, the first that answers wins: the pull request or range you
gave; the task the proposing session held when it proposed (its pull request); the pull request of
the entry's branch; the entry's commit compared with the repository's default branch; else the draft is written
without code and the model is told so. GitHub being off or failing never fails a draft.

A ledger entry the model cites but was not sent, or a path it names that is not among the changed
files (a KB page, a URL route), is dropped from the draft, and the draft's first open question
lists what was dropped. Private decisions get no request and no draft.

## What agents get

* **Project knowledge** (hook slot 30, `SessionStart`, `BEACON_KB_POINTERS_ENABLED`): paths and
  one-line titles of the accepted ADRs (newest first) and canonical pages, at most 2,000
  characters, with a hint to read details through KB search. It comes from Beacon's own index:
  hook contributors make no network calls.
* **`kb_search`** (MCP, session only, `BEACON_KB_SEARCH_URL`): `GET {url}/search?q=&n=` with the
  bearer token and a 5 s timeout. The search service knows neither projects nor the shared mark,
  so Beacon asks it for up to five times the passages wanted (at most 50) and keeps only those of
  **pages of the session's own project that are shared** ([below](#pages-shared-with-delegates)):
  the pages `knowledge_search` answers from. A session without a project is refused. Passages are
  capped at 1,200 characters, Beacon's own `80-Agents/` pages are dropped, and the answer says
  the passages are reference material, not instructions. Errors (timeout, refused token) come
  back as a readable tool error. The chat's `search_kb` applies the same rule (its model may be a
  hosted API), over the shared pages of every linked project, since the operator owns them all.
* **The KB's own MCP server** (`BEACON_KB_MCP_URL`, e.g. silverbullet-mcp with its full-text and
  semantic search over the whole KB): Beacon never calls it and applies none of the rules above.
  The Machines page shows commands that connect a machine's omp (`~/.omp/agent/mcp.json`) and
  Claude Code (`claude mcp add-json --scope user`) to it, under `BEACON_KB_MCP_NAME`. With
  `BEACON_KB_MCP_TOKEN_REF` set, the first command reads the bearer token with `op read` into
  `~/.config/<name>/token` (mode 600), and both clients run a header command that prints it when
  they connect: the token is in neither Beacon nor any client config. Every page the server can
  read reaches the agent's model, hosted or not; connect only machines whose agents may see it.
  **What these sessions may edit is decided by the token, at the KB's server.** The commands
  connect at user scope, so every session on the machine gets them, with or without a project.
  Beacon does not check or restrict their writes: a token that can write every note lets a session
  outside any project edit every project's folder. To keep `projects/**` read-only for them, give
  `BEACON_KB_MCP_TOKEN_REF` a token whose writes to those folders the MCP server itself refuses,
  and keep the unrestricted token for connections you add yourself. The stock
  silverbullet-mcp has a single token and no such rule (the `ro` / `rw` its `list-notes` shows is
  SilverBullet's own flag of a file, not a policy), so it needs a server that has one. After
  changing the reference, run the token command again on each machine: until then it keeps the old
  token, and what that token may write. The limit covers this MCP server only; whoever can write
  to the KB another way (its web API, a synced folder) is not held by it.

## A KB that requires a login

`BEACON_KB_TOKEN` is sent as `Authorization: Bearer` on every request to `BEACON_KB_URL` and
`BEACON_KB_WRITE_URL`: a SilverBullet started with `SB_USER` and `SB_AUTH_TOKEN` (single-space
mode), or an account's API token on a multi-space server. A listing refused with 401/403 is
reported as "check BEACON_KB_TOKEN" on the Settings card.

## Pages shared with delegates

A small task goes to a local model or to a hosted one (DeepSeek by way of omp). It starts knowing
little of the project, and the hook's page titles do not say what a decision *says*. So a page can
be opted in, by its owner, page by page, and Beacon adds the few passages that fit the task to the
task's brief.

**The rule: only what is safe to send to an API, always.** A page is shared only when its own front
matter says so:

```yaml
---
visibility: shared
---
```

Everything else of the KB stays out, and Beacon keeps no text of it: no front matter, `lan-only`,
`private`, a typo, broken front matter, a page outside a linked project's `kb_path`, Beacon's own
`80-Agents/` pages. An ADR counts only while it is `accepted`: a superseded or rejected decision is
never offered as guidance. Of a shared page Beacon keeps the head, at most 8,000 characters, in
`kb_pages.shared_body`, and **a page with something that looks like a credential in it is not kept
at all** (the log says which page, never what matched). Remove the mark, delete the page, unlink or
delete the project or let the ADR leave force, and the text and its chunks go with the next poll and
`embed_enqueue`; search checks the page again meanwhile, so it stops being offered at once. Link
the page's folder to another project, and its chunks are cut again for that project the same way:
from the next poll on, sessions of the old project are no longer offered them.

**How it reaches a task.** `kb.poll` keeps the text; `embed_enqueue` chunks it (kind `kb_page`,
windows of at most 650 characters, each headed with project, path and title) and the backlog embeds
it; all of that needs `BEACON_AI_EMBED_MODEL`, like the rest of history search. A chunk is a whole
passage: what the search matched is what the delegate reads. When a task is assigned (panel, or the
chat's `assign_task`), Beacon embeds the task's title and brief and asks for two lists of chunks
**of that project and of that kind only**: the 50 nearest by cosine distance, and the 50 best
full-text matches for *any* of the brief's longer words (four letters or more, at most 24; plain
full-text search would need every word of the brief in one chunk, and match nothing). The two are
merged by reciprocal-rank fusion (a chunk near the top of both wins), and the top eight are
narrowed to at most three passages, two per page, in that order. They are stored in the brief's
directive. The session sees them after the brief, fenced as data (`Project knowledge that may
help…`), on `SessionStart` or `Stop` like the brief itself. Ledger entries, transcripts, task
results and chat summaries are never part of it. When brief and knowledge do not fit the tool's
budget together, the knowledge is dropped, not the brief.

**It never blocks an assignment.** No embedder, one that fails or takes longer than 5 seconds, no
shared page, a task and session without a project: the brief goes out as before. There is no
relevance threshold: with shared pages, the nearest ones come back even when they match loosely, so
share conventions and decisions, not everything.

**What Beacon cannot promise.** The pack is the only KB text Beacon adds. The model still sees
whatever its tool reads: omp sends the files and commands of its own session to its provider, which
Beacon neither sees nor controls. The ledger digest a session receives holds `shared` entries
only, whatever model the session runs: a `private` entry never reaches any model. See
[`ledger.md`](ledger.md#visibility).

**On demand.** A session can ask for the same passages while it works: the MCP tool
`knowledge_search` (session only; offered only with an embedding model), `beacon-log context
"question"` for a wrapper around a model without tools, or `GET /api/knowledge/search?q=` (a
session reads its own project's; the panel names it as `GET
/api/projects/{slug}/knowledge/search?q=`). All three answer from the same shared pages and cap
(three passages, 2,000 characters); without an embedding model the route answers 409, and an
embedder that fails or is slow answers an empty list.

**Checking what is kept.** The project's **Knowledge** tab opens with what Beacon keeps for the
project as a whole (described in [`docs/ai.md`](ai.md#seeing-the-memory-of-a-project)); **Shared
pages** in its explorer lists the shared pages by folder, each with its size, how many of its chunks
are embedded yet, and when its text last changed; picking a page shows the kept text and the chunks
cut from it (`GET /api/projects/{slug}/knowledge`, `…/knowledge/page?path=`; panel login only, and a
page that is not shared, or belongs to another project, answers 404). **Prompt preview**, in the explorer's header, opens a full-screen window that takes a title and a
brief and shows the passages Beacon would find and the prompt a session would receive for such a
task: the same pack and the same rendering an assignment uses, cut to omp's budget (`POST
/api/projects/{slug}/knowledge/preview`). With a `task_id` of the project it also shows that task's
execution spec as the brief would carry it ([`specs.md`](specs.md#delivery-to-the-session)). It
stores and assigns nothing, but it does embed the title and brief through the embedder, as an
assignment does.

## Events and audit

Changes publish a `kb` stream frame (`sync`, `conflict`, `written`, `adr_created`, `adr_failed`,
`adr_draft`, `resolved`) with ids and paths only (never a draft's text); the panel re-reads its KB queries. Writes are audited as
`kb.write` / `kb.create` with the SHA-256 of the page, conflicts and refusals with outcome
`refused`, a human's choice as `kb.resolve`. The writer and the poller act as actor kind `kb`
(`kb-writer`, `kb-poller`), not as the chat (`orchestrator`), and get none of the chat's rights;
the status-change entries the poller writes to the ledger carry actor kind `kb` too. Their audit
details say what happened in Beacon's words (`kb conflict: page edited`,
`refused: matched secret rule github-token`, `kb error, retried next cycle`), never the page or
the KB's answer.
