"""Сессии входа и одноразовые токены писем."""
import uuid
from datetime import datetime

from sqlalchemy import ForeignKey, Index, String
from sqlalchemy.dialects.postgresql import INET
from sqlalchemy.orm import Mapped, mapped_column, relationship

from db import Base
from models.common import UUID_PK, now_column, ts_column, uuid_pk


class Session(Base):
    """Одна сессия — одно устройство.

    В базе лежит не токен, а его sha256: для сверки хеша достаточно, а для
    предъявления — нет. Утёкший дамп не должен давать вход.
    """
    __tablename__ = "sessions"

    id: Mapped[uuid.UUID] = uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID_PK, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)

    user_agent: Mapped[str] = mapped_column(String(400), nullable=False, default="")
    ip: Mapped[str | None] = mapped_column(INET)

    created_at: Mapped[datetime] = now_column()
    # Продление скользящее, но запись — не чаще раза в сутки: иначе опрос
    # прогресса раз в 1.2 с превратится в запись в базу с той же частотой.
    last_seen_at: Mapped[datetime] = now_column()
    expires_at: Mapped[datetime] = ts_column(nullable=False)
    # Browser persistence is a client-side choice. The existing configured
    # server-side idle expiry remains the limit for both kinds of session; keep
    # this policy here so sliding renewals do not make session cookies durable.
    # Existing rows default to True to preserve their 30-day cookie behavior.
    remember_me: Mapped[bool] = mapped_column(nullable=False, default=True, server_default="true")
    # Выход гасит куки И помечает строку. Без второго выход на украденном
    # устройстве не даёт ничего.
    revoked_at: Mapped[datetime | None] = ts_column()

    user: Mapped["User"] = relationship(back_populates="sessions")  # noqa: F821

    __table_args__ = (
        Index("ix_sessions_user_id", "user_id"),
        # Уборка просроченных ходит по этому полю.
        Index("ix_sessions_expires_at", "expires_at"),
    )


class EmailToken(Base):
    """Подтверждение адреса и сброс пароля: одноразовые, живут хешем."""
    __tablename__ = "email_tokens"

    id: Mapped[uuid.UUID] = uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID_PK, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    # verify — подтверждение адреса, reset — сброс пароля.
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)

    created_at: Mapped[datetime] = now_column()
    expires_at: Mapped[datetime] = ts_column(nullable=False)
    used_at: Mapped[datetime | None] = ts_column()

    __table_args__ = (
        Index("ix_email_tokens_user_id", "user_id"),
    )
