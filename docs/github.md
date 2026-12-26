# Task branches, pull requests and code review

Beacon shows every open pull request its GitHub App can see, whoever opened it and whether or not
the repository belongs to a project. Each has a review page with its diff, where you write line
comments, let a separate review model draft some, approve and merge. What you submit reaches GitHub
as one review, posted by the App.

Every task of a project that owns a repository works on a branch of its own and ends in a pull
request. Beacon links that one to the task: the review page then also shows the task's acceptance
criteria and lets you ask the session that did the work.

Code: `backend/src/beacon/board/branches.py` (the branch rules), `board/directives.py` (the branch
paragraph of a brief), `backend/src/beacon/github/` (the App client, the stored pull requests and
their sync), `backend/src/beacon/reviews/`, `api/pulls.py` and `api/reviews.py` (the list and the
review page), `backend/src/beacon/review_model/` and `domain/diffs.py` (the review model),
`domain/reviews.py` (the closed vocabularies), migrations `0025`, `0030` and the one that adds
`pull_requests`. Panel: `frontend/src/views/PullsView.tsx` and `ReviewView.tsx`.

## A branch per task

| Project | `repo` | `base_branch` | Task branch |
|---|---|---|---|
| Owns one repository | that one (or name it) | the one you name, else `main` | `beacon/<task_id>` |
| Owns several | required: one of the project's | the one you name, else `main` | `beacon/<task_id>` |
| Owns none, or no project | refused if given | refused if given | none |

