"""Готовый файл прогона: горизонталь, вертикаль, субтитры, график."""
import uuid
from datetime import datetime

from sqlalchemy import BigInteger, Float, ForeignKey, Index, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from db import Base
from models.common import UUID_PK, now_column, ts_column, uuid_pk

# Что именно за файл. Вертикаль — отдельная запись, а не поле у горизонтали:
# она у каждого клипа своя, весит столько же, и удаляться они могут порознь.
KINDS = ("horizontal", "vertical", "subtitle", "plot", "thumb", "words")


class Clip(Base):
    __tablename__ = "clips"

    id: Mapped[uuid.UUID] = uuid_pk()
    job_id: Mapped[uuid.UUID] = mapped_column(
        UUID_PK, ForeignKey("jobs.id", ondelete="CASCADE"), nullable=False)
    # Владелец продублирован из задачи намеренно: проверка прав и уборка по
    # человеку не должны ходить в jobs, а удаление аккаунта — это удаление
    # префикса в хранилище плюс строки по user_id.
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID_PK, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)

    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    # Ключ в бакете: users/<user_id>/runs/<job_id>/<имя файла>. Наружу не
    # отдаётся — по нему выписывается подписанная ссылка на 15 минут.
    storage_key: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    bytes: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)

    title: Mapped[str] = mapped_column(Text, nullable=False, default="")
    candidate_id: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    start_sec: Mapped[float | None] = mapped_column(Float)
    end_sec: Mapped[float | None] = mapped_column(Float)
    duration_sec: Mapped[float | None] = mapped_column(Float)

    created_at: Mapped[datetime] = now_column()
    # Срок хранения: 7 дней по умолчанию, дальше по тарифу. Ночная уборка ходит
    # именно по этому полю, а правило жизненного цикла бакета — страховка на
    # случай, если уборка сломается и никто не заметит.
    expires_at: Mapped[datetime | None] = ts_column()

    job: Mapped["Job"] = relationship(back_populates="clips")  # noqa: F821

    __table_args__ = (
        Index("ix_clips_job_id", "job_id"),
        Index("ix_clips_user_id", "user_id"),
        Index("ix_clips_expires_at", "expires_at"),
    )
