"""Очередь прогонов: постановка задачи и связь с воркером.

Две очереди. `gpu` — прогоны, по числу того, что на самом деле в дефиците.
`render` — перерисовка заголовка (этап 4): секундная задача, которая в общей
очереди ждала бы за часовым прогоном.
"""
from settings import settings

# Час: прогон из пяти клипов идёт минуты, но часовой стрим на слабой машине
# может занять заметно дольше. Задача, висящая дольше часа, — не медленная, а
# сломанная, и её надо снять, чтобы она не держала видеокарту.
JOB_TIMEOUT = 3600
# Сколько RQ хранит результат и упавшую задачу. Итог всё равно в базе, здесь —
# только для разбора полётов.
RESULT_TTL = 24 * 3600

QUEUE_NAME = "gpu"
STREAM_QUEUE = "stream"

_queue = None


def queue():
    """Очередь или None, если Redis не настроен."""
    global _queue
    if _queue is not None:
        return _queue
    from jobs import bus
    connection = bus.raw_client()
    if connection is None:
        return None
    from rq import Queue
    _queue = Queue(QUEUE_NAME, connection=connection,
                   default_timeout=JOB_TIMEOUT)
    return _queue


def available() -> bool:
    return bool(settings.redis_url) and queue() is not None


# Дорезка клипов к готовому прогону (план управления клипами, этап 5): та же
# очередь видеокарты — она тоже скачивает, распознаёт и кодирует.
EXTEND_FUNC = "jobs.extend.run_extend"


def enqueue(job_id, func="jobs.runner.run_job") -> bool:
    """Поставить прогон (или дорезку, func=EXTEND_FUNC) в очередь. False — очереди нет."""
    target = queue()
    if target is None:
        return False
    target.enqueue(
        func,
        str(job_id),
        job_id=str(job_id),          # идентификатор в RQ совпадает с нашим
        job_timeout=JOB_TIMEOUT,
        result_ttl=RESULT_TTL,
        failure_ttl=RESULT_TTL,
    )
    return True


def stop(job_id) -> bool:
    """Снять задачу: из очереди — убрать, идущую — прервать.

    Грубая мера на случай, когда мягкая отмена (флаг в Redis, который смотрит
    пайплайн) не сработала за отведённое время. Воркеру при этом прилетает
    сигнал, и текущий ffmpeg умирает вместе с ним.
    """
    from jobs import bus
    connection = bus.raw_client()
    if connection is None:
        return False
    from rq.exceptions import NoSuchJobError
    try:
        from rq.command import send_stop_job_command
        from rq.job import Job as RQJob
        rq_job = RQJob.fetch(str(job_id), connection=connection)
        if rq_job.is_started:
            send_stop_job_command(connection, str(job_id))
        else:
            rq_job.cancel()
        return True
    except NoSuchJobError:
        # Задача уже отработала, снята или её никогда не ставили (так бывает в
        # тестах). Снимать нечего — это не ошибка, и пугать журнал незачем.
        return True
    except Exception as exc:
        print(f"Очередь: снять задачу не удалось ({exc})", flush=True)
        return False


# Перерисовка заголовка — своя очередь. В общей она ждала бы за часовым
# прогоном, а человек смотрит на крутилку у кнопки и ждёт секунды, не час.
# В пилотном прод-стеке общий воркер слушает обе очереди и не совмещает два
# GPU-прогона. Отдельный render-worker включают после замера параллельности.
RENDER_QUEUE = "render"
RENDER_FUNC = "jobs.rerender.run_batch"
RENDER_FRAMING_FUNC = "jobs.rerender_framing.run_framing"
# Пакет из двадцати клипов на x264 — это минуты. Полчаса — уже не пакет, а
# зависший ffmpeg.
RENDER_TIMEOUT = 1800
# Итог перерисовки нужен только странице, которая его ждёт, и опрашивает она
# раз в секунду. Час — с большим запасом на закрытую и вновь открытую вкладку.
RENDER_RESULT_TTL = 3600

