"""Готовые файлы прогона — в хранилище и в таблицу clips.

Заливка идёт по мере готовности каждого клипа, а не пачкой в конце: клип
показывается на странице сразу, как только нарезан, и ссылка на него должна
появляться тогда же.

Локальная папка результата при этом остаётся: это рабочая копия. Перерисовка
заголовка прожигает видео заново из неё, а уборка по сроку хранения удаляет и
её, и объекты в бакете одновременно. Пока машина одна, скачивать файл обратно
из бакета ради перерисовки незачем; со второй машиной (этап 9) это изменится.
"""
import os
import subprocess
import uuid
from datetime import timedelta

import blobs
from config import FFMPEG
from settings import settings

# Что за файл и с каким типом его отдавать. Тип важен: без него хранилище
# отдаст видео как application/octet-stream, и браузер скачает его вместо
# показа в плеере.
CONTENT_TYPES = {
    ".mp4": "video/mp4",
    ".ass": "text/plain; charset=utf-8",
    ".srt": "text/plain; charset=utf-8",
    ".jpg": "image/jpeg",
    ".png": "image/png",
    ".csv": "text/csv; charset=utf-8",
    ".json": "application/json",
}


def _expires_at(db=None, user_id=None):
    """Срок хранения файла: по тарифу владельца (этап 5), без него — из настроек."""
    from auth.sessions import now
    days = settings.retention_days
    if db is not None and user_id is not None:
        from jobs import quota
        days = quota.retention_days(db, user_id) or days
    return now() + timedelta(days=days)


def _put(db, job, path, name, kind, *, expected_bytes=None, uploaded=None, **fields):
    """Залить файл под ключом прогона и завести строку clips. Возвращает строку."""
    from sqlalchemy import select
    from models import Clip, DeletionTask, User

    # Lock the owner just like account deletion: a late render must not put
    # files back into storage after the account has been closed.
    owner = db.get(User, job.user_id, with_for_update=True)
    if owner is None or owner.deleted_at is not None:
        raise RuntimeError("account_deleted")

    size = os.path.getsize(path)
    if uploaded is None or expected_bytes is None:
        raise RuntimeError("upload_budget_preflight_required")
    if expected_bytes is not None and size > expected_bytes:
        raise RuntimeError("output_changed_during_upload")
    key = blobs.key_for(job.user_id, job.id, name)
    if db.scalar(select(Clip.id).where(Clip.storage_key == key)) is not None:
        raise RuntimeError("output_key_already_recorded")
    if any(key in (payload or {}).get("keys", []) for payload in db.scalars(
            select(DeletionTask.payload).where(DeletionTask.user_id == job.user_id))):
        raise RuntimeError("output_key_pending_cleanup")
    extension = os.path.splitext(path)[1].lower()
    # Include the key before PUT: a transport error can occur after S3
    # accepted the object but before the client received its response.
    uploaded.append((key, size))
    blobs.put_file(key, path, CONTENT_TYPES.get(extension))

    if "expires_at" not in fields:
        fields["expires_at"] = _expires_at(db, job.user_id)
    clip = Clip(job_id=job.id, user_id=job.user_id, kind=kind, storage_key=key,
                bytes=size, **fields)
    db.add(clip)
    db.flush()
    return clip


def _store(db, job, output_dir, filename, kind, *, expected_bytes=None,
           uploaded=None, **fields):
    """Один файл: залить и завести строку. Возвращает id строки или None."""
    # Имени может не быть вовсе: у клипа без вертикали vertical_file пуст, а
    # это самый частый случай. Проверка — до сборки пути, иначе os.path.join
    # падает на None и роняет заливку всего клипа.
    if not filename:
        return None
    path = os.path.join(output_dir, filename)
    if not os.path.isfile(path):
        return None
    if expected_bytes is None:
        raise RuntimeError("output_appeared_after_budget_check")
    return str(_put(db, job, path, filename, kind,
                    expected_bytes=expected_bytes, uploaded=uploaded, **fields).id)


