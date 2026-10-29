"""Пользователь и привязанные входы через сторонние сервисы."""
import uuid
from datetime import datetime

from sqlalchemy import ForeignKey, Index, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from db import Base
from models.common import UUID_PK, now_column, ts_column, updated_column, uuid_pk


class User(Base):
    __tablename__ = "users"

    id: Mapped[uuid.UUID] = uuid_pk()

    # Адрес хранится приведённым к нижнему регистру, уникальность — обычным
    # индексом. Расширение citext ради этого не ставится: нормализовать ввод
    # всё равно придётся (Vasya@ и vasya@ — один человек), а раз она есть,
    # второй механизм поверх неё ничего не добавляет.
    email: Mapped[str] = mapped_column(String(320), nullable=False, unique=True)
    password_hash: Mapped[str | None] = mapped_column(Text)
    display_name: Mapped[str] = mapped_column(String(80), nullable=False, default="")

    email_verified_at: Mapped[datetime | None] = ts_column()
    # Согласие с условиями: галочка в форме регистрации уже есть, и её отметка
    # должна где-то храниться, иначе спрашивать было незачем.
    accepted_terms_at: Mapped[datetime | None] = ts_column()
    accepted_terms_version: Mapped[str | None] = mapped_column(String(64))

    role: Mapped[str] = mapped_column(String(16), nullable=False, default="user")
    # Ссылка на таблицу тарифов, а не свободная строка: опечатка в команде
    # выдачи тарифа («por» вместо «pro») тихо оставила бы человека без потолков.
    plan: Mapped[str] = mapped_column(
        String(16), ForeignKey("plans.id"), nullable=False, default="free")

    created_at: Mapped[datetime] = now_column()
    updated_at: Mapped[datetime] = updated_column()
    # Удаление аккаунта оставляет маркер для повторной уборки файлов.
    # Вход и восстановление невозможны; уборку доводит до конца sweeper.
    deleted_at: Mapped[datetime | None] = ts_column()

    sessions: Mapped[list["Session"]] = relationship(  # noqa: F821
        back_populates="user", cascade="all, delete-orphan")
    oauth_accounts: Mapped[list["OAuthAccount"]] = relationship(
        back_populates="user", cascade="all, delete-orphan")

    __table_args__ = (
        # Живых аккаунтов ищут по адресу, удалённых — не ищут вовсе.
        Index("ix_users_email_active", "email", postgresql_where=deleted_at.is_(None)),
    )


class OAuthAccount(Base):
    """Вход через Twitch или Google, привязанный к аккаунту."""
    __tablename__ = "oauth_accounts"

    id: Mapped[uuid.UUID] = uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID_PK, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    provider: Mapped[str] = mapped_column(String(32), nullable=False)
    provider_user_id: Mapped[str] = mapped_column(String(128), nullable=False)
    created_at: Mapped[datetime] = now_column()

    user: Mapped[User] = relationship(back_populates="oauth_accounts")

    __table_args__ = (
        # Один аккаунт площадки — одному человеку. Без этого один и тот же
        # Twitch-аккаунт можно было бы привязать к двум разным профилям.
        UniqueConstraint("provider", "provider_user_id",
                         name="uq_oauth_accounts_provider_user"),
        Index("ix_oauth_accounts_user_id", "user_id"),
    )
