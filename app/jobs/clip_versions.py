"""История версий клипа: прожиг и перекадрирование больше не затирают файлы.

Каждая правка становится версией рядом с клипом:

    <клип>.vN.mp4                    горизонталь
    <клип>_vertical.vN.mp4           вертикаль
    <клип>_vertical.clean.vN.mp4     вертикаль без прожига — из неё прожигают заново
    <клип>.vN.ass                    субтитры с заголовком этой версии

Активная версия выставляется под привычные имена (`<клип>.mp4`,
`<клип>_vertical.mp4`, …). Весь остальной код — ссылки карточки, скачивание,
прожиг, перекадрирование, заливка в хранилище — продолжает работать с ними и о
версиях не знает. Имена вертикали совпадают с теми, что раньше писала вкладка
«Кадр», поэтому её прежние версии переезжают сюда без переименования.

Видео выставляется жёсткой ссылкой, а не копией: места на диске это почти не
стоит. Отсюда правило, на котором держится модуль: главное имя никогда не
пишется на месте, только подменяется через os.replace. Запись поверх файла по
ссылке испортила бы версию, которая делит с ним данные. Субтитры .ass прожиг
правит на месте, поэтому версии .ass — копии.

v1 — исходник, каким клип вышел из нарезки: он не удаляется. Из остальных
хранятся последние KEEP, активная — всегда.
"""
import csv
import json
import os
import shutil
import time
import uuid
from datetime import datetime, timezone

KEEP = 10
ROLES = ("horizontal", "vertical", "vertical_clean", "ass")
# Временные имена при подмене файла. Префикс знает и уборка папки прогона
# (cutter._WORK_PREFIXES): хвост от убитого процесса не останется навсегда.
TMP_PREFIX = "_vtmp_"


def clean_base_of(path):
    """`клип` из любого его файла: `клип.mp4`, `клип_vertical.mp4`, `…clean.mp4`."""
    base = os.path.splitext(os.path.basename(path))[0]
    if base.endswith(".clean"):
        base = base[:-6]
    if base.endswith("_vertical"):
        base = base[:-9]
    return base


def main_names(cb):
    return {"horizontal": f"{cb}.mp4", "vertical": f"{cb}_vertical.mp4",
            "vertical_clean": f"{cb}_vertical.clean.mp4", "ass": f"{cb}.ass"}


def version_names(cb, vid):
    return {"horizontal": f"{cb}.{vid}.mp4", "vertical": f"{cb}_vertical.{vid}.mp4",
            "vertical_clean": f"{cb}_vertical.clean.{vid}.mp4", "ass": f"{cb}.{vid}.ass"}


def _manifest(folder, cb):
    return os.path.join(folder, f"{cb}.versions.json")


