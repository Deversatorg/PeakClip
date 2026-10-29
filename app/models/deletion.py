"""Durable file cleanup after a user removes a clip or run from history."""
import uuid
from datetime import datetime

from sqlalchemy import DateTime, Index, String
from sqlalchemy.orm import Mapped, mapped_column

from db import Base
from models.common import JSON_COLUMN, UUID_PK, now_column, uuid_pk


class DeletionTask(Base):
    __tablename__ = "deletion_tasks"

    id: Mapped[uuid.UUID] = uuid_pk()
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    # No foreign keys: the task must survive deletion of the run and account.
    user_id: Mapped[uuid.UUID] = mapped_column(UUID_PK, nullable=False)
    job_id: Mapped[uuid.UUID] = mapped_column(UUID_PK, nullable=False)
    payload: Mapped[dict] = mapped_column(JSON_COLUMN, nullable=False, default=dict)
    created_at: Mapped[datetime] = now_column()
    last_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (Index("ix_deletion_tasks_created_at", "created_at"),)
