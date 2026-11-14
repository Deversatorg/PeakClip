"""Оценка клипа и неявные сигналы — для закрытой беты (2026-10-16).

Оценка — 0–3 (0 — клип сломан, 1 — слабый, 2 — хороший, 3 — очень
сильный, models/clip_feedback.py), причины и заметка; одна у человека на
клип, повторная заменяет прежнюю. Ставится и у идущей нарезки, как звезда
(jobs/history_manage.set_favorite): живёт в своей таблице, и раннер,
переписывающий `result`, её не задевает.

Неявные сигналы — скачал и удалил. Удаление пишется в той же транзакции, что
и само удаление клипа (clip_manage.delete_clip): удалённый клип без следа —
это отказ, который никто не увидит. Скачивание пишется, когда сервер выдаёт
ссылку на скачивание, — до самой загрузки, которую сервер не видит: файл
браузер берёт прямо из хранилища.

К оценке и сигналу прикладывается снимок момента (snapshot, 2026-10-18):
признаки кандидата, параметры прогона, версия клипа и место в выдаче — в ту
минуту, когда человек решил. Так каждая строка сразу годится в датасет, и
обучению не нужен ни прогон, который успеют удалить, ни база воркера.

Версия — та, что была перед глазами (seen_version, 2026-10-19): версия
истории клипа (jobs/clip_versions), что в неё вшито и чей кадр. Запись клипа
в прогоне этого не знает: прожиг и перекадрирование правят в ней только
название и файлы. У скачивания версия — та, чей файл взят, а в `meta` — id
его строки clips.

У оценки «0 · сломан» в снимке ещё и паспорт файлов клипа (`file`,
2026-10-19, jobs/clip_passport): что в них на самом деле — дорожки, сдвиг
звука, громкость. Файлы уходят с уборкой, а разобрать поломку нужно и потом.

Чужая нарезка, дорезка и кривой идентификатор отвечают одинаково — 404, как
везде в истории.
"""
import json
import math
import os
import re
import uuid

from sqlalchemy import delete, func, select

from jobs import clip_files, clip_versions
from jobs.clip_manage import ClipManageError, find_clip
from models.clip_feedback import REASONS_BY_GRADE

# Снимок момента: какая у него схема и какие поля записи клипа в него идут.
# Поля — списком, а не «всё, что есть»: в записи ещё ссылки, id файлов и
# пословные тайминги субтитров, которые о моменте ничего не говорят.
# v2 (2026-10-18): в месте выдачи — кто поставил момент в набор и какой
# моделью резал прогон (pick_source, model_of); у v1 это выводится из прочего.
# Паспорт файла у оценки 0 (`file`, 2026-10-19) — поле добавочное: выгрузка
# его не читает, и схема осталась прежней.
# v3 (2026-10-19): версия перед глазами (`version`, seen_version). `clip` —
# по-прежнему запись клипа: субтитры и кадр в ней — какими их оставила
# нарезка, хоть клип потом и прожигали. У v1 и v2 версии нет вовсе.
SNAPSHOT_SCHEMA = "beta-moment-v3"
CLIP_FIELDS = ("uid", "title", "title_profile", "event_time", "duration_s", "boundary_source",
               "audio_filter", "language", "subtitles", "subtitle_style", "vertical_mode",
               "vertical_template", "vertical_confidence", "vertical_reason", "widened",
               "clip_version", "added_by", "picked_by", "weak", "model_track", "model_seen_vod")
LOCAL_ML = ("local_ml", "local_ml_only")

# Сколько событий скачивания за час записывается одному человеку. Сверх
# этого скачивание работает, но в сводку не идёт: сигнал — не повод отказать
# в файле, а зациклившийся скрипт не должен раздувать таблицу.
DOWNLOAD_EVENTS_PER_HOUR = 300

# Файлы правок клипа лежат в хранилище в папке своей версии хранилища
# (uploads.store_version: …/v2/<файл>), файлы нарезки — без неё.
EDIT_KEY = re.compile(r"/v\d+/[^/]+$")


def _session():
    from db import session_factory
    return session_factory()()


