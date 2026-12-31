# Summaries of long texts

A summary says in a few lines what a long text of the panel says: what to do next, the point in one
sentence, at most five facts, and what to watch out for. It is written in Polish and in English at
once, by a model, when the operator asks. The text itself is never changed or replaced.

The shape follows [i-have-adhd](https://github.com/ayghri/i-have-adhd) (MIT): the action first, no
preamble, no recap.

Code: `backend/src/beacon/tldr/`, `api/tldrs.py`. The code says "tldr" because "summarize" already
names the chat's folding of old messages ([`ai.md`](ai.md)).

## In the panel

**Summarize** is on a task, an execution spec, the review of a pull request, a ledger entry and a proposal,
a session's answer, an answer in the chat and an ADR draft. It is there when AI is on and the text has at
least 800 characters. The summary opens above the text, which stays as it was. **PL / EN** switches the
language of every summary without asking the model again, and the browser remembers it; the first time it
follows the browser's language. When the text changes, the summary is marked *outdated* and **Summarize
again** writes a new one. The summary of an ADR draft is of the saved draft, not of unsaved edits.

Code: `frontend/src/tldr.ts`, `frontend/src/components/tldr/`.

## What can be summarized

| `kind` | `ref` | What the model reads |
|---|---|---|
| `task` | the task's id | title, brief, acceptance criteria, result |
| `spec` | the spec's id | an execution spec that is done |
| `review` | the pull request's id | its title, its brief, and every open finding |
| `ledger_entry` | `<project slug>/<entry id>` | subject, summary and text of the entry |
| `session_answer` | the event's id | what the session said when it stopped; any other event is a 404 |
| `chat_answer` | the message's id | a finished answer of the orchestrator |
| `adr_draft` | the draft's number | the fields of the draft, and the pull request it was written from |

The panel sends a `kind` and a `ref`, never a text, so the route cannot be used to send anything else
to a model. The text is read again on every request: when it is gone, so is its summary (404). A
ledger entry is summarized only when agents may read it too: a private or retracted entry, or one
from a quarantined source, is a 404, also when a summary was stored before; so is the ADR draft of such
a decision.

## Asking for one

`POST /api/tldrs` `{kind, ref, regenerate?}` answers

- **200** with the stored summary when the text is as it was: no model is asked;
- **202** while it is being written. A `tldr` frame `{tldr_id, status}` says when that changes, and
  `GET /api/tldrs/{tldr_id}` reads it.

`stale` is true when the text changed since; asking again writes a new one in the same row.
`regenerate: true` writes an unchanged text again. A failed summary says why in `error`, and the next
request tries again. There is one summary per text and one generation of it at a time; an answer that
comes late, for a text that changed meanwhile, is dropped.

Refusals: AI off (409, `ai_off`); more generations in the last hour than `BEACON_TLDR_PER_HOUR`
(default 60) allows (429, `tldr_rate_limited`; stored answers do not count). Summaries are deleted 30
days after they were asked for, and within about an hour once their text was deleted, retracted or
quarantined.

## What it holds

`content` has `pl` and `en`, each with `next_step` (or null), `bottom_line`, `points` and `watch_out`
(or null). Lines are at most 160 characters, points at most five of 140; Beacon cuts what is longer.

A review names every finding, the worst first, before it tells any in full. `omitted` is the number of
findings that did not fit the model's context even so. Any other text that does not fit fails, and
says so.

## The model

The role **TL;DR writer** (Settings → AI) names it; the default is `BEACON_AI_FAST_MODEL`. An
OpenRouter model may be chosen only when `BEACON_OPENROUTER_PURPOSES` names `beacon.tldr`, a purpose
of its own, so an earlier opt-in never widens by itself. Those calls go only to providers that neither
keep nor train on what they get, like a review's brief. When the fast model is on OpenRouter and the
purpose is not named, `BEACON_AI_MODEL` writes the summaries.

## Safety

The texts are other people's and agents': they reach the model fenced as data, with what looks like a
credential withheld ([`ai.md`](ai.md)). A text could still ask for a flattering summary. So where the
operator is about to decide (a review, a proposal, a task in review, an ADR draft) the model is told to
say what to check, and Beacon drops a next step with any form of the words approve, merge, accept,
reject, dismiss or publish in it, in either language. Only "before you approve" (or "before merging")
and a place in the code (`reviews/merge.py:42`) may stay; a harmless "check that the merge keeps both
columns" is dropped too. A proposal that has its verdict is not judged any more. The other lines report
what the text says, so they may repeat its author's wish. A summary is shown as text and is never given
to another model or an action. Read the original before a decision that matters.
