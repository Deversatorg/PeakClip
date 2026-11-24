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
import re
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


def _lock_upload(db, job, *, publisher=False):
    """Fence account/run deletion while a publication holds its transaction."""
    from sqlalchemy import select
    from models import Job, User

    owner = db.get(User, job.user_id, with_for_update=True)
    if owner is None or owner.deleted_at is not None:
        raise RuntimeError("account_deleted")
    # Normal edits hold the parent row through PUT to fence retention. The
    # independent publisher instead holds the owner row only: the GPU must
    # be able to commit running -> publishing without waiting for slow S3.
    # Publication is never made terminal while an item is in flight, and
    # retention/manual deletion only claim terminal jobs. Account deletion
    # takes this same owner lock before it checks for active jobs.
    statement = select(Job).where(Job.id == job.id)
    if not publisher:
        statement = statement.with_for_update()
    parent = db.execute(statement.execution_options(populate_existing=True)).scalar_one_or_none()
    if parent is None or parent.retention_state != "live":
        raise RuntimeError("run_expired")
    if publisher and parent.status not in ("running", "publishing"):
        raise RuntimeError("publication_not_active")
    if publisher and (parent.publication_data or {}).get("cancel_requested"):
        raise RuntimeError("publication_cancelled")
    return parent


def _prepare_upload(db, job, paths, *, publisher=False):
    """Fence expiry and check the complete batch before reserving its bytes."""
    from jobs import output_budget

    _lock_upload(db, job, publisher=publisher)
    sizes = {path: os.path.getsize(path) for path in paths if path and os.path.isfile(path)}
    output_budget.require_room(db, job.user_id, sum(sizes[path] for path in paths
                                                     if path in sizes))
    return sizes


def _reserve_upload(db, job, specs, *, publisher=False):
    """Commit every prospective S3 key before the first PUT.

    A separate publication transaction may then die at any instruction. The
    committed rows retain both cleanup targets and the account byte charge.
    """
    from sqlalchemy import select
    from models import Clip, DeletionTask, UploadIntent

    specs = [spec for spec in specs if spec["path"] and os.path.isfile(spec["path"])]
    sizes = _prepare_upload(db, job, [spec["path"] for spec in specs],
                            publisher=publisher)
    if not specs:
        return None, []
    batch_id = uuid.uuid4()
    planned = []
    for spec in specs:
        item = dict(spec, size=sizes[spec["path"]],
                    key=blobs.key_for(job.user_id, job.id, spec["name"]))
        key = item["key"]
        if db.scalar(select(Clip.id).where(Clip.storage_key == key)) is not None:
            raise RuntimeError("output_key_already_recorded")
        if db.scalar(select(UploadIntent.id).where(
                UploadIntent.storage_key == key)) is not None:
            raise RuntimeError("output_key_upload_in_progress")
        if any(key in (payload or {}).get("keys", []) for payload in db.scalars(
                select(DeletionTask.payload).where(DeletionTask.user_id == job.user_id))):
            raise RuntimeError("output_key_pending_cleanup")
        db.add(UploadIntent(batch_id=batch_id, user_id=job.user_id,
                            job_id=job.id, bucket=settings.storage_bucket or "",
                            target_id=blobs.target_id(),
                            storage_key=key, bytes=item["size"]))
        planned.append(item)
    db.commit()
    return batch_id, planned


def _claim_upload(db, job, batch_id, planned, *, publisher=False):
    """Exclude the cleaner and validate the durable reservation before PUT."""
    from sqlalchemy import select
    from models import UploadIntent

    _lock_upload(db, job, publisher=publisher)
    if batch_id is None:
        if planned:
            raise RuntimeError("upload_intent_missing")
        return []
    rows = list(db.scalars(select(UploadIntent).where(
        UploadIntent.batch_id == batch_id).with_for_update()))
    expected = {item["key"]: item["size"] for item in planned}
    actual = {row.storage_key: row.bytes for row in rows}
    if (actual != expected or any(row.user_id != job.user_id or row.job_id != job.id
                                  or row.bucket != (settings.storage_bucket or "")
                                  or row.target_id != blobs.target_id()
                                  for row in rows)):
        raise RuntimeError("upload_intent_missing")
    return rows