_render_queue = None


class RenderQueueFull(Exception):
    """The pilot GPU cannot accept another waiting edit yet."""


class RenderQueueUserBusy(RenderQueueFull):
    """This account already has its allowed number of waiting edits."""


class RenderQueueUnavailable(Exception):
    """A render may still exist, but Redis cannot answer its status now."""


class RenderOwnerDeleted(Exception):
    """The account was deleted while its render request was being admitted."""


class RenderTargetDeleted(Exception):
    """A clip or run disappeared between API validation and RQ admission."""


def _render_targets_available(db, args, user_id):
    """Recheck file identity under the same owner lock used by deletion."""
    import os
    import uuid
    from sqlalchemy import select
    from jobs.file_access import output_file
    from jobs.rerender import relative_clip_path
    from models import DeletionTask, Job
    import footage

    items = args[0] if args else []
    for item in items if isinstance(items, list) else [items]:
        if not isinstance(item, dict):
            continue
        pick = item.get("footage")
        if pick is not None:
            if (not isinstance(pick, dict)
                    or not footage.available(pick.get("id"), str(user_id),
                                             settings.footage_presets)):
                return False
        for field in ("clip_url", "vertical_url"):
            url = item.get(field)
            if not url:
                continue
            folder, slash, name = relative_clip_path(str(url)).partition("/")
            if not slash or not name:
                return False
            try:
                job_id = uuid.UUID(folder)
            except ValueError:
                return False
            job = db.get(Job, job_id)
            if (job is None or str(job.user_id) != str(user_id)
                    or job.retention_state != "live"):
                return False
            if db.execute(select(DeletionTask.id).where(
                    DeletionTask.job_id == job_id).limit(1)).first():
                return False
            path = output_file(f"{folder}/{name}", expected_folder=folder)
            if path is None or not os.path.isfile(path):
                return False
    return True


def render_queue():
    global _render_queue
    if _render_queue is not None:
        return _render_queue
    from jobs import bus
    connection = bus.raw_client()
    if connection is None:
        return None
    from rq import Queue
    _render_queue = Queue(RENDER_QUEUE, connection=connection,
                          default_timeout=RENDER_TIMEOUT)
    return _render_queue


def enqueue_render(items, user_id, *, idempotency=None):
    """Поставить перерисовку пакета клипов. Возвращает идентификатор или None."""
    return _enqueue_render(RENDER_FUNC, (items, str(user_id)), user_id,
                           idempotency=idempotency)


def enqueue_framing_render(item, user_id, *, idempotency=None):
    """Поставить перекадрирование клипа. Возвращает идентификатор или None."""
    return _enqueue_render(RENDER_FRAMING_FUNC, (item, str(user_id)), user_id,
                           idempotency=idempotency)


def _render_capacity(target, user_id, *, replay_id=None, db=None):
    """Count committed admissions even during the DB-to-Redis gap."""
    from sqlalchemy import select
    from db import session_factory
    from models import RenderRequest
    from rq.job import Job as RQJob
    queued_ids = target.job_ids
    if db is None:
        with session_factory()() as session:
            return _render_capacity(target, user_id, replay_id=replay_id, db=session)
    persisted = {str(row.id): str(row.user_id) for row in db.scalars(
        select(RenderRequest).where(RenderRequest.status.in_(("pending", "queued"))))}
    waiting = set(queued_ids) | set(persisted)
    if replay_id is not None:
        waiting.discard(str(replay_id))
    if len(waiting) >= settings.render_queue_max_waiting:
        raise RenderQueueFull
    legacy_ids = [job_id for job_id in queued_ids if job_id not in persisted
                  and job_id != str(replay_id)]
    queued = RQJob.fetch_many(legacy_ids, connection=target.connection)
    own_waiting = sum(owner == str(user_id) for job_id, owner in persisted.items()
                      if job_id != str(replay_id))
    own_waiting += sum(job is not None and job.meta.get("user_id") == str(user_id)
                       for job in queued)
    if own_waiting >= settings.render_queue_max_per_user:
        raise RenderQueueUserBusy


