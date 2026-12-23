# Task branches, pull requests and code review

Every task of a project that owns a repository works on a branch of its own and ends in a pull
request. Beacon links that pull request to the task, and the task's review page shows its diff,
where you write line comments, ask the session that did the work, or let a separate review model
draft comments. What you submit reaches GitHub as one review, posted by Beacon's GitHub App.

Code: `backend/src/beacon/board/branches.py` (the branch rules), `board/directives.py` (the branch
paragraph of a brief), `backend/src/beacon/github/` (the App client and the pull-request sync),
`backend/src/beacon/reviews/` and `api/reviews.py` (the review page), `backend/src/beacon/review_model/`
and `domain/diffs.py` (the review model), `domain/reviews.py` (the closed vocabularies), migration
`0025` and `0030`. Panel: `frontend/src/views/ReviewView.tsx`.

## A branch per task

| Project | `repo` | `base_branch` | Task branch |
|---|---|---|---|
| Owns one repository | that one (or name it) | the one you name, else `main` | `beacon/<task_id>` |
| Owns several | required: one of the project's | the one you name, else `main` | `beacon/<task_id>` |
| Owns none, or no project | refused if given | refused if given | none |

You set them when you create the task (panel form, `POST /api/tasks`, or the chat's `create_task`)
and may change them only while the task is `queued` (`PATCH /api/tasks/{task_id}`; 409 later).
A base branch follows git's naming rules, narrowed to letters, digits and `._/-`, at most 200
characters, never starting with `-`. Tasks created before this existed have no branch and no review
page.

The brief a session gets (on assignment or `task_claim`) carries, outside the operator's fenced
text, Beacon's own paragraph: fetch, `git switch -c beacon/<task_id> origin/<base>`, commit there,
`git push -u origin beacon/<task_id>`, `gh pr create --base <base> --head beacon/<task_id>`; if the
session cannot open a pull request, pushing the branch is enough. The budget logic cuts only the
brief, never this paragraph.

## Beacon's GitHub App

Off by default (`BEACON_GITHUB_ENABLED`). With it off, tasks still get their branch name, but no
pull request is linked, opened or reviewed.

1. Create a GitHub App on the account that owns the repositories (Settings → Developer settings →
   GitHub Apps). No webhook (untick "Active"): Beacon runs on your network and polls instead.
   Repository permissions: **Pull requests: read and write**, **Contents: read**, Metadata: read.
2. Install it on the repositories of your projects. The installation id is the number at the end of
   the installation's settings page.
3. Generate a private key and save it as `github-app.pem` in `./secrets` next to `compose.yaml` (or
   in `BEACON_GITHUB_KEY_DIR`), readable by the container's user (uid 10001), for example
   `chmod 0444` or `chown 10001`. The directory is mounted read-only into `app` and `worker`;
   `secrets/` is git-ignored.
4. In `.env`: `BEACON_GITHUB_ENABLED=true`, `BEACON_GITHUB_APP_ID`, `BEACON_GITHUB_INSTALLATION_ID`.
   For GitHub Enterprise also `BEACON_GITHUB_API_URL` and `BEACON_GITHUB_HOST`. Then
   `docker compose up -d app worker`. Beacon refuses to start with the switch on and any of the
   three missing.

The App signs a short JWT with the key (RS256, at most 9 minutes) and trades it for an installation
token, cached until 5 minutes before it expires. Beacon calls only `BEACON_GITHUB_API_URL`, follows
no redirect, gives each call 20 seconds and reads at most 16 MiB. Tokens and the key never appear in
logs, errors or the audit log. A repository must be a normalised remote on `BEACON_GITHUB_HOST`
(`github.com/owner/repo`).

## Linking the pull request

Beacon never trusts a link from the agent: it asks GitHub for the newest pull request whose head is
the task's branch and stores its number, link, state (`open`, `closed`, `merged`) and head commit on
the task.

- **`github_pr_link`**: queued when a session reports its task `done` (it lands in `review`). It links
  the pull request; when there is none but the branch was pushed, the App opens one into the base
  branch, titled with the task's title, the session's result as the body (cut at 4,000 characters,
  `@mentions` and `#123` references defused so they ping nobody and close nothing). GitHub down:
  the job is retried.
- **`github_pr_sync`**: every `BEACON_GITHUB_PR_POLL_SECONDS` (120 by default), the tasks with a
  branch that are in progress or in review, or whose pull request is still open, least recently
  checked first, 50 per run. One task's failure does not stop the others.

Both are audited (`task.pr_linked`, `task.pr_opened`) and update the board live. A task in `review`
whose pull request is seen merged (by either job or a review page view) moves to `done`, audited as
`task.status` by the system.

## The review page

`/tasks/<task_id>/review` in the panel, `GET /api/tasks/{task_id}/review` behind it (panel login
only; a machine or session token is refused). It answers 409 while GitHub is off, the task has no
branch, or there is no pull request yet, and 502 with GitHub's reason when GitHub fails. Besides
the pull request (with `merged_at` once it is merged), the files, the drafts, the reviews and the
runs, it says whether a model review can be started (`model_review`: `available`, and a `reason`
in the words of the refusal when it cannot).

`GET /api/tasks/{task_id}/review/activity` returns the comments, the submitted reviews and the
model runs from Beacon's database alone, without a call to GitHub: the panel polls it while a run
is open. A comment is `outdated` there against the head commit the task last saw (a page view or
the poll stores it). In both answers a done run that read an older commit than that head has the
status `superseded` (reported, never stored): its findings may be out of date.

The page opens on the model's verdict: a band with its overall verdict (merge, changes or unclear)
and its numbered findings, each jumping to its comment, with *Run again* beside it. Three tabs
follow: **Comments** (every draft and submitted comment as a card, by file), **Files changed** (the
changed files, each with how many drafts the review model and you have on it, and the selected
file's diff with the comments under their lines) and **Model summary** (the whole summary and how
the run went). Your verdict (Comment, Request changes or Approve, with a short note) is sent from a
bar at the bottom of the page; on a phone it is a bar above the tab bar that opens a sheet. A
merged pull request has no bar, only a note that it is merged.

- **Files and diff** come live from GitHub (at most 300 files; a larger pull request says it was
  cut). Binary files and very large diffs have no patch: open them on GitHub. A file's `no_patch`
  says which it is (`binary` or `too_large`). `binary` is a guess: GitHub gives no sure sign, only
  that it counted no changed lines, so an empty added or removed file and a pure mode change look
  the same; a pure rename is not called binary.
- **Line comments** are drafts in Beacon until you submit them, edited or discarded where they sit.
  A draft sits on a line of the current head commit, on the old (`LEFT`) or new (`RIGHT`) side, and
  only on a line GitHub would accept (inside the diff's hunks); anything else is refused with 422.
  When the agent pushes again, older drafts are outdated: they leave their line, wait under the
  verdict in their own list and are not submitted.
- **Submit** posts every current draft as one GitHub review: `COMMENT`, `REQUEST_CHANGES` or
  `APPROVE` (a comment or a change request needs some text or a draft). One submit per task at a
  time: a second one while the first talks to GitHub gets 409. If GitHub refuses, the review is
  recorded as failed with its reason and the drafts stay drafts. Audited as `review.submit`. A
  merged pull request takes no review (409, code `pull_request_merged`; the panel hides Submit).
- **Merge** (`POST .../review/merge`) is offered (`merge`: `available`, `reason`) while the task is
  in `review`, the pull request is open and the newest submitted review approves its current head.
  The head commit goes with the merge, so GitHub refuses (502) a pull request pushed to since; any
  other state is a 409 (code `not_mergeable`). The task then moves to `done`. Audited as
  `review.merge`.
- **Ask the agent** sends a question as an operator reply to the session that last held the task
  ([Replying to a session](board.md#replying-to-a-session): an idle omp or Claude Code session is
  woken): about a file and line from a comment or the diff, or about the whole pull request from the
  page's header (`POST .../review/consult` without `path`; a `line` needs a `path`). Only the
  question (at most 4,000 characters) and a one-line reference go, never the diff. Its answer
  appears in that session's transcript; the page links to it.

## The review model

An optional second opinion from a model of your choice, separate from the chat's (a local model, a
hosted one): `BEACON_REVIEW_AI_BASE_URL`, `BEACON_REVIEW_AI_MODEL`, `BEACON_REVIEW_AI_API_KEY`
(any OpenAI-compatible endpoint), `BEACON_REVIEW_AI_CONTEXT_TOKENS` (the model's context window,
65536 by default) and `BEACON_REVIEW_AI_ANSWER_TOKENS` (room kept for the answer, thinking included;
12288 by default, at most a quarter of the context). **Run model review** queues it; one run per
task at a time (also refused, with the same 409, on a merged pull request). With more models on that
endpoint (`BEACON_REVIEW_AI_MODELS`, comma-separated) the button comes with a model picker; the
reviewer role's model (Settings → AI) is picked first, and a run asks the model it was started with
on every step (`POST .../review/model-run` with `{"model": ...}`; 422 `unknown_model` for one that
is not offered).

**On OpenRouter.** With `beacon.review` in `BEACON_OPENROUTER_PURPOSES`, every model of
`BEACON_OPENROUTER_MODELS` joins the list (marked "OpenRouter" in the picker), and a review can run
without `BEACON_REVIEW_AI_BASE_URL` at all (then the first OpenRouter model is the default). Such a
run sends the pull request's diffs, the code around them and the review guidelines to a third party,
through the chat's OpenRouter client (its key and headers, traced to Phoenix when that export is on).
`BEACON_REVIEW_AI_CONTEXT_TOKENS` and `BEACON_REVIEW_AI_ANSWER_TOKENS` apply to these models too. A
review endpoint model may not share a name with an OpenRouter one.

A thinking model needs its thinking capped on the server, below `BEACON_REVIEW_AI_ANSWER_TOKENS`.
Unbounded, it can think through the whole answer budget and stop before writing the JSON, which
fails the run. With llama.cpp, set `reasoning-budget` in the model's preset, for example 10240
with an answer budget of 16384.

- **One changed file at a time, with the code around it.** For each changed file the model gets its
  diff (never cut), the whole file after the change (or the lines around the changes when it does
  not fit, and for docs and generated files), up to three of its tests, and the places in the
  repository that use it: files that import it or use the names the diff adds, changes or removes,
  as windows around the hits. When the diff removes a name no other file mentions, Beacon says so.
  The repository is read from GitHub at the pull request's head commit (a tarball, read in memory,
  text files only); if that fails, the file is reviewed from its diff and the run says so.
- **Then the whole pull request once.** A last step reads the file list, every file's summary and
  the kept comments: it writes the overall summary, drops duplicates and may add comments about how
  the files fit together. It also gives a verdict: `merge`, `changes` or `unclear` (a missing or
  unknown word is `unclear`). The run shows it once it is done; a failed run, a run where the model
  was not called, and runs from before verdicts have none.
- **One unreadable answer does not end the run.** The answer must be one JSON object; closing
  brackets a model left off at the very end are added. A file whose answer still cannot be read is
  named in the summary as not reviewed, and the verdict is then never `merge`. The run fails only
  when no file's answer could be read, or the last step's cannot.
- **Short steps.** The worker runs one job at a time, so a run is a chain of jobs, one per file and
  one for the summary; the panel shows "Reading file 3 of 9" and the file's name (`current_path`,
  read from the plan the first step stores). The run pins the head commit: if the
  agent pushes during the review, the run fails and says to run it again. A run with no progress
  for an hour is given up.