def _run(db, job_id, user):
    """Нарезка этого человека — без блокировки строки: оценка прогон не правит."""
    from models import Job
    try:
        key = uuid.UUID(str(job_id))
    except (ValueError, AttributeError, TypeError):
        key = None
    job = db.get(Job, key) if key is not None else None
    from jobs import clip_visibility
    if (job is None or job.kind != "run" or str(job.user_id) != str(user.id)
            or not clip_visibility.available(job)):
        raise ClipManageError(404, "not_found", "Нарезка не найдена")
    return job


def _version_id(record):
    version = record.get("clip_version")
    return str(version.get("version_id") or "")[:64] if isinstance(version, dict) else ""


def pick_source(candidate_id, clip, ranking_groups, params):
    """Кто поставил момент в набор — чтобы сравнивать модели по оценкам беты.

    model — топ умного отбора, chat — топ по чату, chat+model — момент в обоих
    топах «двух способов»; heuristic и ollama — свои методы; user — момент
    выбрал человек («Выбрать момент…»), extension — дорезка из пула по силе
    всплеска («+ Ещё клип», «Заменить»). Оценка клипа, который поставил не
    метод, о методе ничего не говорит — по этому полю её и отделяют.

    Работает и по живой записи клипа, и по её копии в снимке момента.
    """
    clip = clip or {}
    if clip.get("added_by") == "extend":
        return "user" if clip.get("picked_by") == "user" else "extension"
    groups = ranking_groups or {}
    # Группы выдачи — только у умного отбора; у прочих методов их нет вовсе
    # или в них нечего искать.
    if groups.get("mode") in ("chat_ml_union", "local_ml_only"):
        in_chat = candidate_id in (groups.get("chat") or [])
        in_model = candidate_id in (groups.get("ml") or [])
        if in_chat and in_model:
            return "chat+model"
        if in_model:
            return "model"
        if in_chat:
            return "chat"
        return "unknown"
    reranker = (params or {}).get("reranker") or "off"
    if reranker == "off":
        return "chat"
    if reranker == "local_ml_only":
        return "model"
    if reranker == "local_ml":
        # «Два способа» без групп: прогон ещё идёт — группы выдачи runner
        # пишет в конце, — и чей момент, пока не узнать. Выгрузка досчитает
        # по группам закончившегося прогона (beta_export._provenance).
        return "unknown"
    return reranker


def model_of(clip, ranking_groups, params):
    """Какой моделью умного отбора резал прогон: (track, experiment_id).

    (None, None) — прогон без модели. Прогоны до выбора модели (до 2026-10-18)
    резала только действующая — у них track «active», а эксперимент неизвестен.
    """
    params = params or {}
    if params.get("reranker") not in LOCAL_ML:
        return None, None
    groups = ranking_groups or {}
    track = ((clip or {}).get("model_track") or groups.get("model_track")
             or params.get("model_track") or "active")
    return track, groups.get("model_experiment_id") or None


def snapshot(job, record, candidate_id="", taken=None):
    """Снимок момента на минуту оценки или сигнала — готовая строка датасета.

    Признаки кандидата берутся из пула в результате прогона: там весь пул,
    включая расширенный дорезкой. У прогона, который ещё идёт, упал или
    отменён, пула в результате нет (runner пишет его в конце) — тогда из
    лабораторной базы воркера, только на чтение. Не нашлись нигде — снимок без
    признаков: параметры, версия и место в выдаче пишутся всё равно, а
    выгрузка такую строку посчитает отдельно.

    `taken` — строка clips скачанного файла: версия в снимке — его
    (seen_version).

    Ничего не роняет: сбой снимка — не повод отказать в оценке или файле.
    """
    try:
        return _snapshot(job, record or {}, candidate_id, taken)
    except Exception as exc:  # noqa: BLE001 — см. docstring
        print(f"Снимок момента для прогона {job.id} не снят ({exc})", flush=True)
        return None


