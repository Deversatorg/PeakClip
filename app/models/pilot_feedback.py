"""Private pilot feedback attached to a single finished run."""
from datetime import datetime
import uuid

from sqlalchemy import CheckConstraint, ForeignKey, Index, Integer, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from db import Base
from models.common import UUID_PK, now_column, updated_column, uuid_pk


class PilotFeedback(Base):
    __tablename__ = "pilot_feedback"

    id: Mapped[uuid.UUID] = uuid_pk()
    job_id: Mapped[uuid.UUID] = mapped_column(
        UUID_PK, ForeignKey("jobs.id", ondelete="CASCADE"), nullable=False)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID_PK, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    rating: Mapped[int | None] = mapped_column(Integer)
    note: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = now_column()
    updated_at: Mapped[datetime] = updated_column()

    __table_args__ = (
        UniqueConstraint("job_id", name="uq_pilot_feedback_job"),
        CheckConstraint("rating IS NULL OR rating BETWEEN 1 AND 5",
                        name="ck_pilot_feedback_rating"),
        Index("ix_pilot_feedback_user", "user_id"),
    )
