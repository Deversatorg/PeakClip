"""Durable, retryable handoff of a finished local clip to object storage."""
import uuid
from datetime import datetime

from sqlalchemy import ForeignKey, Index, Integer, String, Text, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column

from db import Base
from models.common import JSON_COLUMN, UUID_PK, now_column, ts_column, uuid_pk


class PublicationItem(Base):
    __tablename__ = "publication_items"

    id: Mapped[uuid.UUID] = uuid_pk()
    job_id: Mapped[uuid.UUID] = mapped_column(
        UUID_PK, ForeignKey("jobs.id", ondelete="CASCADE"), nullable=False)
    moment_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID_PK, ForeignKey("stream_moments.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(16), nullable=False)  # clip or plot
    ordinal: Mapped[int] = mapped_column(Integer, nullable=False)
    source_name: Mapped[str] = mapped_column(Text, nullable=False)
    uid: Mapped[str | None] = mapped_column(String(32))
    record: Mapped[dict] = mapped_column(JSON_COLUMN, nullable=False)
    state: Mapped[str] = mapped_column(
        String(16), nullable=False, default="pending", server_default=text("'pending'"))
    files: Mapped[dict | None] = mapped_column(JSON_COLUMN)
    attempts: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0"))
    next_attempt_at: Mapped[datetime | None] = ts_column()
    claim_token: Mapped[uuid.UUID | None] = mapped_column(UUID_PK)
    claim_until: Mapped[datetime | None] = ts_column()
    error_kind: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = now_column()

    __table_args__ = (
        Index("uq_publication_items_moment_id", "moment_id", unique=True,
              postgresql_where=text("moment_id IS NOT NULL")),
        UniqueConstraint("job_id", "kind", "ordinal",
                         name="uq_publication_items_job_kind_ordinal"),
        UniqueConstraint("job_id", "kind", "source_name",
                         name="uq_publication_items_job_kind_source"),
        Index("ix_publication_items_due", "state", "next_attempt_at", "claim_until"),
        Index("ix_publication_items_job_state", "job_id", "state"),
    )
