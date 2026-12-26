"""Reviews run on the operator's machines, with findings and a brief.

Revision ID: 0051
Revises: 0050
Create Date: 2026-12-26

Until now a review model behind an API read a pull request file by file and
drafted line comments. Now a run is one reviewer with the whole repository, on
a machine whose agent takes ``review_pull`` (docs/github.md):

* ``review_runs`` gains the base branch, where it runs and what the machine reported, and loses
  what only the file-by-file steps needed (their count, plan, summary, verdict
  and tallies);
* ``review_findings`` holds what a run found, each open or dismissed;
* ``pull_briefs`` holds what a reviewer is told beforehand, one per head
  commit and base branch.

**What is kept.** Every old run stays as history: its model, commit, status,
error and dates, with ``brief`` NULL to tell it apart. One that was still open
is failed, since nothing will finish it. Submitted comments stay. A draft the
old model wrote is discarded, unless the operator edited it: then it is theirs.
The model's quote and title of a comment go, and so does the ``reviewer`` role
of Settings -> AI, whose model nothing asks any more.

**Downgrade.** The old columns come back empty; findings and briefs are dropped,
and a run still open is failed.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0051"
down_revision: str | None = "0050"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OPEN = "status IN ('queued', 'running')"
VERDICTS = "('merge', 'changes', 'unclear')"


def _ts() -> sa.DateTime:
    return sa.DateTime(timezone=True)


def _fail_open_runs(reason: str) -> None:
    op.execute(
        sa.text(
            "UPDATE review_runs SET status = 'failed', finished_at = now(), error = :reason "
            "WHERE status IN ('queued', 'running')"
        ).bindparams(reason=reason)
    )


def upgrade() -> None:
    _fail_open_runs("Beacon was updated while this review was open; start a new one")
    op.execute(
        "DELETE FROM jobs WHERE kind = 'review_model_run' "
        "AND finished_at IS NULL AND failed_at IS NULL"
    )
    # An edit moves updated_at.
    op.execute(
        "UPDATE review_comments SET state = 'discarded', updated_at = now() "
        "WHERE state = 'draft' AND author_kind = 'reviewer_model' AND updated_at = created_at"
    )
    op.execute(
        "UPDATE review_comments SET author_kind = 'human' "
        "WHERE state = 'draft' AND author_kind = 'reviewer_model'"
    )
    op.execute("DELETE FROM ai_roles WHERE role_id = 'reviewer'")

    op.drop_constraint(op.f("ck_review_comments_title_length"), "review_comments", type_="check")
    for name in ("run_id", "evidence", "title"):
        op.drop_column("review_comments", name)
    op.drop_constraint(op.f("ck_review_runs_verdict"), "review_runs", type_="check")
    for name in (
        "summary",
        "verdict",
        "comment_count",
        "units_total",
        "units_done",
        "plan",
        "unverified_count",
        "repeat_count",
    ):
        op.drop_column("review_runs", name)

    for column in (
        sa.Column("brief", sa.Text(), nullable=True),
        # Not known for the runs already here: it stays NULL.
        sa.Column("base_branch", sa.Text(), nullable=True),
        sa.Column(
            "machine_id",
            sa.Text(),
            sa.ForeignKey(
                "machines.machine_id",
                ondelete="SET NULL",
                name="fk_review_runs_machine_id_machines",
            ),
            nullable=True,
        ),
        sa.Column(
            "action_id",
            sa.Text(),
            sa.ForeignKey(
                "agent_actions.action_id",
                ondelete="SET NULL",
                name="fk_review_runs_action_id_agent_actions",
            ),
            nullable=True,
        ),
        sa.Column("deadline_at", _ts(), nullable=True),
        sa.Column("refused_at", _ts(), nullable=True),
        sa.Column("result_digest", sa.Text(), nullable=True),
        sa.Column("seconds", sa.Integer(), nullable=True),
        sa.Column("cost_usd", sa.Float(), nullable=True),
        sa.Column("tokens", postgresql.JSONB(), nullable=True),
        sa.Column("tool_calls", sa.Integer(), nullable=True),
        sa.Column("blocked_calls", sa.Integer(), nullable=True),
    ):
        op.add_column("review_runs", column)
    op.create_check_constraint(
        op.f("ck_review_runs_brief"),
        "review_runs",
        "brief IS NULL OR brief IN ('without', 'waiting', 'with', 'missing')",
    )
    op.create_index(
        "ix_review_runs_open", "review_runs", ["created_at"], postgresql_where=sa.text(OPEN)
    )

    op.create_table(
        "review_findings",
        sa.Column("finding_id", sa.Text(), primary_key=True),
        sa.Column(
            "run_id",
            sa.Text(),
            sa.ForeignKey(
                "review_runs.run_id",
                ondelete="CASCADE",
                name="fk_review_findings_run_id_review_runs",
            ),
            nullable=False,
        ),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("severity", sa.Text(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("file", sa.Text(), nullable=False),
        sa.Column("line", sa.Integer(), nullable=False),
        sa.Column("failure", sa.Text(), nullable=False),
        sa.Column("state", sa.Text(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("dismissed_at", _ts(), nullable=True),
        sa.Column(
            "review_id",
            sa.Text(),
            sa.ForeignKey(
                "code_reviews.review_id",
                ondelete="SET NULL",
                name="fk_review_findings_review_id_code_reviews",
            ),
            nullable=True,
        ),
        sa.CheckConstraint(
            "severity IN ('high', 'medium', 'low')", name=op.f("ck_review_findings_severity")
        ),
        sa.CheckConstraint("state IN ('open', 'dismissed')", name=op.f("ck_review_findings_state")),
    )
    op.create_index("ix_review_findings_run_id", "review_findings", ["run_id"])
    op.create_table(
        "pull_briefs",
        sa.Column(
            "pull_id",
            sa.Text(),
            sa.ForeignKey(
                "pull_requests.pull_id",
                ondelete="CASCADE",
                name="fk_pull_briefs_pull_id_pull_requests",
            ),
            primary_key=True,
        ),
        sa.Column("commit_sha", sa.Text(), primary_key=True),
        sa.Column("base_branch", sa.Text(), primary_key=True),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("model", sa.Text(), nullable=False),
        sa.Column("content", postgresql.JSONB(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("created_at", _ts(), nullable=False),
        sa.Column("finished_at", _ts(), nullable=True),
        sa.CheckConstraint(
            "status IN ('open', 'done', 'failed')", name=op.f("ck_pull_briefs_status")
        ),
    )


def downgrade() -> None:
    _fail_open_runs("Beacon was set back to an older version while this review was open")
    op.drop_table("pull_briefs")
    op.drop_table("review_findings")
    op.drop_index("ix_review_runs_open", table_name="review_runs")
    op.drop_constraint(op.f("ck_review_runs_brief"), "review_runs", type_="check")
    for name in (
        "brief",
        "base_branch",
        "machine_id",
        "action_id",
        "deadline_at",
        "refused_at",
        "result_digest",
        "seconds",
        "cost_usd",
        "tokens",
        "tool_calls",
        "blocked_calls",
    ):
        op.drop_column("review_runs", name)

    counts = ("comment_count", "units_done", "unverified_count", "repeat_count")
    for column in (
        sa.Column("summary", sa.Text(), nullable=True),
        sa.Column("verdict", sa.Text(), nullable=True),
        sa.Column("units_total", sa.Integer(), nullable=True),
        sa.Column("plan", postgresql.JSONB(), nullable=True),
        *(
            sa.Column(name, sa.Integer(), nullable=False, server_default=sa.text("0"))
            for name in counts
        ),
    ):
        op.add_column("review_runs", column)
    op.create_check_constraint(
        op.f("ck_review_runs_verdict"),
        "review_runs",
        f"verdict IS NULL OR verdict IN {VERDICTS}",
    )
    op.add_column("review_comments", sa.Column("evidence", sa.Text(), nullable=True))
    op.add_column("review_comments", sa.Column("title", sa.Text(), nullable=True))
    op.create_check_constraint(
        op.f("ck_review_comments_title_length"),
        "review_comments",
        "title IS NULL OR char_length(title) BETWEEN 1 AND 80",
    )
    op.add_column(
        "review_comments",
        sa.Column(
            "run_id",
            sa.Text(),
            sa.ForeignKey(
                "review_runs.run_id",
                ondelete="SET NULL",
                name="fk_review_comments_run_id_review_runs",
            ),
            nullable=True,
        ),
    )
