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
}


def _expires_at(db=None, user_id=None):
    """Срок хранения файла: по тарифу владельца (этап 5), без него — из настроек."""
    from auth.sessions import now
    days = settings.retention_days
    if db is not None and user_id is not None:
        from jobs import quota
        days = quota.retention_days(db, user_id) or days
    return now() + timedelta(days=days)


def _put(db, job, path, name, kind, **fields):
    """Залить файл под ключом прогона и завести строку clips. Возвращает строку."""
    from models import Clip, User

    # Lock the owner just like account deletion: a late render must not put
    # files back into storage after the account has been closed.
    owner = db.get(User, job.user_id, with_for_update=True)
    if owner is None or owner.deleted_at is not None:
        raise RuntimeError("account_deleted")

    key = blobs.key_for(job.user_id, job.id, name)
    extension = os.path.splitext(path)[1].lower()
    blobs.put_file(key, path, CONTENT_TYPES.get(extension))

    if "expires_at" not in fields:
        fields["expires_at"] = _expires_at(db, job.user_id)
    clip = Clip(job_id=job.id, user_id=job.user_id, kind=kind, storage_key=key,
                bytes=os.path.getsize(path), **fields)
    db.add(clip)
    db.flush()
    return clip


def _store(db, job, output_dir, filename, kind, **fields):
    """Один файл: залить и завести строку. Возвращает id строки или None."""
    # Имени может не быть вовсе: у клипа без вертикали vertical_file пуст, а
    # это самый частый случай. Проверка — до сборки пути, иначе os.path.join
    # падает на None и роняет заливку всего клипа.
    if not filename:
        return None
    path = os.path.join(output_dir, filename)
    if not os.path.isfile(path):
        return None
    return str(_put(db, job, path, filename, kind, **fields).id)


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
    thumb = thumbnail(output_dir, clip_file, record.get("duration_s"))

    common = {
        "title": record.get("title") or "",
        "candidate_id": str(record.get("candidate_id") or "")[:64],
        "duration_sec": record.get("duration_s"),
    }
    if expires_at is not None:
        common["expires_at"] = expires_at

    with session_factory()() as db:
        job = db.get(Job, job_id)
        if job is None:
            return {}
        ids = {
            "horizontal": _store(db, job, output_dir, clip_file, "horizontal", **common),
            "vertical": _store(db, job, output_dir, record.get("vertical_file"),
                               "vertical", **common),
            "subtitle": _store(db, job, output_dir, subtitle, "subtitle", **common),
            "thumb": _store(db, job, output_dir, thumb, "thumb", **common),
        }
        db.commit()
    return {kind: value for kind, value in ids.items() if value}


def store_plot(job_id, output_dir):
    """График активности прогона. Один на прогон."""
    from db import session_factory
    from models import Job

    with session_factory()() as db:
        job = db.get(Job, job_id)
        if job is None:
            return None
        plot_id = _store(db, job, output_dir, "engagement_plot.png", "plot")
        db.commit()
    return plot_id


def store_version(job_id, paths, title):
    """Новая версия файлов клипа после перерисовки заголовка.

    `paths` — {вид: путь к файлу}. Возвращает ({вид: id строки}, {вид: ссылка}).

    Ключ версии — `.../runs/<задача>/v<N>/<файл>`: имя файла прежнее, поэтому и
    имя при скачивании прежнее, а прошлая версия остаётся по своему ключу. Срок
    хранения версия берёт у своего прогона: перерисовка не должна продлевать
    жизнь файлам, иначе ею можно было бы держать клипы вечно.
    """
    from sqlalchemy import select

    from db import session_factory
    from models import Clip, Job

    ids, urls = {}, {}
    with session_factory()() as db:
        job = db.get(Job, job_id)
        if job is None:
            return ids, urls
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
            clip = _put(db, job, path, f"v{len(same) + 1}/{name}", kind, **fields)
            ids[kind] = str(clip.id)
            urls[kind] = blobs.signed_url(clip.storage_key, download_name=name)
        db.commit()
    return ids, urls
