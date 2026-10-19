"""Набор клипов прогона: удаление клипа (план управления клипами, этапы 0–2).

Дорезка и замена (этапы 3–6) лягут сюда же: им нужны те же блокировка записи
прогона и то же удаление файлов — замена удаляет старый клип ровно этим путём.

Удаление — навсегда. Возможность передумать даёт страница: запрос уходит через
5 секунд после нажатия, и «Отменить» в эти секунды просто его не отправляет.
Поэтому сервер ничего не прячет «в корзину» и освобождает место сразу.

Порядок, как у ночной уборки (jobs/cleanup.py): сначала база, потом хранилище
и диск. Сбой хранилища после коммита оставит объект без строки — его подберёт
правило жизненного цикла бакета. Обратный порядок оставил бы строку без файла:
клип в списке, ссылка в никуда.
"""
import os
import uuid

from sqlalchemy import select

import blobs
from config import OUTPUT_DIR
from jobs import clip_files

ACTIVE = ("queued", "running")


class ClipManageError(Exception):
    """Отказ с HTTP-кодом. `code` — для интерфейса: по нему он выбирает текст."""

    def __init__(self, status, code, message):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message

    def payload(self):
        return {"code": self.code, "message": self.message}


def _session():
    from db import session_factory
    return session_factory()()


def locked_job(db, job_id, user):
    """Задача этого человека под блокировкой строки — или None.

    Блокировка — потому что запись прогона правят по принципу «прочитал весь
    список клипов — записал весь список»: так же делает и перерисовка
    (store.rename_clip). Без неё удаление и перерисовка, сошедшиеся во
    времени, затёрли бы друг друга, и удалённый клип вернулся бы в список.
    """
    from models import Job
    try:
        key = uuid.UUID(str(job_id))
    except (ValueError, AttributeError, TypeError):
        return None
    job = db.execute(select(Job).where(Job.id == key).with_for_update()).scalar_one_or_none()
    if job is None:
        return None
    if user is not None and str(job.user_id) != str(user.id):
        return None
    return job


def find_clip(clips, key):
    """Запись клипа по ключу (clip_files.clip_key) или None."""
    key = str(key or "")
    if not key:
        return None
    return next((clip for clip in clips if clip_files.clip_key(clip) == key), None)


def active_extension(db, parent_id, lock=False):
    """Идущая или ждущая дорезка прогона (kind='extend') — или None."""
    from models import Job
    query = (select(Job).where(Job.parent_id == parent_id, Job.kind == "extend",
                               Job.status.in_(ACTIVE))
             .order_by(Job.queued_at.desc()).limit(1))
    if lock:
        query = query.with_for_update()
    return db.execute(query).scalar_one_or_none()


def open_ops(extension):
    """Операции дорезки, которые ещё не сделаны: ждут или режутся."""
    if extension is None:
        return []
    return [op for op in (extension.params or {}).get("ops") or []
            if op.get("state") in ("pending", "working")]


def drop_record(db, job, payload, record):
    """Убрать клип из записи прогона и его строки хранилища — в открытой
    транзакции, под блокировкой строки прогона. Возвращает ключи хранилища,
    которые надо стереть ПОСЛЕ коммита (purge)."""
    from models import Clip

    names = clip_files.stored_names(record)
    # Строки хранилища клипа: основные файлы и все версии (у версий тот же
    # файл в подкаталоге v<N>/, см. uploads.store_version) плюс те, на
    # которые указывает сама запись, — на случай, если имя не совпало.
    file_ids = {str(value) for value in (record.get("files") or {}).values() if value}
    rows = [row for row in db.execute(select(Clip).where(Clip.job_id == job.id)).scalars()
            if row.storage_key.rsplit("/", 1)[-1] in names or str(row.id) in file_ids]
    keys = [row.storage_key for row in rows]
    for row in rows:
        db.delete(row)

    key = clip_files.clip_key(record)
    payload["clips"] = [clip for clip in payload.get("clips") or []
                        if clip_files.clip_key(clip) != key]
    # Звезда удалённого клипа (план 2026-10-05) уходит вместе с ним. Замена
    # удаляет старый клип этим же путём, и новый звезды не наследует: человек
    # отмечал другой момент. Новый список — правку внутри JSON SQLAlchemy не видит.
    favorites = list(getattr(job, "favorite_clips", None) or [])
    if key in favorites:
        job.favorite_clips = [k for k in favorites if k != key]
    # Момент удалённого клипа больше не предлагается: ни дорезкой, ни
    # заменой (этапы 4–5). Заодно это след решения человека — какие моменты
    # он отверг, — на будущее для ранжирования.
    candidate = record.get("candidate_id")
    rejected = list(payload.get("rejected") or [])
    if candidate and candidate not in rejected:
        rejected.append(candidate)
    payload["rejected"] = rejected
    return keys