def _dispatch_render_locked(target, render_id):
    """Redis admission lock is held; replays keep exactly the same RQ ID."""
    import uuid
    from sqlalchemy import select
    from db import session_factory
    from models import RenderRequest
    from rq.exceptions import NoSuchJobError
    from rq.job import Job as RQJob, JobStatus

    with session_factory()() as db:
        row = db.execute(select(RenderRequest).where(
            RenderRequest.id == uuid.UUID(str(render_id))).with_for_update()).scalar_one_or_none()
        if row is None:
            raise RenderOwnerDeleted
        if row.status in ("running", "done", "error"):
            return
        func = RENDER_FUNC if row.kind == "title" else RENDER_FRAMING_FUNC
        try:
            rq_job = RQJob.fetch(str(row.id), connection=target.connection)
        except NoSuchJobError:
            rq_job = None
        if rq_job is not None:
            if rq_job.func_name != func or rq_job.meta.get("user_id") != str(row.user_id):
                raise RenderQueueUnavailable
            if rq_job.get_status() == JobStatus.FAILED:
                # A worker can fail before begin() commits, leaving this
                # durable request queued. Requeue the same RQ job so its
                # failed-registry entry is removed and its ID stays stable.
                _render_capacity(target, row.user_id, replay_id=row.id, db=db)
                rq_job.requeue()
        else:
            _render_capacity(target, row.user_id, replay_id=row.id, db=db)
            target.enqueue(
                func, row.args["payload"], str(row.user_id), str(row.id),
                job_id=str(row.id), job_timeout=RENDER_TIMEOUT,
                result_ttl=RENDER_RESULT_TTL, failure_ttl=RESULT_TTL,
                meta={"user_id": str(row.user_id)},
            )
        if row.status == "pending":
            row.status = "queued"
            db.commit()


def _enqueue_render(func, args, user_id, *, idempotency=None):
    """Bound waiting GPU edits across API processes before RQ accepts them."""
    import uuid
    from sqlalchemy import select
    from db import session_factory
    from models import RenderRequest, User

    # Account deletion takes the same row lock. Either the render is admitted
    # before deletion checks RQ, or this request sees the tombstone and stops.
    with session_factory()() as db:
        owner = db.execute(select(User).where(
            User.id == uuid.UUID(str(user_id))).with_for_update()).scalar_one_or_none()
        if owner is None or owner.deleted_at is not None:
            raise RenderOwnerDeleted
        target = render_queue()
        if target is None:
            return None
        # Queue.count and enqueue must be one admission decision. The Redis lock
        # is shared by every API process, while the worker may dequeue at any time.
        lock = target.connection.lock("peakclip:render:admit", timeout=60)
        if not lock.acquire(blocking=True, blocking_timeout=3):
            raise RenderQueueFull
        try:
            from auth.sessions import now
            from jobs import render_requests
            if idempotency is not None:
                prior = render_requests.existing(db, user_id, *idempotency, now())
                if prior is not None:
                    render_id = str(prior.id)
                    db.commit()
                    _dispatch_render_locked(target, render_id)
                    return render_id
            from jobs.edit_lock import try_user_edit_lock
            if not try_user_edit_lock(db, user_id):
                raise RenderQueueUserBusy
            if not _render_targets_available(db, args, user_id):
                raise RenderTargetDeleted
            _render_capacity(target, user_id, db=db)
            render_id = str(uuid.uuid4())
            from jobs import run_edit_claims
            try:
                claimed = run_edit_claims.reserve(db, args[0], render_id, user_id)
            except ValueError as exc:
                raise RenderTargetDeleted from exc
            if not claimed:
                raise RenderTargetDeleted
            db.add(RenderRequest(
                id=uuid.UUID(render_id), user_id=uuid.UUID(str(user_id)),
                kind="title" if func == RENDER_FUNC else "framing",
                args={"payload": args[0]}, status="pending",
                key_hash=idempotency[0] if idempotency else None,
                request_hash=idempotency[1] if idempotency else None,
                key_expires_at=now() + render_requests.KEY_WINDOW if idempotency else None,
            ))
            db.commit()
            _dispatch_render_locked(target, render_id)
            return render_id
        finally:
            lock.release()


