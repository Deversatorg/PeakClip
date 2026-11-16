"""Снимок момента у оценок беты и выгрузка их в обучающий набор ранжировщика.

Без Postgres. Снимок (jobs/clip_feedback.snapshot) берёт признаки из пула в
результате прогона, а у прогона без пула — из базы воркера; эта база здесь
временная (своя PEAKCLIP_CACHE_DIR), рабочая не трогается. Выгрузка
(jobs/beta_export.py) делает из снимков строки: как слова и действия
становятся метками и весами, что не легло в набор и почему. Загрузчик обучения
(ml_training.load_labeled_rows) эти строки понимает, а бета для него — отдельный
слабый источник.

Со своей базой Postgres, как test_clip_feedback.py: оценка и сигналы через
jobs.clip_feedback кладут снимок рядом со строкой, команда
`python -m jobs.beta_export` пишет из снимков набор без базы воркера, а
--with-lab без лабораторной базы отказывается. Пропускается без
PEAKCLIP_DATABASE_URL.

    py tests/test_beta_export.py
"""
import contextlib
import csv
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.dirname(HERE)
sys.path.insert(0, APP)
sys.path.insert(0, os.path.join(APP, "src"))

# Своя папка cache: снимок прогона без пула читает базу воркера оттуда, и
# тест кладёт туда свою. Ставится ДО config — он читает путь при импорте.
CACHE = tempfile.mkdtemp(prefix="beta-export-cache-")
os.environ["PEAKCLIP_CACHE_DIR"] = CACHE

import config  # noqa: F401,E402 — UTF-8 в консоли Windows

SOURCE_URL = os.environ.get("PEAKCLIP_DATABASE_URL", "").strip()

# Настройки читаются при импорте модулей приложения, поэтому адрес временной
# базы ставится ДО них.
admin_engine = temp_name = None
if SOURCE_URL:
    from sqlalchemy import create_engine, text
    from sqlalchemy.engine import make_url

    source = make_url(SOURCE_URL)
    temp_name = f"peakclip_betaexport_{uuid.uuid4().hex[:8]}"
    admin_engine = create_engine(source.set(database="postgres"), isolation_level="AUTOCOMMIT")
    with admin_engine.connect() as connection:
        connection.execute(text(f'CREATE DATABASE "{temp_name}"'))
    os.environ.update({
        "PEAKCLIP_DATABASE_URL": source.set(database=temp_name).render_as_string(hide_password=False),
        "PEAKCLIP_LAB": "false",
        "PEAKCLIP_MAIL_BACKEND": "log",
        "PEAKCLIP_CORS_ORIGINS": "http://testserver",
    })

import ml_training  # noqa: E402
from jobs import beta_export, clip_feedback  # noqa: E402
from storage import LABEL_SCHEMA_VERSION, PeakclipStore  # noqa: E402

failures = []


def check(name, got, expected):
    if got == expected:
        print(f"  ok   {name}")
    else:
        print(f"  FAIL {name}: получено {got!r}, ожидалось {expected!r}")
        failures.append(name)


T0 = datetime(2026, 10, 17, 12, 0, tzinfo=timezone.utc)


def at(minutes):
    return T0 + timedelta(minutes=minutes)


# --- прогоны -----------------------------------------------------------------
def chat(candidate_id, seconds, rank, **extra):
    """Кандидат по чату — с признаками, которые берёт chat-модель."""
    return {"candidate_id": candidate_id, "time": f"0:{seconds // 60:02d}:{seconds % 60:02d}",
            "event_seconds": seconds, "clip_start": seconds - 10, "clip_end": seconds + 20,
            "raw_score": 10.0 - rank, "z_score": 3.0 - rank / 10, "rank_score": 1.0 / rank,
            "rank_percentile": 1.0 - rank / 10, "coverage": 0.9, "local_baseline": 1.0,
            "unique_chatters": 40 - rank, "reaction_users": 20 - rank, "reaction_share": 0.5,
            "signal_mode": "early", **extra}


def replay(candidate_id, seconds, source="heatmap"):
    """Момент YouTube: по карте перемоток — с её признаками, по главам — без."""
    item = {"candidate_id": candidate_id, "time": "0:01:40", "event_seconds": seconds,
            "clip_start": seconds - 6, "clip_end": seconds + 24, "mode": "highlights"}
    if source == "heatmap":
        item.update(replay_source="heatmap",
                    replay={"value": 0.8, "value_percentile": 0.9, "z": 2.0, "prominence": 0.3,
                            "local_baseline": 0.4, "score": 0.7, "peak_width": 3.0,
                            "is_local_max": 1.0, "position_ratio": 0.2, "has_chapter": 0.0,
                            "bucket_seconds": 5.0})
    else:
        item["replay_source"] = source
    return item


def clip_record(key, candidate_id, **extra):
    """Запись клипа, как её хранит прогон: со ссылками, файлами и таймингами слов,
    которым в снимке не место."""
    return {"uid": key, "candidate_id": candidate_id, "title": f"Клип {key}",
            "clip": f"clip_{key}.mp4",
            "event_time": "0:10:00", "duration_s": 30.0, "vertical_mode": "auto",
            "clip_version": {"version_id": f"v-{key}", "schema_version": 1},
            "url": f"/files/x/{key}.mp4", "files": {"vertical": str(uuid.uuid4())},
            "words": [{"w": "привет", "s": 0.1}], **extra}


U1, U2, GONE = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
JA, JB, JC, JG, JY, JY_OLD, J3A, J3B, JZ = (uuid.uuid4() for _ in range(9))

# Прогон: владелец, площадка, запись, пул (None — пула в результате нет:
# прогон упал), клипы, номер прогона лаборатории, минута старта.
RUNS = {
    JA: (U1, "twitch", "111", [chat(f"c{n}", 600 + 60 * n, n) for n in range(1, 6)]
         + [chat("c6", 1000, 9, widened=True)],
         [clip_record(f"a{n}", f"c{n}") for n in range(1, 7)], "111-aaaa", 1),
    JB: (U2, "twitch", "111", [chat("c1", 660, 1), chat("c2", 720, 2)],
         [clip_record("b1", "c1"), clip_record("b2", "c2")], "111-bbbb", 2),
    JG: (GONE, "twitch", "111", [chat("c1", 660, 1)], [clip_record("g1", "c1")], "111-gggg", 0),
    JC: (U1, "twitch", "222", None, [clip_record("c9", "c9", chat_rank=1)], None, 3),
    JY_OLD: (U2, "youtube", "yt1", [replay("yt1-youtube-0", 500)],
             [clip_record("o0", "yt1-youtube-0")], "yt1-old", 4),
    JY: (U1, "youtube", "yt1", [replay("yt1-youtube-0", 100),
                                replay("yt1-youtube-1", 300, "chapters")],
         [clip_record("y0", "yt1-youtube-0"), clip_record("y1", "yt1-youtube-1")], "yt1-new", 5),
    J3A: (U2, "twitch", "333", [chat("c7", 700, 1)], [clip_record("s1", "c7")], "333-a", 6),
    J3B: (U2, "twitch", "333", [chat("c7", 700, 1)], [clip_record("s2", "c7")], "333-b", 7),
    JZ: (U1, "twitch", "999", None, [clip_record("z1", "cz"), clip_record("z2", "cz2")],
         None, 8),
}


