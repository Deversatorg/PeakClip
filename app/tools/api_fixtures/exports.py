"""Экспорт клипов: прожиг, чистый исходник и выдача ссылок (M)."""
import os
from contextlib import contextmanager

from .engine import scenario
from .versions import clip

AREA = "exports"
TITLE = "POST /api/clips/rerender-title"
BATCH = "POST /api/clips/rerender-title-batch"
SOURCE = "GET /api/clips/source"
URL = "GET /api/clips/{clip_id}/url"
GET_DOWNLOAD = "GET /api/clips/{clip_id}/download"
POST_DOWNLOAD = "POST /api/clips/{clip_id}/download"


def title(w, url, *, who=None, reset_limit=True, **changes):
    if reset_limit:
        from auth import ratelimit
        key = f"render:{w.owner.user_id}"
        ratelimit._local_hits.pop(key, None)  # noqa: SLF001 — независимые сценарии
        client = ratelimit._client()  # noqa: SLF001
        if client is not None:
            client.delete(key)
        if key not in w.limited:
            w.limited.append(key)
    return (who or w.owner.client).post(TITLE.split(" ", 1)[1], json={
        "clip_url": url, "new_title": "Новое название", **changes,
    })


def batch(w, items, *, who=None):
    return (who or w.owner.client).post(BATCH.split(" ", 1)[1], json={"items": items})


def source(w, url, *, who=None, target="horizontal"):
    return (who or w.owner.client).get(SOURCE.split(" ", 1)[1], params={
        "clip": url, "target": target,
    })


@contextmanager
def queued(w, answer):
    """Убрать только созданную этим сценарием RQ-задачу."""
    from jobs import queue
    from rq.job import Job

    if answer.status_code != 202:
        raise RuntimeError(f"ожидалась очередь: {answer.status_code} {answer.text}")
    render_id = answer.json()["render_id"]
    try:
        yield answer
    finally:
        target = queue.render_queue()
        Job.fetch(render_id, connection=target.connection).delete()
        target.connection.delete(f"rq:results:{render_id}")
        if not target.job_ids:
            target.connection.srem("rq:queues", target.key)


def clip_url(w, *, account=None):
    _, url = clip(w, account=account)
    return url


def stable_file(folder, filename):
    """FileResponse строит ETag из размера и mtime; заглушке нужен постоянный mtime."""
    path = os.path.join(folder, filename)
    os.utime(path, (1_700_000_000, 1_700_000_000))


@scenario(TITLE, "queued", 202, area=AREA,
          notes="Настоящая задача RQ в Redis DB 15; воркер не запущен, задача удалена после ответа.")
def title_queued(w):
    with queued(w, title(w, clip_url(w))) as answer:
        return answer


@scenario(TITLE, "unauthorized", 401, code="Нужно войти", area=AREA)
def title_unauthorized(w):
    return title(w, clip_url(w), who=w.guest)


@scenario(TITLE, "email_not_verified", 403, code="email_not_verified", area=AREA)
def title_unverified(w):
    return title(w, clip_url(w), who=w.unverified.client)


@scenario(TITLE, "empty_title", 400, area=AREA)
def title_empty(w):
    return title(w, clip_url(w), new_title=" ")


@scenario(TITLE, "empty_url", 400, area=AREA)
def title_empty_url(w):
    return title(w, "")


@scenario(TITLE, "foreign_folder", 404, area=AREA)
def title_foreign(w):
    return title(w, clip_url(w, account=w.other))


@scenario(TITLE, "missing_file", 404, area=AREA)
def title_missing(w):
    run, _ = clip(w)
    return title(w, f"/files/{run.id}/absent.mp4")


@scenario(TITLE, "invalid_body", 422, area=AREA)
def title_invalid(w):
    return w.owner.client.post(TITLE.split(" ", 1)[1], json=[])


@scenario(TITLE, "rate_limited", 429, area=AREA,
          notes="Счётчик render заполнен настоящими ratelimit.hit в Redis DB 15.")
def title_limited(w):
    w.exhaust(w.owner, "render")
    return title(w, clip_url(w), reset_limit=False)