def _compensate_failed_upload(user_id, job_id, uploaded):
    """Delete PUTs whose Clip transaction failed; retry durably if S3 is down."""
    if not uploaded:
        return
    from sqlalchemy import select
    from db import session_factory
    from models import Clip, DeletionTask

    sizes = dict(uploaded)
    keys = list(sizes)
    try:
        # A commit error can mean that its response was lost after a successful
        # commit. Never delete an object that a new transaction sees in Clip.
        with session_factory()() as db:
            recorded = set(db.scalars(select(Clip.storage_key).where(
                Clip.storage_key.in_(keys))))
        keys = [key for key in keys if key not in recorded]
    except Exception as exc:  # noqa: BLE001 — ambiguous commit; keep the data
        print(f"Не удалось проверить откат загрузки {job_id} "
              f"({type(exc).__name__}: {exc}); нужна сверка бакета", flush=True)
        return
    if not keys:
        return
    try:
        blobs.delete_keys(keys)
        return
    except Exception as exc:  # noqa: BLE001 — preserve a retry intent below
        print(f"Не удалось откатить загрузку {job_id} ({type(exc).__name__}: {exc})",
              flush=True)
    try:
        with session_factory()() as db:
            db.add(DeletionTask(kind="objects", user_id=user_id,
                                job_id=uuid.UUID(str(job_id)),
                                payload={"bucket": settings.storage_bucket or "",
                                         "keys": keys,
                                         "bytes": sum(sizes[key] for key in keys)}))
            db.commit()
    except Exception as exc:  # noqa: BLE001 — storage audit finds any orphan
        print(f"Не удалось записать повтор очистки {job_id} "
              f"({type(exc).__name__}: {exc})", flush=True)


def _prepare_upload(db, job, paths):
    """Fence expiry and reserve room before the first storage PUT."""
    from sqlalchemy import select
    from models import Job, User
    from jobs import output_budget

    owner = db.get(User, job.user_id, with_for_update=True)
    if owner is None or owner.deleted_at is not None:
        raise RuntimeError("account_deleted")
    # Hold the parent row lock through PUT and Clip commit. Expiry takes the
    # same lock before it marks the run deleting; no object can appear after
    # its prefix deletion, even if this worker was already preparing a file.
    parent = db.execute(select(Job).where(Job.id == job.id).with_for_update()
                        .execution_options(populate_existing=True)).scalar_one_or_none()
    if parent is None or parent.retention_state != "live":
        raise RuntimeError("run_expired")
    sizes = {path: os.path.getsize(path) for path in paths if path and os.path.isfile(path)}
    output_budget.require_room(db, job.user_id, sum(sizes[path] for path in paths
                                                     if path in sizes))
    return sizes


def thumbnail(output_dir, clip_file, duration):
    """Кадр из середины клипа — для истории прогонов.

    Без него список в профиле — это список текста, а по названию, которое
    придумала модель, свой клип узнаёшь не всегда. Один кадр стоит один вызов
    ffmpeg без перекодирования всего видео.
    """
    source = os.path.join(output_dir, clip_file)
    if not os.path.isfile(source):
        return None
    name = os.path.splitext(clip_file)[0] + ".jpg"
    target = os.path.join(output_dir, name)
    middle = max(0.0, float(duration or 0) / 2)
    try:
        subprocess.run(
            [FFMPEG, "-v", "error", "-y", "-ss", f"{middle:.2f}", "-i", source,
             "-frames:v", "1", "-vf", "scale=480:-2", "-q:v", "4", target],
            check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=60)
    except (subprocess.SubprocessError, OSError) as exc:
        # Без превью история работает, просто без картинки.
        print(f"  превью не получилось ({exc})")
        return None
    return name if os.path.isfile(target) else None


def store_clip(job_id, record, output_dir, expires_at=None):
    """Все файлы одного клипа. Возвращает {вид: id} для записи клипа.

    `expires_at` — срок хранения, если он должен совпасть с чужим: клип,
    дорезанный к прогону, живёт столько же, сколько остальные клипы прогона,
    а не неделю от дня дорезки."""
    from db import session_factory
    from models import Job

    clip_file = record.get("clip")
    base = os.path.splitext(clip_file or "")[0]
    subtitle = next((base + ext for ext in (".ass", ".srt")
                     if os.path.isfile(os.path.join(output_dir, base + ext))), None)
    # Слова клипа — данные для вкладки «Субтитры» (план 2026-10-07): из них
    # субтитры собираются любым стилем после нарезки.
    words = base + ".words.json"
    thumb = thumbnail(output_dir, clip_file, record.get("duration_s"))

    common = {
        "title": record.get("title") or "",
        "candidate_id": str(record.get("candidate_id") or "")[:64],
        "duration_sec": record.get("duration_s"),
    }
    if expires_at is not None:
        common["expires_at"] = expires_at

    uploaded = []
    owner_id = None
    try:
        with session_factory()() as db:
            job = db.get(Job, job_id)
            if job is None:
                return {}
            owner_id = job.user_id
            names = (clip_file, record.get("vertical_file"), subtitle, words, thumb)
            sizes = _prepare_upload(db, job, [os.path.join(output_dir, name)
                                              for name in names if name])
            def size_of(name):
                return sizes.get(os.path.join(output_dir, name)) if name else None
            ids = {
                "horizontal": _store(db, job, output_dir, clip_file, "horizontal",
                                     expected_bytes=size_of(clip_file), uploaded=uploaded,
                                     **common),
                "vertical": _store(db, job, output_dir, record.get("vertical_file"),
                                   "vertical", expected_bytes=size_of(record.get("vertical_file")),
                                   uploaded=uploaded, **common),
                "subtitle": _store(db, job, output_dir, subtitle, "subtitle",
                                   expected_bytes=size_of(subtitle), uploaded=uploaded,
                                   **common),
                "words": _store(db, job, output_dir, words, "words",
                                expected_bytes=size_of(words), uploaded=uploaded,
                                **common),
                "thumb": _store(db, job, output_dir, thumb, "thumb",
                                expected_bytes=size_of(thumb), uploaded=uploaded,
                                **common),
            }
            db.commit()
    except Exception:
        _compensate_failed_upload(owner_id, job_id, uploaded)
        raise
    return {kind: value for kind, value in ids.items() if value}


