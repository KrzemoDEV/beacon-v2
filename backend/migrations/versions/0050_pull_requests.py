"""Pull requests get a table of their own.

Revision ID: 0050
Revises: 0049
Create Date: 2026-12-26

A pull request existed only as five columns of the task whose branch it came
from, and its reviews hung on that task. Now ``pull_requests`` holds every pull
request the GitHub App can see (docs/github.md); a task points at its own
(``tasks.pull_id``), and ``review_runs``, ``code_reviews`` and
``review_comments`` belong to the pull request. ``github_repos`` holds the
repositories the sync follows: GitHub's id of each, and why one cannot be read.

**What is carried over.** Each task's pull request becomes a row, and so does
each earlier one its reviews name (a task whose first pull request was closed
and replaced). What the old columns did not hold is filled with what stands
nearest until GitHub is read again: the task's title and times, no author, and
``open`` for an earlier pull request, so the next sync reads its real state.
``updated_at`` is the task's creation, which is before any answer of GitHub's
about its pull request, so the first one is always taken as newer.

**No repository is guessed.** The old rows hold a number and no repository, and
a queued task could be moved to another one: its reviews of number 5 may be of
number 5 *elsewhere*. ``CARRIED`` says what counts as proof. A row without one
gets a stand-in of its own (``unknown/<task id>``, closed), which no real pull
request can meet: its reviews are kept, and Beacon shows it as one whose
repository it does not know. The same goes for a pull request two tasks claim:
one keeps it. Nothing the old schema allowed may stop the upgrade.

``code_reviews`` gets ``base_branch``, the branch a review was for.

``tasks.pr_checked_at`` becomes ``pull_searched_at``: when GitHub was last asked
for the branch's pull request, which is the only thing the task still tracks.

**Downgrade.** Every row goes back to its task. A pull request without a task,
with its reviews, has no place in the old schema and is dropped.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0050"
down_revision: str | None = "0049"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

PR_STATES = "('open', 'closed', 'merged')"
# (table, its index by owner and what it adds to the owner)
REVIEW_TABLES = (
    ("review_runs", "created", "created_at"),
    ("code_reviews", "created", "created_at"),
    ("review_comments", "state", "state"),
)

# One row per pull request a task or its reviews name, with the repository it is
# taken to be in. ``commit_sha`` is NULL for a task's own link. The proofs, in
# order, for the rows of one task, number and commit:
#
# 1. A review of them was submitted: GitHub's link to it names the repository.
# 2. It is the number the task is linked to now, whose link names the
#    repository: of the same commit, or with no sign that the task moved since
#    (the audit log, or a submitted review of that number elsewhere).
# 3. The task did not move since: a review always took the task's repository,
#    and the audit log, complete from the task's creation, has no later edit
#    that may have changed it (one without details counts as such).
CARRIED = r"""
CREATE TEMPORARY TABLE carried ON COMMIT DROP AS
WITH owned AS (
    SELECT t.*, lower(substring(t.pr_url FROM '^https://(.+)/pull/[0-9]+$')) AS link_repo
    FROM tasks t
),
named AS (
    SELECT task_id, pr_number, commit_sha, created_at, github_url FROM code_reviews
    UNION ALL SELECT task_id, pr_number, commit_sha, created_at, NULL FROM review_runs
    UNION ALL SELECT task_id, pr_number, commit_sha, created_at, NULL FROM review_comments
),
reviewed AS (
    SELECT task_id, pr_number AS number, commit_sha,
           min(created_at) AS first_at, max(created_at) AS last_at,
           max(lower(substring(github_url FROM '^https://(.+)/pull/[0-9]+'))) AS url_repo
    FROM named GROUP BY task_id, pr_number, commit_sha
),
edits AS (
    SELECT target AS task_id, at, coalesce(detail LIKE '%repo%', false) AS moved,
           detail IS NULL OR detail LIKE '%repo%' AS may_have_moved
    FROM audit WHERE action = 'task.update'
),
claimed AS (
    SELECT task_id, pr_number AS number, NULL AS commit_sha, link_repo AS repo,
           coalesce(pr_checked_at, updated_at) AS seen_at
    FROM owned WHERE pr_number IS NOT NULL
    UNION ALL
    SELECT r.task_id, r.number, r.commit_sha,
           CASE
               WHEN r.url_repo IS NOT NULL THEN r.url_repo
               WHEN r.number = o.pr_number AND o.link_repo IS NOT NULL AND (
                   r.commit_sha = o.pr_head_sha
                   OR NOT EXISTS (
                       SELECT 1 FROM edits e
                       WHERE e.task_id = r.task_id AND e.moved AND e.at >= r.first_at
                   ) AND NOT EXISTS (
                       SELECT 1 FROM reviewed other
                       WHERE other.task_id = r.task_id AND other.number = r.number
                         AND other.url_repo <> o.link_repo
                   )
               ) THEN o.link_repo
               WHEN EXISTS (
                   SELECT 1 FROM audit a
                   WHERE a.action = 'task.create' AND a.target = r.task_id
               ) AND NOT EXISTS (
                   SELECT 1 FROM edits e
                   WHERE e.task_id = r.task_id AND e.may_have_moved AND e.at >= r.first_at
               ) THEN o.repo
           END,
           r.last_at
    FROM reviewed r JOIN owned o USING (task_id)
),
-- One task per pull request: the one linked to it, before one that only
-- reviewed it.
keeper AS (
    SELECT DISTINCT ON (repo, number) repo, number, task_id
    FROM claimed WHERE repo IS NOT NULL
    ORDER BY repo, number, commit_sha IS NULL DESC, task_id
)
SELECT c.task_id, c.number, c.commit_sha, c.seen_at, k.task_id IS NOT NULL AS known,
       CASE WHEN k.task_id IS NULL THEN 'unknown/' || c.task_id ELSE c.repo END AS repo
