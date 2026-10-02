"""Расход: сколько минут исходного видео человек отдал в обработку."""
import uuid
from datetime import datetime

from sqlalchemy import BigInteger, Float, ForeignKey, Index, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from db import Base
from models.common import UUID_PK, now_column, uuid_pk


class UsageEvent(Base):
    """Одна запись на прогон.

    Считается минутами исходного видео, а не клипами: пять клипов из
    трёхчасового стрима стоят втрое дороже пяти из часового, потому что скан
    чата и поиск моментов идут по всей записи.

    `gpu_seconds` пишется рядом не для счёта, а для сверки: через месяц по нему
    будет видно, совпадает ли то, за что мы берём, с тем, что мы тратим.
    """
    __tablename__ = "usage_events"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID_PK, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    job_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID_PK, ForeignKey("jobs.id", ondelete="SET NULL"))

    source_minutes: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    clips: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    gpu_seconds: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)

    # Календарный месяц UTC в виде «2026-09». Скользящее окно честнее, но
    # объяснить его в интерфейсе заметно труднее, а остаток человек должен
    # понимать без документации.
    period: Mapped[str] = mapped_column(String(7), nullable=False)
    # reserved — место под прогон занято на старте, final — заменено фактом,
    # released — возвращено (авария сервиса), unmetered — прогон в режиме
    # разработчика: записан для замеров, в остаток не входит.
    kind: Mapped[str] = mapped_column(String(16), nullable=False, default="final")

    created_at: Mapped[datetime] = now_column()

    __table_args__ = (
        # Остаток за месяц считается ровно этим срезом.
        Index("ix_usage_events_user_period", "user_id", "period"),
        # Одна запись на прогон — уникальным индексом, а не договорённостью:
        # повторный резерв того же прогона (воркер перезапустили посреди задачи)
        # иначе списал бы минуты дважды.
        Index("uq_usage_events_job_id", "job_id", unique=True),
    )
