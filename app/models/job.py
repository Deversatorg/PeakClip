"""Задача нарезки: то, что сейчас живёт в словаре в памяти процесса."""
import uuid
from datetime import datetime

from sqlalchemy import Boolean, CheckConstraint, Float, ForeignKey, Index, String, Text, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from db import Base
from models.common import JSON_COLUMN, UUID_PK, now_column, ts_column, uuid_pk

# queued — принята и стоит в очереди, running — GPU воркер взял,
# publishing — рендер завершён, но файлы ещё доставляются в хранилище;
# done/error/cancelled — закончилась. Проверка значений появится вместе с
# очередью (этап 3): пока писать сюда некому, и ограничение защищало бы пустую
# таблицу от несуществующего кода.
STATUSES = ("queued", "running", "publishing", "done", "error", "cancelled")

# run — прогон; extend — дорезка: новые клипы к готовому прогону и замена
# клипов в нём (план управления клипами, 2026-10-04). Дорезка — та же задача
# той же очереди, но у человека в истории её нет: её клипы живут в прогоне.
KINDS = ("run", "extend", "stream")


class Job(Base):
    __tablename__ = "jobs"

    id: Mapped[uuid.UUID] = uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID_PK, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)

    status: Mapped[str] = mapped_column(String(16), nullable=False, default="queued")
    # Expiry workers claim a run before deleting its files. The token and lease
    # make that claim recoverable if the cleaner exits mid-operation.
    retention_state: Mapped[str] = mapped_column(
        String(16), nullable=False, default="live", server_default=text("'live'"))
    retention_claim_token: Mapped[uuid.UUID | None] = mapped_column(UUID_PK)
    retention_claim_until: Mapped[datetime | None] = ts_column()
    # server_default — как у error_kind: колонка добавлена к таблице, где уже
    # лежат прогоны, и модель обязана говорить то же, что миграция.
    kind: Mapped[str] = mapped_column(String(16), nullable=False, default="run",
                                      server_default=text("'run'"))
    # Прогон, к которому относится дорезка. Удалён прогон — удалены и дорезки:
    # им некуда класть клипы.
    parent_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID_PK, ForeignKey("jobs.id", ondelete="CASCADE"))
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
    # One accepted launch and its idempotency key commit together. Keeping the
    # hashes on the Job makes a lost API reply recoverable even if Redis loses
    # its state. Expired keys are cleared without deleting job history.
    idempotency_key_hash: Mapped[str | None] = mapped_column(String(64))
    idempotency_request_hash: Mapped[str | None] = mapped_column(String(64))
    idempotency_expires_at: Mapped[datetime | None] = ts_column()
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
    # Отметки человека в истории (план 2026-10-05): когда нарезку закрепили
    # наверху списка и какие клипы он отметил звездой (ключи
    # jobs/clip_files.clip_key). Не в `result`: его целиком переписывают
    # нарезка, дорезка и перерисовка, и отметка пропала бы при первой правке.
    pinned_at: Mapped[datetime | None] = ts_column()
    favorite_clips: Mapped[list] = mapped_column(
        JSON_COLUMN, nullable=False, default=list, server_default=text("'[]'::jsonb"))
    # Разбивка по стадиям из timings.py: сейчас она печатается в отчёт и
    # умирает вместе с прогоном (этап 7).
    timings: Mapped[dict | None] = mapped_column(JSON_COLUMN)
    # Чем прогон обходился на самом деле: каким кодировщиком кодировал, было ли
    # распознавание речи, чем ранжировал, почему сработал хуже обычного.
    #
    # Это ответ на тихие деградации (7.5 плана): без видеокарты прогон не
    # падает, а кодирует процессором — втрое медленнее и молча. Узнать об этом
    # по журналу нельзя, а по такому полю метрика считается одним запросом.
    facts: Mapped[dict | None] = mapped_column(JSON_COLUMN)

    # Ошибка разведена на две части намеренно (7.3 плана).
    #
    # `error` уходит человеку на страницу — короткая причина без внутренних
    # путей сервера. `error_kind` — класс исключения: по нему падения
    # группируются в метриках, потому что «CalledProcessError» это одна беда,
    # а «MemoryError» совсем другая. `error_detail` — полный стек, он не
    # выходит за пределы базы и журнала: внешнего трекера ошибок у сервиса
    # нет намеренно (решение 2026-09-20), и подробности живут здесь.
    error: Mapped[str] = mapped_column(Text, nullable=False, default="")
    # server_default — не украшение: обе колонки добавлены к таблице, в которой
    # уже лежат прогоны, и без умолчания на стороне базы миграция не смогла бы
    # сделать их обязательными. Модель обязана говорить то же самое, иначе
    # `alembic check` при каждом выкате будет требовать несуществующую ревизию.
    error_kind: Mapped[str] = mapped_column(String(64), nullable=False, default="",
                                            server_default=text("''"))
    error_detail: Mapped[str] = mapped_column(Text, nullable=False, default="",
                                              server_default=text("''"))
    worker: Mapped[str] = mapped_column(String(64), nullable=False, default="")

    queued_at: Mapped[datetime] = now_column()
    started_at: Mapped[datetime | None] = ts_column()
    finished_at: Mapped[datetime | None] = ts_column()
    # Стук воркера. Без него убитый воркер оставит вечно «идущие» прогоны,
    # которые никто не закроет.
    heartbeat_at: Mapped[datetime | None] = ts_column()
    # The GPU slot ends before asynchronous S3 publication. Keep its actual
    # duration for quota recovery; finished_at may be much later.
    render_finished_at: Mapped[datetime | None] = ts_column()
    render_seconds: Mapped[float | None] = mapped_column(Float)
    # Private handoff: final pipeline payload and intended terminal outcome.
    # It is never returned to an API client before publication completes.
    publication_data: Mapped[dict | None] = mapped_column(JSON_COLUMN)

    clips: Mapped[list["Clip"]] = relationship(  # noqa: F821
        back_populates="job", cascade="all, delete-orphan")

    __table_args__ = (
        CheckConstraint("kind IN ('run', 'extend', 'stream')", name="kind"),
        # История прогонов в профиле: свои задачи, свежие сверху.
        Index("ix_jobs_user_queued", "user_id", "queued_at"),
        # Один активный прогон на пользователя держит не проверка в коде, а
        # этот индекс: два запроса в одну секунду проверку обойдут, а
        # уникальность — нет. Обработчик превращает нарушение в понятный 409.
        Index("uq_jobs_one_active_per_user", "user_id", unique=True,
              postgresql_where="status IN ('queued', 'running', 'publishing')"),
        Index("uq_jobs_user_idempotency_key", "user_id", "idempotency_key_hash",
              unique=True, postgresql_where="idempotency_key_hash IS NOT NULL"),
        # Очередь и сборщик зависших ходят по статусу.
        Index("ix_jobs_status", "status"),
        # Дорезки прогона: активная — чтобы дописывать в неё операции,
        # последняя — для ответа страницы.
        Index("ix_jobs_parent_id", "parent_id"),
    )