def retry_render(render_id, user_id):
    """Recover a committed admission whose HTTP or Redis reply was lost."""
    import uuid
    from db import session_factory
    from models import RenderRequest

    with session_factory()() as db:
        row = db.get(RenderRequest, uuid.UUID(str(render_id)))
        if row is None or str(row.user_id) != str(user_id):
            raise RenderOwnerDeleted
        if row.status in ("running", "done", "error"):
            return str(row.id)
    target = render_queue()
    if target is None:
        return None
    lock = target.connection.lock("peakclip:render:admit", timeout=60)
    if not lock.acquire(blocking=True, blocking_timeout=3):
        raise RenderQueueFull
    try:
        _dispatch_render_locked(target, render_id)
        return str(render_id)
    finally:
        lock.release()


def has_active_render(user_id):
    """Whether this account has queued or running RQ edits.

    Read queued IDs before started IDs: a worker may move a job from the
    former to the latter while we inspect them. A lost Redis connection must
    raise, so deletion never confirms safety from an incomplete snapshot.
    """
    import uuid
    from sqlalchemy import select
    from db import session_factory
    from models import RenderRequest

    # A request can commit before its RQ enqueue. Deletion must see it.
    with session_factory()() as db:
        if db.execute(select(RenderRequest.id).where(
                RenderRequest.user_id == uuid.UUID(str(user_id)),
                RenderRequest.status.in_(("pending", "queued", "running")))
                .limit(1)).first():
            return True
    target = render_queue()
    if target is None:
        raise RenderQueueUnavailable
    from rq.job import Job as RQJob, JobStatus
    from rq.registry import StartedJobRegistry
    queued_ids = target.job_ids
    started_ids = StartedJobRegistry(target.name, connection=target.connection).get_job_ids()
    ids = list(dict.fromkeys([*queued_ids, *started_ids]))
    for job in RQJob.fetch_many(ids, connection=target.connection):
        if job is not None and job.meta.get("user_id") == str(user_id):
            if job.get_status() in (JobStatus.QUEUED, JobStatus.STARTED):
                return True
    return False


def render_status(render_id, user_id):
    """Состояние своей перерисовки; None означает только «нет такой»."""
    import uuid
    try:
        uuid.UUID(str(render_id))
    except ValueError:
        return None
    from jobs import render_requests
    persisted = render_requests.status(render_id, user_id)
    if persisted is not None and persisted["status"] in ("done", "error"):
        return persisted
    from jobs import bus
    connection = bus.raw_client()
    if connection is None:
        raise RenderQueueUnavailable
    from rq.exceptions import NoSuchJobError
    from rq.job import Job as RQJob, JobStatus
    try:
        rq_job = RQJob.fetch(str(render_id), connection=connection)
    except NoSuchJobError:
        return persisted
    # Чужая перерисовка и прогон под тем же видом идентификатора отвечают так
    # же, как несуществующая.
    if rq_job.func_name not in (RENDER_FUNC, RENDER_FRAMING_FUNC) or rq_job.meta.get("user_id") != str(user_id):
        return None

    status = rq_job.get_status()
    abandoned = persisted is not None and (
        (status == JobStatus.FAILED and persisted["status"] == "running")
        or (status in (JobStatus.STOPPED, JobStatus.CANCELED)
            and persisted["status"] in ("pending", "queued", "running"))
    )
    if abandoned:
        # A terminal worker can no longer write files. Serialize this
        # reconciliation with replay, then release the durable edit claim so
        # the user can start a fresh request without waiting for the sweeper.
        lock = connection.lock("peakclip:render:admit", timeout=60)
        if not lock.acquire(blocking=True, blocking_timeout=3):
            raise RenderQueueUnavailable
        try:
            try:
                rq_job = RQJob.fetch(str(render_id), connection=connection)
            except NoSuchJobError:
                return persisted
            status = rq_job.get_status()
            render_requests.settle_terminal(render_id, user_id, status)
            persisted = render_requests.status(render_id, user_id)
        finally:
            lock.release()
        if persisted is None or persisted["status"] in ("done", "error"):
            return persisted
    if status == JobStatus.FINISHED:
        # An older RQ result can outlive (or race) its durable DB result.
        val = render_requests._fresh_urls(dict(rq_job.return_value() or {}), user_id)
        inner_code = val.pop("status", None)
        res = {"status": "done", **val}
        if inner_code is not None and inner_code != "done":
            res["http_status"] = inner_code
        return res
    if status in (JobStatus.FAILED, JobStatus.STOPPED, JobStatus.CANCELED):
        # Сюда попадает только авария всей задачи (таймаут, убитый воркер):
        # ошибка отдельного клипа приходит строкой в results. Текст исключения
        # наружу не отдаём — в нём пути на сервере.
        return {"status": "error",
                "error": "Перерисовка не завершилась. Попробуйте ещё раз.",
                "retryable": status == JobStatus.FAILED and persisted is not None
                             and persisted["status"] in ("pending", "queued")}
    if status == JobStatus.STARTED:
        return {"status": "running"}
    return {"status": "queued", "position": rq_job.get_position()}


