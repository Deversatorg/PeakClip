"""Клип прогона как семейство файлов: что удалять, когда его удаляют из набора.

На диске клип — не один файл. У базы `B` (имя без `.mp4`) бывают:

    B.mp4, B.clean.mp4                  горизонталь с прожигом и без
    B_vertical.mp4, B_vertical.clean.mp4    вертикаль с прожигом и без
    B.ass, B.srt                        субтитры (что вшито в вертикаль)
    B.words.json                        слова клипа для вкладки «Субтитры»
    B.jpg                               превью для истории (jobs/uploads.thumbnail)
    B.versions.json                     история версий (jobs/clip_versions)
    B.vN.mp4, B_vertical.vN.mp4, …      файлы версий — имена в истории
    B.restore.json, B.ass.restore,
    B.mp4.restore.mp4, …                точки возврата до истории версий
    B.mp4.orig.mp4, …                   копия до прожига (jobs/rerender)
    B.framing_versions.json             версии вкладки «Кадр» до истории
    clip-version-<id>.json              рецепт клипа (clip_contract.save_version)

Всё ищется по точным именам, а не по префиксу: `clip_1_…` не должен задеть
`clip_10_…`, а у части имён после номера идёт время, у части — название.
"""
import json
import os
import re

from jobs import clip_versions

# Хвосты к базе клипа: всё, что пишут нарезка, прожиг и старые точки возврата.
SUFFIXES = (
    ".mp4", ".clean.mp4", "_vertical.mp4", "_vertical.clean.mp4",
    ".ass", ".srt", ".jpg", ".words.json",
    ".versions.json", ".framing_versions.json", ".restore.json", ".ass.restore",
    ".render-update.lock", ".render-update.json",
    ".mp4.restore.mp4", "_vertical.mp4.restore.mp4",
    ".mp4.orig.mp4", "_vertical.mp4.orig.mp4",
)

# Под какими именами файлы клипа лежат в хранилище. Версии там — под теми же
# именами в подкаталоге `v<N>/` (jobs/uploads.store_version), поэтому строки
# всех версий находятся по последней части ключа.
STORED_SUFFIXES = (".mp4", "_vertical.mp4", ".ass", ".srt", ".jpg", ".words.json")


def clip_key(record):
    """Ключ клипа в наборе прогона: `uid`, а у прогонов до него — имя файла.

    Имя файла клипа не меняется ни при перерисовке заголовка, ни при смене
    версии — меняются только название и строки хранилища, — поэтому для
    старых прогонов оно годится как постоянный ключ.
    """
    return str(record.get("uid") or record.get("clip") or "")


def base_of(record):
    """База имён клипа: `клип` из `клип.mp4`."""
    name = record.get("clip") or record.get("vertical_file") or ""
    return clip_versions.clean_base_of(name) if name else ""


def stored_names(record):
    """Имена файлов клипа в хранилище — без каталога версии."""
    cb = base_of(record)
    names = {cb + suffix for suffix in STORED_SUFFIXES} if cb else set()
    names.update(name for name in (record.get("clip"), record.get("vertical_file")) if name)
    return names


def _version_id(record):
    version = record.get("clip_version")
    if isinstance(version, str):
        # В clips.csv рецепт лежит строкой JSON.
        try:
            version = json.loads(version)
        except ValueError:
            return ""
    return str((version or {}).get("version_id") or "") if isinstance(version, dict) else ""


def _legacy_framing_names(folder, cb):
    try:
        with open(os.path.join(folder, f"{cb}.framing_versions.json"), encoding="utf-8") as f:
            entries = json.load(f)
    except (OSError, ValueError):
        return set()
    names = set()
    for entry in entries if isinstance(entries, list) else []:
        try:
            n = int((entry or {}).get("version") or 0)
        except (TypeError, ValueError, AttributeError):
            continue
        if n > 0:
            names.update(clip_versions.version_names(cb, f"v{n}").values())
    return names


def _version_files_on_disk(folder, cb):
    """Файлы версий по их точному виду (clip_versions.version_names).

    Манифест бывает неполным — испорчен, или версия выпала из него, а файл
    остался, — и тогда файлы версий остались бы на диске навсегда. После базы
    обязана идти метка версии, так что `clip_10_…` под шаблон `clip_1_…` не
    попадает.
    """
    pattern = re.compile(re.escape(cb) + r"(?:\.|_vertical\.|_vertical\.clean\.)v\d+\.(?:mp4|ass)")
    try:
        return {name for name in os.listdir(folder) if pattern.fullmatch(name)}
    except OSError:
        return set()


def clip_files(folder, record):
    """Пути всех существующих файлов клипа в папке прогона."""
    cb = base_of(record)
    if not cb or not folder:
        return []
    names = {cb + suffix for suffix in SUFFIXES}
    names.update(name for name in (record.get("clip"), record.get("vertical_file")) if name)
    for entry in (clip_versions.load(folder, cb) or {}).get("versions") or []:
        names.update(name for name in (entry.get("files") or {}).values() if name)
    names.update(_legacy_framing_names(folder, cb))
    names.update(_version_files_on_disk(folder, cb))
    version = _version_id(record)
    if version:
        names.add(f"clip-version-{version}.json")
    paths = []
    for name in names:
        # Имена приходят и из манифестов на диске: путь с каталогом там
        # означал бы файл за пределами клипа, и удалять его нельзя.
        if not name or os.path.basename(name) != name:
            continue
        path = os.path.join(folder, name)
        if os.path.isfile(path):
            paths.append(path)
    return sorted(paths)


def remove_clip_files(folder, record, strict=False):
    """Удалить файлы клипа и его строку в clips.csv. Возвращает число файлов."""
    removed = 0
    errors = []
    for path in clip_files(folder, record):
        try:
            os.remove(path)
            removed += 1
        except OSError as exc:
            print(f"  файл клипа не удалён ({os.path.basename(path)}: {exc})")
            errors.append(exc)
    cb = base_of(record)
    if cb:
        clip_versions.drop_row(folder, cb, strict=strict)
    if strict and errors:
        raise OSError(f"Не удалено файлов клипа: {len(errors)}") from errors[0]
    return removed
