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

import blobs


def _clip_rows(db, ids, user_id):
    from models import Clip
    from sqlalchemy import select

    keys = []
    for value in ids:
        try:
            keys.append(uuid.UUID(str(value)))
        except (ValueError, TypeError):
            continue
    if not keys:
        return {}
    query = select(Clip).where(Clip.id.in_(keys))
    if user_id is not None:
        query = query.where(Clip.user_id == uuid.UUID(str(user_id)))
    return {str(row.id): row for row in db.execute(query).scalars()}


def _url(row, disposition="inline", download_name=None):
    if row is None:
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
                            disposition=disposition)


def sign(records, plot_id=None, user_id=None):
    """Подставить подписанные ссылки в записи клипов. Возвращает (клипы, график).

    Без хранилища записи остаются как есть — у них уже ссылки /files, и это
    ровно поведение локального инструмента.
    """
    if not blobs.enabled():
        return records, None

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
        entry = dict(record)
        files = entry.get("files") or {}
        # Поля — ровно те, что интерфейс уже читает (legacy.js): переписывать
        # страницу ради смены источника файлов незачем.
        for field, kind in (("url", "horizontal"), ("vertical_url", "vertical"),
                            ("subtitle_url", "subtitle"), ("thumb_url", "thumb")):
            row = rows.get(files.get(kind))
            url = _url(row, disposition="inline")
            if url:
                entry[field] = url
            # Для прямого скачивания — ссылка с заголовком attachment
            if kind in ("horizontal", "vertical"):
                dl_url = _url(row, disposition="attachment")
                if dl_url:
                    entry[f"{field}_download"] = dl_url
        signed.append(entry)
    return signed, _url(rows.get(plot_id)) if plot_id else None


def clip_url(clip_id, user_id, disposition="inline", download_name=None):
    """Свежая ссылка на один файл — когда прежняя протухла у открытой вкладки."""
    if not blobs.enabled():
        return None
    from db import session_factory
    with session_factory()() as db:
        row = _clip_rows(db, [clip_id], user_id).get(str(clip_id))
        return _url(row, disposition=disposition, download_name=download_name)
