"""Выгрузка оценок беты в обучающий набор ранжировщика (jobs/beta_export.py).

Без Postgres: временная лабораторная SQLite (PeakclipStore во временной
папке) и оценки словарями — как слова и действия становятся метками и весами,
что не легло на признаки и почему, и что выгрузку понимает загрузчик обучения
(ml_training.load_labeled_rows): бета там — отдельный слабый источник, без
include_weak её нет, а момент с лабораторной оценкой остаётся за лабораторией.

Со своей базой Postgres, как test_clip_feedback.py: команда
`python -m jobs.beta_export` читает clip_ratings и clip_events, печатает счёт
и пишет файл; без лабораторной базы или с базой без прогонов сервиса говорит
об этом и файла не пишет. Пропускается без PEAKCLIP_DATABASE_URL.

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

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.dirname(HERE)
sys.path.insert(0, APP)
sys.path.insert(0, os.path.join(APP, "src"))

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
from jobs import beta_export  # noqa: E402
from storage import LABEL_SCHEMA_VERSION, PeakclipStore  # noqa: E402

failures = []


def check(name, got, expected):
    if got == expected:
        print(f"  ok   {name}")
    else:
        print(f"  FAIL {name}: получено {got!r}, ожидалось {expected!r}")
        failures.append(name)


# --- лабораторная база -------------------------------------------------------
JA, JB, JC, JY, JY_OLD, J3A, J3B, JZ = (uuid.uuid4() for _ in range(8))


def chat(candidate_id, seconds, rank):
    """Кандидат по чату — с признаками, которые берёт chat-модель."""
    return {"candidate_id": candidate_id, "time": f"0:{seconds // 60:02d}:{seconds % 60:02d}",
            "event_seconds": seconds, "clip_start": seconds - 10, "clip_end": seconds + 20,
            "raw_score": 10.0 - rank, "z_score": 3.0 - rank / 10, "rank_score": 1.0 / rank,
            "rank_percentile": 1.0 - rank / 10, "coverage": 0.9, "local_baseline": 1.0,
            "unique_chatters": 40 - rank, "reaction_users": 20 - rank, "reaction_share": 0.5,
            "signal_mode": "early"}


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


def service_run(store, run_id, job_id, vod_id, candidates, platform="twitch"):
    store.start_run(run_id, str(job_id), vod_id, {"platform": platform, "reranker": "off"},
                    "contextual-reranker-v1")
    store.save_candidates(run_id, candidates, [item["candidate_id"] for item in candidates], [])
    store.finish_run(run_id, "ok")


def make_lab(path, service=True):
    store = PeakclipStore(path)
    if service:
        service_run(store, "111-aaaa", JA, "111", [chat(f"c{n}", 600 + 60 * n, n)
                                                   for n in range(1, 6)])
        service_run(store, "111-bbbb", JB, "111", [chat("c1", 660, 1), chat("c2", 720, 2)])
        # Под номером 0 у старого прогона — другой момент той же записи.
        service_run(store, "yt1-old", JY_OLD, "yt1", [replay("yt1-youtube-0", 500)], "youtube")
        service_run(store, "yt1-new", JY, "yt1", [replay("yt1-youtube-0", 100),
                                                  replay("yt1-youtube-1", 300, "chapters")],
                    "youtube")
        # Задачу перезапускали: свежий прогон — второй.
        service_run(store, "222-old", JC, "222", [dict(chat("c9", 900, 1), raw_score=1.0)])
        service_run(store, "222-new", JC, "222", [dict(chat("c9", 900, 1), raw_score=2.0)])
        service_run(store, "333-a", J3A, "333", [chat("c7", 700, 1)])
        service_run(store, "333-b", J3B, "333", [chat("c7", 700, 1)])
        store.mark_vod_role("333", "validation", "отложенная запись")
    # Ручная разметка лаборатории на той же записи 111: c1 — лучший, c3 — мимо.
    store.start_run("train-111", "train-111", "111",
                    {"mode": "training", "platform": "twitch",
                     "label_schema_version": LABEL_SCHEMA_VERSION},
                    "training-active-selection-v1")
    store.save_candidates("train-111", [chat("c1", 660, 1), chat("c3", 780, 3)], ["c1", "c3"], [])
    store.save_training_annotations("train-111", [{"candidate_id": "c1", "relevance": 3},
                                                  {"candidate_id": "c3", "relevance": 0}])
    return store


# --- оценки и сигналы беты ---------------------------------------------------
U1, U2, GONE = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
T0 = datetime(2026, 10, 17, 12, 0, tzinfo=timezone.utc)


def at(minutes):
    return T0 + timedelta(minutes=minutes)


def rating(user, job, key, candidate, verdict, reasons=(), note="", minute=0):
    return {"user_id": user, "job_id": job, "clip_key": key, "candidate_id": candidate,
            "verdict": verdict, "reasons": list(reasons), "note": note,
            "created_at": at(minute), "updated_at": at(minute)}


def event(user, job, key, candidate, kind, minute=0):
    return {"user_id": user, "job_id": job, "clip_key": key, "candidate_id": candidate,
            "kind": kind, "created_at": at(minute)}


RATINGS = [
    rating(U1, JA, "a1", "c1", "take", note="огонь", minute=1),
    rating(U2, JB, "b1", "c1", "miss", minute=2),
    rating(U1, JA, "a2", "c2", "meh", ["subtitles"], minute=3),          # не про момент
    rating(U1, JA, "a3", "c3", "miss", ["wrong_moment", "subtitles"], minute=4),
    rating(U1, JA, "a6", "c6", "take", minute=5),                        # дорезка из пула
    rating(U1, JZ, "z1", "cz", "take", minute=6),                        # прогона нет
    rating(U1, JY, "y0", "yt1-youtube-0", "take", minute=7),
    rating(U2, JY_OLD, "o0", "yt1-youtube-0", "miss", minute=8),         # другой момент
    rating(U1, JY, "y1", "yt1-youtube-1", "take", minute=9),             # главы
    rating(GONE, JA, "g1", "c1", "miss", minute=10),                     # аккаунт удалён
    rating(U1, JC, "c9", "c9", "take", minute=11),
    rating(U2, J3A, "s1", "c7", "miss", minute=12),                      # передумал:
    rating(U2, J3B, "s2", "c7", "take", minute=13),                      # голос — последний
]
EVENTS = [
    event(U1, JA, "a1", "c1", "download", 20),
    event(U1, JA, "a3", "", "download", 21),       # момент — по оценке того же клипа
    event(U1, JA, "a4", "c4", "download", 22),
    event(U1, JA, "a4", "c4", "download", 23),
    event(U1, JA, "a4", "c4", "delete", 24),       # скачал и удалил — уборка
    event(U1, JA, "a5", "c5", "delete", 25),
    event(U1, JZ, "z2", "cz2", "download", 26),    # прогона нет
    event(U1, JA, "", "", "download", 27),         # клип без момента
]


def brief(rows):
    """То, что решает выгрузка: запись, прогон, момент, метка, статус, вес."""
    return [(row["vod_id"], row["run_id"], row["candidate_id"], str(row["relevance"]),
             row["review_status"], str(float(row["sample_weight"])), row["label_source"])
            for row in rows]


EXPECTED = [
    ("111", "111-aaaa", "c2", "", "invalid", "1.0", "beta"),
    ("111", "111-aaaa", "c3", "0", "graded", "1.0", "beta"),
    ("111", "111-aaaa", "c4", "2", "graded", "0.5", "beta"),
    ("111", "111-aaaa", "c5", "0", "graded", "0.2", "beta"),
    ("111", "111-bbbb", "c1", "1", "graded", "1.0", "beta"),
    ("222", "222-new", "c9", "2", "graded", "1.0", "beta"),
    ("333", "333-b", "c7", "2", "graded", "1.0", "beta"),
    ("yt1", "yt1-new", "yt1-youtube-0", "2", "graded", "1.0", "beta"),
]


def read(path):
    with open(path, encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


work = tempfile.mkdtemp(prefix="beta-export-")
try:
    lab_path = os.path.join(work, "lab.sqlite3")
    store = make_lab(lab_path)
    base = beta_export.LabBase(lab_path)
    lab = beta_export.LabIndex(base)

    print("колонки снимка обучения")
    snapshot = os.path.join(work, "graded.csv")
    store.export_graded_csv(snapshot)
    with open(snapshot, encoding="utf-8-sig", newline="") as handle:
        header = next(csv.reader(handle))
    check("колонки = заголовок storage.export_graded_csv", beta_export.GRADED_FIELDS, header)
    check("свои колонки — в конце", beta_export.FIELDS[-2:], ["job_id", "evidence_json"])

    print()
    print("лабораторная база: только на чтение и только сервис")
    check("прогоны сервиса — по job_id, лабораторный без UUID не в счёт", lab.service_runs, 8)
    check("перезапуск задачи: первым — свежий прогон",
          [run["run_id"] for run in lab.by_job[str(JC)]], ["222-new", "222-old"])
    with base.connect() as db:
        try:
            db.execute("DELETE FROM candidates")
            written = True
        except Exception:  # noqa: BLE001 — sqlite3.OperationalError: readonly
            written = False
    check("запись в базу воркера невозможна", written, False)
    check("кандидаты на месте", len(store.run_candidates("111-aaaa")), 5)

    print()
    print("слова и действия → строки")
    rows, report = beta_export.build(RATINGS, EVENTS, lab, gone={GONE})
    check("строки: момент — одна, по порядку снимка", brief(rows), EXPECTED)
    by_id = {(row["vod_id"], row["candidate_id"]): row for row in rows}
    merged = json.loads(by_id["111", "c1"]["evidence_json"])
    check("c1: «беру» и «мимо» двух людей → «так себе» из последнего прогона",
          (merged["people"], merged["verdicts"], by_id["111", "c1"]["job_id"]),
          (2, {"take": 1, "miss": 1}, str(JB)))
    check("заметка человека — в note", by_id["111", "c1"]["note"], "огонь")
    check("«так себе» только из-за субтитров — invalid, без метки",
          (by_id["111", "c2"]["verdict"], by_id["111", "c2"]["label"],
           json.loads(by_id["111", "c2"]["evidence_json"])["label_from"]),
          ("skip", "", {"invalid": 1}))
    check("«не тот момент» среди причин — слово в силе", by_id["111", "c3"]["verdict"], "reject")
    check("скачал дважды и удалил — одно «беру» с весом скачивания",
          json.loads(by_id["111", "c4"]["evidence_json"]),
          {"people": 1, "label_from": {"download": 1}, "verdicts": {}, "reasons": {},
           "downloaded": 1, "deleted": 1})
    check("признаки — из свежего прогона перезапущенной задачи",
          json.loads(by_id["222", "c9"]["features_json"])["raw_score"], 2.0)
    check("время строки — от первой оценки до последнего действия",
          (by_id["111", "c4"]["created_at"], by_id["111", "c4"]["updated_at"]),
          (at(22).isoformat(), at(24).isoformat()))
    check("схема метки — своя", {row["label_schema_version"] for row in rows}, {"beta-verdict-v1"})

    print()
    print("счёт: что не легло на признаки и почему")
    check("в Postgres: оценки, скачивания, удаления",
          dict(report.source), {"rating": 13, "download": 6, "delete": 2})
    check("легли на признаки — 11 голосов человек × клип", report.matched, 11)
    check("не легли — по причинам",
          dict(report.lost), {("gone", "rating"): 1, ("no_run", "rating"): 1,
                              ("no_run", "signal"): 1, ("no_candidate", "rating"): 1,
                              ("no_moment", "signal"): 1, ("no_replay", "rating"): 1})
    check("прогон, которого нет в базе, назван", report.lost_jobs, [str(JZ)])
    check("«мимо», но скачал — расхождение", report.conflicts, 1)
    check("момент с голосами двух людей", report.merged, 1)
    check("YouTube: тот же номер, другой момент — не слит", report.clashes, 1)
    check("строки по тому, что решило метку",
          dict(report.rows), {"rating": 5, "download": 1, "delete": 1, "invalid": 1})
    check("признаки: чат, звук и речь, перемотки",
          dict(report.features), {"chat": 6, "media": 0, "replay": 1})
    check("запись с ролью validation посчитана", dict(report.roles), {"validation": 1})
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        beta_export.print_report(report, rows, lab_path, lab)
    printed = out.getvalue()
    for line in ("Голосов «человек × клип»: 17 — легли на признаки 11, не выгружены 6:",
                 "  аккаунт удалён: оценок 1",
                 f"  прогона нет в лабораторной базе: оценок 1, сигналов без оценки 1 "
                 f"(прогоны: {JZ})",
                 "  момента нет среди кандидатов прогона: оценок 1",
                 "  у клипа нет момента: сигналов без оценки 1",
                 "  YouTube без карты перемоток: оценок 1",
                 "Строк: 8 на 4 записях — по оценке 5, по скачиванию 1, по удалению 1, "
                 "invalid 1 (оценка не про момент)"):
        check(f"напечатано: {line.strip()[:48]}…", line in printed.splitlines(), True)

    print()
    print("параметры перевода")
    stderr = io.StringIO()
    with contextlib.redirect_stderr(stderr):
        args, options = beta_export.parse(["--take", "3", "--download-weight", "0",
                                           "--delete-weight", "0", "--production-reasons", ""])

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
        check("метка вне 0–3 — отказ", refused(["--take", "4"]), True)
    check("флаги дошли до правил", (options.labels, options.download_weight,
                                     options.delete_weight, options.production_reasons),
          ({"take": 3, "meh": 1, "miss": 0}, 0.0, 0.0, frozenset()))
    check("по умолчанию — 2/1/0, веса 1/0.5/0.2",
          beta_export.parse([])[1], beta_export.Options())
    rows, report = beta_export.build(RATINGS, EVENTS, lab, options, gone={GONE})
    by_id = {(row["vod_id"], row["candidate_id"]): row for row in rows}
    check("«беру»=3 и «мимо»=0 у двух людей → 1.5 → 2 (половина — вверх)",
          by_id["111", "c1"]["relevance"], 2)
    check("без причин изготовления «так себе» из-за субтитров — просто 1",
          (by_id["111", "c2"]["relevance"], by_id["111", "c2"]["review_status"]), (1, "graded"))
    check("сигналы с весом 0 меток не дают", (("111", "c4") in by_id, ("111", "c5") in by_id,
                                             report.switched_off), (False, False, 2))
    rows, _ = beta_export.build(RATINGS, EVENTS, lab, beta_export.Options(download_weight=0.0),
                                gone={GONE})
    c4 = next(row for row in rows if row["candidate_id"] == "c4")
    check("скачивание выключено — решает удаление", (c4["relevance"], c4["sample_weight"]),
          (0, 0.2))

    print()
    print("загрузчик обучения читает выгрузку")
    rows, _ = beta_export.build(RATINGS, EVENTS, lab, gone={GONE})
    beta_path = os.path.join(work, "beta.csv")
    beta_export.write(beta_path, rows)
    check("файл целиком, временного не осталось",
          sorted(name for name in os.listdir(work) if name.startswith("beta.csv")), ["beta.csv"])
    loaded, audit = ml_training.load_labeled_rows(beta_path)
    check("без include_weak беты нет — это слабый источник",
          (loaded, audit["weak_excluded"]), ([], 8))
    loaded, audit = ml_training.load_labeled_rows(beta_path, include_weak=True)
    got = {(row["vod_id"], row["candidate_id"]): (row["label"], row["sample_weight"],
                                                  row["platform"], row["label_source"])
           for row in loaded}
    check("с include_weak — метки, веса и площадки", got, {
        ("111", "c1"): (1, 1.0, "twitch", "beta"), ("111", "c3"): (0, 1.0, "twitch", "beta"),
        ("111", "c4"): (2, 0.5, "twitch", "beta"), ("111", "c5"): (0, 0.2, "twitch", "beta"),
        ("222", "c9"): (2, 1.0, "twitch", "beta"), ("333", "c7"): (2, 1.0, "twitch", "beta"),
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
          ["c1", "c3", "c4", "c5", "c9", "yt1-youtube-0"])

    print()
    print("смешивание с лабораторией — только флагом")
    manual = beta_export.lab_rows(base)
    check("ручная разметка лаборатории — её выгрузкой",
          sorted((row["candidate_id"], row["relevance"], row["label_source"]) for row in manual),
          [("c1", "3", "training"), ("c3", "0", "training")])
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
    check("бета в общем файле — своим источником",
          sorted({row["label_source"] for row in read(mixed_path)}), ["beta", "training"])
finally:
    shutil.rmtree(work, ignore_errors=True)


# --- команда на своей базе Postgres ------------------------------------------
def run_command():
    migrate = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"], cwd=APP,
        env=dict(os.environ, PYTHONIOENCODING="utf-8"),
        capture_output=True, text=True, encoding="utf-8", errors="replace")
    if migrate.returncode != 0:
        check("схема накатилась", migrate.stderr[-500:], "")
        return

    from auth.sessions import now
    from db import session_factory
    from models import ClipEvent, ClipRating, User

    folder = tempfile.mkdtemp(prefix="beta-export-cmd-")
    try:
        lab_path = os.path.join(folder, "lab.sqlite3")
        make_lab(lab_path)
        bare_path = os.path.join(folder, "bare.sqlite3")
        make_lab(bare_path, service=False)
        output = os.path.join(folder, "out", "beta.csv")

        def command(*argv):
            result = subprocess.run(
                [sys.executable, "-m", "jobs.beta_export", *argv], cwd=APP,
                env=dict(os.environ, PYTHONIOENCODING="utf-8"),
                capture_output=True, text=True, encoding="utf-8", errors="replace")
            return result.returncode, result.stdout + result.stderr

        print()
        print("команда: пустая бета")
        code, text_ = command("--lab-db", lab_path, "--output", output)
        check("оценок нет — ответ 0 и «выгружать нечего»",
              (code, "выгружать нечего" in text_), (0, True))
        check("файл не писался", os.path.exists(output), False)

        with session_factory()() as db:
            for user_id, email in ((U1, "one@example.com"), (U2, "two@example.com"),
                                   (GONE, "gone@example.com")):
                db.add(User(id=user_id, email=email, display_name=email.split("@")[0],
                            accepted_terms_at=now(),
                            deleted_at=now() if user_id == GONE else None))
            db.flush()
            for item in RATINGS:
                db.add(ClipRating(**item))
            for item in EVENTS:
                db.add(ClipEvent(**item, meta={}))
            db.commit()

        print()
        print("команда: выгрузка")
        code, text_ = command("--lab-db", lab_path, "--output", output)
        check("ответ 0", code, 0)
        check("строки — те же, что у разбора без базы", brief(read(output)), EXPECTED)
        for line in ("  аккаунт удалён: оценок 1",
                     f"  прогона нет в лабораторной базе: оценок 1, сигналов без оценки 1 "
                     f"(прогоны: {JZ})",
                     "  момента нет среди кандидатов прогона: оценок 1",
                     "  у клипа нет момента: сигналов без оценки 1",
                     "  YouTube без карты перемоток: оценок 1",
                     "Строк: 8 на 4 записях — по оценке 5, по скачиванию 1, по удалению 1, "
                     "invalid 1 (оценка не про момент)"):
            check(f"напечатано: {line.strip()[:48]}…", line in text_.splitlines(), True)
        check("сказано, как его брать в обучение", "include_weak=True" in text_, True)

        print()
        print("команда: --with-lab")
        mixed = os.path.join(folder, "mixed.csv")
        code, text_ = command("--lab-db", lab_path, "--output", mixed, "--with-lab")
        rows = read(mixed)
        check("ответ 0, рядом с бетой — ручная разметка",
              (code, sorted({row["label_source"] for row in rows}), len(rows)),
              (0, ["beta", "training"], 10))
        check("пересечение названо",
              "Ручная разметка лаборатории — строк: 2; моментов и там, и в бете: 2" in text_,
              True)

        print()
        print("команда: не та база")
        missing = os.path.join(folder, "nope", "peakclip.sqlite3")
        stray = os.path.join(folder, "stray.csv")
        code, text_ = command("--lab-db", missing, "--output", stray)
        check("базы нет — ответ 1 и так и сказано",
              (code, "Лабораторной базы нет" in text_), (1, True))
        check("пустой базы на её месте не появилось", os.path.exists(missing), False)
        code, text_ = command("--lab-db", bare_path, "--output", stray)
        check("в базе нет прогонов сервиса — ответ 1 и так и сказано",
              (code, "нет ни одного прогона сервиса" in text_), (1, True))
        check("и файла нет", os.path.exists(stray), False)
    finally:
        shutil.rmtree(folder, ignore_errors=True)


if not SOURCE_URL:
    print()
    print("команда на своей базе: пропущено — не задан PEAKCLIP_DATABASE_URL")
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

print()
if failures:
    print(f"{len(failures)} FAILED: {', '.join(failures)}")
    sys.exit(1)
print("all checks passed")
