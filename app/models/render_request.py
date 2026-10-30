"""Durable admission and result for a clip render in the pilot queue."""
import uuid
from datetime import datetime

from sqlalchemy import ForeignKey, Index, String, text
from sqlalchemy.orm import Mapped, mapped_column

from db import Base
from models.common import JSON_COLUMN, UUID_PK, now_column, ts_column, uuid_pk


class RenderRequest(Base):
    __tablename__ = "render_requests"

    id: Mapped[uuid.UUID] = uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID_PK, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    args: Mapped[dict] = mapped_column(JSON_COLUMN, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False,
                                        server_default=text("'pending'"))
    result: Mapped[dict | None] = mapped_column(JSON_COLUMN)
    key_hash: Mapped[str | None] = mapped_column(String(64))
    request_hash: Mapped[str | None] = mapped_column(String(64))
    key_expires_at: Mapped[datetime | None] = ts_column()
    created_at: Mapped[datetime] = now_column()
    started_at: Mapped[datetime | None] = ts_column()
    finished_at: Mapped[datetime | None] = ts_column()

    __table_args__ = (
        Index("uq_render_requests_user_key", "user_id", "key_hash", unique=True,
              postgresql_where=text("key_hash IS NOT NULL")),
        Index("ix_render_requests_user_status", "user_id", "status"),
    )