- **It reads two things of the project only**: the project's review guidelines (the project's Edit form;
  Beacon's built-in ones when empty) and the code. No brief, no session text, no task context: it
  judges the code as a reviewer who was not there.
- **The code is untrusted data.** It is fenced and the model is told that text in it never changes
  its instructions. Lines that look like credentials are withheld, and a file holding a private key
  is not sent at all. Files that do not fit the token budget are skipped. The run lists every file it
  did not read with the reason (`skipped`: `no_diff`, `too_large_for_model` or `secret`).
- **Every comment must quote the code.** The model has to copy the line or lines its comment is
  about from what it was shown; a comment whose quotes are not in that code is dropped. The quote
  that kept a comment is shown under it, and the run's card counts the comments drafted, the
  repeats the last step dropped and the comments dropped without proof. A comment must also sit on
  a line GitHub accepts. At most 50 comments of 2,000 characters per file, and a summary of 4,000:
  its first paragraph is shown, the rest unfolds. Each comment carries a short `title` (one line, at
  most 80 characters) that names the finding in the verdict band; a draft from before titles is
  named by the first sentence of its body (the API's `title` says it either way; your own drafts
  have none). Everything it writes is a draft marked "review
  model": you edit, discard or submit it. Model drafts have `@mentions` defused when submitted.
