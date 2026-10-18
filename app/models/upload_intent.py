"""Durable accounting records for planned object storage uploads."""
import uuid
from datetime import datetime

from sqlalchemy import BigInteger, DateTime, Index, Text
from sqlalchemy.orm import Mapped, mapped_column

from db import Base
from models.common import UUID_PK, now_column, uuid_pk


class UploadIntent(Base):
    __tablename__ = "upload_intents"

    id: Mapped[uuid.UUID] = uuid_pk()
    batch_id: Mapped[uuid.UUID] = mapped_column(UUID_PK, nullable=False)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID_PK, nullable=False)
    job_id: Mapped[uuid.UUID] = mapped_column(UUID_PK, nullable=False)
    bucket: Mapped[str] = mapped_column(Text, nullable=False)
    # NULL is a legacy reservation whose endpoint cannot be proven. Keep it
    # until an operator reconciles it against the old storage target.
    target_id: Mapped[str | None] = mapped_column(Text)
    storage_key: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    created_at: Mapped[datetime] = now_column()
    last_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    # No foreign keys: intents remain available for reconciliation after the
    # related account or job has been deleted.
    __table_args__ = (
        Index("ix_upload_intents_batch_id", "batch_id"),
        Index("ix_upload_intents_user_id", "user_id"),
    )
