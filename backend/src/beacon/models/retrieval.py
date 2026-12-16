"""Retrieval: the embedded chunks and the scan cursors that feed them."""

from datetime import datetime

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Computed,
    ForeignKey,
    Identity,
    Index,
    Integer,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import TSVECTOR
from sqlalchemy.orm import Mapped, mapped_column

from beacon.db import Base
from beacon.models.base import Timestamp, sql_in

EMBED_DIMENSIONS = 1024
EMBED_SOURCE_KINDS = ["transcript_window", "task_result", "chat_summary", "ledger_entry", "kb_page"]
EMBED_TSV_SQL = "to_tsvector('simple'::regconfig, content)"


class Embedding(Base):
    """One chunk of past work, for ``search_history``: its text, its
    full-text vector (computed by Postgres) and, once the worker got to it,
    its embedding. ``embedding IS NULL`` is the backlog."""

    __tablename__ = "embeddings"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    source_kind: Mapped[str] = mapped_column(Text)
    # The event, task, conversation or ledger entry it was cut from.
    source_id: Mapped[str] = mapped_column(Text)
    chunk_no: Mapped[int] = mapped_column(Integer)
    project_id: Mapped[str | None] = mapped_column(
        Text, ForeignKey("projects.project_id", ondelete="SET NULL")
    )
    session_id: Mapped[str | None] = mapped_column(Text)
    # A ledger entry's visibility (re-checked at search time); NULL otherwise.
    visibility: Mapped[str | None] = mapped_column(Text)
    content: Mapped[str] = mapped_column(Text)
    content_sha256: Mapped[str] = mapped_column(Text)
    content_tsv: Mapped[str | None] = mapped_column(
        TSVECTOR, Computed(EMBED_TSV_SQL, persisted=True)
    )
    embedding: Mapped[list[float] | None] = mapped_column(Vector(EMBED_DIMENSIONS))
    embed_model: Mapped[str | None] = mapped_column(Text)
    # When the source happened (the event, the task's last change, ...).
    source_at: Mapped[datetime] = mapped_column(Timestamp)
    created_at: Mapped[datetime] = mapped_column(Timestamp)
    embedded_at: Mapped[datetime | None] = mapped_column(Timestamp)

    __table_args__ = (
        # The same text of the same kind is embedded once: overlapping
        # transcript windows sent by successive events collapse here.
        UniqueConstraint("source_kind", "content_sha256", name="uq_embeddings_source_kind"),
        CheckConstraint(f"source_kind IN {sql_in(EMBED_SOURCE_KINDS)}", name="source_kind"),
        Index(
            "ix_embeddings_vector",
            "embedding",
            postgresql_using="hnsw",
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
        Index("ix_embeddings_tsv", "content_tsv", postgresql_using="gin"),
        Index("ix_embeddings_backlog", "id", postgresql_where=text("embedding IS NULL")),
        Index("ix_embeddings_source", "source_kind", "source_id"),
        # The panel's per-project counts and chunk list (migration 0023).
        Index("ix_embeddings_project_kind", "project_id", "source_kind"),
    )


class EmbedCursor(Base):
    """How far ``embed_enqueue`` has scanned one source."""

    __tablename__ = "embed_cursors"

    source_kind: Mapped[str] = mapped_column(Text, primary_key=True)
    last_seen_at: Mapped[datetime] = mapped_column(Timestamp)
    updated_at: Mapped[datetime] = mapped_column(Timestamp)

    __table_args__ = (
        CheckConstraint(f"source_kind IN {sql_in(EMBED_SOURCE_KINDS)}", name="source_kind"),
    )
