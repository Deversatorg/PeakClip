"""Подписанные ссылки на файлы прогона.

Ссылки не хранятся — они собираются при каждом чтении. Подписанная ссылка
живёт 15 минут, и сохранённая в базе протухла бы у человека на глазах. Храним
только идентификаторы строк в таблице clips; по ним ссылка подписывается
заново, когда её просят.

Владелец проверяется ДО подписи и здесь же: ссылка — это доступ к файлу без
входа, и выписать её чужому значит отдать файл.
"""
import os
import uuid
from urllib.parse import quote

import blobs
from obs import failures


def _public_clip(record):
    """Keep historical subtitle diagnostics safe on every clip read path."""
    entry = dict(record)
    for key in ("subtitle_warning", "subtitle_error"):
        if isinstance(entry.get(key), str):
            entry[key] = failures.strip_paths(entry[key])
    subtitles = entry.get("subtitles")
    if isinstance(subtitles, dict):
        subtitles = dict(subtitles)
        for key in ("warning", "error"):
            if isinstance(subtitles.get(key), str):
                subtitles[key] = failures.strip_paths(subtitles[key])
        entry["subtitles"] = subtitles
    return entry


def _clip_rows(db, ids, user_id):
    from auth.sessions import now
    from models import Clip, Job
    from sqlalchemy import select

    keys = []
    for value in ids:
        try:
            keys.append(uuid.UUID(str(value)))
        except (ValueError, TypeError):
            continue
    if not keys:
        return {}
    # Signing a fresh URL after expiry would bypass the clean-master gate
    # until the hourly cleaner removes the S3 object and its database row.
    query = (select(Clip).join(Job, Job.id == Clip.job_id)
             .where(Clip.id.in_(keys), Clip.expires_at > now(),
                    Job.retention_state == "live", Job.status != "error"))
    if user_id is not None:
        query = query.where(Clip.user_id == uuid.UUID(str(user_id)))
    return {str(row.id): row for row in db.execute(query).scalars()}


def url_for_clip(row, disposition="inline", download_name=None):
    """Sign a fresh clip URL no longer than the stored bytes remain available."""
    if row is None:
        return None
    from auth.sessions import now
    from settings import settings

    remaining = int((row.expires_at - now()).total_seconds()) if row.expires_at else 0
    if remaining <= 0:
        return None
    name = os.path.basename(row.storage_key)
    if download_name:
        # Имя задаёт владелец файла. Путь и управляющие символы в заголовок
        # Content-Disposition не пропускаем; пустой результат вернёт имя ключа.
        candidate = str(download_name).replace("\\", "/").rsplit("/", 1)[-1].strip()
        safe = "".join(ch for ch in candidate if ch.isprintable())
        if safe not in ("", ".", ".."):
            name = safe
    return blobs.signed_url(row.storage_key, download_name=name,
                            seconds=min(settings.storage_url_seconds, remaining),
                            disposition=disposition)


def sign(records, plot_id=None, user_id=None, job_id=None):
    """Подставить подписанные ссылки в записи клипов. Возвращает (клипы, график).

    Без хранилища записи остаются как есть — у них уже ссылки /files, и это
    ровно поведение локального инструмента.
    """
    if not blobs.enabled():
        return [_public_clip(record) for record in records], None

    from db import session_factory

    wanted = set()
    for record in records:
        wanted.update((record.get("files") or {}).values())
    if plot_id:
        wanted.add(plot_id)

    with session_factory()() as db:
        rows = _clip_rows(db, wanted, user_id)

    signed = []
    for record in records:
        entry = _public_clip(record)
        files = entry.get("files") or {}
        # Поля — те, что читает модель карточки в clipCardModel.ts и
        # раскладка ответа в renderResults.ts; страницу менять не нужно.
        for field, kind in (("url", "horizontal"), ("vertical_url", "vertical"),
                            ("subtitle_url", "subtitle"), ("thumb_url", "thumb")):
            row = rows.get(files.get(kind))
            url = url_for_clip(row, disposition="inline")
            if url:
                entry[field] = url
            else:
                # Локальные /files URL в сервисе с бакетом всегда отвечают
                # 404. Не отдаём их как будто файл можно открыть.
                entry.pop(field, None)
            # Для прямого скачивания — ссылка с заголовком attachment
            if kind in ("horizontal", "vertical"):
                dl_url = url_for_clip(row, disposition="attachment")
                if dl_url:
                    entry[f"{field}_download"] = dl_url
                else:
                    entry.pop(f"{field}_download", None)
                clean_field = "clean_url" if kind == "horizontal" else "clean_vertical_url"
                filename = entry.get("clip" if kind == "horizontal" else "vertical_file")
                if (entry.get("words") and job_id and user_id and row is not None
                        and str(row.job_id) == str(job_id) and row.kind == kind
                        and isinstance(filename, str) and filename.endswith(".mp4")
                        and os.path.basename(row.storage_key) == filename):
                    entry[clean_field] = (f"/api/jobs/{job_id}/clean/"
                                          f"{quote(filename, safe='')}")
                else:
                    entry.pop(clean_field, None)
        signed.append(entry)
    return signed, url_for_clip(rows.get(plot_id)) if plot_id else None


def clip_url(clip_id, user_id, disposition="inline", download_name=None):
    """Свежая ссылка на один файл — когда прежняя протухла у открытой вкладки."""
    if not blobs.enabled():
        return None
    from db import session_factory
    with session_factory()() as db:
        row = _clip_rows(db, [clip_id], user_id).get(str(clip_id))
        return url_for_clip(row, disposition=disposition, download_name=download_name)