def fake_job(job_id):
    owner, platform, vod_id, pool, clips, run_id, minute = RUNS[job_id]
    result = {"clips": clips}
    if pool is not None:
        result.update(candidates=pool, run_id=run_id, status="ok",
                      ranking_groups={"mode": "chat", "top": len(clips)})
    return SimpleNamespace(
        id=job_id, user_id=owner, kind="run", platform=platform, vod_id=vod_id,
        status="done" if pool is not None else "error", result=result,
        params={"platform": platform, "reranker": "off", "top": len(clips),
                "url": f"https://example.com/{vod_id}"},
        facts={"asr": True}, started_at=at(minute), finished_at=at(minute) + timedelta(seconds=30))


def record_of(job_id, key):
    return next(item for item in RUNS[job_id][4] if item["uid"] == key)


# Один и тот же момент c1 записи 444 — в прогонах двух моделей умного отбора;
# в прогоне graded v3 ещё клип c2, который человек выбрал сам («Выбрать момент…»).
JM_ACTIVE, JM_V3 = uuid.uuid4(), uuid.uuid4()


def ml_job(job_id, track, minute):
    clips = [clip_record("m1", "c1", ranking_mode="local_ml_only", ml_rank=1, chat_rank=3,
                         model_track=track, model_seen_vod=False)]
    if track == "staged_v3":
        clips.append(clip_record("m2", "c2", added_by="extend", picked_by="user"))
    return SimpleNamespace(
        id=job_id, user_id=U1, kind="run", platform="twitch", vod_id="444", status="done",
        result={"clips": clips, "candidates": [chat("c1", 660, 3), chat("c2", 720, 5)],
                "run_id": f"444-{track}", "status": "ok",
                "ranking_groups": {"mode": "local_ml_only", "chat": [], "ml": ["c1"],
                                   "model_track": track, "model_experiment_id": f"exp-{track}",
                                   "model_seen_vod": False}},
        params={"platform": "twitch", "reranker": "local_ml_only", "model_track": track,
                "url": "https://example.com/444"},
        facts={}, started_at=at(minute), finished_at=at(minute) + timedelta(seconds=30))


def make_lab(path):
    """База воркера: прогоны без пула в результате (JC — задачу перезапускали)
    и ручная разметка лаборатории на записи 111; запись 333 — отложенная."""
    store = PeakclipStore(path)
    for run_id, raw in (("222-old", 1.0), ("222-new", 2.0)):
        store.start_run(run_id, str(JC), "222", {"platform": "twitch", "reranker": "off"},
                        "contextual-reranker-v1")
        # NaN в признаках бывает (json.dumps его пишет), а JSONB его не примет.
        store.save_candidates(run_id, [chat("c9", 900, 1, raw_score=raw,
                                            coverage=float("nan"))], ["c9"], [])
    store.start_run("train-111", "train-111", "111",
                    {"mode": "training", "platform": "twitch",
                     "label_schema_version": LABEL_SCHEMA_VERSION},
                    "training-active-selection-v1")
    store.save_candidates("train-111", [chat("c1", 660, 1), chat("c3", 780, 3)], ["c1", "c3"], [])
    store.save_training_annotations("train-111", [{"candidate_id": "c1", "relevance": 3},
                                                  {"candidate_id": "c3", "relevance": 0}])
    store.mark_vod_role("333", "validation", "отложенная запись")
    return store


# Что люди сказали и сделали: (человек, прогон, клип, оценка 0–3, причины, заметка).
RATINGS = [
    (U1, JA, "a1", 3, (), "огонь"),
    (U2, JB, "b1", 2, (), ""),                                  # с a1: 2.5 → 3
    (U1, JA, "a2", 1, ("subtitles",), ""),                      # слабый только из-за монтажа
    (U1, JA, "a3", 1, ("wrong_moment", "subtitles"), ""),
    (U1, JA, "a6", 2, (), ""),                                  # дорезка из расширенного пула
    (U1, JZ, "z1", 2, (), ""),                                  # признаков нет нигде
    (U1, JY, "y0", 2, (), ""),
    (U2, JY_OLD, "o0", 1, (), ""),                              # тот же номер, другой момент
    (U1, JY, "y1", 2, (), ""),                                  # главы, а не перемотки
    (GONE, JG, "g1", 1, (), ""),                                # аккаунт удалён
    (U1, JC, "c9", 2, (), ""),                                  # прогон упал: признаки — у воркера
    (U2, J3A, "s1", 1, (), ""),                                 # передумал:
    (U2, J3B, "s2", 2, (), ""),                                 # голос — последний
]
# (человек, прогон, клип или None, вид). У «a3 без момента» момент найдётся по
# оценке того же клипа, у None — ни ключа, ни момента.
EVENTS = [
    (U1, JA, "a1", "download"),
    (U1, JA, "a3*", "download"),
    (U1, JA, "a4", "download"),
    (U1, JA, "a4", "download"),
    (U1, JA, "a4", "delete"),                                   # скачал и удалил — уборка
    (U1, JA, "a5", "delete"),
    (U1, JZ, "z2", "download"),
    (U1, JA, None, "download"),
]
# Оценка до снимков: строка без moment.
LEGACY = (U2, JB, "b2", "c2", 2)


def event_record(job_id, key):
    if key is None:
        return None
    if key.endswith("*"):
        return {"uid": key[:-1]}
    return record_of(job_id, key)


def brief(rows):
    """То, что решает выгрузка: запись, прогон, момент, метка, статус, вес."""
    return [(row["vod_id"], row["run_id"], row["candidate_id"], str(row["relevance"]),
             row["review_status"], str(float(row["sample_weight"])), row["label_source"])
            for row in rows]