You set them when you create the task (panel form, `POST /api/tasks`, or the chat's `create_task`)
and may change them only while the task is `queued` (`PATCH /api/tasks/{task_id}`; 409 later).
A base branch follows git's naming rules, narrowed to letters, digits and `._/-`, at most 200
characters, never starting with `-`. Tasks created before this existed have no branch.

The brief a session gets (on assignment or `task_claim`) carries, outside the operator's fenced
text, Beacon's own paragraph: fetch, `git switch -c beacon/<task_id> origin/<base>`, commit there,
`git push -u origin beacon/<task_id>`, `gh pr create --base <base> --head beacon/<task_id>`; if the
session cannot open a pull request, pushing the branch is enough. The budget logic cuts only the
brief, never this paragraph.

## Beacon's GitHub App

Off by default (`BEACON_GITHUB_ENABLED`). With it off, tasks still get their branch name, but no
pull request is read, linked, opened or reviewed.

1. Create a GitHub App on the account that owns the repositories (Settings → Developer settings →
   GitHub Apps). No webhook (untick "Active"): Beacon runs on your network and polls instead.
   Repository permissions: **Pull requests: read and write**, **Contents: read**, Metadata: read.
2. Install it on the repositories whose pull requests you want in Beacon, or on all of them. The
   installation id is the number at the end of the installation's settings page.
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

## Which pull requests Beacon knows

The worker's `github_pr_sync` job runs every `BEACON_GITHUB_PR_POLL_SECONDS` (120 by default). It asks
GitHub for the repositories the App's installation sees (at most 1,000) and for the open pull requests
of each (at most 1,000), and stores them. One stored as open that GitHub no longer lists is read once, to
learn whether it was merged or closed. Closed and merged ones stay in Beacon with their reviews; one that
was closed before Beacon first saw it is not fetched.

- **A project is not needed.** A pull request belongs to the project that owns its repository, if one
  does, and follows the repository when it changes hands.
- **What cannot be read is reported.** The page names a project's repository on this GitHub host that
  the App is not installed on, a repository GitHub refused or gave no answer for, and one the App was
  removed from while a pull request of it is still open here, each with the reason. The open pull
  requests of a repository the App no longer sees stay in the list, marked "cannot be read", and are
  not counted as open.
- **One repository's failure does not stop the others**, a server error or a timeout included. Two of
  those in a row are taken for GitHub being down and end the run; so do a refused token and a used-up
  rate limit. The next period tries again and starts with the repositories read longest ago, so none
  is left out for good.
- **A renamed or transferred repository keeps its pull requests.** Beacon stores GitHub's id of each
  repository; when the installation lists that id under another name, the stored pull requests move
  to the new name with their reviews. The project and its tasks keep the name you gave them and still
  match, so sessions with the old remote go on working; add the new name to the project when their
  remotes change. If GitHub gives the old name to another repository, the two are not mixed.
- **Newer data stays.** An answer from GitHub that is older than what is stored (by GitHub's own
  `updated_at`) changes nothing.
- **What a run costs.** One request per 100 repositories and one per repository (one more per 100 open
  pull requests), one after the other. They are conditional (`ETag`): GitHub does not count an answer of
  "not modified" against the App's hourly limit (at least 5,000 requests). With 50 repositories and the
  default period that is at most about 1,500 counted requests an hour, and close to none while nothing
  changes. On top: one request per pull request that was closed or merged, and one to three per task in
  review that has no open pull request (at most 50 tasks a run).
- **Other people's text.** Titles, author names and branch names are cut (256, 100 and 255 characters);
  titles and names lose line breaks and invisible characters. The panel shows them as text.

`GET /api/pulls` is the list behind the **Pull requests** page (panel login only), read from Beacon's
database alone: newest update first, at most `limit` (200; up to 500, and `more` says when there are
others), filtered by `state` (`open`, `merged`, `closed`), `project_id`, or `no_project=true`. Each row
carries the newest review you submitted and the newest model run, and whether they are of an older commit.
`readable` is false for one whose repository the App no longer sees or Beacon cannot name (`repo` is
then null). The answer also has the counts per project and state (without the open ones that are not
readable), when GitHub was last read (`checked_at`) and the
`unreachable` repositories. Changes reach open panels as `pull` live updates (ids only).

## Linking a task's pull request

Beacon never trusts a link from the agent. A task is linked to the newest pull request whose head is the
task's branch **in the repository itself**. Anyone can name a branch of their fork `beacon/<task_id>`, so
a pull request from a fork is shown (marked "from a fork") and never linked.

- **`github_pr_link`**: queued when a session reports its task `done` (it lands in `review`). It links
  the pull request; when there is none but the branch was pushed, the App opens one into the base
  branch, titled with the task's title, the session's result as the body (cut at 4,000 characters,
  `@mentions` and `#123` references defused so they ping nobody and close nothing). GitHub down:
  the job is retried.
- **`github_pr_sync`** links every task that is not done or cancelled whose pull request it has just seen. For a
  task in review without an open pull request it does what `github_pr_link` does, least recently searched
  first, 50 per run.

Both are audited (`task.pr_linked`, `task.pr_opened`) and update the board live. A task in `review`
whose pull request is seen merged (by either job or a review page view) moves to `done`, audited as
`task.status` by the system. A task edited to work in another repository (possible while it is queued)
lets go of the pull request it had. Deleting a task keeps its pull request and the reviews on it.

## The review page

`/pulls/<pull_id>` in the panel, reached from the list and from the task;
`GET /api/pulls/{pull_id}/review` behind it (panel login only; a machine or session token is refused).
`pull_id` is Beacon's own id; a task carries it (`pull_id` in the task API). It answers 409 while GitHub
is off, 409 (code `repository_unknown`) for a pull request whose repository Beacon does not know, and 502
with GitHub's reason when GitHub fails. Besides the pull request (with its `task_id` if
it has one, and `merged_at` once it is merged), the files, the drafts, the reviews and the runs, it says
whether a model review can be started (`model_review`: `available`, and a `reason` in the words of the
refusal when it cannot).

`GET /api/pulls/{pull_id}/review/activity` returns the comments, the submitted reviews and the
model runs from Beacon's database alone, without a call to GitHub: the panel polls it while a run
is open. A comment is `outdated` there against the head commit Beacon last saw (a page view or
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
  cut). The pull request is read again after its files. When it changed in between, both are read
  once more, and one that keeps changing is answered 502: try again. Binary files and very large
  diffs have no patch: open them on GitHub. A file's `no_patch` says which it is (`binary` or
  `too_large`). `binary` is a guess: GitHub gives no sure sign, only that it counted no changed
  lines, so an empty added or removed file and a pure mode change look the same; a pure rename is not
  called binary.
