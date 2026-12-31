# Task branches, pull requests and code review

Beacon shows every open pull request its GitHub App can see, whoever opened it and whether or not
the repository belongs to a project. Each has a review page with its diff, where you write line
comments, have it reviewed by an agent on one of your machines, approve and merge. What you submit
reaches GitHub as one review, posted by the App.

Every task of a project that owns a repository works on a branch of its own and ends in a pull
request. Beacon links that one to the task: the review page then also shows the task's acceptance
criteria and lets you ask the session that did the work.

Code: `backend/src/beacon/board/branches.py` (the branch rules), `board/directives.py` (the branch
paragraph of a brief), `backend/src/beacon/github/` (the App client, the stored pull requests and
their sync), `backend/src/beacon/reviews/`, `api/pulls.py` and `api/reviews.py` (the list and the
review page), `api/machine_reviews.py` (what a machine fetches and reports), `domain/diffs.py` and
`domain/reviews.py` (diffs and the closed vocabularies), migrations `0025`, `0050` and `0051`. Panel: `frontend/src/views/PullsView.tsx` and `ReviewView.tsx`.

## A branch per task

| Project | `repo` | `base_branch` | Task branch |
|---|---|---|---|
| Owns one repository | that one (or name it) | the one you name, else the repository's default branch | `beacon/<task_id>` |
| Owns several | required: one of the project's | the one you name, else the repository's default branch | `beacon/<task_id>` |
| Owns none, or no project | refused if given | refused if given | none |

The default branch is the one GitHub had at the last sync; for a repository the App does not see, or
with GitHub off, Beacon takes `main`.