FROM claimed c
LEFT JOIN keeper k ON k.repo = c.repo AND k.number = c.number AND k.task_id = c.task_id
"""

# One pull request per (repo, number), as its task's link describes it, else as
# its newest review does.
CARRY_OVER = """
INSERT INTO pull_requests (
    pull_id, repo, number, project_id, title, author, url, state, draft, from_fork,
    base_branch, head_branch, head_sha, created_at, updated_at, merged_at, closed_at, checked_at
)
SELECT DISTINCT ON (c.repo, c.number)
       substr(md5(random()::text || c.task_id || c.number), 1, 16),
       c.repo, c.number,
       (SELECT r.project_id FROM project_repos r WHERE r.remote_url_normalized = c.repo),
       t.title, NULL,
       CASE
           WHEN c.commit_sha IS NULL THEN coalesce(t.pr_url, '')
           WHEN c.known THEN 'https://' || c.repo || '/pull/' || c.number
           ELSE ''
       END,
       CASE
           WHEN c.commit_sha IS NULL AND t.pr_state IS NOT NULL THEN t.pr_state
           WHEN c.known THEN 'open'
           ELSE 'closed'
       END,
       false, false,
       coalesce(t.base_branch, 'main'), 'beacon/' || t.task_id,
       coalesce(c.commit_sha, t.pr_head_sha, ''),
       t.created_at, t.created_at, NULL, NULL, c.seen_at