- **Running it again replaces the last review.** When a run finishes, the drafts of earlier runs
  that you never touched are discarded, so the list does not fill with repeats. A draft you
  edited stays, as do your own drafts. A run that fails keeps the earlier drafts.

## Data

| Table | What it holds |
|---|---|
| `tasks` | `repo`, `base_branch`, `work_branch` (all or none), `pr_number`, `pr_url`, `pr_state`, `pr_head_sha`, `pr_checked_at` |
| `projects` | `review_guidelines` (at most 20,000 characters) |
| `review_comments` | drafts, submitted and discarded comments, with their commit, file, line, side and author (`human` or `reviewer_model`); a model's draft keeps the quote that proved it (`evidence`) and its `title` |
| `code_reviews` | each submit: event, body, state (`pending`, `submitted`, `failed`), GitHub's review id and link or the error |
| `review_runs` | each model run: model, commit, status, steps done of steps in all, the plan (the files its steps read, and the ones it skipped with the reason), summary, verdict, error, number of drafts, comments dropped without proof (`unverified_count`) and repeats dropped (`repeat_count`) |

## Known limits

- No webhooks: a pull request opened or merged on GitHub shows up at the next poll.
- One GitHub App installation per Beacon (one owner account).
- Replies to review comments written on GitHub are not brought back into Beacon.
- A task created before branches existed has no review page.