def purge(keys, job_id, record):
    """Стереть файлы клипа в хранилище и на диске. После коммита."""
    removed_objects = 0
    if keys and blobs.enabled():
        try:
            removed_objects = blobs.delete_keys(keys)
        except Exception as exc:  # noqa: BLE001 — клип из набора уже убран
            print(f"Хранилище: файлы удалённого клипа не стёрты ({exc}); "
                  f"их уберёт правило бакета", flush=True)
    removed_files = clip_files.remove_clip_files(os.path.join(OUTPUT_DIR, str(job_id)), record)
    return {"removed_files": removed_files, "removed_objects": removed_objects}


def delete_clip(job_id, user, key):
    """Удалить клип из набора прогона вместе со всеми его файлами.

    Возвращает {"removed_files": число файлов на диске, "removed_objects":
    число объектов хранилища}. Поднимает ClipManageError с понятной причиной.
    """
    from jobs import queue

    with _session() as db:
        job = locked_job(db, job_id, user)
        if job is None or job.kind != "run":
            raise ClipManageError(404, "not_found", "Задача не найдена")
        if job.status in ACTIVE:
            # Итог прогона пишется целиком в конце (runner._finish): удалённый
            # сейчас клип вернулся бы в список вместе с ним.
            raise ClipManageError(409, "run_active",
                                  "Дождитесь конца нарезки: пока она идёт, набор клипов меняется")
        payload = dict(job.result or {})
        if payload.get("comparison"):
            # Слепое сравнение оценивается по всему показанному набору сразу
            # (save_feedback требует оценку каждого клипа).
            raise ClipManageError(409, "comparison",
                                  "В слепом сравнении клипы не удаляются: оценка идёт по всему набору")
        payload["clips"] = [dict(clip) for clip in payload.get("clips") or []]
        record = find_clip(payload["clips"], key)
        if record is None:
            raise ClipManageError(404, "clip_not_found", "Клип не найден — возможно, он уже удалён")

        # Клип, который сейчас заменяется: дорезка удалит его сама, когда
        # нарежет замену, а удалённый раньше времени оставил бы её без места.
        if any(op.get("op") == "replace" and op.get("target") == clip_files.clip_key(record)
               for op in open_ops(active_extension(db, job.id))):
            raise ClipManageError(409, "clip_busy",
                                  "Клип сейчас заменяется — дождитесь замены")
        if queue.render_touches(job.id, clip_files.stored_names(record), job.user_id):
            raise ClipManageError(409, "render_pending",
                                  "Клип сейчас перерисовывается. Дождитесь конца перерисовки")

        # Удалённый клип — самый ясный отказ от него, даже без оценки. След —
        # в той же транзакции: удаление без следа беты не увидела бы
        # (jobs/clip_feedback). И до drop_record: снимок момента должен застать
        # клип на его месте в выдаче. Замена удаляет старый клип через
        # drop_record, а не отсюда, и удалением не считается.
        from jobs import clip_feedback
        clip_feedback.note_event(db, job, "delete", record)
        keys = drop_record(db, job, payload, record)
        job.result = payload
        db.commit()
        job_id = job.id

    return purge(keys, job_id, record)