def items_touch_clip(items, job_id, names):
    """Пишет ли перерисовка с такими `items` файлы клипа `names` прогона `job_id`.

    `items` — первый аргумент задачи перерисовки: список клипов у пакетного
    прожига, один клип у перекадрирования. Ссылки в них бывают всех трёх видов
    (rerender.relative_clip_path): /files/…, подписанная и подписанная версии.
    `names=None` — любой файл прогона: так спрашивает удаление нарезки целиком.
    """
    from jobs.rerender import relative_clip_path
    wanted = None if names is None else set(names)
    for item in items if isinstance(items, list) else [items]:
        if not isinstance(item, dict):
            continue
        for field in ("clip_url", "vertical_url"):
            folder, _, name = relative_clip_path(str(item.get(field) or "")).partition("/")
            if folder == str(job_id) and (wanted is None or name in wanted):
                return True
    return False


def render_touches(job_id, names, user_id):
    """Ждёт или идёт ли перерисовка, которая пишет файлы этого клипа.

    `names` — имена файлов клипа (jobs/clip_files.stored_names), None — любой
    клип прогона. Удалять клип, пока его прожигают, нельзя: перерисовка
    допишет новые файлы версии в папку и в хранилище уже удалённого клипа.
    То же и с нарезкой целиком. В локальном режиме без Redis перерисовка не
    идёт; в сервисе ошибка проверки очереди поднимает RenderQueueUnavailable,
    чтобы удаление не принимало неизвестное состояние за свободную очередь.
    """
    target = render_queue()
    if target is None:
        # In local mode there is no render queue to inspect. In service mode,
        # however, a missing Redis client means queued work cannot be ruled out.
        if settings.redis_url:
            raise RenderQueueUnavailable
        return False
    try:
        from rq.job import Job as RQJob
        from rq.registry import StartedJobRegistry

        ids = list(target.get_job_ids()) + list(StartedJobRegistry(queue=target).get_job_ids())
        for rq_job in RQJob.fetch_many(ids, connection=target.connection):
            if rq_job is None or rq_job.meta.get("user_id") != str(user_id):
                continue
            if items_touch_clip(rq_job.args[0] if rq_job.args else [], job_id, names):
                return True
    except Exception as exc:  # noqa: BLE001 — deletion must fail closed
        print(f"Очередь: перерисовки не проверены ({exc})", flush=True)
        raise RenderQueueUnavailable from exc
    return False


def reset():
    global _queue, _render_queue
    _queue = None
    _render_queue = None