def _reuse_committed_upload(db, job, specs, *, publisher=False):
    """Return IDs for an already committed, matching publication.

    The S3 writes and Clip rows are published as one batch. If the caller lost
    the reply after commit, a retry must recognize those rows instead of trying
    to PUT the same keys again. Partial or inconsistent rows are ambiguous and
    fail closed.
    """
    from sqlalchemy import select
    from models import Clip, DeletionTask, UploadIntent

    _lock_upload(db, job, publisher=publisher)
    specs = [spec for spec in specs if spec.get("name")]
    if not specs:
        return None
    keys = {blobs.key_for(job.user_id, job.id, spec["name"]): spec
            for spec in specs}
    rows = list(db.scalars(select(Clip).where(
        Clip.storage_key.in_(keys)).with_for_update()))
    if not rows:
        return None
    by_key = {row.storage_key: row for row in rows}
    if set(by_key) != set(keys):
        raise RuntimeError("output_key_already_recorded")

    if any(not os.path.isfile(spec["path"]) for spec in keys.values()):
        raise RuntimeError("output_source_missing")

    intents = set(db.scalars(select(UploadIntent.storage_key).where(
        UploadIntent.storage_key.in_(keys))))
    if intents:
        raise RuntimeError("output_key_upload_in_progress")
    pending_deletes = [payload for payload in db.scalars(select(DeletionTask.payload).where(
        DeletionTask.user_id == job.user_id))]
    if any(key in (payload or {}).get("keys", [])
           for payload in pending_deletes for key in keys):
        raise RuntimeError("output_key_pending_cleanup")

    ids = {}
    for key, spec in keys.items():
        row = by_key[key]
        fields = spec.get("fields") or {}
        if (row.job_id != job.id or row.user_id != job.user_id
                or row.kind != spec["kind"]
                or row.bytes != os.path.getsize(spec["path"])
                or any(getattr(row, name) != value for name, value in fields.items())):
            raise RuntimeError("output_key_already_recorded")
        ids[row.kind] = str(row.id)
    return ids


def _recover_failed_batch(batch_id):
    """Ordinary failures clean now; process death leaves the same durable work."""
    if batch_id is None:
        return
    try:
        from jobs.upload_intents import recover_batch
        recover_batch(batch_id)
    except Exception as exc:  # noqa: BLE001 — retain intent for hourly retry
        print(f"Не удалось сверить загрузку {batch_id} "
              f"({type(exc).__name__}: {exc}); повторит cleaner", flush=True)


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


def store_clip(job_id, record, output_dir, expires_at=None, *, publisher=False,
               before_commit=None):
    """Все файлы одного клипа. Возвращает {вид: id} для записи клипа.

    `expires_at` — срок хранения, если он должен совпасть с чужим: клип,
    дорезанный к прогону, живёт столько же, сколько остальные клипы прогона,
    а не неделю от дня дорезки. `before_commit(db, ids)` может сохранить
    ссылку на клип в этой же транзакции."""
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

    specs = [{"kind": kind, "name": name, "path": os.path.join(output_dir, name),
              "fields": common}
             for kind, name in (("horizontal", clip_file),
                                ("vertical", record.get("vertical_file")),
                                ("subtitle", subtitle),
                                ("words", words if os.path.isfile(
                                    os.path.join(output_dir, words)) else None),
                                ("thumb", thumb)) if name]
    with session_factory()() as db:
        job = db.get(Job, job_id)
        if job is None:
            return {}
        existing = _reuse_committed_upload(db, job, specs, publisher=publisher)
        if existing is not None:
            if before_commit is not None:
                before_commit(db, existing)
                db.commit()
            return existing
    batch_id = None
    try:
        with session_factory()() as db:
            job = db.get(Job, job_id)
            if job is None:
                return {}
            batch_id, planned = _reserve_upload(db, job, specs, publisher=publisher)
        with session_factory()() as db:
            job = db.get(Job, job_id)
            if job is None:
                raise RuntimeError("run_expired")
            intents = _claim_upload(db, job, batch_id, planned, publisher=publisher)
            uploaded = []
            ids = {}
            for item in planned:
                clip = _put(db, job, item["path"], item["name"], item["kind"],
                            expected_bytes=item["size"], uploaded=uploaded,
                            **item["fields"])
                ids[item["kind"]] = str(clip.id)
            for intent in intents:
                db.delete(intent)
            if before_commit is not None:
                before_commit(db, ids)
            db.commit()
    except Exception:
        _recover_failed_batch(batch_id)
        raise
    return ids