You set them when you create the task (panel form, `POST /api/tasks`, or the chat's `create_task`)
and may change them only while the task is `queued` (`PATCH /api/tasks/{task_id}`; 409 later).
A base branch follows git's naming rules, narrowed to letters, digits and `._/-`, at most 200
characters, never starting with `-`. Tasks created before this existed have no branch.

The brief a session gets (on assignment or `task_claim`) carries, outside the operator's fenced
text, Beacon's own paragraph: fetch, `git switch -c beacon/<task_id> origin/<base>`, commit there,
`git push -u origin beacon/<task_id>`, `gh pr create --base <base> --head beacon/<task_id>`; if the
session cannot open a pull request, pushing the branch is enough. The budget logic cuts only the
brief, never this paragraph. The session holding the task gets it from `task_get` and `task_spec`
too. A pull request from any other branch is not linked to the task.

## Beacon's GitHub App

Off by default (`BEACON_GITHUB_ENABLED`). With it off, tasks still get their branch name, but no
pull request is read, linked, opened or reviewed.

1. Create a GitHub App on the account that owns the repositories (Settings → Developer settings →
   GitHub Apps). No webhook (untick "Active"): Beacon runs on your network and polls instead.
   Repository permissions: **Pull requests: read and write**, **Contents: read and write**,
   **Checks: read**, **Commit statuses: read**, **Actions: read**, Metadata: read. Without the CI
   permissions everything else works; without the first two the checks read as unknown (see [CI checks](#ci-checks)). Merging needs write access to contents; with read only, reviews work and **Merge** fails with
   HTTP 403. If you change permissions later, also accept them on the installation's page, then
   `docker compose up -d --force-recreate app worker` so Beacon asks for a new token.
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
logs, errors or the audit log; requests are logged without their query, since a download link is
signed there. A repository must be a normalised remote on `BEACON_GITHUB_HOST`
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
carries the newest review you submitted and how the newest reviews by Beacon's reviewers stand
(`reviewed`: `reviewing`, `waiting`, `done` or `failed`, how many were started, are not over and
failed, with the open findings and the high ones; those of its present changes, if there are any), and
whether they are `outdated`: of another head commit or base branch than the pull request has now.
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

## CI checks

Beacon reads the checks of a pull request's head commit: check runs (GitHub Actions and other Apps,
"Checks: read") and commit statuses ("Commit statuses: read"). Which of them are **required** comes
from the base branch's rulesets, the organisation's too (`GET .../rules/branches/{branch}`,
"Metadata: read"), and its classic branch protection (`GET .../branches/{branch}`, "Contents: read").
**An installation that predates this feature has to accept the three new permissions** on its settings
page, then `docker compose up -d --force-recreate app worker`.

A check is `queued`, `running`, `passed` (success or neutral), `failed` (failure, cancelled, timed
out, action required, stale, startup failure) or `skipped`. A required check nothing has reported yet
is `queued`. The state of the whole commit is, in this order: `failed` (any check), `pending`,
`unknown` (check runs or statuses could not be read, or there are more than 300), `none`, `passed`.
**Unknown is never shown as passed.**

- **Merge is not offered** while a required check has failed or has not finished; the reason names it.
  Optional checks never hold it back.
- **When the required checks cannot be read**, each check's `required` is unknown and Beacon does not
  hold the merge back. GitHub still enforces its rules, and its reason is shown (HTTP 405 or 409).
  Rulesets that require a *workflow* rather than a check name are left to GitHub in the same way.
- The panel shows icons only: on the review page one folded line with a count per state, which opens
  into every check with its link; in the list one icon per pull request, a failed one linking to the
  check. A refused Merge stays visible, unavailable, with the reason.
- The review page reads the checks of an open pull request live on every view (`ci` in
  `GET /api/pulls/{pull_id}/review`; null and not shown once it is merged or closed); a
  merge reads them again. The list shows what `github_pr_sync` or the last page view stored (`ci` in
  `GET /api/pulls`; null: not read for the present head and base). With the state it keeps the names of
  up to 30 checks that did not pass, for [`pr_review`](#reading-a-review-through-mcp).
- **Cost.** Per open pull request three requests a sync run (check runs, statuses, Actions runs), per base branch two
  more, at most 50 pull requests of a repository per run, the longest unread first. All are
  conditional (`ETag`), so unchanged checks cost none of the hourly limit. A refused request does
  count, so after a 403 a sync run stops asking for that source (for rulesets and branch protection:
  for that repository). CI is read after every repository's pull requests, and stops 240 s into the
  run; what is left is read first next time. A timeout or a server error ends the reading of that
  repository's checks for the run, and two in a row the reading of all checks. The list shows no CI state for what the sync no longer reads: an
  open pull request in a repository out of the App's reach, and a merged or closed one last seen
  with checks running.
- **A workflow triggered again** on the same commit (an edited title, a label, a reopen) leaves the old
  run listed. With "Actions: read" (`GET .../actions/runs?head_sha=`) a later run of the same
  workflow, event, branch and pull request replaces the earlier one whole: a job it has not reported
  yet counts as not run. "Later" goes by when the latest attempt began (`run_started_at`), so "Re-run" on an older run
  counts. Where the pull request cannot be told (two open pull requests with one head
  commit, or a fork's) nothing is replaced, so another pull request's run never hides a failure. A
  cancelled run with a newer one of the same name is left out with or without the permission (a
  concurrency group also cancels across events). Jobs of the same name in different workflows are
  always listed apart.

## The review page

`/pulls/<pull_id>` in the panel, reached from the list and from the task;
`GET /api/pulls/{pull_id}/review` behind it (panel login only; a machine or session token is refused).
`pull_id` is Beacon's own id; a task carries it (`pull_id` in the task API). It answers 409 while GitHub
is off, 409 (code `repository_unknown`) for a pull request whose repository Beacon does not know, and 502
with GitHub's reason when GitHub fails. Besides the pull request (with its `task_id` if
it has one, and `merged_at` once it is merged), the files, the drafts and the submitted reviews, it
carries the runs, their findings, the brief of its present changes, and whether a review can be started
(`start`: `available`, a `reason` in the words of the refusal when it cannot, and what it would wait
for).

`GET /api/pulls/{pull_id}/review/activity` returns all of that but the pull request and its files from
Beacon's database alone, without a call to GitHub: the panel polls it while a run is open. A comment is
`outdated` there against the head commit Beacon last saw (a page view or the poll stores it). In both
answers a done run over another head commit or base branch has the status `superseded` (reported, never
stored). `findings` are those of the present changes, or, until they have been reviewed, of the newest
ones that were (`findings_outdated`).

The page is in the order of the decision. First **the reviews**: one headline (how many high findings
are open), the findings with their place, the worst first (low and dismissed ones are folded), and who
read it. Then **what it must do**: the goal and the criteria, the task's own to tick, or guessed from
the description and marked so. Under them two tabs: **Comments** (your drafts and submitted comments,
by file) and **Files changed** (the changed files, each with its findings and drafts counted, and the
selected file's diff with both under their lines). The page opens on the comments when there are any,
else on the files. Your verdict (Comment, Request changes or
Approve, with a short note) is sent from a bar at the bottom of the page; on a phone it is a bar above
the tab bar that opens a sheet. A merged pull request has no bar, only a note that it is merged.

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
  `APPROVE` (a comment or a change request needs some text, a draft or a finding). One submit per pull request at a
  time: a second one while the first talks to GitHub gets 409. If GitHub refuses, the review is
  recorded as failed with its reason and the drafts stay drafts. Audited as `review.submit`. The request
  names the commit and the base branch the page showed (`head_sha`, `base_branch`): when the author pushed
  since, or sent the pull request to another branch, nothing is sent (409, code `head_moved` or
  `base_moved`). The panel then shows what changed, keeps your text, and lets you submit once you say
  you have read it; it does the same when the change reaches the open page by itself. A
  merged pull request takes no review (409, code `pull_request_merged`; the panel hides Submit).
- **Approve waits for high findings.** While a finished review of the present changes has an open high
  finding, an approval is refused (409, code `open_findings`): it is fixed with a new commit, or you
  dismiss it with a reason. Medium and low findings never block. The merge is held back the same way, so a finding that
  arrives after your approval is not passed over.
- **Request changes takes findings along** (`finding_ids`): the open ones you leave ticked, high and
  medium by default. One on a line of the diff becomes a line comment, any other goes into the review's
  text with its `file:line`. A finding you sent stays open; it says that it was sent.
- **Merge** (`POST .../review/merge`) is offered (`merge`: `available`, `reason`) while the pull
  request is open and not a draft, no required check has failed or is unfinished, the newest submitted review approves its current head for its current
  base branch, no high finding of these changes is open and its task, if it has one, is in `review`. An
  approval from before Beacon kept the base branch does not count: approve again. The request names the
  commit and base branch the page showed, and is refused like a submit when either moved. GitHub gets the
  commit too, so it refuses (502) one pushed in the last moment. Any other state is a 409 (code `not_mergeable`). The task then moves to
  `done`. Audited as `review.merge`.
- **Ask the agent** is there for a pull request with a task. It sends a question as an operator reply to
  the session that last held the task
  ([Replying to a session](board.md#replying-to-a-session): an idle omp or Claude Code session is
  woken): about a file and line from a comment or the diff, or about the whole pull request from the
  page's header (`POST .../review/consult` without `path`; a `line` needs a `path`). Only the
  question (at most 4,000 characters) and a one-line reference go, never the diff. Its answer
  appears in that session's transcript; the page links to it.

## Reading a review through MCP

A session asked to "check the review and fix it" reads it with two tools of Beacon's MCP server, offered
while GitHub is on:

- **`pr_list`**: the open pull requests of its project (at most 50, newest update first), with number,
  repository, title, head commit, how the reviews by Beacon's reviewers and your own stand, and the CI
  state.
- **`pr_review`**: one of them, open or not, named by its `pull_id`, its number or the URL of its page in
  Beacon. It has the head commit, the runs (status, commit, error), the findings (severity, state, place,
  title, failure, run) and whether they are outdated, your submitted reviews, the comments, the checks that
  did not pass, and why it cannot be merged. A number that two repositories of the project share is
  refused with the ids to choose from.

The rules:

- **Read only.** No tool submits, approves, dismisses, merges or starts a review. Each call writes its
  audit row (`mcp.pr_list`, `mcp.pr_review`) and nothing else.
- **The session's own project only.** Another project's pull request answers "no such pull request",
  like one that does not exist. A machine's token without a session, or a session without a project, is
  refused.
- **Your drafts are included**, marked `draft, not submitted`, so a session can work on them before you
  send the review. Discarded ones are not.
- **From Beacon's database**, never from GitHub, so a call costs none of the rate limit. `checked_at` says
  when the pull request was last read. The CI state has its own `checked_at` and `age_seconds`, and is
  `unknown` when the checks of the present head and base were not read. Unknown is not passed.
  `readable` is false for a pull request Beacon can no longer reach on GitHub; an open one like that is
  never reported as mergeable.
- **Other people's words are data.** Titles, findings, comments and check names come in one fenced `text`
  that says so. A title, path or error is cut at 300 characters, a finding's failure, a comment or a
  review's text at 2,000. Each section has a limit (findings 20,000 characters, comments 12,000), the
  whole text 54,000; the open and worst findings and the newest comments come first, and the text says
  how many were left out.

## Reviews by an agent

A review is done by a fresh headless OMP on one of your machines, with the whole repository to read and
nothing to write with ([Code reviews](agent.md#code-reviews) says how the machine keeps it in). It only
finds: it never approves, and nothing it writes reaches GitHub unless you send it.

It needs `BEACON_AGENT_ENABLED`, a machine whose agent is switched on in the panel, and `reviews = true`
in that agent's `config.toml`.

| Button | What runs |
|---|---|
| **Review** | One reviewer, `BEACON_REVIEW_MODEL`, that is told the goal. |
| **Three reviews** | That one; the same model without the goal; and `BEACON_REVIEW_SECOND_MODEL` without it. A reviewer that knows the goal looks at what it names; one that does not looks elsewhere. |

`POST .../review/runs` with `{"kind": "single"}` or `"full"` starts them (audited as `review.start`). It
is refused (409) when the agents are off or no machine has its agent switched on (code `agents_off`),
GitHub is off, the pull request is merged or closed, or a review of it is open (code `run_open`).

**A run** is one reviewer over one head commit and the base branch it goes into:

- **It waits** (`queued`) for its brief, then for a connected machine that runs reviews (only the one
  named in `BEACON_REVIEW_MACHINE`, if you set it) and has room. The panel says for what. It is sent by
  itself when that changes, and given up after 24 hours.
- **It runs** for at most 30 minutes. Only the machine's report ends it, so a run whose machine went
  away fails 20 minutes after that.
- **A review is clean only when every run of it finished.** When some failed, the list and the page say
  that first ("2 of 3 reviews failed · nothing found by the third"), and never in green.
  A failed run stops counting once the same reviewer (the same model, told the goal or not) finishes a
  later one over the same commit and base branch; another reviewer's does not replace it.
- **Merged or closed**: a run that still waits is ended, and none is started.
- **A push fails it, and so does another base branch**: its findings would be about changes that are
  gone. Start another one.
- **It ends** `done`, with or without findings, or `failed` with the reason. The runs list keeps every
  run with its machine, time, cost, tokens and tool calls. Runs from before reviews ran on machines are
  still there, without findings.

**A finding** has a severity (`high`, `medium`, `low`), a title, a file and line, and the case that
fails. It opens in the diff, or on GitHub when the diff does not show its line. The findings of several
reviewers are listed together with the reviewer's model; the same defect found twice is there twice. You
**dismiss** one that does not hold or that you accept (a high one needs a reason), and can reopen it;
both are audited as `review.finding`. Only you can: no machine or session token reaches these routes.

**Automatic reviews** (`BEACON_REVIEW_AUTO=true`, off by default): a single review of every open pull
request whose changes have none and that has been quiet for five minutes. Newest first, at most three waiting at
a time. Never a draft or a pull request from a fork, and never the same head commit and base branch
twice, whatever became of the first review.

### What a machine gets and may say

Two routes, for the agent's own credential, and only for the machine the run was sent to, only while it is
running and its agent is switched on:

- `GET /api/agent/reviews/{run_id}/bundle`: the repository at the run's commit (GitHub's archive, its
  plain files only: no links), the diff, the title and description, the brief, and the prompt with the
  project's review guidelines. The diff names every changed file it does not show, with the reason:
  generated, binary, or too large for GitHub to give. A repository that is too large for the agent fails
  the run.
- `POST /api/agent/reviews/{run_id}/result`: its findings or its error. The same report twice is taken
  once; anything else about a run that has ended is refused (409). Text from it is a model's: bounded,
  shown as text, and with `@mentions` and `#references` defused when it is sent to GitHub.

### The brief

The first reviewer gets a brief of at most 450 words, written by `BEACON_REVIEW_BRIEF_MODEL` on
OpenRouter: the goal, three to six criteria (the task's own when it has them, else guessed from the
description and marked so), up to five of the repository's rules, and questions about places where the
change meets code that did not change. The panel shows it at the top of the page. One brief is written per
head commit and base branch and used again.

- It is written from the title and description, the task's acceptance criteria, the changed files and as
  much of the diff as fits. **The rules** come from `CLAUDE.md` and `AGENTS.md` **on the target branch**
  (the root's and those nearest to the changed files), so a pull request cannot rewrite the rules it is
  judged by; a quote that is not in them is dropped.
- It is sent only when `BEACON_OPENROUTER_PURPOSES` names `beacon.review`, and only to providers that
  neither keep nor train on it. Lines that look like credentials are withheld.
- Off, failed or lost (15 minutes old and its job no longer open): the review runs without it, and the
  page says so. While the job waits its turn or runs, the review waits for it.

| Setting | Default | |
|---|---|---|
| `BEACON_REVIEW_MODEL` | `anthropic/claude-opus-5-6` | The reviewer, as OMP names it: provider, then model. The code goes to that provider with the machine's own login. |
| `BEACON_REVIEW_SECOND_MODEL` | `openrouter/deepseek/deepseek-v4.1-flash-1214` | The third of **Three reviews**. |
| `BEACON_REVIEW_MACHINE` | unset | The only machine to use, by name. |
| `BEACON_REVIEW_AUTO` | `false` | Review by itself. |
| `BEACON_REVIEW_BRIEF_MODEL` | `deepseek/deepseek-v4.1-flash-1214` | OpenRouter's id of the model that writes the brief. |

## Data

| Table | What it holds |
|---|---|
| `pull_requests` | each pull request Beacon has seen: its id here, repository and number (unique), project, title, author, link, state, draft, from a fork, base and head branch, head commit, GitHub's times, and when Beacon last read it |
| `github_repos` | the repositories Beacon knows: name, GitHub's id (two names with one id are a renamed repository), whether the App sees it, its default branch, when it was last read, and the reason when its pull requests cannot be read |
| `tasks` | `repo`, `base_branch`, `work_branch` (all or none), `pull_id` (its pull request), `pull_searched_at` |
| `projects` | `review_guidelines` (at most 20,000 characters) |
| `review_comments` | of a pull request: drafts, submitted and discarded comments, with their commit, file, line, side and author (`human`; `reviewer_model` on submitted ones from when a model drafted comments) |
| `code_reviews` | each submit: commit, base branch, event, body, state (`pending`, `submitted`, `failed`), GitHub's review id and link or the error |
| `review_runs` | each run: commit, base branch, model, what it had of the brief, status, machine and agent action, deadline, error, and what the machine reported (seconds, cost, tokens, tool calls and refused ones) |
| `review_findings` | what a run found: severity, title, file, line, failure, state (`open`, `dismissed`), your reason, and the last review it was sent with |
| `pull_briefs` | the brief of a head commit and base branch: model, status, its parts or the error |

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
- The same defect found by two reviewers is listed twice.
- A review cannot be stopped from the panel; it ends by itself, or with the agent on its machine.
