"""Задача нарезки: то, что сейчас живёт в словаре в памяти процесса."""
import uuid
from datetime import datetime

from sqlalchemy import Boolean, ForeignKey, Index, String, Text, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from db import Base
from models.common import JSON_COLUMN, UUID_PK, now_column, ts_column, uuid_pk

# queued — принята и стоит в очереди, running — воркер взял,
# done/error/cancelled — закончилась. Проверка значений появится вместе с
# очередью (этап 3): пока писать сюда некому, и ограничение защищало бы пустую
# таблицу от несуществующего кода.
STATUSES = ("queued", "running", "done", "error", "cancelled")


class Job(Base):
    __tablename__ = "jobs"

    id: Mapped[uuid.UUID] = uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID_PK, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)

    status: Mapped[str] = mapped_column(String(16), nullable=False, default="queued")
    platform: Mapped[str] = mapped_column(String(16), nullable=False)
    source_url: Mapped[str] = mapped_column(Text, nullable=False)
    vod_id: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    # Название стрима: раньше оно было именем папки с результатом, а с этапа 3
    # папка называется идентификатором задачи, и название живёт здесь.
    title: Mapped[str] = mapped_column(Text, nullable=False, default="")

    # Повторяет JobRequest целиком. Раскладывать по колонкам сейчас — значит
    # писать миграцию на каждую новую ручку формы, а их всё ещё прибавляется;
    # проверяет содержимое всё равно pydantic.
    params: Mapped[dict] = mapped_column(JSON_COLUMN, nullable=False, default=dict)
    progress: Mapped[dict | None] = mapped_column(JSON_COLUMN)
    # Что вернул пайплайн: список клипов со ссылками, найденные моменты,
    # слепое сравнение, причина деградации. Раньше всё это лежало в словаре в
    # памяти веб-процесса и умирало вместе с ним.
    #
    # Одним полем, а не колонками: набор полей ответа меняется вместе с
    # пайплайном, и раскладывать его — значит писать миграцию на каждую
    # правку. Клипы переедут в таблицу `clips` на этапе 4, когда у них
    # появятся ключи в хранилище и срок жизни.
    result: Mapped[dict | None] = mapped_column(JSON_COLUMN)
    # Оценка слепого сравнения уже отправлена: до этого раскрывать, где чей
    # набор, нельзя.
    feedback_submitted: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false"))
    # Разбивка по стадиям из timings.py: сейчас она печатается в отчёт и
    # умирает вместе с прогоном (этап 7).
    timings: Mapped[dict | None] = mapped_column(JSON_COLUMN)

    error: Mapped[str] = mapped_column(Text, nullable=False, default="")
    worker: Mapped[str] = mapped_column(String(64), nullable=False, default="")

    queued_at: Mapped[datetime] = now_column()
    started_at: Mapped[datetime | None] = ts_column()
    finished_at: Mapped[datetime | None] = ts_column()
    # Стук воркера. Без него убитый воркер оставит вечно «идущие» прогоны,
    # которые никто не закроет.
    heartbeat_at: Mapped[datetime | None] = ts_column()

    clips: Mapped[list["Clip"]] = relationship(  # noqa: F821
        back_populates="job", cascade="all, delete-orphan")

    __table_args__ = (
        # История прогонов в профиле: свои задачи, свежие сверху.
        Index("ix_jobs_user_queued", "user_id", "queued_at"),
        # Один активный прогон на пользователя держит не проверка в коде, а
        # этот индекс: два запроса в одну секунду проверку обойдут, а
        # уникальность — нет. Обработчик превращает нарушение в понятный 409.
        Index("uq_jobs_one_active_per_user", "user_id", unique=True,
              postgresql_where="status IN ('queued', 'running')"),
        # Очередь и сборщик зависших ходят по статусу.
        Index("ix_jobs_status", "status"),
    )
