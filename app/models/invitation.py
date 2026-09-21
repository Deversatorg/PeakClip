"""Приглашения для закрытой беты: одноразовые токены со сроком действия."""
import uuid
from datetime import datetime

from sqlalchemy import ForeignKey, Index, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from db import Base
from models.common import UUID_PK, now_column, ts_column, uuid_pk


class Invitation(Base):
    """Одноразовое приглашение для регистрации в закрытой бете."""
    __tablename__ = "invitations"

    id: Mapped[uuid.UUID] = uuid_pk()
    email: Mapped[str] = mapped_column(String(320), nullable=False)
    # sha256 от секретного токена
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)

    created_at: Mapped[datetime] = now_column()
    expires_at: Mapped[datetime] = ts_column(nullable=False)
    used_at: Mapped[datetime | None] = ts_column()
    revoked_at: Mapped[datetime | None] = ts_column()

    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID_PK, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)

    created_by: Mapped["User | None"] = relationship(foreign_keys=[created_by_user_id])  # noqa: F821

    __table_args__ = (
        Index("ix_invitations_email", "email"),
        Index("ix_invitations_expires_at", "expires_at"),
    )