def seen_version(job, record, taken=None):
    """Версия клипа перед глазами: что в неё вшито и чей кадр
    (clip_versions.contents), плюс `active` — какая версия активна.

    Оценка — про активную версию истории: её играет окно клипа. Скачивание —
    про версию, чей файл взят (`taken`, строка clips). Обычно это та же
    активная, но горизонталь после перекадрирования — файл прежней версии
    (кадр её не трогает), а вкладка, открытая до переключения версий, отдаёт
    файл той, что была. Клип без истории — исходник после нарезки, v1; а
    без папки прогона (файлы убраны по сроку) версию не узнать.

    Ничего не роняет: не узнали — None, а снимок пишется и без версии.
    """
    try:
        return _seen_version(job, record or {}, taken)
    except Exception as exc:  # noqa: BLE001 — см. docstring
        print(f"Версия клипа прогона {job.id} для снимка не узнана ({exc})", flush=True)
        return None


def _seen_version(job, record, taken):
    from config import OUTPUT_DIR
    # История лежит рядом с файлами клипа в папке прогона. Записи клипа у
    # скачивания может уже не быть — тогда её найдёт имя самого файла.
    name = (record.get("clip") or record.get("vertical_file")
            or (taken.storage_key.rsplit("/", 1)[-1] if taken is not None else None))
    folder = os.path.join(OUTPUT_DIR, str(job.id))
    if not name or not os.path.isdir(folder):
        return None
    cb = clip_versions.clean_base_of(str(name))
    data = clip_versions.load(folder, cb)
    active = (data or {}).get("active") or "v1"
    vid = (_taken_version(data, taken) if taken is not None else None) or active
    return {**clip_versions.contents(data, cb, vid, record), "active": active}


def _taken_version(data, row):
    """Версия истории, чей файл — строка clips `row`, или None, если не узнать.

    Файл правки записан у своей версии (blob, clip_versions.set_blob); файл
    нарезки лежит в хранилище без папки версии (EDIT_KEY) — это исходник v1.
    """
    wanted = str(row.id)
    for entry in (data or {}).get("versions") or []:
        if wanted in {str(value) for value in (entry.get("blob") or {}).values()}:
            return entry.get("id")
    return None if EDIT_KEY.search(row.storage_key or "") else "v1"


def _snapshot(job, record, candidate_id, taken):
    result = job.result or {}
    candidate_id = str(record.get("candidate_id") or candidate_id or "")
    clips = result.get("clips") or []
    key = clip_files.clip_key(record) if record else ""
    # Место в выдаче: номер клипа в наборе, который человек видел, место
    # момента в пуле (у Twitch и Kick пул идёт по чату) и ранги умного отбора.
    position = {"clip": next((index for index, item in enumerate(clips, 1)
                              if key and clip_files.clip_key(item) == key), None),
                "clips": len(clips), "pool": None, "pool_size": None,
                **{name: record.get(name) for name in ("chat_rank", "ml_rank", "ranking_mode")}}
    # Кто поставил момент и чьей моделью — у каждого голоса свои: один и тот
    # же момент бывает и в прогоне действующей модели, и в прогоне graded v3.
    groups, params = result.get("ranking_groups"), job.params or {}
    position["picked_by"] = pick_source(candidate_id, record, groups, params)
    position["model_track"], position["model_experiment_id"] = model_of(record, groups, params)
    candidate, source, lab_run = None, None, ""
    pool = result.get("candidates") or []
    for index, item in enumerate(pool, 1):
        if candidate_id and str(item.get("candidate_id") or "") == candidate_id:
            candidate, source = item, "result"
            position.update(pool=index, pool_size=len(pool))
            break
    if candidate is None and candidate_id:
        found = _lab_candidate(job.id, candidate_id)
        if found:
            candidate, lab_run, rank, size = found
            source = "lab"
            position.update(pool=rank, pool_size=size)
    return _finite({
        "schema": SNAPSHOT_SCHEMA,
        "run": {
            "job_id": str(job.id),
            "lab_run_id": str(result.get("run_id") or lab_run or ""),
            "platform": job.platform, "vod_id": job.vod_id, "status": job.status,
            "started_at": _stamp(job.started_at), "finished_at": _stamp(job.finished_at),
            # Адрес записи — не признак: запись и так названа площадкой и vod_id.
            "params": {name: value for name, value in (job.params or {}).items()
                       if name != "url"},
            "facts": job.facts or {},
            "ranking_groups": result.get("ranking_groups"),
            "degradation_reason": result.get("degradation_reason") or "",
        },
        "candidate": candidate,
        "features_from": source,
        "clip": {name: record[name] for name in CLIP_FIELDS if name in record},
        "version": seen_version(job, record, taken),
        "position": position,
    })


