"""Что человек думает о клипе: оценка и неявные сигналы — скачал, удалил.

Ради этого затевалась закрытая бета (2026-10-16): понять, какие клипы люди
реально берут, и собрать разметку для ранжирования. Модель пока не обгоняет
выдачу по чату, и учить её дальше нечем: оценка была только в лаборатории, и
ставил её один человек под именем «local-user».

Прогон здесь — идентификатор БЕЗ внешнего ключа, и это намеренно. Удалить
нарезку из истории можно в два нажатия, «Очистить историю» — в три, и
каскад унёс бы вместе с ней оценки и удаления — то есть ровно разметку, ради
которой бета идёт. Человек же — обычный внешний ключ с каскадом: это его
данные, и уходят они вместе с ним.

Каждая строка несёт снимок момента (`moment`, 2026-10-18), снятый в минуту
оценки или сигнала: признаки кандидата, параметры прогона, версия клипа и
место в выдаче (jobs/clip_feedback.snapshot). Без него оценка — только
ссылки, и признаки пришлось бы искать потом: в результате прогона, который
уходит с удалением нарезки, или в лабораторной базе воркера, которая на
другой машине или в cache без резервной копии. Со снимком строка — готовая
запись датасета, и выгрузка для обучения (jobs/beta_export.py) берёт всё
отсюда.
"""
import uuid
from datetime import datetime

from sqlalchemy import (BigInteger, CheckConstraint, ForeignKey, Index, SmallInteger, String,
                        Text, UniqueConstraint)
from sqlalchemy.orm import Mapped, mapped_column

from db import Base
from models.common import JSON_COLUMN, UUID_PK, now_column, updated_column, uuid_pk

# Оценка — шкала 0–3, как в лаборатории (frontend/src/clipGrades.js), с одним
# отличием: 0 здесь не «мимо», а сломанный клип — нет звука, плохая картинка,
# звук не совпадает с картинкой. О моменте такой клип не говорит ничего, и в
# обучение он не идёт; 1–3 — слабый, хороший, очень сильный — ложатся в
# датасет той же цифрой (jobs/beta_export.py). Решение 2026-10-18: прежние
# «беру / так себе / мимо» не отличали сломанный файл от слабого момента.
GRADES = (0, 1, 2, 3)

# Что не так — по желанию и сколько угодно сразу, у каждой нижней ступени
# своё: у сломанного клипа — что сломано, у слабого — что с ним не так. У
# хорошего и сильного «что не так» — странный вопрос. Порядок — как на экране.
BROKEN_REASONS = ("no_audio", "bad_video", "desync")
WEAK_REASONS = ("wrong_moment", "cut_start", "cut_end", "bad_frame", "subtitles", "title")
REASONS = BROKEN_REASONS + WEAK_REASONS
REASONS_BY_GRADE = {0: BROKEN_REASONS, 1: WEAK_REASONS}

# Неявные сигналы. Скачал — значит взял; удалил — значит не взял, даже если
# оценку так и не поставил.
EVENT_KINDS = ("download", "delete")


class ClipRating(Base):
    """Оценка клипа: одна у человека на клип, последняя побеждает."""
    __tablename__ = "clip_ratings"

    id: Mapped[uuid.UUID] = uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID_PK, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    # Без внешнего ключа — см. docstring модуля.
    job_id: Mapped[uuid.UUID] = mapped_column(UUID_PK, nullable=False)
    # Ключ клипа в наборе прогона (jobs/clip_files.clip_key): uid, у старых
    # прогонов — имя файла.
    clip_key: Mapped[str] = mapped_column(Text, nullable=False)
    # Момент и рецепт нарезки (clip_contract.clip_version): по моменту
    # разметка ложится на признаки кандидата. Рецепт прожиг и
    # перекадрирование не меняют; версия, которую видели, и что в неё вшито —
    # в снимке (moment["version"], с 2026-10-19), и причина «плохой кадр»
    # ложится на неё.
    candidate_id: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    version_id: Mapped[str] = mapped_column(String(64), nullable=False, default="")

    grade: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    reasons: Mapped[list] = mapped_column(JSON_COLUMN, nullable=False, default=list)
    note: Mapped[str] = mapped_column(Text, nullable=False, default="")
    # Снимок момента — см. docstring модуля. Обновляется вместе с оценкой: она
    # про ту версию клипа, которую человек видел последней. Грузится только по
    # требованию: истории он не нужен, а весит килобайты на строку.
    moment: Mapped[dict | None] = mapped_column(JSON_COLUMN, deferred=True)

    created_at: Mapped[datetime] = now_column()
    updated_at: Mapped[datetime] = updated_column()

    __table_args__ = (
        # Одна оценка на клип — индексом, а не проверкой в коде: два нажатия
        # подряд обходят проверку, а уникальность — нет (запись — upsert).
        UniqueConstraint("user_id", "job_id", "clip_key", name="uq_clip_ratings_user_clip"),
        CheckConstraint("grade BETWEEN 0 AND 3", name="grade"),
        Index("ix_clip_ratings_job_id", "job_id"),
    )


class ClipEvent(Base):
    """Неявный сигнал: что человек сделал с клипом и когда. Только дописывается."""
    __tablename__ = "clip_events"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID_PK, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    job_id: Mapped[uuid.UUID] = mapped_column(UUID_PK, nullable=False)
    clip_key: Mapped[str] = mapped_column(Text, nullable=False, default="")
    candidate_id: Mapped[str] = mapped_column(String(64), nullable=False, default="")

    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    # Подробности: какой файл скачан (вертикаль или горизонталь), id его
    # строки clips (`clip_id`, с 2026-10-19: у каждой версии клипа свои) и
    # откуда.
    meta: Mapped[dict] = mapped_column(JSON_COLUMN, nullable=False, default=dict)
    # Снимок момента на минуту сигнала — как у оценки.
    moment: Mapped[dict | None] = mapped_column(JSON_COLUMN, deferred=True)

    created_at: Mapped[datetime] = now_column()

    __table_args__ = (
        CheckConstraint("kind IN ('download', 'delete')", name="kind"),
        # Сводка беты идёт по человеку; разбор клипа — по прогону.
        Index("ix_clip_events_user_created", "user_id", "created_at"),
        Index("ix_clip_events_job_id", "job_id"),
    )
