"""Прогон через очередь: режим сервиса.

Задача — строка в базе, работа — в воркере, состояние на время ожидания — в
Redis. Веб-процесс здесь только записывает и читает: он не считает ничего и
переживает перезапуск, не унося с собой чужой прогон.

Пара с local.py: тот же набор функций, но для одного человека без базы.
Выбирает между ними store.py — по наличию адреса базы.
"""
import uuid

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from jobs import bus, clip_feedback, clip_files, links, queue
from jobs.sweeper import sweep_stale
from settings import settings

ACTIVE = ("queued", "running")


def _session():
    from db import session_factory
    return session_factory()()


def _job_or_none(db, job_id, user, lock=False):
    """Задача этого человека. Чужая и несуществующая неразличимы намеренно.

    `lock` — взять строку под блокировку до конца транзакции: см. cancel."""
    from models import Job
    try:
        key = uuid.UUID(str(job_id))
    except (ValueError, AttributeError, TypeError):
        return None
    job = db.get(Job, key, with_for_update=lock)
    if job is None:
        return None
    if user is not None and str(job.user_id) != str(user.id):
        return None
    return job


def create(req, user, unmetered=False):
    """Строка в базе плюс задача в очереди. Возвращает идентификатор.

    `unmetered` — лимиты сняты режимом разработчика. Флаг едет к воркеру в
    параметрах прогона, но полем JobRequest не является: его ставит сервер
    после проверки прав, а не присылает браузер.
    """
    from models import Job

    params = req.model_dump(mode="json")
    if unmetered:
        params["unmetered"] = True

    if not queue.available():
        raise HTTPException(503, "Очередь недоступна: не настроен PEAKCLIP_REDIS_URL "
                                 "или Redis не отвечает")

    with _session() as db:
        # Перед постановкой — уборка призраков: прогон умершего воркера иначе
        # навсегда займёт место единственного активного и человек больше
        # ничего не запустит.
        sweep_stale(db)

        # Ограничение ёмкости очереди: не накапливаем хвост задач при загруженном воркере
        queued_count = db.scalar(select(func.count()).select_from(Job).where(Job.status == "queued")) or 0
        if queued_count >= settings.queue_max_waiting:
            raise HTTPException(503, "Очередь заполнена. Попробуйте позже.",
                                headers={"Retry-After": "30"})

        from utils import get_cached_vod_title
        cached_title = get_cached_vod_title(req.url)

        job = Job(
            user_id=user.id,
            status="queued",
            platform=req.platform,
            source_url=req.url,
            vod_id=_vod_id(req.url),
            title=cached_title or "",
            params=params,
        )
        db.add(job)
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            # Уникальный частичный индекс: один активный прогон на человека.
            # Два запроса в одну секунду проверку в коде обошли бы, а его — нет.
            raise HTTPException(409, "Уже выполняется другой запуск. "
                                     "Дождитесь его завершения.") from None
        job_id = str(job.id)

    if not queue.enqueue(job_id):
        with _session() as db:
            job = db.get(type(job), uuid.UUID(job_id))
            if job is not None:
                job.status = "error"
                job.error = "Очередь недоступна: задача не поставлена"
                # Причиной в метриках: это поломка самого сервиса, а не
                # прогона, и разбирается она отдельно от падений пайплайна.
                job.error_kind = "QueueUnavailable"
                db.commit()
        raise HTTPException(503, "Очередь недоступна: задача не поставлена")
    return job_id


def _vod_id(url):
    from utils import extract_vod_id
    try:
        return (extract_vod_id(url) or "")[:64]
    except Exception:
        return ""


def _iso(moment):
    return moment.isoformat() if moment else None


def describe(job):
    """Прогон глазами страницы, которая открылась заново (план 2026-10-07).

    Время старта — серверное: часы прогона на странице идут от него, а не от
    момента, когда человек перезашёл. У дорезки есть родитель — восстанавливать
    страница будет его.
    """
    from jobs.store import public_params
    return {
        "job_id": str(job.id),
        "kind": job.kind,
        "parent_id": str(job.parent_id) if job.parent_id else None,
        "status": job.status,
        "title": job.title or "",
        "queued_at": _iso(job.queued_at),
        "started_at": _iso(job.started_at),
        "finished_at": _iso(job.finished_at),
        "params": public_params(job.params),
    }