@scenario(TITLE, "already_rendering", 409, area=AREA,
          notes="Настоящая ожидающая задача RQ касается того же файла; второй POST видит её.")
def title_parallel(w):
    url = clip_url(w)
    with queued(w, title(w, url)):
        return title(w, url)


@scenario(BATCH, "queued", 202, area=AREA,
          notes="Настоящая задача RQ с одним клипом; удалена после ответа.")
def batch_queued(w):
    with queued(w, batch(w, [{"clip_url": clip_url(w), "new_title": "Пачка"}])) as answer:
        return answer


@scenario(BATCH, "empty", 200, area=AREA)
def batch_empty(w):
    return batch(w, [])


@scenario(BATCH, "unauthorized", 401, code="Нужно войти", area=AREA)
def batch_guest(w):
    return batch(w, [], who=w.guest)


@scenario(BATCH, "email_not_verified", 403, code="email_not_verified", area=AREA)
def batch_unverified(w):
    return batch(w, [], who=w.unverified.client)


@scenario(BATCH, "invalid_body", 422, area=AREA)
def batch_invalid(w):
    return w.owner.client.post(BATCH.split(" ", 1)[1], json={"items": "wrong"})


@scenario(BATCH, "rate_limited", 429, area=AREA,
          notes="Счётчик render-batch заполнен настоящими ratelimit.hit в Redis DB 15.")
