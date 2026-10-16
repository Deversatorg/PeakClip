"""Оценка клипа и неявные сигналы — для закрытой беты (2026-10-16).

Оценка — «беру / так себе / мимо», причины и заметка; одна у человека на
клип, повторная заменяет прежнюю. Ставится и у идущей нарезки, как звезда
(jobs/history_manage.set_favorite): живёт в своей таблице, и раннер,
переписывающий `result`, её не задевает.

Неявные сигналы — скачал и удалил. Удаление пишется в той же транзакции, что
и само удаление клипа (clip_manage.delete_clip): удалённый клип без следа —
это отказ, который никто не увидит. Скачивание пишется, когда сервер выдаёт
ссылку на скачивание, — до самой загрузки, которую сервер не видит: файл
браузер берёт прямо из хранилища.

Чужая нарезка, дорезка и кривой идентификатор отвечают одинаково — 404, как
везде в истории.
"""
import uuid

from sqlalchemy import delete, func, select

from jobs import clip_files
from jobs.clip_manage import ClipManageError, find_clip
from models.clip_feedback import REASONS

# Сколько событий скачивания за час записывается одному человеку. Сверх
# этого скачивание работает, но в сводку не идёт: сигнал — не повод отказать
# в файле, а зациклившийся скрипт не должен раздувать таблицу.
DOWNLOAD_EVENTS_PER_HOUR = 300


def _session():
    from db import session_factory
    return session_factory()()


def _run(db, job_id, user):
    """Нарезка этого человека — без блокировки строки: оценка прогон не правит."""
    from models import Job
    try:
        key = uuid.UUID(str(job_id))
    except (ValueError, AttributeError, TypeError):
        key = None
    job = db.get(Job, key) if key is not None else None
    if job is None or job.kind != "run" or str(job.user_id) != str(user.id):
        raise ClipManageError(404, "not_found", "Нарезка не найдена")
    return job


def _version_id(record):
    version = record.get("clip_version")
    return str(version.get("version_id") or "")[:64] if isinstance(version, dict) else ""


def public(row):
    """Оценка глазами страницы."""
    return {"verdict": row.verdict, "reasons": list(row.reasons or []), "note": row.note,
            "updatedAt": row.updated_at.isoformat() if row.updated_at else None}


def rate(job_id, user, key, verdict, reasons=(), note=""):
    """Поставить или заменить оценку клипа. Возвращает её в форме для страницы."""
    from sqlalchemy.dialects.postgresql import insert

    from models import ClipRating

    # Причины — в порядке экрана и без повторов: так их проще считать в сводке.
    reasons = [reason for reason in REASONS if reason in set(reasons or ())]
    note = (note or "").strip()
    with _session() as db:
        job = _run(db, job_id, user)
        record = find_clip((job.result or {}).get("clips") or [], key)
        if record is None:
            raise ClipManageError(404, "clip_not_found",
                                  "Клип не найден — возможно, он уже удалён")
        values = {"candidate_id": str(record.get("candidate_id") or "")[:64],
                  "version_id": _version_id(record),
                  "verdict": verdict, "reasons": reasons, "note": note}
        # Upsert, а не «нашёл — поправил»: два быстрых нажатия иначе оба не
        # нашли бы строку, и второе упало бы на уникальном индексе.
        statement = insert(ClipRating).values(
            id=uuid.uuid4(), user_id=job.user_id, job_id=job.id,
            clip_key=clip_files.clip_key(record), **values)
        statement = statement.on_conflict_do_update(
            constraint="uq_clip_ratings_user_clip",
            set_={**values, "updated_at": func.now()},
        ).returning(ClipRating)
        row = db.execute(statement).scalar_one()
        db.commit()
        return public(row)


def clear(job_id, user, key):
    """Снять оценку. Снятая или не стоявшая — тот же ответ: цель достигнута."""
    from models import ClipRating
    with _session() as db:
        job = _run(db, job_id, user)
        db.execute(delete(ClipRating).where(ClipRating.user_id == job.user_id,
                                            ClipRating.job_id == job.id,
                                            ClipRating.clip_key == str(key)))
        db.commit()


def ratings_for(db, user_id, job_ids):
    """Оценки человека по прогонам: {job_id: {ключ клипа: оценка}}."""
    from models import ClipRating
    keys = [uuid.UUID(str(job_id)) for job_id in job_ids]
    if user_id is None or not keys:
        return {}
    found = {}
    for row in db.execute(select(ClipRating).where(
            ClipRating.user_id == uuid.UUID(str(user_id)), ClipRating.job_id.in_(keys))).scalars():
        found.setdefault(row.job_id, {})[row.clip_key] = public(row)
    return found


def note_event(db, job, kind, record, candidate_id="", **meta):
    """Записать сигнал в открытой транзакции вызывающего; коммитит он.

    Человек — владелец прогона: до сюда доходят только его собственные
    действия, владельца проверяют раньше. `candidate_id` — момент, если
    записи клипа под рукой нет.
    """
    from models import ClipEvent
    record = record or {}
    db.add(ClipEvent(user_id=job.user_id, job_id=job.id, kind=kind,
                     clip_key=clip_files.clip_key(record),
                     candidate_id=str(record.get("candidate_id") or candidate_id or "")[:64],
                     meta=meta))


def _record_of(job, row):
    """Запись клипа, к которой относится файл: по id файла, а у файла старой
    версии — по моменту."""
    clips = (job.result or {}).get("clips") or []
    wanted = str(row.id)
    for record in clips:
        if wanted in {str(value) for value in (record.get("files") or {}).values()}:
            return record
    if row.candidate_id:
        return next((record for record in clips
                     if str(record.get("candidate_id") or "") == row.candidate_id), None)
    return None


def note_download(clip_id, user, via):
    """Человек берёт файл клипа. Ничего не роняет: скачивание важнее сигнала."""
    from auth import ratelimit
    from models import Clip, Job
    try:
        key = uuid.UUID(str(clip_id))
    except (ValueError, AttributeError, TypeError):
        return
    try:
        if not ratelimit.hit(f"clip-download-events:{user.id}", DOWNLOAD_EVENTS_PER_HOUR, 3600):
            return
        with _session() as db:
            row = db.get(Clip, key)
            if row is None or str(row.user_id) != str(user.id):
                return
            job = db.get(Job, row.job_id)
            if job is None:
                return
            # Записи клипа может уже не быть в наборе, но момент известен по
            # самому файлу — сигнал без ключа всё равно чего-то стоит.
            note_event(db, job, "download", _record_of(job, row),
                       candidate_id=row.candidate_id, file=row.kind, via=via)
            db.commit()
    except Exception as exc:  # noqa: BLE001 — см. docstring
        print(f"Сигнал скачивания клипа {clip_id} не записан ({exc})", flush=True)