def active_for(user):
    """Идущий или ждущий очереди прогон человека — или None.

    Уборка призраков — перед поиском, как и перед постановкой: прогон
    умершего воркера иначе числился бы идущим, и вернувшаяся страница
    показывала бы его вечно застывшим. Активный у человека один — это держит
    уникальный индекс, так что limit(1) ничего не прячет.
    """
    from models import Job
    if user is None:
        return None
    with _session() as db:
        sweep_stale(db)
        job = db.execute(
            select(Job).where(Job.user_id == user.id, Job.status.in_(ACTIVE))
            .order_by(Job.queued_at.desc()).limit(1)
        ).scalar_one_or_none()
        return describe(job) if job is not None else None


def view(job_id, user, log_from=0):
    with _session() as db:
        job = _job_or_none(db, job_id, user)
        if job is None:
            return None
        meta = describe(job)
        result = dict(job.result or {})
        clips = result.pop("clips", [])
        status = job.status
        error = job.error
        submitted = job.feedback_submitted
        stored_progress = job.progress
        extension = latest_extension(db, job.id) if job.kind == "run" else None
        params = dict(job.params or {})
        # Оценки беты — окно клипа показывает выбранное слово сразу.
        ratings = clip_feedback.ratings_for(db, job.user_id, [job.id]).get(job.id, {})

    lines, total = bus.read_log(job_id, log_from)
    # Снимок из Redis — пока прогон идёт; после завершения он там ещё сутки, но
    # итоговый снимок лежит в базе и переживает их.
    live = bus.read_progress(job_id)
    # Ссылки на файлы подписываются при чтении: сохранённая ссылка протухла бы
    # через 15 минут у человека на глазах.
    clips, signed_plot = links.sign(clips, result.get("plot_id"),
                                    user.id if user is not None else None)
    clips = [{**clip, "rating": ratings.get(clip_files.clip_key(clip))} for clip in clips]
    return {
        "status": status,
        "error": error,
        "clips": clips,
        "result": result,
        "plot_url": signed_plot or result.get("plot_url"),
        "feedback_submitted": bool(submitted),
        "progress": live or stored_progress or {},
        "log_lines": lines,
        "log_total": total,
        "extension": extension,
        # «Подряд» — части записи по порядку: их не заменяют, а дорезают
        # следующие; странице это надо знать до первого нажатия.
        "sequential": _sequential(result, params),
        # Готовый клип: удалить можно, дорезать и заменить — нечем.
        "single_clip": _single_clip(result, params),
        "job": meta,
    }


def _sequential(result, params):
    from jobs import moment_pool
    return moment_pool.is_sequential(result, params)


def _single_clip(result, params):
    from jobs import moment_pool
    return moment_pool.is_single_clip(result, params)


def latest_extension(db, job_id):
    """Активная или последняя дорезка прогона — для страницы, или None.

    Страница по ней узнаёт, какие клипы ещё режутся и какие операции не
    удались (план управления клипами, этап 6). Последняя по времени
    постановки: активная всегда новее законченных — две активные сразу не
    пускает уникальный индекс «один активный прогон на человека».
    """
    from models import Job
    row = db.execute(
        select(Job).where(Job.parent_id == job_id, Job.kind == "extend")
        .order_by(Job.queued_at.desc()).limit(1)
    ).scalar_one_or_none()
    if row is None:
        return None
    return {"id": str(row.id), "status": row.status, "error": row.error,
            "ops": list((row.params or {}).get("ops") or [])}


def owns_folder(folder, user):
    """Принадлежит ли папка результата этому человеку.

    Папка называется идентификатором задачи, так что вопрос сводится к «чья
    это задача». Старые папки с названиями стримов (до этапа 3) не принадлежат
    никому из пользователей сервиса — и не отдаются никому.
    """
    if user is None:
        return False
    with _session() as db:
        return _job_or_none(db, folder, user) is not None


def cancel(job_id, user):
    with _session() as db:
        # Под блокировкой, как и взятие задачи воркером (runner.run_job): без
        # неё отмена и воркер в одну секунду оба читали «queued». Отмена
        # писала cancelled и стирала флаг отмены, воркер поверх писал running —
        # и отменённый прогон шёл дальше. Теперь кто-то из двоих ждёт другого:
        # либо воркер увидит cancelled, либо отмена — running и мягкий путь.
        job = _job_or_none(db, job_id, user, lock=True)
        if job is None:
            return None
        if job.status not in ACTIVE:
            return {"ok": False, "status": job.status}
        was_queued = job.status == "queued"
        if was_queued:
            # До воркера задача не дошла: закрываем сразу, ждать некого.
            job.status = "cancelled"
            job.error = "Задача отменена пользователем"
            from auth.sessions import now
            job.finished_at = now()
            db.commit()

    # Мягкая отмена: флаг видит пайплайн и выходит сам, прибрав за собой.
    bus.request_cancel(job_id)
    if was_queued:
        queue.stop(job_id)
        bus.clear(job_id)
    return {"ok": True, "status": "cancelled"}


