"""История файлов клипа: переключение версии и возврат к исходнику (M)."""
import os

from .engine import scenario

AREA = "versions"
SWITCH = "POST /api/clips/switch-version"
RESTORE = "POST /api/clips/restore-title"


def clip(w, *, account=None):
    run = w.run(clips=("c1",), account=account)
    name = next(name for name in os.listdir(run.folder)
                if name.endswith(".mp4") and not name.endswith(".clean.mp4"))
    return run, f"/files/{run.id}/{name}"


def with_burn_version(w, *, activate_original=False):
    """Завести v2 тем же кодом, что прожиг, без ffmpeg: содержимое файла — заглушка мира."""
    from jobs import clip_versions

    run, url = clip(w)
    base = clip_versions.clean_base_of(url)
    clip_versions.ensure(run.folder, base)
    clip_versions.add(run.folder, base, "burn", changed=("horizontal",),
                      details={"subtitles": {"style": "marker_box", "position": "middle"}})
    if activate_original:
        clip_versions.activate(run.folder, base, "v1")
    return run, url


def switch(w, url, version="v1", *, who=None, **changes):
    return (who or w.owner.client).post("/api/clips/switch-version",
                                        json={"clip_url": url, "version_id": version, **changes})


def restore(w, url, *, who=None, **changes):
    return (who or w.owner.client).post("/api/clips/restore-title",
                                        json={"clip_url": url, **changes})


@scenario(SWITCH, "to_burn_version", 200, area=AREA,
          notes="История v1/v2 создана clip_versions.ensure/add; v1 активирована через activate. "
                "POST сам выбирает v2 и возвращает VersionResult. Содержимое mp4 — заглушка мира, ffmpeg не нужен.")
def switch_to_burn(w):
    _, url = with_burn_version(w, activate_original=True)
    return switch(w, url, "v2")


@scenario(SWITCH, "to_original", 200, area=AREA,
          notes="Настоящее переключение с активной v2 на исходную v1 через clip_versions.activate.")
def switch_to_original(w):
    _, url = with_burn_version(w)
    return switch(w, url)


@scenario(SWITCH, "same_version", 200, area=AREA,
          notes="Повторный выбор уже активной v1: сервер отвечает текущей историей.")
def switch_same(w):
    _, url = clip(w)
    return switch(w, url)


@scenario(SWITCH, "unauthorized", 401, code="Нужно войти", area=AREA)
def switch_guest(w):
    _, url = clip(w)
    return switch(w, url, who=w.guest)


@scenario(SWITCH, "email_not_verified", 403, code="email_not_verified", area=AREA)
def switch_unverified(w):
    _, url = clip(w)
    return switch(w, url, who=w.unverified.client)


@scenario(SWITCH, "missing_version", 400, area=AREA)
def switch_missing_version(w):
    _, url = clip(w)
    return switch(w, url, "")


@scenario(SWITCH, "empty_url", 400, area=AREA)
def switch_empty_url(w):
    return switch(w, "")


@scenario(SWITCH, "foreign_folder", 404, area=AREA)
def switch_foreign(w):
    _, url = clip(w, account=w.other)
    return switch(w, url)


@scenario(SWITCH, "missing_file", 404, area=AREA)
def switch_missing_file(w):
    run, _ = clip(w)
    return switch(w, f"/files/{run.id}/absent.mp4")


@scenario(SWITCH, "unknown_version", 404, area=AREA)
def switch_unknown_version(w):
    _, url = clip(w)
    return switch(w, url, "v99")


@scenario(SWITCH, "render_pending", 409, area=AREA,
          notes="queue.render_touches подменён на True внутри запроса: отдельную RQ-задачу этот маршрут не создаёт.")
def switch_pending(w):
    from jobs import queue
    _, url = clip(w)
    with w.patched(queue, "render_touches", lambda *args: True):
        return switch(w, url)


@scenario(SWITCH, "invalid_body", 422, area=AREA)
def switch_invalid_body(w):
    return w.owner.client.post("/api/clips/switch-version", json=[])


@scenario(RESTORE, "to_original", 200, area=AREA,
          notes="История v1/v2 создана clip_versions.ensure/add; активна v2. "
                "POST возвращает v1 без ffmpeg и добавляет restorable:false.")
def restore_to_original(w):
    _, url = with_burn_version(w)
    return restore(w, url)


@scenario(RESTORE, "already_original", 409, area=AREA)
def restore_original(w):
    _, url = clip(w)
    return restore(w, url)


@scenario(RESTORE, "unauthorized", 401, code="Нужно войти", area=AREA)
def restore_guest(w):
    _, url = clip(w)
    return restore(w, url, who=w.guest)


@scenario(RESTORE, "email_not_verified", 403, code="email_not_verified", area=AREA)
def restore_unverified(w):
    _, url = clip(w)
    return restore(w, url, who=w.unverified.client)


@scenario(RESTORE, "empty_url", 400, area=AREA)
def restore_empty_url(w):
    return restore(w, "")


@scenario(RESTORE, "foreign_folder", 404, area=AREA)
def restore_foreign(w):
    _, url = clip(w, account=w.other)
    return restore(w, url)


@scenario(RESTORE, "missing_file", 404, area=AREA)
def restore_missing_file(w):
    run, _ = clip(w)
    return restore(w, f"/files/{run.id}/absent.mp4")


@scenario(RESTORE, "render_pending", 409, area=AREA,
          notes="Активна v2; queue.render_touches подменён на True внутри вызова switch(v1).")
def restore_pending(w):
    from jobs import queue
    _, url = with_burn_version(w)
    with w.patched(queue, "render_touches", lambda *args: True):
        return restore(w, url)


@scenario(RESTORE, "invalid_body", 422, area=AREA)
def restore_invalid_body(w):
    return w.owner.client.post("/api/clips/restore-title", json=[])
