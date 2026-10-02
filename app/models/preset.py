"""Сохранённый набор параметров запуска."""
import uuid
from datetime import datetime

from sqlalchemy import Boolean, ForeignKey, Index, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from db import Base
from models.common import JSON_COLUMN, UUID_PK, now_column, updated_column, uuid_pk


class Preset(Base):
    """Вкладка пресетов в профиле уже написана и ждёт именно этого.

    Поля параметров названы как в JobRequest (snake_case) и уходят в
    POST /api/jobs без переименований — так задумано ещё в моках интерфейса.
    """
    __tablename__ = "presets"

    id: Mapped[uuid.UUID] = uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID_PK, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)

    name: Mapped[str] = mapped_column(String(80), nullable=False)
    params: Mapped[dict] = mapped_column(JSON_COLUMN, nullable=False, default=dict)
    is_default: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    used_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    created_at: Mapped[datetime] = now_column()
    updated_at: Mapped[datetime] = updated_column()

    __table_args__ = (
        Index("ix_presets_user_id", "user_id"),
        # Пресет по умолчанию — ровно один на человека. «По умолчанию» во
        # множественном числе не имеет смысла, и ловить это в коде поздно.
        Index("uq_presets_one_default_per_user", "user_id", unique=True,
              postgresql_where="is_default"),
    )
