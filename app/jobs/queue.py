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
# Слушает её отдельный воркер (render-worker в compose); общий воркер берёт её
# тоже, первой, — чтобы на машине с одним воркером перерисовка вообще шла.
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


def enqueue_render(items, user_id):
    """Поставить перерисовку пакета клипов. Возвращает идентификатор или None."""
    import uuid
    target = render_queue()
    if target is None:
        return None
    render_id = str(uuid.uuid4())
    target.enqueue(
        RENDER_FUNC, items, str(user_id),
        job_id=render_id,
        job_timeout=RENDER_TIMEOUT,
        result_ttl=RENDER_RESULT_TTL,
        failure_ttl=RESULT_TTL,
        # Владелец — в метаданных задачи: опрос итога проверяет его, иначе
        # чужой идентификатор отдавал бы чужие подписанные ссылки.
        meta={"user_id": str(user_id)},
    )
    return render_id


def enqueue_framing_render(item, user_id):
    """Поставить перекадрирование клипа. Возвращает идентификатор или None."""
    import uuid
    target = render_queue()
    if target is None:
        return None
    render_id = str(uuid.uuid4())
    target.enqueue(
        RENDER_FRAMING_FUNC, item, str(user_id),
        job_id=render_id,
        job_timeout=RENDER_TIMEOUT,
        result_ttl=RENDER_RESULT_TTL,
        failure_ttl=RESULT_TTL,
        meta={"user_id": str(user_id)},
    )
    return render_id


def render_status(render_id, user_id):
    """Состояние перерисовки для того, кто её поставил. None — нет такой."""
    import uuid
    try:
        uuid.UUID(str(render_id))
    except ValueError:
        return None
    from jobs import bus
    connection = bus.raw_client()
    if connection is None:
        return None
    from rq.exceptions import NoSuchJobError
    from rq.job import Job as RQJob, JobStatus
    try:
        rq_job = RQJob.fetch(str(render_id), connection=connection)
    except NoSuchJobError:
        return None
    # Чужая перерисовка и прогон под тем же видом идентификатора отвечают так
    # же, как несуществующая.
    if rq_job.func_name not in (RENDER_FUNC, RENDER_FRAMING_FUNC) or rq_job.meta.get("user_id") != str(user_id):
        return None

    status = rq_job.get_status()
    if status == JobStatus.FINISHED:
        val = dict(rq_job.return_value() or {})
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
                "error": "Перерисовка не завершилась. Попробуйте ещё раз."}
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
    То же и с нарезкой целиком. Сбой Redis отвечает «нет»:
    без Redis перерисовка не идёт вовсе.
    """
    target = render_queue()
    if target is None:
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
    except Exception as exc:  # noqa: BLE001 — проверка не должна ронять удаление
        print(f"Очередь: перерисовки не проверены ({exc})", flush=True)
    return False


def reset():
    global _queue, _render_queue
    _queue = None
    _render_queue = None