def file_passport(job, record, kept=None):
    """Паспорт файлов сломанного клипа (jobs/clip_passport) или None.

    `kept` — паспорт прежней оценки этого клипа (_kept_passport). Ничего не
    роняет, как и снимок: оценка важнее паспорта.
    """
    try:
        from jobs import clip_passport
        return _finite(clip_passport.passport(job, record, kept))
    except Exception as exc:  # noqa: BLE001 — см. docstring
        print(f"Паспорт файлов клипа прогона {job.id} не снят ({exc})", flush=True)
        return None


def _kept_passport(db, job, record):
    """Паспорт, который уже лежит в оценке этого клипа, или None."""
    from models import ClipRating
    moment = db.execute(select(ClipRating.moment).where(
        ClipRating.user_id == job.user_id, ClipRating.job_id == job.id,
        ClipRating.clip_key == clip_files.clip_key(record))).scalar_one_or_none()
    return (moment or {}).get("file")


def _lab_candidate(job_id, candidate_id):
    """(признаки, прогон лаборатории, место в чатовом топе, размер пула) из
    базы воркера или None. Только чтение: база — воркера, и пишет её он."""
    import pathlib
    import sqlite3

    from config import CACHE_DIR

    path = os.path.join(CACHE_DIR, "peakclip.sqlite3")
    if not os.path.isfile(path):
        return None
    try:
        connection = sqlite3.connect(pathlib.Path(path).as_uri() + "?mode=ro", uri=True,
                                     timeout=5)
        try:
            row = connection.execute(
                """SELECT r.run_id, c.baseline_rank, c.features_json,
                          (SELECT COUNT(*) FROM candidates p WHERE p.run_id = r.run_id)
                   FROM candidates c JOIN candidate_runs r ON r.run_id = c.run_id
                   WHERE r.job_id = ? AND c.candidate_id = ?
                   ORDER BY r.started_at DESC, r.rowid DESC LIMIT 1""",
                (str(job_id), candidate_id)).fetchone()
        finally:
            connection.close()
    except sqlite3.Error:
        return None
    if row is None:
        return None
    return json.loads(row[2] or "{}"), row[0], row[1], row[3]