EXPECTED = [
    ("111", "111-aaaa", "c2", "", "invalid", "1.0", "beta"),
    ("111", "111-aaaa", "c3", "1", "graded", "1.0", "beta"),
    ("111", "111-aaaa", "c4", "2", "graded", "0.5", "beta"),
    ("111", "111-aaaa", "c5", "0", "graded", "0.2", "beta"),
    ("111", "111-aaaa", "c6", "2", "graded", "1.0", "beta"),
    ("111", "111-bbbb", "c1", "3", "graded", "1.0", "beta"),
    ("222", "222-new", "c9", "2", "graded", "1.0", "beta"),
    ("333", "333-b", "c7", "2", "graded", "1.0", "beta"),
    ("yt1", "yt1-new", "yt1-youtube-0", "2", "graded", "1.0", "beta"),
]
LOST_LINES = (
    "Голосов «человек × клип»: 18 — легли в набор 12, не выгружены 6:",
    "  аккаунт удалён: оценок 1",
    "  у клипа нет момента: сигналов без оценки 1",
    "  нет снимка момента (записано до снимков): оценок 1",
    f"  в снимке нет признаков момента: оценок 1, сигналов без оценки 1 (прогоны: {JZ})",
    "  YouTube без карты перемоток: оценок 1",
    "Строк: 9 на 4 записях — по оценке 6, по скачиванию 1, по удалению 1, "
    "invalid 1 (клип сломан или оценка не про момент)",
)