def batch_limited(w):
    from auth import ratelimit
    from settings import settings
    key = f"render-batch:{w.owner.user_id}"
    w.limited.append(key)
    limit = max(1, settings.renders_per_hour // 10)
    for _ in range(limit):
        ratelimit.hit(key, limit, 3600)
    return batch(w, [])


@scenario(SOURCE, "horizontal", 200, area=AREA,
          notes="Файл .clean.mp4 — заглушка мира; маршрут и заголовки настоящие.")
def source_horizontal(w):
    run, url = clip(w)
    stable_file(run.folder, os.path.basename(url)[:-4] + ".clean.mp4")
    return source(w, url)


@scenario(SOURCE, "vertical", 200, area=AREA,
          notes="Чистый вертикальный мастер — заглушка мира; маршрут и заголовки настоящие.")
def source_vertical(w):
    run, url = clip(w)
    name = os.path.basename(url)
    base = name[:-4]
    with open(os.path.join(run.folder, base + "_vertical.clean.mp4"), "wb") as handle:
        handle.write(b"vertical-source")
    stable_file(run.folder, base + "_vertical.clean.mp4")
    return source(w, url, target="vertical")


@scenario(SOURCE, "vertical_v1_fallback", 200, area=AREA,
          notes="Чистого вертикального мастера нет; маршрут отдаёт сохранённую v1-заглушку.")
def source_vertical_v1(w):
    run, url = clip(w)
    base = os.path.basename(url)[:-4]
    with open(os.path.join(run.folder, base + "_vertical.v1.mp4"), "wb") as handle:
        handle.write(b"vertical-v1")
    stable_file(run.folder, base + "_vertical.v1.mp4")
    return source(w, url, target="vertical")


@scenario(SOURCE, "no_source", 404, area=AREA)
def source_missing_master(w):
    return source(w, clip_url(w), target="vertical")


@scenario(SOURCE, "unauthorized", 401, code="Нужно войти", area=AREA)
def source_guest(w):
    return source(w, clip_url(w), who=w.guest)


@scenario(SOURCE, "foreign_folder", 404, area=AREA)
def source_foreign(w):
    return source(w, clip_url(w, account=w.other))


@scenario(SOURCE, "invalid_target", 422, area=AREA)
def source_invalid(w):
    return source(w, clip_url(w), target="square")


@contextmanager
def stored_clip(w, *, account=None):
    """Настоящая строка Clip; подменена только подпись S3, без обращения к бакету."""
    import blobs
    from db import session_factory
    from models import Clip
    from settings import settings

    account = account or w.owner
    run, url = clip(w, account=account)
    filename = os.path.basename(url)
    with session_factory()() as db:
        row = Clip(job_id=run.id, user_id=account.user_id, kind="horizontal",
                   storage_key=blobs.key_for(account.user_id, run.id, filename),
                   bytes=1, title="Клип c1", candidate_id="c1")
        db.add(row)
        db.commit()
        clip_id = str(row.id)

    def sign(key, download_name=None, seconds=None, disposition="inline"):
        from urllib.parse import quote
        header = f"{disposition}; filename*=UTF-8''{quote(download_name or os.path.basename(key))}"
        return ("https://fixture-storage.invalid/fixture-bucket/" + quote(key)
                + "?response-content-disposition=" + quote(header, safe=""))

    with w.patched(settings, "storage_bucket", "fixture-bucket"), \
         w.patched(blobs, "signed_url", sign):
        yield clip_id


def link(w, route, clip_id, *, who=None, filename=None):
    client = who or w.owner.client
    path = route.split(" ", 1)[1].replace("{clip_id}", clip_id)
    if route.startswith("POST "):
        return client.post(path, json={"filename": filename}) if filename is not None else client.post(path)
    return client.get(path)


for _route in (URL, GET_DOWNLOAD, POST_DOWNLOAD):
    def register(route):
        @scenario(route, "own", 307 if route == GET_DOWNLOAD else 200, area=AREA,
                  notes="Настоящая запись Clip и проверка владельца; только подпись S3 подменена "
                        "на детерминированную ссылку fixture-storage.invalid. Бакет не затронут.")
        def own(w):
            with stored_clip(w) as clip_id:
                return link(w, route, clip_id)

        @scenario(route, "unauthorized", 401, code="Нужно войти", area=AREA)
        def guest(w):
            with stored_clip(w) as clip_id:
                return link(w, route, clip_id, who=w.guest)

        @scenario(route, "foreign_clip", 404, code="Файл не найден", area=AREA)
        def foreign(w):
            with stored_clip(w, account=w.other) as clip_id:
                return link(w, route, clip_id)

        @scenario(route, "unknown_clip", 404, code="Файл не найден", area=AREA)
        def unknown(w):
            return link(w, route, "00000000-0000-0000-0000-000000000001")

        return own, guest, foreign, unknown

    register(_route)


@scenario(POST_DOWNLOAD, "own_named", 200, area=AREA, sha="312db5f",
          notes="Имя Мой клип.mp4 передано POST и дошло до response-content-disposition. "
                "Настоящая Clip и проверка владельца; подпись S3 подменена детерминированной ссылкой.")
def named_download(w):
    from urllib.parse import parse_qs, quote, urlparse
    with stored_clip(w) as clip_id:
        answer = link(w, POST_DOWNLOAD, clip_id, filename="Мой клип.mp4")
        if answer.status_code == 200:
            signed = answer.json()["url"]
            header = parse_qs(urlparse(signed).query)["response-content-disposition"][0]
            if header != f"attachment; filename*=UTF-8''{quote('Мой клип.mp4')}":
                raise RuntimeError(f"имя не дошло до Content-Disposition: {header}")
        return answer


@scenario(POST_DOWNLOAD, "filename_too_long", 422, area=AREA, sha="312db5f",
          notes="Pydantic ограничивает имя для Content-Disposition 180 символами.")
def long_download_name(w):
    with stored_clip(w) as clip_id:
        return link(w, POST_DOWNLOAD, clip_id, filename="x" * 181)


@scenario(POST_DOWNLOAD, "dot_name_falls_back", 200, area=AREA, sha="05c5fbd",
          notes="Имя '..' не попадает в Content-Disposition; сервер берёт имя файла из ключа Clip. "
                "Подмена только S3-подписи, как в own_named.")
def dot_download_name(w):
    from urllib.parse import parse_qs, quote, urlparse
    with stored_clip(w) as clip_id:
        answer = link(w, POST_DOWNLOAD, clip_id, filename="..")
        if answer.status_code == 200:
            signed = answer.json()["url"]
            header = parse_qs(urlparse(signed).query)["response-content-disposition"][0]
            expected = f"attachment; filename*=UTF-8''{quote('clip_1_0-01-00_Клип c1.mp4')}"
            if header != expected:
                raise RuntimeError(f"имя '..' не заменено именем ключа: {header}")
        return answer
