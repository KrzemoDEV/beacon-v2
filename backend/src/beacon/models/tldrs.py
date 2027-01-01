"""Summaries of long texts (docs/summaries.md)."""

from datetime import datetime
from typing import Any

from sqlalchemy import CheckConstraint, Index, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from beacon.db import Base
from beacon.domain.tldrs import TldrKind, TldrStatus
from beacon.models.base import Timestamp, sql_in


class Tldr(Base):
    """The one summary of a text, written over when the text changed.

    ``ref`` points into another table by ``kind``, so it is no foreign key:
    whoever reads a row reads its source again first, and a row whose source is
    gone is never shown (the worker deletes it within the hour, and old rows)."""

    __tablename__ = "tldrs"

    tldr_id: Mapped[str] = mapped_column(Text, primary_key=True)
    kind: Mapped[str] = mapped_column(Text)
    ref: Mapped[str] = mapped_column(Text)
    # SHA-256 of what the model reads (tldr/sources.py): another one now means
    # that the text changed since.
    inputs_sha: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text)
    # The model that writes (or wrote) it.
    model: Mapped[str] = mapped_column(Text)
    # ``tldr.content.TldrContent``, once it is done: a model's words over other
    # people's text, shown as text.
    content: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    error: Mapped[str | None] = mapped_column(Text)
    # When this writing was asked for.
    created_at: Mapped[datetime] = mapped_column(Timestamp)
    started_at: Mapped[datetime | None] = mapped_column(Timestamp)
    # When it was written (or failed).
    finished_at: Mapped[datetime | None] = mapped_column(Timestamp)

    __table_args__ = (
        UniqueConstraint("kind", "ref", name="uq_tldrs_kind_ref"),
        # The clean-up of old rows.
        Index("ix_tldrs_created_at", "created_at"),
        CheckConstraint(f"kind IN {sql_in([k.value for k in TldrKind])}", name="kind"),
        CheckConstraint(f"status IN {sql_in([s.value for s in TldrStatus])}", name="status"),
    )