FROM carried c JOIN tasks t USING (task_id)
ORDER BY c.repo, c.number, c.commit_sha IS NULL DESC, c.seen_at DESC, c.commit_sha
"""

# The task a pull request goes back to: the one that points at it, else the
# one its branch is named after (an earlier pull request of the same task).
TASK_OF = """
SELECT p.pull_id, p.number, coalesce(linked.task_id, named.task_id) AS task_id
FROM pull_requests p
LEFT JOIN tasks linked ON linked.pull_id = p.pull_id
LEFT JOIN tasks named ON NOT p.from_fork AND p.head_branch = 'beacon/' || named.task_id
"""


def _ts() -> sa.DateTime:
    return sa.DateTime(timezone=True)


def upgrade() -> None:
    op.create_table(
        "github_repos",
        sa.Column("repo", sa.Text(), primary_key=True),
        sa.Column("github_id", sa.BigInteger(), nullable=True),
        sa.Column("installed", sa.Boolean(), nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("read_at", _ts(), nullable=True),
    )
    op.create_index("ix_github_repos_github_id", "github_repos", ["github_id"])
    op.create_table(
        "pull_requests",
        sa.Column("pull_id", sa.Text(), primary_key=True),
        sa.Column("repo", sa.Text(), nullable=False),
        sa.Column("number", sa.Integer(), nullable=False),
        sa.Column(
            "project_id",
            sa.Text(),
            sa.ForeignKey(
                "projects.project_id",
                ondelete="SET NULL",
                name="fk_pull_requests_project_id_projects",
            ),
            nullable=True,
        ),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("author", sa.Text(), nullable=True),
        sa.Column("url", sa.Text(), nullable=False),
        sa.Column("state", sa.Text(), nullable=False),
        sa.Column("draft", sa.Boolean(), nullable=False),
        sa.Column("from_fork", sa.Boolean(), nullable=False),
        sa.Column("base_branch", sa.Text(), nullable=False),
        sa.Column("head_branch", sa.Text(), nullable=False),
        sa.Column("head_sha", sa.Text(), nullable=False),
        sa.Column("created_at", _ts(), nullable=False),
        sa.Column("updated_at", _ts(), nullable=False),
        sa.Column("merged_at", _ts(), nullable=True),
        sa.Column("closed_at", _ts(), nullable=True),
        sa.Column("checked_at", _ts(), nullable=False),
        sa.UniqueConstraint("repo", "number", name="uq_pull_requests_repo_number"),
        sa.CheckConstraint(f"state IN {PR_STATES}", name=op.f("ck_pull_requests_state")),
    )
    op.create_index("ix_pull_requests_state_updated", "pull_requests", ["state", "updated_at"])
    op.create_index("ix_pull_requests_project_id", "pull_requests", ["project_id"])
    op.execute(CARRIED)
    op.execute(CARRY_OVER)

    op.add_column("tasks", sa.Column("pull_id", sa.Text(), nullable=True))
    op.create_foreign_key(
        "fk_tasks_pull_id_pull_requests",
        "tasks",
        "pull_requests",
        ["pull_id"],
        ["pull_id"],
        ondelete="SET NULL",
    )
    op.execute(
        "UPDATE tasks t SET pull_id = p.pull_id "
        "FROM carried c JOIN pull_requests p USING (repo, number) "
        "WHERE c.task_id = t.task_id AND c.commit_sha IS NULL"
    )
    op.create_index("uq_tasks_pull_id", "tasks", ["pull_id"], unique=True)

    # The indexes go with their column: made again on the new key.
    op.drop_index("uq_code_reviews_one_pending", table_name="code_reviews")
    for table, index, ordered_by in REVIEW_TABLES:
        op.add_column(table, sa.Column("pull_id", sa.Text(), nullable=True))
        # nosemgrep: sqlalchemy-execute-raw-query -- fixed table names, no input
        op.execute(
            f"UPDATE {table} r SET pull_id = p.pull_id "
            "FROM carried c JOIN pull_requests p USING (repo, number) "
            "WHERE c.task_id = r.task_id AND c.number = r.pr_number "
            "AND c.commit_sha = r.commit_sha"
        )
        op.alter_column(table, "pull_id", nullable=False)
        op.create_foreign_key(
            f"fk_{table}_pull_id_pull_requests",
            table,
            "pull_requests",
            ["pull_id"],
            ["pull_id"],
            ondelete="CASCADE",
        )
        op.drop_index(f"ix_{table}_task_{index}", table_name=table)
        op.create_index(f"ix_{table}_pull_{index}", table, ["pull_id", ordered_by])
        op.drop_column(table, "task_id")
        op.drop_column(table, "pr_number")
    op.create_index(
        "uq_code_reviews_one_pending",
        "code_reviews",
        ["pull_id"],
        unique=True,
        postgresql_where=sa.text("state = 'pending'"),
    )

    # Not known for the reviews already here: it stays NULL.
    op.add_column("code_reviews", sa.Column("base_branch", sa.Text(), nullable=True))

    op.execute("DROP TABLE carried")
    op.drop_index("ix_tasks_pr_sync", table_name="tasks")
    op.drop_constraint(op.f("ck_tasks_pr_state"), "tasks", type_="check")
    for name in ("pr_number", "pr_url", "pr_state", "pr_head_sha"):
        op.drop_column("tasks", name)
    op.alter_column("tasks", "pr_checked_at", new_column_name="pull_searched_at")


def downgrade() -> None:
    op.alter_column("tasks", "pull_searched_at", new_column_name="pr_checked_at")
    for name, type_ in (
        ("pr_number", sa.Integer()),
        ("pr_url", sa.Text()),
        ("pr_state", sa.Text()),
        ("pr_head_sha", sa.Text()),
    ):
        op.add_column("tasks", sa.Column(name, type_, nullable=True))
    op.execute(
        "UPDATE tasks t SET pr_number = p.number, pr_url = nullif(p.url, ''), pr_state = p.state, "
        "pr_head_sha = nullif(p.head_sha, ''), pr_checked_at = p.checked_at "
        "FROM pull_requests p WHERE p.pull_id = t.pull_id"
    )
    op.create_check_constraint(
        op.f("ck_tasks_pr_state"), "tasks", f"pr_state IS NULL OR pr_state IN {PR_STATES}"
    )
    op.create_index(
        "ix_tasks_pr_sync",
        "tasks",
        ["pr_checked_at"],
        postgresql_where=sa.text("work_branch IS NOT NULL"),
    )

    op.drop_column("code_reviews", "base_branch")
    op.drop_index("uq_code_reviews_one_pending", table_name="code_reviews")
    # Two pull requests of one task may each have a review on its way, which
    # the old index (one per task) refuses: the earlier one's submit is given up.
    op.execute(
        "UPDATE code_reviews SET state = 'failed', "
        "error = 'the submit was given up when the database was downgraded' "
        "WHERE state = 'pending' AND pull_id NOT IN "
        "(SELECT pull_id FROM tasks WHERE pull_id IS NOT NULL)"
    )
    # Comments first: they point at the runs and reviews.
    for table, index, ordered_by in reversed(REVIEW_TABLES):
        op.add_column(table, sa.Column("task_id", sa.Text(), nullable=True))
        op.add_column(table, sa.Column("pr_number", sa.Integer(), nullable=True))
        # nosemgrep: sqlalchemy-execute-raw-query -- fixed table names, no input
        op.execute(
            f"UPDATE {table} r SET task_id = o.task_id, pr_number = o.number "
            f"FROM ({TASK_OF}) o WHERE o.pull_id = r.pull_id"
        )
        # nosemgrep: formatted-sql-query, sqlalchemy-execute-raw-query -- constants, no input
        op.execute(f"DELETE FROM {table} WHERE task_id IS NULL")
        op.alter_column(table, "task_id", nullable=False)
        op.alter_column(table, "pr_number", nullable=False)
        op.create_foreign_key(
            f"fk_{table}_task_id_tasks",
            table,
            "tasks",
            ["task_id"],
            ["task_id"],
            ondelete="CASCADE",
        )
        op.drop_index(f"ix_{table}_pull_{index}", table_name=table)
        op.create_index(f"ix_{table}_task_{index}", table, ["task_id", ordered_by])
        op.drop_column(table, "pull_id")
    op.create_index(
        "uq_code_reviews_one_pending",
        "code_reviews",
        ["task_id"],
        unique=True,
        postgresql_where=sa.text("state = 'pending'"),
    )

    op.drop_index("uq_tasks_pull_id", table_name="tasks")
    op.drop_column("tasks", "pull_id")
    op.drop_index("ix_pull_requests_project_id", table_name="pull_requests")
    op.drop_index("ix_pull_requests_state_updated", table_name="pull_requests")
    op.drop_table("pull_requests")
    op.drop_index("ix_github_repos_github_id", table_name="github_repos")
    op.drop_table("github_repos")
