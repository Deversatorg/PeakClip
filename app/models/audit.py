"""Что и кем было сделано: вход, смена пароля, удаление аккаунта, выдача прав."""
import uuid
from datetime import datetime

from sqlalchemy import BigInteger, ForeignKey, Index, String
from sqlalchemy.dialects.postgresql import INET
from sqlalchemy.orm import Mapped, mapped_column

from db import Base
from models.common import JSON_COLUMN, UUID_PK, now_column


class AuditLog(Base):
    """Отдельно от журнала приложения, и это не дублирование.

    Журнал приложения вращается по размеру и нужен разработчику; здесь —
    события действий аккаунта. В публичном пилоте они удаляются через
    настроенные 90 суток. Пишутся редко, читаются руками.

    Пользователь — с `SET NULL`: запись о том, что аккаунт удалён, не должна
    исчезать вместе с аккаунтом.
    """
    __tablename__ = "audit_log"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID_PK, ForeignKey("users.id", ondelete="SET NULL"))

    action: Mapped[str] = mapped_column(String(64), nullable=False)
    # Подробности действия. Токенов, паролей и подписанных ссылок здесь быть не
    # должно: это хранилище надолго.
    meta: Mapped[dict] = mapped_column(JSON_COLUMN, nullable=False, default=dict)
    ip: Mapped[str | None] = mapped_column(INET)

    created_at: Mapped[datetime] = now_column()

    __table_args__ = (
        Index("ix_audit_log_user_id", "user_id"),
        Index("ix_audit_log_action_created", "action", "created_at"),
    )