def load(folder, cb):
    try:
        with open(_manifest(folder, cb), encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or not data.get("versions"):
        return None
    return data


def _save(folder, cb, data):
    # Через временный файл: оборванная запись не должна оставить историю,
    # которую потом нельзя прочитать вовсе.
    path = _manifest(folder, cb)
    tmp = os.path.join(folder, f"{TMP_PREFIX}{uuid.uuid4().hex[:8]}.json")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def _place(src, dst, copy=False):
    """Сделать dst тем же содержимым, что src: ссылкой или копией.

    Только через временное имя и os.replace. Копирование прямо в dst писало бы
    в файл, с которым dst, возможно, делит данные по жёсткой ссылке.
    """
    tmp = os.path.join(os.path.dirname(dst), f"{TMP_PREFIX}{uuid.uuid4().hex[:8]}_{os.path.basename(dst)}")
    try:
        if copy:
            shutil.copy2(src, tmp)
        else:
            try:
                os.link(src, tmp)
            except OSError:
                # Файловая система без ссылок (часть монтирований Docker на
                # Windows) — копия: дороже по месту, но работает так же.
                shutil.copy2(src, tmp)
        os.replace(tmp, dst)
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass


def _now():
    return datetime.now(timezone.utc).isoformat()


# --- строка clips.csv ------------------------------------------------------
#
# Название, оформление и коррекция клипа живут в строке clips.csv. Версия
# помнит их, какими они были, и при переключении возвращает: следующий прожиг
# должен стартовать от той версии, на которую переключились.
_ROW_FIELDS = ("title", "title_style", "color_grade", "subtitles", "subtitle_warning", "subtitle_error")


def _matches(row, cb):
    names = main_names(cb)
    return row.get("clip") in (names["horizontal"], names["vertical"]) or \
        (row.get("vertical_file") or None) in (names["horizontal"], names["vertical"])


def read_row(folder, cb):
    csv_path = os.path.join(folder, "clips.csv")
    if not os.path.isfile(csv_path):
        return {}
    try:
        with open(csv_path, "r", encoding="utf-8-sig", newline="") as f:
            for row in csv.DictReader(f):
                if _matches(row, cb):
                    return {key: row.get(key) for key in _ROW_FIELDS}
    except Exception as e:  # noqa: BLE001 — без строки версия всё равно полезна
        print(f"Warning: could not read clips.csv: {e}")
    return {}


def write_row(folder, cb, values):
    csv_path = os.path.join(folder, "clips.csv")
    if not values or not os.path.isfile(csv_path):
        return
    try:
        with open(csv_path, "r", encoding="utf-8-sig", newline="") as f:
            reader = csv.DictReader(f)
            rows = list(reader)
            fields = list(reader.fieldnames or [])
        for row in rows:
            if _matches(row, cb):
                for key, value in values.items():
                    if key in fields:
                        row[key] = value if value is not None else ""
        with open(csv_path, "w", encoding="utf-8-sig", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=fields)
            writer.writeheader()
            writer.writerows(rows)
    except Exception as e:  # noqa: BLE001
        print(f"Warning: could not write clips.csv: {e}")


def append_row(folder, record):
    """Дописать строку клипа в clips.csv — клип дорезан к готовому прогону.

    Колонки — те, что уже есть в файле: у clips.csv одна шапка на все строки.
    Файла нет — шапка берётся из самой записи.
    """
    csv_path = os.path.join(folder, "clips.csv")
    row = dict(record)
    if isinstance(row.get("clip_version"), (dict, list)):
        row["clip_version"] = json.dumps(row["clip_version"], ensure_ascii=False)
    try:
        fields = None
        if os.path.isfile(csv_path):
            with open(csv_path, "r", encoding="utf-8-sig", newline="") as f:
                fields = list(csv.DictReader(f).fieldnames or []) or None
        if fields is None:
            with open(csv_path, "w", encoding="utf-8-sig", newline="") as f:
                writer = csv.DictWriter(f, fieldnames=list(row.keys()))
                writer.writeheader()
                writer.writerow(row)
            return True
        with open(csv_path, "a", encoding="utf-8", newline="") as f:
            csv.DictWriter(f, fieldnames=fields, extrasaction="ignore", restval="").writerow(row)
        return True
    except Exception as e:  # noqa: BLE001 — индекс папки вторичен
        print(f"Warning: could not append to clips.csv: {e}")
        return False


def drop_row(folder, cb):
    """Убрать строку клипа из clips.csv: клип удалён из набора прогона.

    Возвращает True, если строка была. Сбой чтения или записи не должен
    срывать удаление: клип уже убран из записи прогона, а строка в индексе
    папки — вторична.
    """
    csv_path = os.path.join(folder, "clips.csv")
    if not os.path.isfile(csv_path):
        return False
    try:
        with open(csv_path, "r", encoding="utf-8-sig", newline="") as f:
            reader = csv.DictReader(f)
            rows = list(reader)
            fields = list(reader.fieldnames or [])
        kept = [row for row in rows if not _matches(row, cb)]
        if len(kept) == len(rows):
            return False
        with open(csv_path, "w", encoding="utf-8-sig", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=fields)
            writer.writeheader()
            writer.writerows(kept)
        return True
    except Exception as e:  # noqa: BLE001
        print(f"Warning: could not update clips.csv: {e}")
        return False


# --- снимок и история ------------------------------------------------------

def _capture(folder, cb, vid, roles, reuse=None, strict=False):
    """Главные файлы → файлы версии. Роли не из `roles` берутся из `reuse`
    (файлы прошлой версии): они не менялись, второй экземпляр им не нужен.
    `strict` — роли не из `roles` не трогать вовсе, даже если взять их не из чего."""
    files = {}
    main = main_names(cb)
    names = version_names(cb, vid)
    for role in ROLES:
        src = os.path.join(folder, main[role])
        if not os.path.isfile(src):
            continue
        kept = (reuse or {}).get(role)
        if role not in roles and kept and os.path.isfile(os.path.join(folder, kept)):
            files[role] = kept
            continue
        if role not in roles and strict:
            continue
        _place(src, os.path.join(folder, names[role]), copy=(role == "ass"))
        files[role] = names[role]
    return files


def _entry(n, kind, files, row, details=None):
    return {"id": f"v{n}", "n": n, "kind": kind, "created_at": _now(),
            "files": files, "row": row or {}, "details": details or {}, "blob": {}}


def _same(a, b):
    try:
        if os.path.samefile(a, b):
            return True
        sa, sb = os.stat(a), os.stat(b)
        # Прежняя вкладка «Кадр» делала копии через copy2: время и размер у
        # копии те же, что у файла, с которого её сняли.
        return sa.st_size == sb.st_size and abs(sa.st_mtime - sb.st_mtime) < 1.0
    except OSError:
        return False


def _migrate(folder, cb):
    """Собрать историю из того, что оставили прежние механизмы.

    Точка возврата прожига (`.restore.*`) — это исходник до первого прожига.
    Версии вкладки «Кадр» (`.framing_versions.json`) уже лежат под нужными
    именами. Текущие главные файлы — последнее состояние: если оно не совпадает
    ни с одной версией, оно становится отдельной версией, иначе переключение
    его бы потеряло.
    """
    main = main_names(cb)
    entries = []
    current_row = read_row(folder, cb)

    framing_path = os.path.join(folder, f"{cb}.framing_versions.json")
    restore_path = os.path.join(folder, f"{cb}.restore.json")
    framing, restore = [], None
    try:
        with open(framing_path, encoding="utf-8") as f:
            framing = [v for v in json.load(f) if isinstance(v, dict)]
    except (OSError, ValueError):
        framing = []
    try:
        with open(restore_path, encoding="utf-8") as f:
            restore = json.load(f)
    except (OSError, ValueError):
        restore = None

    active = None
    if framing:
        # Нумерация прежняя: файлы `_vertical.vN.mp4` уже так называются.
        # Горизонталь кадр не менял — у всех версий она общая, текущая.
        for legacy in sorted(framing, key=lambda v: int(v.get("version") or 0)):
            n = int(legacy.get("version") or 0)
            if n <= 0:
                continue
            vid = f"v{n}"
            names = version_names(cb, vid)
            files = {}
            for role in ("vertical", "vertical_clean"):
                if os.path.isfile(os.path.join(folder, names[role])):
                    files[role] = names[role]
            if not files.get("vertical"):
                continue
            details = {"framing": {key: legacy.get(key) for key in
                                   ("mode", "template", "confidence", "reason", "manual_crop")}}
            entries.append(_entry(n, "original" if n == 1 else "framing", files, current_row, details))
            if legacy.get("active"):
                active = vid
        if entries:
            shared = _capture(folder, cb, entries[0]["id"], roles=("horizontal", "ass"), strict=True)
            for entry in entries:
                for role in ("horizontal", "ass"):
                    if role in shared:
                        entry["files"][role] = shared[role]
    elif restore:
        # Исходник из точки возврата: файлы переезжают под имена v1.
        names = version_names(cb, "v1")
        files = {}
        for name in restore.get("videos") or []:
            backup = os.path.join(folder, os.path.basename(name) + ".restore.mp4")
            role = next((r for r in ("horizontal", "vertical") if main[r] == os.path.basename(name)), None)
            if role and os.path.isfile(backup):
                os.replace(backup, os.path.join(folder, names[role]))
                files[role] = names[role]
        ass_backup = os.path.join(folder, os.path.basename(restore.get("ass") or main["ass"]) + ".restore")
        if os.path.isfile(ass_backup):
            os.replace(ass_backup, os.path.join(folder, names["ass"]))
            files["ass"] = names["ass"]
        if os.path.isfile(os.path.join(folder, main["vertical_clean"])):
            # Чистую вертикаль прожиг не трогает: у исходника она та же.
            _place(os.path.join(folder, main["vertical_clean"]),
                   os.path.join(folder, names["vertical_clean"]))
            files["vertical_clean"] = names["vertical_clean"]
        if files:
            entries.append(_entry(1, "original", files, restore.get("row") or {}))

    details = {}
    sub_raw = current_row.get("subtitles")
    if sub_raw:
        if isinstance(sub_raw, dict):
            details["subtitles"] = sub_raw
        elif isinstance(sub_raw, str):
            try:
                details["subtitles"] = json.loads(sub_raw)
            except Exception:
                pass
    if current_row.get("subtitle_warning"):
        details["subtitle_warning"] = current_row.get("subtitle_warning")
    if current_row.get("subtitle_error"):
        details["subtitle_error"] = current_row.get("subtitle_error")

    if not entries:
        files = _capture(folder, cb, "v1", roles=ROLES)
        return {"active": "v1", "versions": [_entry(1, "original", files, current_row, details=details)]}

    # Совпадает ли то, что сейчас под главными именами, с какой-то версией.
    if not restore and active:
        chosen = next(e for e in entries if e["id"] == active)
        vertical = chosen["files"].get("vertical")
        if vertical and _same(os.path.join(folder, vertical), os.path.join(folder, main["vertical"])):
            return {"active": active, "versions": entries}

    n = max(e["n"] for e in entries) + 1
    files = _capture(folder, cb, f"v{n}", roles=ROLES)
    entries.append(_entry(n, "burn" if restore else "framing", files, current_row))
    return {"active": f"v{n}", "versions": entries}


def _drop_legacy(folder, cb):
    """Прежние точки возврата и манифест кадра больше не нужны: всё в истории."""
    main = main_names(cb)
    leftovers = [f"{cb}.restore.json", f"{cb}.framing_versions.json", main["ass"] + ".restore",
                 main["horizontal"] + ".restore.mp4", main["vertical"] + ".restore.mp4"]
    for name in leftovers:
        try:
            os.remove(os.path.join(folder, name))
        except OSError:
            pass


def ensure(folder, cb):
    """История клипа; при первом обращении — заводится из текущих файлов.

    Зовётся ДО того, как прожиг или кадрирование тронет главные файлы: иначе
    исходник был бы уже потерян к моменту снимка.
    """
    data = load(folder, cb)
    if data:
        return data
    data = _migrate(folder, cb)
    _save(folder, cb, data)
    _drop_legacy(folder, cb)
    return data


def entry_of(data, vid):
    return next((e for e in data.get("versions") or [] if e.get("id") == vid), None)


def add(folder, cb, kind, changed, details=None):
    """Записать текущие главные файлы новой версией и сделать её активной.

    `changed` — какие роли правка действительно переписала; остальные версия
    берёт у прежней активной, а не снимает заново.
    """
    data = ensure(folder, cb)
    current = entry_of(data, data.get("active")) or data["versions"][-1]
    n = max(e["n"] for e in data["versions"]) + 1
    vid = f"v{n}"
    files = _capture(folder, cb, vid, roles=tuple(changed), reuse=current.get("files"))
    entry = _entry(n, kind, files, read_row(folder, cb), details)
    data["versions"].append(entry)
    data["active"] = vid
    _prune(folder, cb, data)
    _save(folder, cb, data)
    return entry, data


def activate(folder, cb, vid):
    """Выставить версию под главные имена и вернуть её строку clips.csv."""
    data = ensure(folder, cb)
    entry = entry_of(data, vid)
    if entry is None:
        raise KeyError(vid)
    main = main_names(cb)
    files = entry.get("files") or {}
    for role, name in files.items():
        src = os.path.join(folder, name)
        if role in main and os.path.isfile(src):
            _place(src, os.path.join(folder, main[role]), copy=(role == "ass"))
    # Версия снята без .ass — значит, тогда в вертикали ничего не было вшито
    # (снимок берёт .ass всегда, когда он есть). Оставленный от другой версии
    # .ass перекадрирование вожгло бы в вертикаль этой. Обратное верно не
    # всегда: .ass нарезки у клипа со словами не вшит никуда (см.
    # rerender_framing.render_framing).
    main_ass = os.path.join(folder, main["ass"])
    if "ass" not in files and os.path.isfile(main_ass):
        os.remove(main_ass)
    write_row(folder, cb, entry.get("row") or {})
    data["active"] = vid
    _save(folder, cb, data)
    return entry, data


def set_blob(folder, cb, vid, ids):
    """Строки хранилища, под которыми версия уже залита (режим сервиса)."""
    if not ids:
        return
    data = load(folder, cb)
    entry = data and entry_of(data, vid)
    if not entry:
        return
    entry["blob"] = dict(ids)
    _save(folder, cb, data)


def _prune(folder, cb, data):
    versions = data["versions"]
    rest = [e for e in versions if e["n"] != 1]
    keep = {e["id"] for e in rest[-KEEP:]} | {"v1", data.get("active")}
    dropped = [e for e in versions if e["id"] not in keep]
    if not dropped:
        return
    data["versions"] = [e for e in versions if e["id"] in keep]
    # Файл может быть общим у нескольких версий (роль, которую правка не
    # меняла): удаляется только то, на что больше никто не ссылается.
    used = {name for e in data["versions"] for name in (e.get("files") or {}).values()}
    for entry in dropped:
        for name in (entry.get("files") or {}).values():
            if name not in used:
                try:
                    os.remove(os.path.join(folder, name))
                except OSError:
                    pass


# --- для интерфейса --------------------------------------------------------

def public(data):
    """Список версий для карточки: что в каждой, без имён файлов на диске."""
    if not data:
        return [], None
    active = data.get("active")
    items = []
    for entry in data.get("versions") or []:
        row = entry.get("row") or {}
        details = entry.get("details") or {}
        framing = details.get("framing") or {}
        items.append({
            "id": entry["id"], "version_id": entry["id"], "n": entry["n"],
            "kind": entry.get("kind"), "active": entry["id"] == active,
            "created_at": entry.get("created_at"),
            "title": row.get("title") or "",
            "mode": framing.get("mode"),
            "music": bool(details.get("music")),
            "footage": bool(details.get("footage")),
            "title_off": bool(details.get("title_off")),
            # Субтитры, вшитые в эту версию: {style, position}, "off" или None
            # (клип нарезан до переноса субтитров или версия — исходник). По
            # ним вкладка «Субтитры» решает, рисовать ли предпросмотр поверх.
            "subtitles": details.get("subtitles"),
        })
    return items, active


# Что из подробностей версии описывает вшитый .ass (субтитры и заголовок).
# Перекадрирование накладывает тот же .ass на новую вертикаль, и его версия
# наследует эти поля у прежней: иначе после смены кадра казалось бы, что в
# файле ничего не вшито.
DECOR_FIELDS = ("subtitles", "title_profile", "title_off")


def active_details(folder, cb):
    """Подробности активной версии клипа (пусто, если истории нет)."""
    data = load(folder, cb)
    entry = entry_of(data, data.get("active")) if data else None
    return dict((entry or {}).get("details") or {})


def burned_decor(details):
    """Какие субтитры вшиты в версию по её подробностям: {style, position},
    "off" (прожиг без субтитров: в кадре разве что заголовок) или None —
    прожига не было (исходник после нарезки) или клип старый."""
    subs = (details or {}).get("subtitles")
    if isinstance(subs, dict):
        if not subs.get("burned", True):
            return None
        res = {k: v for k, v in subs.items() if k in ("style", "position")}
        return res or subs
    return subs


def burned_subtitles(clip, job_folder):
    """Какие субтитры вшиты в активную версию (burned_decor).

    По этому история решает, предлагать ли перед скачиванием вшить
    оформление (план субтитров, этап 6).
    """
    from config import OUTPUT_DIR
    name = clip.get("clip") or clip.get("vertical_file")
    if not name or not job_folder:
        return None
    root = os.path.join(OUTPUT_DIR, os.path.basename(str(job_folder)))
    return burned_decor(active_details(root, clean_base_of(name)))


def attach(clips, folder):
    """Дописать в записи клипов прогона их историю версий — для показа страницы.

    История живёт на диске рядом с клипом, а не в записи прогона: её меняют
    и прожиг в воркере, и переключение в API, и записи прогона об этом знать
    незачем.
    """
    from config import OUTPUT_DIR
    if not folder:
        return clips
    root = os.path.join(OUTPUT_DIR, os.path.basename(folder))
    out = []
    for clip in clips:
        name = clip.get("clip") or clip.get("vertical_file")
        data = load(root, clean_base_of(name)) if name else None
        if data:
            clip = dict(clip)
            clip["versions"], clip["active_version"] = public(data)
        out.append(clip)
    return out


def switch(item, user):
    """Сделать активной одну из версий клипа. Без ffmpeg: только файлы на диске."""
    from jobs import rerender
    vid = str(item.get("version_id") or "").strip()
    if not vid:
        raise rerender.RerenderError(400, "Не указана версия (version_id)")
    target = rerender._find_clip(item.get("clip_url") or "", user)
    folder = os.path.dirname(target)
    cb = clean_base_of(target)
    # Перерисовка этого клипа ждёт в очереди или идёт: она читает главные
    # файлы и пишет поверх них новую версию. Переключение подменило бы файлы
    # у неё под ногами — как и удаление клипа, которое здесь уже отказывает
    # (clip_manage.delete_clip, render_pending).
    if rerender._service() and user is not None:
        from jobs import queue
        if queue.render_touches(os.path.basename(folder), set(main_names(cb).values()), user.id):
            raise rerender.RerenderError(
                409, "Клип сейчас перерисовывается — переключите версию, когда перерисовка закончится")
    data = ensure(folder, cb)
    if entry_of(data, vid) is None:
        raise rerender.RerenderError(404, f"Версии {vid} у этого клипа нет")
    entry, data = activate(folder, cb, vid)
    return response(folder, cb, entry, data, user, item)


def response(folder, cb, entry, data, user, item=None):
    """Ответ интерфейсу после смены активной версии: ссылки, название, история.

    В сервисе у версии свои строки в хранилище. Если их ещё нет (версия
    собрана из старых файлов), версия заливается сейчас и запоминает их.
    """
    row = entry.get("row") or {}
    title = row.get("title") or ""
    parse = lambda raw: json.loads(raw) if raw else None  # noqa: E731
    try:
        title_style, color_grade = parse(row.get("title_style")), parse(row.get("color_grade"))
    except ValueError:
        title_style = color_grade = None
    details = entry.get("details") or {}
    versions, active = public(data)
    result = {"ok": True, "version_id": entry["id"], "active_version": active,
              "versions": versions, "title": title, "title_style": title_style,
              "color_grade": color_grade, "restored": entry.get("kind") == "original",
              "music": details.get("music"), "footage": details.get("footage")}
    main = main_names(cb)
    paths = {"horizontal": os.path.join(folder, main["horizontal"]),
             "vertical": os.path.join(folder, main["vertical"]),
             "subtitle": os.path.join(folder, main["ass"])}
    paths = {kind: path for kind, path in paths.items() if os.path.isfile(path)}

    files = None
    import blobs
    from jobs import rerender
    if rerender._service() and blobs.enabled() and user is not None:
        from jobs import links, uploads
        files = dict(entry.get("blob") or {})
        urls = {kind: links.clip_url(files[kind], user.id) for kind in files}
        if not files or any(not urls.get(kind) for kind in paths):
            files, urls = uploads.store_version(os.path.basename(folder), paths, title)
            set_blob(folder, cb, entry["id"], files)
        result.update({"url": urls.get("horizontal"), "vertical_url": urls.get("vertical"),
                       "subtitle_url": urls.get("subtitle"), "files": files})
    else:
        ts = int(time.time())
        base = f"/files/{os.path.basename(folder)}"
        result["url"] = f"{base}/{main['horizontal']}?t={ts}" if "horizontal" in paths else None
        result["vertical_url"] = f"{base}/{main['vertical']}?t={ts}" if "vertical" in paths else None
        result["subtitle_url"] = f"{base}/{main['ass']}?t={ts}" if "subtitle" in paths else None

    if title:
        from jobs import store
        name = main["horizontal"] if "horizontal" in paths else main["vertical"]
        store.rename_clip(os.path.basename(folder), name, title, user, files=files)
    return result


# --- для разметки беты -----------------------------------------------------

def made_by(data, cb, entry, role):
    """Версия, которая сняла файл роли `role` у версии `entry`, или None.

    Правка снимает заново только то, что переписала (add, `changed`); прочие
    роли версия берёт у прежней активной тем же файлом — под именем той
    версии. Так прожиг после перекадрирования держит чистую вертикаль «Кадра».
    """
    name = ((entry or {}).get("files") or {}).get(role)
    if not name:
        return None
    return next((item for item in (data or {}).get("versions") or []
                 if version_names(cb, item.get("id"))[role] == name), None)


def contents(data, cb, vid, clip):
    """Что в файлах версии `vid` — вшитое и кадр, для снимка оценки беты.

    `data` — история клипа (None — её нет: клип такой, каким вышел из
    нарезки), `clip` — его запись в прогоне. subtitles — как у burned_decor:
    {style, position}, "off" или None, если не вшиты; у исходника — то, что
    вшила сама нарезка (burn_subs; с октября 2026 у клипов формы — ничего).
    Заголовок, музыка и вставка — из подробностей версии. framing — кадр
    вертикали: {mode, template, version} — режим, шаблон и версия, которая
    кадрировала (v1 — нарезка); None — вертикали нет или кадр не узнать.
    """
    entry = (entry_of(data, vid) if data else None) or {}
    details = entry.get("details") or {}
    subtitles = burned_decor(details)
    if (subtitles is None and entry.get("kind", "original") == "original"
            and isinstance(clip.get("subtitles"), dict)):
        subtitles = burned_decor(clip)
    return {"id": vid, "kind": entry.get("kind") or "original", "subtitles": subtitles,
            "title_profile": details.get("title_profile"),
            "title_off": bool(details.get("title_off")),
            "music": details.get("music") or None, "footage": details.get("footage") or None,
            "framing": _framing(data, cb, entry, clip)}


def _framing(data, cb, entry, clip):
    """Кадр вертикали версии — см. contents.

    Свой кадр — у версии «Кадр». Прожиг кадр не меняет: вертикаль он собирает
    из чистой вертикали прежней активной версии и берёт её файл как есть,
    поэтому кадр — той версии, что этот файл сняла (made_by). Кадр исходника
    выбрала нарезка — он в записи клипа.
    """
    files = entry.get("files") or {}
    if not (files.get("vertical") or clip.get("vertical_file")):
        return None
    source = entry
    if not (entry.get("details") or {}).get("framing") and files.get("vertical_clean"):
        source = made_by(data, cb, entry, "vertical_clean")
        if source is None:
            # Версия, кадрировавшая вертикаль, ушла из истории (_prune).
            return None
    framing = (source.get("details") or {}).get("framing")
    if framing:
        return {"mode": framing.get("mode"), "template": framing.get("template"),
                "version": source.get("id")}
    if source.get("kind", "original") != "original" or not clip.get("vertical_mode"):
        return None
    return {"mode": clip.get("vertical_mode"), "template": clip.get("vertical_template"),
            "version": "v1"}