def _finite(value):
    """JSONB не принимает NaN и бесконечности, а признаки из SQLite их знают."""
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, dict):
        return {key: _finite(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_finite(item) for item in value]
    return value


def _stamp(value):
    return value.isoformat() if value else None


def public(row):
    """Оценка глазами страницы."""
    return {"grade": row.grade, "reasons": list(row.reasons or []), "note": row.note,
            "updatedAt": row.updated_at.isoformat() if row.updated_at else None}


def rate(job_id, user, key, grade, reasons=(), note=""):
    """Поставить или заменить оценку клипа. Возвращает её в форме для страницы."""
    from sqlalchemy.dialects.postgresql import insert

    from models import ClipRating

    # Причины — только своей ступени, в порядке экрана и без повторов: «нет
    # звука» у очень сильного клипа — противоречие, а не уточнение, и в
    # сводке его не должно быть.
    reasons = [reason for reason in REASONS_BY_GRADE.get(grade, ())
               if reason in set(reasons or ())]
    note = (note or "").strip()
    with _session() as db:
        job = _run(db, job_id, user)
        record = find_clip((job.result or {}).get("clips") or [], key)
        if record is None:
            raise ClipManageError(404, "clip_not_found",
                                  "Клип не найден — возможно, он уже удалён")
        values = {"candidate_id": str(record.get("candidate_id") or "")[:64],
                  "version_id": _version_id(record),
                  "grade": grade, "reasons": reasons, "note": note,
                  "moment": snapshot(job, record)}
        if grade == 0 and values["moment"] is not None:
            values["moment"]["file"] = file_passport(job, record, _kept_passport(db, job, record))
        # Upsert, а не «нашёл — поправил»: два быстрых нажатия иначе оба не
        # нашли бы строку, и второе упало бы на уникальном индексе.
        statement = insert(ClipRating).values(
            id=uuid.uuid4(), user_id=job.user_id, job_id=job.id,
            clip_key=clip_files.clip_key(record), **values)
        statement = statement.on_conflict_do_update(
            constraint="uq_clip_ratings_user_clip",
            set_={**values, "updated_at": func.now()},
        ).returning(ClipRating)
        row = db.execute(statement).scalar_one()
        db.commit()
        return public(row)


def clear(job_id, user, key):
    """Снять оценку. Снятая или не стоявшая — тот же ответ: цель достигнута."""
    from models import ClipRating
    with _session() as db:
        job = _run(db, job_id, user)
        db.execute(delete(ClipRating).where(ClipRating.user_id == job.user_id,
                                            ClipRating.job_id == job.id,
                                            ClipRating.clip_key == str(key)))
        db.commit()


def ratings_for(db, user_id, job_ids):
    """Оценки человека по прогонам: {job_id: {ключ клипа: оценка}}."""
    from models import ClipRating
    keys = [uuid.UUID(str(job_id)) for job_id in job_ids]
    if user_id is None or not keys:
        return {}
    found = {}
    for row in db.execute(select(ClipRating).where(
            ClipRating.user_id == uuid.UUID(str(user_id)), ClipRating.job_id.in_(keys))).scalars():
        found.setdefault(row.job_id, {})[row.clip_key] = public(row)
    return found


def note_event(db, job, kind, record, candidate_id="", taken=None, **meta):
    """Записать сигнал в открытой транзакции вызывающего; коммитит он.

    Человек — владелец прогона: до сюда доходят только его собственные
    действия, владельца проверяют раньше. `candidate_id` — момент, если
    записи клипа под рукой нет. Клип в этот момент ещё должен быть в
    `job.result`: по нему снимок находит место в выдаче. `taken` — строка
    clips скачанного файла (см. snapshot).
    """
    from models import ClipEvent
    record = record or {}
    db.add(ClipEvent(user_id=job.user_id, job_id=job.id, kind=kind,
                     clip_key=clip_files.clip_key(record),
                     candidate_id=str(record.get("candidate_id") or candidate_id or "")[:64],
                     meta=meta, moment=snapshot(job, record, candidate_id, taken)))


def _record_of(job, row):
    """Запись клипа, к которой относится файл: по id файла, а у файла старой
    версии — по моменту."""
    clips = (job.result or {}).get("clips") or []
    wanted = str(row.id)
    for record in clips:
        if wanted in {str(value) for value in (record.get("files") or {}).values()}:
            return record
    if row.candidate_id:
        return next((record for record in clips
                     if str(record.get("candidate_id") or "") == row.candidate_id), None)
    return None


def note_download(clip_id, user, via):
    """Человек берёт файл клипа. Ничего не роняет: скачивание важнее сигнала."""
    from auth import ratelimit
    from jobs import clip_visibility
    from models import Clip, Job
    try:
        key = uuid.UUID(str(clip_id))
    except (ValueError, AttributeError, TypeError):
        return
    try:
        if not ratelimit.hit(f"clip-download-events:{user.id}", DOWNLOAD_EVENTS_PER_HOUR, 3600):
            return
        with _session() as db:
            row = db.get(Clip, key)
            if row is None or str(row.user_id) != str(user.id):
                return
            job = db.get(Job, row.job_id)
            if not clip_visibility.available(job):
                return
            # Записи клипа может уже не быть в наборе, но момент известен по
            # самому файлу — сигнал без ключа всё равно чего-то стоит. Какой
            # именно файл взят — id его строки: у каждой версии клипа свои.
            note_event(db, job, "download", _record_of(job, row),
                       candidate_id=row.candidate_id, taken=row,
                       file=row.kind, clip_id=str(row.id), via=via)
            db.commit()
    except Exception as exc:  # noqa: BLE001 — см. docstring
        print(f"Сигнал скачивания клипа {clip_id} не записан ({exc})", flush=True)
