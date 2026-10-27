"""Ответы перекадрирования и опроса RQ: настоящий API, Redis DB 15 и воркер."""
import os
import subprocess
import uuid
from contextlib import contextmanager

from .engine import scenario, skipped

AREA = "renders"
POST = "POST /api/clips/rerender-framing"
GET = "GET /api/renders/{render_id}"
CROP = {"x": 0.2, "y": 0.1, "width": 0.5, "height": 0.8}


def clip(w, *, account=None, video=False):
    """Свой прогон; при необходимости заменить тестовую заглушку видео 16:9."""
    run = w.run(clips=("c1",), account=account)
    name = next(name for name in os.listdir(run.folder)
                if name.endswith(".mp4") and not name.endswith(".clean.mp4"))
    if video:
        from config import FFMPEG
        clean = os.path.join(run.folder, name[:-4] + ".clean.mp4")
        subprocess.run([
            FFMPEG, "-loglevel", "error", "-y",
            "-f", "lavfi", "-i", "color=c=blue:s=1280x720:d=1:r=25",
            "-f", "lavfi", "-i", "anullsrc=r=44100:cl=mono",
            "-t", "1", "-c:v", "libx264", "-preset", "ultrafast",
            "-c:a", "aac", clean,
        ], check=True, capture_output=True)
        # В мире .mp4 — заглушка. Для результата нужен исходный вертикальный файл.
        import shutil
        shutil.copyfile(clean, os.path.join(run.folder, name))
        os.remove(os.path.join(run.folder, name[:-4] + ".ass"))
    return run, f"/files/{run.id}/{name}"


def body(url, **changes):
    return {"clip_url": url, "mode": "manual", "manual_crop": CROP, **changes}


def post(w, url, *, who=None, reset_limit=True, **changes):
    if reset_limit:
        from auth import ratelimit
        key = f"render:{w.owner.user_id}"
        ratelimit._local_hits.pop(key, None)  # noqa: SLF001 — изолировать сценарии
        client = ratelimit._client()  # noqa: SLF001
        if client is not None:
            client.delete(key)
        if key not in w.limited:
            w.limited.append(key)
    return (who or w.owner.client).post("/api/clips/rerender-framing",
                                        json=body(url, **changes))


def poll(w, render_id, *, who=None):
    return (who or w.owner.client).get(f"/api/renders/{render_id}")


@contextmanager
def queued(w, *, video=False):
    """Задача живёт только внутри сценария; остальные ключи DB 15 не трогаем."""
    from jobs import queue
    from rq.job import Job

    run, url = clip(w, video=video)
    answer = post(w, url)
    if answer.status_code != 202:
        raise RuntimeError(f"постановка в очередь: {answer.status_code} {answer.text}")
    render_id = answer.json()["render_id"]
    try:
        yield run, url, render_id, answer
    finally:
        target = queue.render_queue()
        Job.fetch(render_id, connection=target.connection).delete()
        target.connection.delete(f"rq:results:{render_id}")
        if not target.job_ids:
            target.connection.srem("rq:queues", target.key)


def worker():
    """Исполнить ровно одну задачу render в текущем процессе, без живых воркеров DB 0."""
    from jobs import bus, queue
    from rq import SimpleWorker

    instance = SimpleWorker([queue.render_queue()], connection=bus.raw_client())
    try:
        processed = instance.work(burst=True, max_jobs=1)
    finally:
        bus.raw_client().delete(instance.key)
    if not processed:
        raise RuntimeError("воркер не взял задачу render")


def expected(answer, status, **fields):
    data = answer.json()
    if data.get("status") != status or any(data.get(key) != value for key, value in fields.items()):
        raise RuntimeError(f"неожиданное состояние рендера: {data}")
    return answer


@scenario(POST, "queued", 202, area=AREA,
          notes="Настоящая очередь RQ в Redis DB 15; воркер не запущен.")
def post_queued(w):
    with queued(w) as (_, _, _, answer):
        return answer


@scenario(POST, "unauthorized", 401, code="Нужно войти", area=AREA)
def post_unauthorized(w):
    _, url = clip(w)
    return post(w, url, who=w.guest)


@scenario(POST, "email_not_verified", 403, code="email_not_verified", area=AREA)
def post_unverified(w):
    _, url = clip(w)
    return post(w, url, who=w.unverified.client)


@scenario(POST, "rate_limited", 429, area=AREA,
          notes="Счётчик render заполнен настоящими ratelimit.hit в Redis DB 15.")
def post_limited(w):
    _, url = clip(w)
    w.exhaust(w.owner, "render")
    return post(w, url, reset_limit=False)


@scenario(POST, "invalid_mode", 422, area=AREA)
def post_invalid_mode(w):
    _, url = clip(w)
    return post(w, url, mode="not-a-mode")


@scenario(POST, "empty_url", 400, code="Не указан адрес клипа (clip_url)", area=AREA)
def post_empty_url(w):
    return post(w, "")


@scenario(POST, "missing_clean", 400, area=AREA)
def post_missing_clean(w):
    _, url = clip(w)
    folder, name = os.path.split(url)
    from config import OUTPUT_DIR
    os.remove(os.path.join(OUTPUT_DIR, folder.split("/")[-1], name[:-4] + ".clean.mp4"))
    return post(w, url)


@scenario(POST, "manual_without_crop", 400, area=AREA)
def post_manual_without_crop(w):
    _, url = clip(w)
    return post(w, url, manual_crop=None)