def store_plot(job_id, output_dir, *, publisher=False):
    """График активности прогона. Один на прогон."""
    from db import session_factory
    from models import Job

    specs = [{
        "kind": "plot", "name": "engagement_plot.png",
        "path": os.path.join(output_dir, "engagement_plot.png"), "fields": {},
    }]
    with session_factory()() as db:
        job = db.get(Job, job_id)
        if job is None:
            return None
        existing = _reuse_committed_upload(db, job, specs, publisher=publisher)
        if existing is not None:
            return existing.get("plot")

    batch_id = None
    try:
        with session_factory()() as db:
            job = db.get(Job, job_id)
            if job is None:
                return None
            batch_id, planned = _reserve_upload(db, job, specs, publisher=publisher)
        with session_factory()() as db:
            job = db.get(Job, job_id)
            if job is None:
                raise RuntimeError("run_expired")
            intents = _claim_upload(db, job, batch_id, planned, publisher=publisher)
            uploaded = []
            plot_id = None
            for item in planned:
                clip = _put(db, job, item["path"], item["name"], "plot",
                            expected_bytes=item["size"], uploaded=uploaded)
                plot_id = str(clip.id)
            for intent in intents:
                db.delete(intent)
            db.commit()
    except Exception:
        _recover_failed_batch(batch_id)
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
    batch_id = None
    try:
        with session_factory()() as db:
            job = db.get(Job, job_id)
            if job is None:
                if publishing:
                    raise RuntimeError("run_expired")
                return ids, urls
            if publishing and str(job.user_id) != str(publish_user_id):
                raise RuntimeError("account_deleted")
            # Version numbers must be chosen under the same job lock used by
            # competing renders and expiry. Otherwise both can plan v<N>.
            _lock_upload(db, job)
            specs = []
            for kind, path in paths.items():
                if not path or not os.path.isfile(path):
                    continue
                name = os.path.basename(path)
                # Compare basenames in Python: SQL LIKE treats '_' as a wildcard.
                same = [row for row in db.execute(
                    select(Clip).where(Clip.job_id == job.id, Clip.kind == kind)
                    .order_by(Clip.created_at)).scalars()
                    if row.storage_key.rsplit("/", 1)[-1] == name]
                fields = {"title": title}
                if same:
                    fields.update(candidate_id=same[-1].candidate_id,
                                  duration_sec=same[-1].duration_sec,
                                  expires_at=same[-1].expires_at)
                # Pruning removes old Clip rows. Counting surviving rows would
                # reuse a storage key and could make an old signed URL point to
                # new content; the highest retained version is monotonic.
                versions = [int(match.group(1)) for row in same
                            if (match := re.fullmatch(
                                r"v([0-9]+)", row.storage_key.rsplit("/", 2)[-2]))]
                next_version = max(versions, default=1) + 1
                specs.append({"kind": kind, "name": f"v{next_version}/{name}",
                              "path": path, "fields": fields,
                              "download_name": name})
            batch_id, planned = _reserve_upload(db, job, specs)
        with session_factory()() as db:
            job = db.get(Job, job_id)
            if job is None:
                raise RuntimeError("run_expired")
            intents = _claim_upload(db, job, batch_id, planned)
            if publishing and str(job.user_id) != str(publish_user_id):
                raise RuntimeError("account_deleted")
            uploaded = []
            for item in planned:
                clip = _put(db, job, item["path"], item["name"], item["kind"],
                            expected_bytes=item["size"], uploaded=uploaded,
                            **item["fields"])
                ids[item["kind"]] = str(clip.id)
                # Reuse the same expiry gate as history and refreshed links.
                # A render near retention expiry must not mint a fresh full-TTL
                # URL for bytes that are about to be removed.
                from jobs.links import url_for_clip
                urls[item["kind"]] = url_for_clip(clip)
            if publishing:
                if not ids:
                    raise RuntimeError("render_version_empty")
                before_commit(ids)
                from jobs.service import _apply_clip_update
                if not _apply_clip_update(job, publish_filename, title or None, ids):
                    raise RuntimeError("Clip result disappeared before version publication")
            for intent in intents:
                db.delete(intent)
            db.commit()
    except Exception:
        _recover_failed_batch(batch_id)
        raise
    return ids, urls