def store_plot(job_id, output_dir):
    """График активности прогона. Один на прогон."""
    from db import session_factory
    from models import Job

    uploaded = []
    owner_id = None
    try:
        with session_factory()() as db:
            job = db.get(Job, job_id)
            if job is None:
                return None
            owner_id = job.user_id
            plot = os.path.join(output_dir, "engagement_plot.png")
            sizes = _prepare_upload(db, job, [plot])
            plot_id = _store(db, job, output_dir, "engagement_plot.png", "plot",
                             expected_bytes=sizes.get(plot), uploaded=uploaded)
            db.commit()
    except Exception:
        _compensate_failed_upload(owner_id, job_id, uploaded)
        raise
    return plot_id


def store_version(job_id, paths, title, *, publish_filename=None,
                  publish_user_id=None, before_commit=None):
    """Новая версия файлов клипа после перерисовки заголовка.

    `paths` — {вид: путь к файлу}. Возвращает ({вид: id строки}, {вид: ссылка}).

    Ключ версии — `.../runs/<задача>/v<N>/<файл>`: имя файла прежнее, поэтому и
    имя при скачивании прежнее, а прошлая версия остаётся по своему ключу. Срок
    хранения версия берёт у своего прогона: перерисовка не должна продлевать
    жизнь файлам, иначе ею можно было бы держать клипы вечно.

    A renderer supplies all three publication arguments. Its local manifest
    records the new Clip IDs before the same database commit publishes those
    rows and Job.result. A worker death can then be resolved by the manifest
    journal without leaving committed rows invisible to the user.
    """
    from sqlalchemy import select

    from db import session_factory
    from models import Clip, Job

    publishing = any(value is not None for value in
                     (publish_filename, publish_user_id, before_commit))
    if publishing and (not publish_filename or publish_user_id is None
                       or before_commit is None
                       or os.path.basename(publish_filename) != publish_filename):
        raise ValueError("version_publication_incomplete")

    ids, urls = {}, {}
    uploaded = []
    owner_id = None
    try:
        with session_factory()() as db:
            job = db.get(Job, job_id)
            if job is None:
                if publishing:
                    raise RuntimeError("run_expired")
                return ids, urls
            owner_id = job.user_id
            sizes = _prepare_upload(db, job, list(paths.values()))
            if publishing and str(owner_id) != str(publish_user_id):
                raise RuntimeError("account_deleted")
            for kind, path in paths.items():
                if not path or not os.path.isfile(path):
                    continue
                name = os.path.basename(path)
                # Сравнение имени — в Python, а не через LIKE: в именах клипов
                # полно подчёркиваний, а в LIKE это «любой символ».
                same = [row for row in db.execute(
                    select(Clip).where(Clip.job_id == job.id, Clip.kind == kind)
                    .order_by(Clip.created_at)).scalars()
                    if row.storage_key.rsplit("/", 1)[-1] == name]
                fields = {"title": title}
                if same:
                    fields.update(candidate_id=same[-1].candidate_id,
                                  duration_sec=same[-1].duration_sec,
                                  expires_at=same[-1].expires_at)
                clip = _put(db, job, path, f"v{len(same) + 1}/{name}", kind,
                            expected_bytes=sizes[path], uploaded=uploaded, **fields)
                ids[kind] = str(clip.id)
                urls[kind] = blobs.signed_url(clip.storage_key, download_name=name)
            if publishing:
                if not ids:
                    raise RuntimeError("render_version_empty")
                before_commit(ids)
                from jobs.service import _apply_clip_update
                if not _apply_clip_update(job, publish_filename, title or None, ids):
                    raise RuntimeError("Clip result disappeared before version publication")
            db.commit()
    except Exception:
        _compensate_failed_upload(owner_id, job_id, uploaded)
        raise
    return ids, urls