@scenario(POST, "malformed_crop", 422, area=AREA,
          notes="Pydantic отклоняет неправильную форму manual_crop до locate_and_validate.")
def post_malformed_crop(w):
    _, url = clip(w)
    return post(w, url, manual_crop=[0.1, 0.1, 0.5, 0.5])


@scenario(POST, "crop_outside", 422, area=AREA,
          notes="Pydantic отклоняет координату вне [0,1] до locate_and_validate.")
def post_crop_outside(w):
    _, url = clip(w)
    return post(w, url, manual_crop={**CROP, "x": 1.1})


@scenario(POST, "crop_too_small", 422, area=AREA,
          notes="Pydantic отклоняет ширину меньше 0.05 до locate_and_validate.")
def post_crop_too_small(w):
    _, url = clip(w)
    return post(w, url, manual_crop={**CROP, "width": 0.01})


@scenario(POST, "crop_overflows", 400, area=AREA,
          notes="Каждая координата валидна по схеме, но x + width выходит за границу.")
def post_crop_overflows(w):
    _, url = clip(w)
    return post(w, url, manual_crop={**CROP, "x": 0.8})


@scenario(POST, "foreign_folder", 404, area=AREA)
def post_foreign_folder(w):
    _, url = clip(w, account=w.other)
    return post(w, url)


@scenario(POST, "missing_file", 404, area=AREA)
def post_missing_file(w):
    run, _ = clip(w)
    return post(w, f"/files/{run.id}/absent.mp4")


@scenario(POST, "already_rendering", 409,
          code="Клип уже перерисовывается — дождитесь конца и повторите", area=AREA,
          notes="Первый POST создал настоящую ожидающую задачу в Redis DB 15; второй видит её через render_touches.")
def post_already_rendering(w):
    with queued(w) as (_, url, _, _):
        return post(w, url)


@scenario(GET, "queued", 200, area=AREA,
          notes="Настоящая ожидающая задача RQ в Redis DB 15.")
def get_queued(w):
    with queued(w) as (_, _, render_id, _):
        return expected(poll(w, render_id), "queued", position=0)


@scenario(GET, "running", 200, area=AREA,
          notes="Статус STARTED выставлен job.set_status без воркера; только этот сценарий синтетический по состоянию задачи.")
def get_running(w):
    from jobs import queue
    from rq.job import Job, JobStatus
    with queued(w) as (_, _, render_id, _):
        Job.fetch(render_id, connection=queue.render_queue().connection).set_status(JobStatus.STARTED)
        return expected(poll(w, render_id), "running")


@scenario(GET, "done", 200, area=AREA,
          notes="Настоящий RQ SimpleWorker обработал секундное видео 1280x720 в режиме manual; .ass убран.")
def get_done(w):
    with queued(w, video=True) as (_, _, render_id, _):
        worker()
        return expected(poll(w, render_id), "done", ok=True)


@scenario(GET, "done_refusal", 200, area=AREA,
          notes="После 202 удалён clean.mp4; настоящий RQ SimpleWorker получил отказ locate_and_validate.")
def get_done_refusal(w):
    with queued(w, video=True) as (run, url, render_id, _):
        os.remove(os.path.join(run.folder, os.path.basename(url)[:-4] + ".clean.mp4"))
        worker()
        return expected(poll(w, render_id), "done", ok=False, http_status=400)


@scenario(GET, "error", 200, area=AREA,
          notes="После 202 clean.mp4 испорчен; настоящий RQ SimpleWorker получил ошибку ffmpeg.")
def get_error(w):
    with queued(w, video=True) as (run, url, render_id, _):
        with open(os.path.join(run.folder, os.path.basename(url)[:-4] + ".clean.mp4"), "w") as handle:
            handle.write("x")
        worker()
        return expected(poll(w, render_id), "error")


@scenario(GET, "unauthorized", 401, code="Нужно войти", area=AREA)
def get_unauthorized(w):
    with queued(w) as (_, _, render_id, _):
        return poll(w, render_id, who=w.guest)


@scenario(GET, "unknown", 404, code="Перерисовка не найдена", area=AREA)
def get_unknown(w):
    return poll(w, uuid.uuid4())


@scenario(GET, "other_owner", 404, code="Перерисовка не найдена", area=AREA)
def get_other_owner(w):
    with queued(w) as (_, _, render_id, _):
        return poll(w, render_id, who=w.other.client)


@scenario(GET, "not_a_render", 404, code="Перерисовка не найдена", area=AREA,
          notes="RQ-задача другого типа с тем же форматом UUID и владельцем.")
def get_not_a_render(w):
    from jobs import bus, queue
    from rq.job import Job
    render_id = str(uuid.uuid4())
    target = queue.render_queue()
    target.enqueue("jobs.runner.run_job", str(uuid.uuid4()), job_id=render_id,
                   meta={"user_id": str(w.owner.user_id)})
    try:
        return poll(w, render_id)
    finally:
        Job.fetch(render_id, connection=bus.raw_client()).delete()
        if not target.job_ids:
            target.connection.srem("rq:queues", target.key)


@scenario(GET, "redis_unavailable", 404, code="Перерисовка не найдена", area=AREA,
          notes="Только на время GET bus.raw_client возвращает None; состояние Redis не меняется.")
def get_redis_unavailable(w):
    from jobs import bus
    with w.patched(bus, "raw_client", lambda: None):
        return poll(w, uuid.uuid4())


skipped(POST, "asd_unavailable", "Отказ зависит от набора моделей в образе; не закрепляем как стабильный ответ API.")