def read(path):
    with open(path, encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def by_moment(rows):
    return {(row["vod_id"], row["candidate_id"]): row for row in rows}


lab_path = os.path.join(CACHE, "peakclip.sqlite3")
store = make_lab(lab_path)
work = tempfile.mkdtemp(prefix="beta-export-")
try:
    print("снимок момента")
    jobs = {job_id: fake_job(job_id) for job_id in RUNS}
    moment = clip_feedback.snapshot(jobs[JA], record_of(JA, "a1"))
    check("схема и прогон", (moment["schema"], moment["run"]["job_id"],
                             moment["run"]["lab_run_id"], moment["run"]["vod_id"]),
          ("beta-moment-v3", str(JA), "111-aaaa", "111"))
    check("папки прогона нет (файлы убраны по сроку) — версию перед глазами не узнать",
          ("version" in moment, moment["version"]), (True, None))
    check("кто поставил момент и чьей моделью: прогон по чату — чат, модели нет",
          (moment["position"]["picked_by"], moment["position"]["model_track"]), ("chat", None))
    check("параметры прогона — без адреса записи",
          ("url" in moment["run"]["params"], moment["run"]["params"]["reranker"],
           moment["run"]["facts"]), (False, "off", {"asr": True}))
    check("признаки — из пула результата", (moment["features_from"], moment["candidate"]),
          ("result", RUNS[JA][3][0]))
    check("версия клипа — да, ссылки, файлы и слова — нет",
          (moment["clip"]["clip_version"]["version_id"],
           sorted(set(moment["clip"]) & {"url", "files", "words"})), ("v-a1", []))
    check("место в выдаче: клип 1 из 6, в пуле 1 из 6",
          {key: moment["position"][key] for key in ("clip", "clips", "pool", "pool_size")},
          {"clip": 1, "clips": 6, "pool": 1, "pool_size": 6})
    widened = clip_feedback.snapshot(jobs[JA], record_of(JA, "a6"))
    check("момент из расширенного пула дорезки — тоже с признаками",
          (widened["candidate"]["widened"], widened["position"]["pool"]), (True, 6))
    fallen = clip_feedback.snapshot(jobs[JC], record_of(JC, "c9"))
    check("прогон без пула: признаки из базы воркера, свежий прогон задачи",
          (fallen["features_from"], fallen["run"]["lab_run_id"],
           fallen["candidate"]["raw_score"]), ("lab", "222-new", 2.0))
    check("NaN из SQLite становится пустым — JSONB его не примет",
          fallen["candidate"]["coverage"], None)
    check("место у воркера: топ по чату, размер пула",
          (fallen["position"]["pool"], fallen["position"]["pool_size"],
           fallen["position"]["chat_rank"]), (1, 1, 1))
    nowhere = clip_feedback.snapshot(jobs[JZ], record_of(JZ, "z1"))
    check("признаков нет нигде — снимок без них, но с прогоном и местом",
          (nowhere["candidate"], nowhere["features_from"], nowhere["position"]["clip"]),
          (None, None, 1))
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        broken = clip_feedback.snapshot(SimpleNamespace(id="x"), {"candidate_id": "c1"})
    check("сбой снимка не роняет оценку: None и строка в журнал",
          (broken, "Снимок момента" in out.getvalue()), (None, True))
    check("снимок сериализуется в JSON без NaN",
          "NaN" in json.dumps(fallen), False)

    print()
    print("кто поставил момент и чьей моделью")
    union = {"mode": "chat_ml_union", "chat": ["c1", "c2"], "ml": ["c2", "c3"],
             "model_track": "staged_v3", "model_experiment_id": "exp-v3"}
    ml_params = {"reranker": "local_ml", "model_track": "staged_v3"}
    check("два топа: чат, оба, модель",
          [clip_feedback.pick_source(cid, {}, union, ml_params) for cid in ("c1", "c2", "c3")],
          ["chat", "chat+model", "model"])
    check("дорезка: выбрал человек / взята из пула / до поля picked_by",
          [clip_feedback.pick_source("c9", {"added_by": "extend", **extra}, union, ml_params)
           for extra in ({"picked_by": "user"}, {"picked_by": "pool"}, {})],
          ["user", "extension", "extension"])
    check("без групп выдачи: чат, модель, свой метод",
          [clip_feedback.pick_source("c1", {}, None, {"reranker": reranker})
           for reranker in ("off", "local_ml_only", "heuristic")],
          ["chat", "model", "heuristic"])
    check("модель прогона: из групп; до выбора модели — действующая; без модели — нет",
          [clip_feedback.model_of({}, union, ml_params),
           clip_feedback.model_of({}, None, {"reranker": "local_ml_only"}),
           clip_feedback.model_of({}, None, {"reranker": "off"})],
          [("staged_v3", "exp-v3"), ("active", None), (None, None)])

    # Строки Postgres словарями — со снимками, как их кладёт clip_feedback.
    ratings, minute = [], 10
    for user, job_id, key, grade, reasons, note in RATINGS:
        minute += 1
        record = record_of(job_id, key)
        ratings.append({"user_id": user, "job_id": job_id, "clip_key": key,
                        "candidate_id": record["candidate_id"], "grade": grade,
                        "reasons": list(reasons), "note": note,
                        "moment": clip_feedback.snapshot(jobs[job_id], record),
                        "created_at": at(minute), "updated_at": at(minute)})
    user, job_id, key, candidate_id, grade = LEGACY
    ratings.append({"user_id": user, "job_id": job_id, "clip_key": key,
                    "candidate_id": candidate_id, "grade": grade, "reasons": [], "note": "",
                    "moment": None, "created_at": at(30), "updated_at": at(30)})
    events = []
    for user, job_id, key, kind in EVENTS:
        minute += 1
        record = event_record(job_id, key) or {}
        events.append({"user_id": user, "job_id": job_id, "clip_key": record.get("uid", ""),
                       "candidate_id": record.get("candidate_id", ""), "kind": kind,
                       "moment": clip_feedback.snapshot(jobs[job_id], record),
                       "created_at": at(minute)})

    print()
    print("колонки снимка обучения")
    snapshot_csv = os.path.join(work, "graded.csv")
    store.export_graded_csv(snapshot_csv)
    with open(snapshot_csv, encoding="utf-8-sig", newline="") as handle:
        header = next(csv.reader(handle))
    check("колонки = заголовок storage.export_graded_csv", beta_export.GRADED_FIELDS, header)
    check("свои колонки — в конце", beta_export.FIELDS[-2:], ["job_id", "evidence_json"])

    print()
    print("снимки → строки")
    rows, report = beta_export.build(ratings, events, gone={GONE})
    check("строки: момент — одна, по порядку снимка", brief(rows), EXPECTED)
    rows_by = by_moment(rows)
    merged = json.loads(rows_by["111", "c1"]["evidence_json"])
    check("c1: 3 и 2 двух людей → 2.5 → 3 (половина — вверх) из свежего прогона",
          (merged["people"], merged["grades"], rows_by["111", "c1"]["job_id"]),
          (2, {"3": 1, "2": 1}, str(JB)))
    check("заметка человека — в note", rows_by["111", "c1"]["note"], "огонь")
    check("«слабый» только из-за субтитров — invalid, без метки",
          (rows_by["111", "c2"]["verdict"], rows_by["111", "c2"]["label"],
           json.loads(rows_by["111", "c2"]["evidence_json"])["label_from"]),
          ("skip", "", {"invalid": 1}))
    check("«не тот момент» среди причин — оценка в силе",
          (rows_by["111", "c3"]["relevance"], rows_by["111", "c3"]["verdict"]), (1, "reject"))
    c4 = json.loads(rows_by["111", "c4"]["evidence_json"])
    check("скачал дважды и удалил — одно «беру» с весом скачивания",
          (c4["people"], c4["label_from"], c4["downloaded"], c4["deleted"]),
          (1, {"download": 1}, 1, 1))
    check("место в выдаче и версия — в evidence",
          (c4["shown"], c4["version_id"], c4["features_from"]),
          ({"clip": 4, "of": 6}, "v-a4", "result"))
    check("ранг по чату — из места в пуле", rows_by["111", "c4"]["baseline_rank"], 4)
    check("признаки — снимком кандидата",
          json.loads(rows_by["111", "c6"]["features_json"])["widened"], True)
    check("прогон без пула: прогон лаборатории и её признаки",
          (rows_by["222", "c9"]["run_id"],
           json.loads(rows_by["222", "c9"]["features_json"])["raw_score"]), ("222-new", 2.0))
    check("площадка — в параметрах прогона, как у лаборатории",
          json.loads(rows_by["yt1", "yt1-youtube-0"]["run_params_json"])["platform"], "youtube")
    check("время строки — от первого действия до последнего",
          (rows_by["111", "c4"]["created_at"], rows_by["111", "c4"]["updated_at"]),
          (at(26).isoformat(), at(28).isoformat()))
    check("схема метки — своя", {row["label_schema_version"] for row in rows}, {"beta-grade-v1"})

    def older(item):
        """Та же строка со снимком прежней схемы: у v2 версии перед глазами нет."""
        moment = item["moment"]
        if moment:
            moment = {key: value for key, value in moment.items() if key != "version"}
            moment["schema"] = "beta-moment-v2"
        return {**item, "moment": moment}

    old = ([older(item) for item in ratings], [older(item) for item in events])
    check("снимки v2 читаются как раньше: те же строки и те же голоса",
          (beta_export.build(*old, gone={GONE})[0], beta_export.build_votes(*old, gone={GONE})[0]),
          (rows, beta_export.build_votes(ratings, events, gone={GONE})[0]))

    # 0 — сломанный клип: метки нет, и правило причин тут ни при чём — даже
    # без него и даже рядом с хорошей оценкой другого человека.
    broken = [dict(next(item for item in ratings if item["clip_key"] == "a6"),
                   grade=0, reasons=["no_audio"])]
    broken_rows, _ = beta_export.build(broken, [], gone={GONE})
    check("0 — invalid, без метки",
          [(row["candidate_id"], row["review_status"], row["label"],
            json.loads(row["evidence_json"])["grades"]) for row in broken_rows],
          [("c6", "invalid", "", {"0": 1})])
    broken_rows, _ = beta_export.build(
        broken, [], beta_export.Options(production_reasons=frozenset()), gone={GONE})
    check("0 — invalid и без правила причин", broken_rows[0]["review_status"], "invalid")
    pair = broken + [dict(broken[0], user_id=U2, grade=2, reasons=[])]
    pair_rows, _ = beta_export.build(pair, [], gone={GONE})
    check("сломанный голос не тянет вниз хороший — метка по 2, оба голоса в evidence",
          (pair_rows[0]["relevance"], json.loads(pair_rows[0]["evidence_json"])["label_from"]),
          (2, {"invalid": 1, "rating": 1}))

    print()
    print("один момент у двух моделей: строка обучения общая, голоса — свои")
    two = {JM_ACTIVE: ml_job(JM_ACTIVE, "active", 50), JM_V3: ml_job(JM_V3, "staged_v3", 51)}

    def ml_rating(user, job_id, key, grade, minute):
        record = next(item for item in two[job_id].result["clips"] if item["uid"] == key)
        return {"user_id": user, "job_id": job_id, "clip_key": key,
                "candidate_id": record["candidate_id"], "grade": grade, "reasons": [],
                "note": "", "moment": clip_feedback.snapshot(two[job_id], record),
                "created_at": at(minute), "updated_at": at(minute)}

    pair = [ml_rating(U1, JM_ACTIVE, "m1", 1, 52), ml_rating(U2, JM_V3, "m1", 3, 53),
            ml_rating(U2, JM_V3, "m2", 2, 54)]
    v3_position = pair[1]["moment"]["position"]
    check("в снимке v3-прогона: модель, эксперимент и кто поставил момент",
          (v3_position["model_track"], v3_position["model_experiment_id"],
           v3_position["picked_by"], pair[2]["moment"]["position"]["picked_by"]),
          ("staged_v3", "exp-staged_v3", "model", "user"))
    check("и признаки, на которые потом ляжет снимок обучения — из пула",
          pair[2]["moment"]["features_from"], "result")
    merged_rows, _ = beta_export.build(pair, [], gone={GONE})
    merged_c1 = by_moment(merged_rows)["444", "c1"]
    votes = json.loads(merged_c1["evidence_json"])["votes"]
    check("строка обучения одна: (1 + 3) / 2 = 2, параметры — свежего прогона",
          (merged_c1["relevance"], json.loads(merged_c1["run_params_json"])["model_track"]),
          (2, "staged_v3"))
    check("а в evidence у каждого голоса — своя модель и кто поставил",
          sorted((vote["model_track"], vote["picked_by"], vote["label"]) for vote in votes),
          [("active", "model", 1), ("staged_v3", "model", 3)])
    vote_rows, vote_report = beta_export.build_votes(pair, [], gone={GONE})
    check("по голосам: строка на человека × клип прогона, без объединения",
          sorted((row["vod_id"], row["candidate_id"], row["model_track"], row["picked_by"],
                  row["label"], row["model_experiment_id"]) for row in vote_rows),
          [("444", "c1", "active", "model", 1, "exp-active"),
           ("444", "c1", "staged_v3", "model", 3, "exp-staged_v3"),
           ("444", "c2", "staged_v3", "user", 2, "exp-staged_v3")])
    check("у голосов — обезличенный человек, а не id",
          ({len(row["person"]) for row in vote_rows}, str(U1) in json.dumps(vote_rows)),
          ({8}, False))
    check("сводка: модели сравниваются по тому, что поставила модель",
          beta_export.vote_summary(vote_rows),
          {("active", "model"): (1.0, 1), ("staged_v3", "model"): (3.0, 1),
           ("staged_v3", "user"): (2.0, 1)})
    main_votes, main_report = beta_export.build_votes(ratings, events, gone={GONE})
    check("по голосам теряются только удалённые аккаунты, клипы без момента и без снимка",
          dict(main_report.lost),
          {("gone", "rating"): 1, ("no_moment", "signal"): 1, ("no_snapshot", "rating"): 1})
    check("а без признаков и YouTube по главам — в таблице: прогон известен и так",
          sorted((row["candidate_id"], row["has_features"]) for row in main_votes
                 if row["candidate_id"] in ("cz", "yt1-youtube-1")),
          [("cz", 0), ("yt1-youtube-1", 1)])
    check("передумавший в двух прогонах — две строки, по строке на прогон",
          sorted(row["label"] for row in main_votes if row["candidate_id"] == "c7"), [1, 2])

    print()
    print("оценка у идущей «двумя способами» нарезки: групп выдачи в снимке нет")
    check("без групп «два способа» — unknown, а не имя метода",
          clip_feedback.pick_source("c1", {}, None, {"reranker": "local_ml"}), "unknown")
    final_groups = {"mode": "chat_ml_union", "chat": ["c1"], "ml": ["c2"],
                    "model_track": "staged_v3", "model_experiment_id": "exp-late"}

    def running_moment(candidate_id, picked):
        """Снимок, снятый до конца прогона: групп нет, picked_by — как писали."""
        return {"run": {"job_id": str(JM_V3), "params": {"reranker": "local_ml",
                                                         "model_track": "staged_v3"},
                        "ranking_groups": None, "status": "running"},
                "clip": {}, "position": {"picked_by": picked, "model_track": "staged_v3",
                                         "model_experiment_id": None}}

    check("по группам закончившегося прогона: чат, модель; эксперимент — оттуда же",
          [(lambda got: (got["picked_by"], got["model_experiment_id"]))(
              beta_export._provenance(running_moment(cid, picked), cid, final_groups))
           for cid, picked in (("c1", "local_ml"), ("c2", "unknown"))],
          [("chat", "exp-late"), ("model", "exp-late")])
    check("прогона нет (удалён) — unknown, имя метода не остаётся",
          beta_export._provenance(running_moment("c1", "local_ml"), "c1")["picked_by"],
          "unknown")
    check("дорезка, выбранная человеком, — человек и без групп",
          beta_export._provenance(running_moment("c1", "user"), "c1",
                                  final_groups)["picked_by"], "user")

    print()
    print("готовый клип Twitch: признаков момента нет — свой список, не набор")
    import twitch_clip
    info = {"slug": "SlugNew-abc", "url": "https://clips.twitch.tv/SlugNew-abc",
            "title": "клип", "duration": 30.0, "channel": "chan",
            "created_at": "2026-10-01T10:00:00Z", "vod_id": "777", "vod_offset": 1530}
    where = {"start": 1500.0, "end": 1530.0, "from_vod": True}
    check("запись стрима: номер, подсказка Twitch и окно в записи",
          twitch_clip.twitch_stream(info, where),
          {"slug": "SlugNew-abc", "channel": "chan", "created_at": "2026-10-01T10:00:00Z",
           "vod_id": "777", "vod_offset": 1530.0, "window": {"start": 1500.0, "end": 1530.0}})
    check("клип не нашёлся в записи — окна нет, подсказка остаётся",
          twitch_clip.twitch_stream(info, {"start": 0.0, "end": 30.0, "from_vod": False})["window"],
          None)
    check("кэш метаданных по чужому имени не открывается",
          [twitch_clip.cached_stream(slug) for slug in ("../etc", "", None)], [None] * 3)

    def ready_job(slug, info_, where_, stream):
        candidate = twitch_clip.moment(info_, where_)
        candidate["clip_source"] = {"from_vod": where_["from_vod"], "reason": "…",
                                    "captions_cropped": False, "kept_height": 1.0, "note": ""}
        if stream:
            candidate["clip_source"]["stream"] = twitch_clip.twitch_stream(info_, where_)
        record = clip_record(f"r-{slug}", candidate["candidate_id"])
        job = SimpleNamespace(
            id=uuid.uuid4(), user_id=U1, kind="run", platform="twitch", vod_id=slug,
            status="done", result={"clips": [record], "candidates": [candidate]},
            params={"platform": "twitch", "mode": "clip", "reranker": "off"}, facts={},
            started_at=at(60), finished_at=at(61))
        return job, record

    new_job, new_record = ready_job("SlugNew-abc", info, where, stream=True)
    # Прежний снимок: записи стрима в моменте нет, она — в кэше метаданных клипа.
    old_info = dict(info, slug="SlugOld-xyz", vod_id="888", vod_offset=200)
    with open(os.path.join(CACHE, "twitch_clip_SlugOld-xyz.json"), "w",
              encoding="utf-8") as handle:
        json.dump(old_info, handle)
    old_job, old_record = ready_job("SlugOld-xyz", old_info,
                                    {"start": 170.0, "end": 200.0, "from_vod": True},
                                    stream=False)
    lost_job, lost_record = ready_job("SlugNone-q", dict(info, slug="SlugNone-q"),
                                      {"start": 0.0, "end": 30.0, "from_vod": False},
                                      stream=False)

    def ready_rating(job, record, grade, minute):
        return {"user_id": U1, "job_id": job.id, "clip_key": record["uid"],
                "candidate_id": record["candidate_id"], "grade": grade, "reasons": [],
                "note": "", "moment": clip_feedback.snapshot(job, record),
                "created_at": at(minute), "updated_at": at(minute)}

    ready_ratings = [ready_rating(new_job, new_record, 3, 62),
                     ready_rating(old_job, old_record, 2, 63),
                     ready_rating(lost_job, lost_record, 2, 64)]
    check("снимок готового клипа несёт запись стрима",
          ready_ratings[0]["moment"]["candidate"]["clip_source"]["stream"]["vod_id"], "777")
    mixed = ratings + ready_ratings
    mixed_rows, mixed_report = beta_export.build(mixed, events, gone={GONE})
    check("в обучающий набор готовые клипы не идут — строки те же",
          brief(mixed_rows), EXPECTED)
    check("и не потеря: свой счёт и свой список",
          (dict(mixed_report.ready), mixed_report.lost == report.lost,
           mixed_report.matched), ({"rating": 3}, True, report.matched))
    check("в списке: запись стрима, окно, откуда она известна, метка",
          [(row["slug"], row["stream_vod_id"], row["vod_offset"], row["window_start"],
            row["window_end"], row["link_from"], row["label"], row["grade"])
           for row in mixed_report.ready_rows],
          [("SlugNew-abc", "777", 1530.0, 1500.0, 1530.0, "snapshot", 3, 3),
           ("SlugNone-q", "", "", "", "", "none", 2, 2),
           ("SlugOld-xyz", "888", 200.0, 170.0, 200.0, "cache", 2, 2)])
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        beta_export.print_report(mixed_report, mixed_rows)
    check("напечатано: отложено и у скольких известна запись",
          ("готовых клипов отложено 3" in out.getvalue(),
           "запись известна у 2 из 3" in out.getvalue()), (True, True))
    ready_csv = os.path.join(work, "ready.csv")
    beta_export.write(ready_csv, mixed_report.ready_rows, beta_export.READY_FIELDS)
    check("список пишется своими колонками", len(read(ready_csv)), 3)
    ready_votes, _ = beta_export.build_votes(ready_ratings, [], gone={GONE})
    check("в голосах готовый клип есть, но без признаков",
          sorted(row["has_features"] for row in ready_votes), [0, 0, 0])
    featured_clip = dict(ready_ratings[0], moment=dict(
        ready_ratings[0]["moment"], candidate={**chat("x", 1500, 1),
                                               **ready_ratings[0]["moment"]["candidate"]}))
    check("готовый клип с собранными признаками — уже строка набора",
          [(row["candidate_id"], row["relevance"])
           for row in beta_export.build([featured_clip], [], gone={GONE})[0]],
          [("SlugNew-abc-clip", 3)])

    print()
    print("счёт: что не легло в набор и почему")
    check("в Postgres: оценки, скачивания, удаления",
          dict(report.source), {"rating": 14, "download": 6, "delete": 2})
    check("легли в набор — 12 голосов человек × клип", report.matched, 12)
    check("не легли — по причинам",
          dict(report.lost), {("gone", "rating"): 1, ("no_moment", "signal"): 1,
                              ("no_snapshot", "rating"): 1, ("no_features", "rating"): 1,
                              ("no_features", "signal"): 1, ("no_replay", "rating"): 1})
    check("прогон со снимками без признаков назван", report.lost_jobs, [str(JZ)])
    check("«слабый», но скачал — расхождение", report.conflicts, 1)
    check("момент с голосами двух людей", report.merged, 1)
    check("YouTube: тот же номер, другой момент — не слит", report.clashes, 1)
    check("строки по тому, что решило метку",
          dict(report.rows), {"rating": 6, "download": 1, "delete": 1, "invalid": 1})
    check("признаки: чат, звук и речь, перемотки, из базы воркера",
          dict(report.features), {"chat": 7, "media": 0, "replay": 1, "lab": 1})
    check("без лаборатории ролей записей нет", dict(report.roles), {})
    _, with_roles = beta_export.build(ratings, events, gone={GONE},
                                      roles={"333": "validation"})
    check("с лабораторией запись с ролью validation посчитана",
          dict(with_roles.roles), {"validation": 1})
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        beta_export.print_report(report, rows)
    printed = out.getvalue().splitlines()
    for line in LOST_LINES:
        check(f"напечатано: {line.strip()[:48]}…", line in printed, True)

    print()
    print("параметры перевода")
    stderr = io.StringIO()
    with contextlib.redirect_stderr(stderr):
        args, options = beta_export.parse(["--download-weight", "0", "--delete-weight", "0",
                                           "--production-reasons", "",
                                           "--download-label", "3", "--delete-label", "1"])

        def refused(argv):
            try:
                beta_export.parse(argv)
                return False
            except SystemExit:
                return True

        check("«не тот момент» в причинах изготовления — отказ",
              refused(["--production-reasons", "wrong_moment"]), True)
        check("незнакомая причина — отказ", refused(["--production-reasons", "boring"]), True)
        check("вес больше 1 — отказ", refused(["--rating-weight", "1.5"]), True)
        check("метка вне 0–3 — отказ", refused(["--download-label", "4"]), True)
        check("прежних флагов слов нет", refused(["--take", "3"]), True)
    check("флаги дошли до правил", (options.labels, options.download_weight,
                                     options.delete_weight, options.production_reasons,
                                     options.download_label, options.delete_label),
          ({1: 1, 2: 2, 3: 3}, 0.0, 0.0, frozenset(), 3, 1))
    check("по умолчанию — цифра = метка, сигналы 2 и 0, веса 1/0.5/0.2",
          beta_export.parse([])[1], beta_export.Options())
    custom, custom_report = beta_export.build(ratings, events, options, gone={GONE})
    custom_by = by_moment(custom)
    check("цифры оценок от флагов сигналов не зависят", custom_by["111", "c1"]["relevance"], 3)
    check("без причин изготовления «слабый» из-за субтитров — просто 1",
          (custom_by["111", "c2"]["relevance"], custom_by["111", "c2"]["review_status"]),
          (1, "graded"))
    check("сигналы с весом 0 меток не дают", (("111", "c4") in custom_by,
                                             ("111", "c5") in custom_by,
                                             custom_report.switched_off), (False, False, 2))
    custom, _ = beta_export.build(ratings, events, beta_export.Options(download_weight=0.0),
                                  gone={GONE})
    c4_row = by_moment(custom)["111", "c4"]
    check("скачивание выключено — решает удаление",
          (c4_row["relevance"], c4_row["sample_weight"]), (0, 0.2))
    relabeled = by_moment(beta_export.build(
        ratings, events, beta_export.Options(download_label=3, delete_label=1),
        gone={GONE})[0])
    check("метки сигналов — из флагов: скачал → 3, удалил → 1",
          (relabeled["111", "c4"]["relevance"], relabeled["111", "c5"]["relevance"]), (3, 1))

    print()
    print("загрузчик обучения читает выгрузку")
    beta_path = os.path.join(work, "beta.csv")
    beta_export.write(beta_path, rows)
    check("файл целиком, временного не осталось",
          sorted(name for name in os.listdir(work) if name.startswith("beta.csv")), ["beta.csv"])
    loaded, audit = ml_training.load_labeled_rows(beta_path)
    check("без include_weak беты нет — это слабый источник",
          (loaded, audit["weak_excluded"]), ([], 9))
    loaded, audit = ml_training.load_labeled_rows(beta_path, include_weak=True)
    got = {(row["vod_id"], row["candidate_id"]): (row["label"], row["sample_weight"],
                                                  row["platform"], row["label_source"])
           for row in loaded}
    check("с include_weak — метки, веса и площадки", got, {
        ("111", "c1"): (3, 1.0, "twitch", "beta"), ("111", "c3"): (1, 1.0, "twitch", "beta"),
        ("111", "c4"): (2, 0.5, "twitch", "beta"), ("111", "c5"): (0, 0.2, "twitch", "beta"),
        ("111", "c6"): (2, 1.0, "twitch", "beta"), ("222", "c9"): (2, 1.0, "twitch", "beta"),
        ("333", "c7"): (2, 1.0, "twitch", "beta"),
        ("yt1", "yt1-youtube-0"): (2, 1.0, "youtube", "beta"),
    })
    check("invalid пропущен загрузчиком, дублей нет",
          (audit["invalid_excluded"], audit["duplicate_labels_replaced"]), (1, 0))
    c9 = next(row for row in loaded if row["candidate_id"] == "c9")
    check("признаки момента дошли до модели",
          (c9["features"]["rank_percentile"], c9["features"]["duration"]), (0.9, 30.0))
    check("отложенная запись режется загрузчиком",
          sorted(row["candidate_id"] for row in ml_training.load_labeled_rows(
              beta_path, include_weak=True, evaluation_vod_ids=["333"])[0]),
          ["c1", "c3", "c4", "c5", "c6", "c9", "yt1-youtube-0"])

    print()
    print("смешивание с лабораторией — только флагом")
    base = beta_export.LabBase(lab_path)
    manual = beta_export.lab_rows(base)
    check("ручная разметка лаборатории — её выгрузкой",
          sorted((row["candidate_id"], row["relevance"], row["label_source"]) for row in manual),
          [("c1", "3", "training"), ("c3", "0", "training")])
    check("роли записей — из лаборатории", beta_export.lab_roles(base), {"333": "validation"})
    with base.connect() as db:
        try:
            db.execute("DELETE FROM candidates")
            written = True
        except Exception:  # noqa: BLE001 — sqlite3.OperationalError: readonly
            written = False
    check("лабораторная база открыта только на чтение", written, False)
    mixed_path = os.path.join(work, "mixed.csv")
    beta_export.write(mixed_path, manual + rows)
    loaded, audit = ml_training.load_labeled_rows(mixed_path)
    check("без include_weak из общего файла — только лаборатория",
          sorted((row["candidate_id"], row["label"]) for row in loaded), [("c1", 3), ("c3", 0)])
    loaded, audit = ml_training.load_labeled_rows(mixed_path, include_weak=True)
    sources = {row["candidate_id"]: (row["label_source"], row["label"]) for row in loaded
               if row["vod_id"] == "111"}
    check("момент с лабораторной оценкой остаётся за лабораторией",
          (sources["c1"], sources["c3"], sources["c4"]),
          (("training", 3), ("training", 0), ("beta", 2)))
finally:
    shutil.rmtree(work, ignore_errors=True)


# --- запись и команда на своей базе Postgres ---------------------------------
def run_command():
    migrate = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"], cwd=APP,
        env=dict(os.environ, PYTHONIOENCODING="utf-8"),
        capture_output=True, text=True, encoding="utf-8", errors="replace")
    if migrate.returncode != 0:
        check("схема накатилась", migrate.stderr[-500:], "")
        return

    from sqlalchemy import select

    from auth.sessions import now
    from db import session_factory
    from models import ClipEvent, ClipRating, Job, User

    folder = tempfile.mkdtemp(prefix="beta-export-cmd-")
    try:
        output = os.path.join(folder, "out", "beta.csv")

        def command(*argv, cache=None):
            env = dict(os.environ, PYTHONIOENCODING="utf-8")
            if cache:
                env["PEAKCLIP_CACHE_DIR"] = cache
            result = subprocess.run(
                [sys.executable, "-m", "jobs.beta_export", *argv], cwd=APP, env=env,
                capture_output=True, text=True, encoding="utf-8", errors="replace")
            return result.returncode, result.stdout + result.stderr

        print()
        print("команда: пустая бета")
        code, text_ = command("--output", output)
        check("оценок нет — ответ 0 и «выгружать нечего»",
              (code, "выгружать нечего" in text_), (0, True))
        check("файл не писался", os.path.exists(output), False)

        with session_factory()() as db:
            for user_id, email in ((U1, "one@example.com"), (U2, "two@example.com"),
                                   (GONE, "gone@example.com")):
                db.add(User(id=user_id, email=email, display_name=email.split("@")[0],
                            accepted_terms_at=now()))
            db.flush()
            for job_id in RUNS:
                fake = fake_job(job_id)
                # The pure snapshot fixtures include old failed runs. For the
                # command's write path these two runs must be successful:
                # failed runs no longer accept ratings or export their clips.
                db.add(Job(id=job_id, user_id=fake.user_id, kind="run", status="done",
                           platform=fake.platform, source_url=fake.params["url"],
                           vod_id=fake.vod_id, title=f"Запись {fake.vod_id}",
                           params=fake.params, result=fake.result, facts=fake.facts,
                           started_at=fake.started_at, finished_at=fake.finished_at))
            db.commit()

        print()
        print("запись: снимок рядом со строкой")
        people = {user_id: SimpleNamespace(id=user_id) for user_id in (U1, U2, GONE)}
        for user, job_id, key, grade, reasons, note in RATINGS:
            clip_feedback.rate(job_id, people[user], key, grade, list(reasons), note)
        with session_factory()() as db:
            for user, job_id, key, kind in EVENTS:
                job = db.get(Job, job_id)
                meta = {"file": "vertical", "via": "button"} if kind == "download" else {}
                clip_feedback.note_event(db, job, kind, event_record(job_id, key), **meta)
            user, job_id, key, candidate_id, grade = LEGACY
            db.add(ClipRating(user_id=user, job_id=job_id, clip_key=key,
                              candidate_id=candidate_id, grade=grade, reasons=[], note=""))
            db.get(User, GONE).deleted_at = now()
            db.commit()
        with session_factory()() as db:
            plain = db.execute(select(ClipRating).where(ClipRating.clip_key == "a1")).scalar_one()
            check("в обычном запросе снимок не грузится", "moment" in plain.__dict__, False)
            check("а по требованию — на месте, с признаками из пула",
                  (plain.moment["features_from"], plain.moment["candidate"]["rank_percentile"],
                   plain.moment["position"]["clip"]), ("result", 0.9, 1))
            fallen = db.execute(select(ClipRating).where(ClipRating.clip_key == "c9")
                                ).scalar_one().moment
            check("оценка у упавшего прогона — признаки из базы воркера, без NaN",
                  (fallen["features_from"], fallen["candidate"]["coverage"]), ("lab", None))
            signal = db.execute(select(ClipEvent).where(ClipEvent.kind == "delete",
                                                        ClipEvent.clip_key == "a5")
                                ).scalar_one().moment
            check("у сигнала удаления — снимок с местом в выдаче",
                  (signal["candidate"]["candidate_id"], signal["position"]["clip"]), ("c5", 5))
            rerated = clip_feedback.rate(JA, people[U1], "a1", 3, [], "огонь")
            check("повторная оценка отвечает как раньше", rerated["grade"], 3)

        print()
        print("команда: выгрузка из снимков, без базы воркера")
        empty_cache = os.path.join(folder, "empty-cache")
        os.makedirs(empty_cache)
        code, text_ = command("--output", output, cache=empty_cache)
        check("ответ 0", code, 0)
        check("строки — те же, что у разбора без базы", brief(read(output)), EXPECTED)
        lines = text_.splitlines()
        for line in LOST_LINES:
            check(f"напечатано: {line.strip()[:48]}…", line in lines, True)
        check("сказано, как его брать в обучение", "include_weak=True" in text_, True)
        check("базы воркера в пустой папке так и не появилось",
              os.listdir(empty_cache), [])

        print()
        print("команда: --with-lab")
        mixed = os.path.join(folder, "mixed.csv")
        code, text_ = command("--output", mixed, "--with-lab", "--lab-db", lab_path)
        rows = read(mixed)
        check("ответ 0, рядом с бетой — ручная разметка",
              (code, sorted({row["label_source"] for row in rows}), len(rows)),
              (0, ["beta", "training"], 11))
        check("пересечение названо",
              "Ручная разметка лаборатории — строк: 2; моментов и там, и в бете: 2" in text_,
              True)
        check("роль записи названа",
              "На записях с ролью в лаборатории (обучение отрежет их само): validation 1"
              in text_, True)
        missing = os.path.join(folder, "nope", "peakclip.sqlite3")
        stray = os.path.join(folder, "stray.csv")
        code, text_ = command("--output", stray, "--with-lab", "--lab-db", missing)
        check("--with-lab без лабораторной базы — ответ 1 и так и сказано",
              (code, "Лабораторной базы нет" in text_), (1, True))
        check("пустой базы на её месте не появилось, файла нет",
              (os.path.exists(missing), os.path.exists(stray)), (False, False))

        print()
        print("команда: --per-vote")
        votes_path = os.path.join(folder, "votes.csv")
        code, text_ = command("--per-vote", "--output", votes_path, cache=empty_cache)
        votes = read(votes_path)
        with open(votes_path, encoding="utf-8-sig", newline="") as handle:
            header = next(csv.reader(handle))
        check("ответ 0, колонки голосов, а не снимка обучения",
              (code, header), (0, beta_export.VOTE_FIELDS))
        check("голоса — те же, что у разбора тех же данных без базы",
              sorted((row["candidate_id"], row["label_from"], row["label"]) for row in votes),
              sorted((row["candidate_id"], row["label_from"], str(row["label"]))
                     for row in main_votes))
        check("сказано, что это не обучающий набор и как сравнивать модели",
              ("это не обучающий набор" in text_, "picked_by=model" in text_), (True, True))
        check("с --with-lab — отказ",
              command("--per-vote", "--with-lab", "--output", votes_path)[0], 2)
    finally:
        shutil.rmtree(folder, ignore_errors=True)


try:
    if not SOURCE_URL:
        print()
        print("запись и команда на своей базе: пропущено — не задан PEAKCLIP_DATABASE_URL")
    else:
        try:
            run_command()
        finally:
            try:
                import db as db_module
                db_module.reset()
            except Exception:  # noqa: BLE001
                pass
            from sqlalchemy import text
            with admin_engine.connect() as connection:
                connection.execute(text(
                    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                    f"WHERE datname = '{temp_name}'"))
                connection.execute(text(f'DROP DATABASE IF EXISTS "{temp_name}"'))
            admin_engine.dispose()
finally:
    shutil.rmtree(CACHE, ignore_errors=True)

print()
if failures:
    print(f"{len(failures)} FAILED: {', '.join(failures)}")
    sys.exit(1)
print("all checks passed")
