"""Durable idempotency receipts for clip extension requests."""
import uuid
from datetime import datetime

from sqlalchemy import ForeignKey, Index, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from db import Base
from models.common import JSON_COLUMN, UUID_PK, now_column, ts_column, uuid_pk


class ExtensionRequest(Base):
    __tablename__ = "extension_requests"

    id: Mapped[uuid.UUID] = uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID_PK, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    extension_id: Mapped[uuid.UUID] = mapped_column(
        UUID_PK, ForeignKey("jobs.id", ondelete="CASCADE"), nullable=False)
    key_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    request_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    status_code: Mapped[int] = mapped_column(Integer, nullable=False, default=202)
    response: Mapped[dict] = mapped_column(JSON_COLUMN, nullable=False)
    created_at: Mapped[datetime] = now_column()
    key_expires_at: Mapped[datetime] = ts_column(nullable=False)

    __table_args__ = (
        Index("uq_extension_requests_user_key", "user_id", "key_hash", unique=True),
        Index("ix_extension_requests_expiry", "key_expires_at"),
    )