- **Line comments** are drafts in Beacon until you submit them, edited or discarded where they sit.
  A draft sits on a line of the current head commit, on the old (`LEFT`) or new (`RIGHT`) side, and
  only on a line GitHub would accept (inside the diff's hunks); anything else is refused with 422.
  When the agent pushes again, older drafts are outdated: they leave their line, wait under the
  verdict in their own list and are not submitted.
- **Submit** posts every current draft as one GitHub review: `COMMENT`, `REQUEST_CHANGES` or
  `APPROVE` (a comment or a change request needs some text or a draft). One submit per pull request at a
  time: a second one while the first talks to GitHub gets 409. If GitHub refuses, the review is
  recorded as failed with its reason and the drafts stay drafts. Audited as `review.submit`. The request
  names the commit and the base branch the page showed (`head_sha`, `base_branch`): when the author pushed
  since, or sent the pull request to another branch, nothing is sent (409, code `head_moved` or
  `base_moved`). The panel then shows what changed, keeps your text, and lets you submit once you say
  you have read it; it does the same when the change reaches the open page by itself. A
  merged pull request takes no review (409, code `pull_request_merged`; the panel hides Submit).
- **Merge** (`POST .../review/merge`) is offered (`merge`: `available`, `reason`) while the pull
  request is open and not a draft, the newest submitted review approves its current head for its current
  base branch and its task, if it has one, is in `review`. An approval from before Beacon kept the base
  branch does not count: approve again. The request names the commit and base branch the page showed, and
  is refused like a submit when either moved. GitHub gets the commit too, so it refuses (502) one pushed
  in the last moment. Any other state is a 409 (code `not_mergeable`). The task then moves to
  `done`. Audited as `review.merge`.
- **Ask the agent** is there for a pull request with a task. It sends a question as an operator reply to
  the session that last held the task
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
pull request at a time (also refused, with the same 409, on a merged pull request). With more models on that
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
  Beacon's built-in ones when empty, or without a project) and the code. No brief, no session text, no task context: it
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
| `pull_requests` | each pull request Beacon has seen: its id here, repository and number (unique), project, title, author, link, state, draft, from a fork, base and head branch, head commit, GitHub's times, and when Beacon last read it |
| `github_repos` | the repositories Beacon knows: name, GitHub's id (two names with one id are a renamed repository), whether the App sees it, when it was last read, and the reason when its pull requests cannot be read |
| `tasks` | `repo`, `base_branch`, `work_branch` (all or none), `pull_id` (its pull request), `pull_searched_at` |
| `projects` | `review_guidelines` (at most 20,000 characters) |
| `review_comments` | of a pull request: drafts, submitted and discarded comments, with their commit, file, line, side and author (`human` or `reviewer_model`); a model's draft keeps the quote that proved it (`evidence`) and its `title` |
| `code_reviews` | each submit: commit, base branch, event, body, state (`pending`, `submitted`, `failed`), GitHub's review id and link or the error |
| `review_runs` | each model run: model, commit, status, steps done of steps in all, the plan (the files its steps read, and the ones it skipped with the reason), summary, verdict, error, number of drafts, comments dropped without proof (`unverified_count`) and repeats dropped (`repeat_count`) |

**Pull requests from before this table.** The upgrade moves every task's pull request and its reviews
here. The old reviews held a number and no repository, so one written before its task was moved to
another repository may not say where it belongs. Beacon does not guess: without proof (GitHub's link to
the submitted review, the task's own link, or an audit log that shows the task never moved) the reviews
go to a stand-in. The list shows it under **Closed** as "unknown repository #5", with the task's title and
"cannot be read"; its page says that its repository is not known. Its reviews and comments stay in the
database, and a downgrade gives them back to the task.

## Known limits

- No webhooks: a pull request opened or merged on GitHub shows up at the next poll.
- One GitHub App installation per Beacon (one owner account).
- A pull request that was already closed when Beacon first read its repository is not shown.
- Beacon reads at most 1,000 repositories. With more than that it cannot tell which are missing, so it
  reports none as not installed.
- GitHub checks the head commit of a merge, not its base branch: a pull request sent to another branch
  in the moment between Beacon's last read and the merge is merged there.
- Replies to review comments written on GitHub are not brought back into Beacon.
