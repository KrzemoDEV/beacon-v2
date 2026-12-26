"""Cut the shared KB pages again whose chunks belong to another project.

Revision ID: 0048
Revises: 0047
Create Date: 2026-12-26

A shared page whose folder was linked to another project, or to a new project
after its own was deleted, kept the chunks of the old one: only a changed text
moved ``share_updated_at``. The poller now moves it with the project too, but it
does not read an unchanged page again, so the pages that moved before this
version would keep their old chunks. This marks them as changed now:
``embed_enqueue`` scans by ``share_updated_at`` and replaces the chunks.

Only pages with such a chunk are touched, and only one timestamp. Idempotent:
once the chunks are replaced there is nothing left to match.

Text left behind by a deleted project needs no migration: the next poll clears it.

The downgrade has nothing to undo: a re-cut of the same text is harmless.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0048"
down_revision: str | None = "0047"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

RECHUNK_SQL = """
UPDATE kb_pages k SET share_updated_at = now()
WHERE EXISTS (
    SELECT 1 FROM embeddings e
    WHERE e.source_kind = 'kb_page' AND e.source_id = k.path
      AND e.project_id IS DISTINCT FROM k.project_id)
"""


def upgrade() -> None:
    op.execute(RECHUNK_SQL)


def downgrade() -> None:
    pass