def force_stop(job_id, user):
    """Снять задачу грубо, если мягкая отмена не сработала.

    Отдельным действием, а не по таймеру внутри `cancel`: убийство процесса
    обрывает кодирование на середине и оставляет хвосты, поэтому такое решение
    принимает человек, а не секундомер.
    """
    with _session() as db:
        job = _job_or_none(db, job_id, user)
        if job is None:
            return None
    return {"ok": queue.stop(job_id)}


def rename_clip(folder, filename, new_title, user, files=None):
    """Новое название клипа после перерисовки заголовка.

    Папка результата называется идентификатором задачи (см. runner), поэтому
    имя папки — это и есть job_id: искать по всем прогонам не нужно.

    `files` — строки clips новой версии файлов. Запись прогона начинает
    указывать на них: история в профиле и повторное открытие страницы должны
    показывать клип с новым заголовком, а не прежнюю версию.

    Под блокировкой строки — как и удаление клипа (jobs/clip_manage): обе
    правки читают весь список и пишут его целиком, и без очереди между ними
    удалённый клип вернулся бы в список.
    """
    from jobs.clip_manage import locked_job
    with _session() as db:
        job = locked_job(db, folder, user)
        if job is None:
            return
        payload = dict(job.result or {})
        clips = [dict(clip) for clip in payload.get("clips", [])]
        touched = False
        for clip in clips:
            if clip.get("clip") == filename or clip.get("vertical_file") == filename:
                clip["title"] = new_title
                if files:
                    clip["files"] = {**(clip.get("files") or {}), **files}
                touched = True
        if touched:
            payload["clips"] = clips
            job.result = payload
            db.commit()


def mark_feedback(job_id, user):
    with _session() as db:
        job = _job_or_none(db, job_id, user)
        if job is None:
            return
        job.feedback_submitted = True
        db.commit()


def busy_moments(extension):
    """Моменты операций активной дорезки, которые ещё не дорезаны."""
    if not extension or extension.get("status") not in ACTIVE:
        return []
    return [op.get("candidate_id") for op in extension.get("ops") or []
            if op.get("state") in ("pending", "working") and op.get("candidate_id")]


def moments_for(job_id, user):
    """Свободные моменты прогона — для панели «Выбрать момент» (этап 4).

    Пул здесь не расширяется: расширение — пересчёт по чату или карте
    перемоток, ему место в воркере дорезки, а не в запросе страницы.
    """
    from jobs import moment_pool
    from jobs.clip_manage import ClipManageError
    with _session() as db:
        job = _job_or_none(db, job_id, user)
        if job is None or job.kind != "run":
            raise ClipManageError(404, "not_found", "Задача не найдена")
        result = dict(job.result or {})
        params = dict(job.params or {})
        extension = latest_extension(db, job.id)
    if result.get("comparison"):
        raise ClipManageError(409, "comparison",
                              "В слепом сравнении набор клипов не меняется")
    if moment_pool.is_single_clip(result, params):
        return {"mode": "clip", "moments": []}
    sequential = moment_pool.is_sequential(result, params)
    return {"mode": "sequential" if sequential else "highlights",
            "moments": moment_pool.public_remaining(result, busy_moments(extension), params)}


def delete_clip(job_id, user, key):
    """Удалить клип из набора прогона (jobs/clip_manage)."""
    from jobs import clip_manage
    return clip_manage.delete_clip(job_id, user, key)


def recent(user, limit=20):
    """История прогонов человека — для вкладки профиля (этап 4)."""
    from models import Job
    with _session() as db:
        rows = db.execute(
            select(Job).where(Job.user_id == user.id, Job.kind == "run")
            .order_by(Job.queued_at.desc()).limit(limit)
        ).scalars().all()
        return [{
            "runId": str(row.id),
            "vodId": row.vod_id,
            "platform": row.platform,
            "title": row.title,
            "startedAt": (row.started_at or row.queued_at).isoformat(),
            "status": row.status,
            "clips": (row.result or {}).get("clips", []),
        } for row in rows]
