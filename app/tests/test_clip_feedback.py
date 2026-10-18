"""Оценка клипа и неявные сигналы беты (2026-10-16).

Без базы: проверка запроса (что сервер вообще примет) и то, что коды оценок
и причин совпадают в трёх местах — запрос, база и страница. Разойдись они,
кнопка на странице слала бы слово, которое сервер отвергает.

Со своей базой Postgres и своим бакетом MinIO, как test_history_actions.py:
владение (чужой прогон — 404), запись под своим user_id, одна оценка на клип,
снятие, оценка в истории и в окне клипа, сигналы скачивания и удаления,
частота, переживание удаления нарезки и сводка `cli.py beta-summary`.
Пропускается без PEAKCLIP_DATABASE_URL или без MinIO (127.0.0.1:9000).

    py tests/test_clip_feedback.py
"""
import contextlib
import io
import os
import re
import shutil
import subprocess
import sys
import urllib.request
import uuid

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.dirname(HERE)
ROOT = os.path.dirname(APP)
sys.path.insert(0, APP)
sys.path.insert(0, os.path.join(APP, "src"))

import config  # noqa: F401,E402 — UTF-8 в консоли Windows

SOURCE_URL = os.environ.get("PEAKCLIP_DATABASE_URL", "").strip()
ENDPOINT = os.environ.get("PEAKCLIP_TEST_STORAGE_ENDPOINT", "http://127.0.0.1:9000")

skip_reason = ""
if not SOURCE_URL:
    skip_reason = "не задан PEAKCLIP_DATABASE_URL"
else:
    try:
        urllib.request.urlopen(ENDPOINT + "/minio/health/live", timeout=3)
    except Exception as exc:  # noqa: BLE001
        skip_reason = f"хранилище недоступно ({exc})"

# Настройки читаются при импорте модулей приложения, поэтому окружение
# временной базы и бакета ставится ДО них.
admin_engine = temp_name = bucket = None
if not skip_reason:
    from sqlalchemy import create_engine, text
    from sqlalchemy.engine import make_url

    source = make_url(SOURCE_URL)
    suffix = uuid.uuid4().hex[:8]
    temp_name = f"peakclip_ratetest_{suffix}"
    bucket = f"peakclip-ratetest-{suffix}"
    admin_engine = create_engine(source.set(database="postgres"), isolation_level="AUTOCOMMIT")
    with admin_engine.connect() as connection:
        connection.execute(text(f'CREATE DATABASE "{temp_name}"'))
    os.environ.update({
        "PEAKCLIP_DATABASE_URL": source.set(database=temp_name).render_as_string(hide_password=False),
        "PEAKCLIP_LAB": "false",
        "PEAKCLIP_MAIL_BACKEND": "log",
        "PEAKCLIP_CORS_ORIGINS": "http://testserver",
        "PEAKCLIP_STORAGE_BUCKET": bucket,
        "PEAKCLIP_STORAGE_ENDPOINT": ENDPOINT,
        "PEAKCLIP_STORAGE_ACCESS_KEY": os.environ.get("PEAKCLIP_TEST_STORAGE_KEY", "peakclip"),
        "PEAKCLIP_STORAGE_SECRET_KEY": os.environ.get("PEAKCLIP_TEST_STORAGE_SECRET",
                                                      "peakclip-dev-secret"),
    })

from pydantic import ValidationError  # noqa: E402

from api.schemas import ClipRatingRequest  # noqa: E402
from models import clip_feedback as feedback_model  # noqa: E402

failures = []


def check(name, got, expected):
    if got == expected:
        print(f"  ok   {name}")
    else:
        print(f"  FAIL {name}: получено {got!r}, ожидалось {expected!r}")
        failures.append(name)


# --- без базы ----------------------------------------------------------------
print("запрос оценки")


def accepted(**payload):
    try:
        ClipRatingRequest(**payload)
        return True
    except ValidationError:
        return False


check("ступень и причины — принято",
      accepted(grade=1, reasons=["cut_start", "title"], note="слабый"), True)
check("одна ступень без причин — принято", accepted(grade=3), True)
check("сломанный клип — тоже оценка", accepted(grade=0, reasons=["no_audio"]), True)
check("ступень выше 3 — отказ", accepted(grade=4), False)
check("ступень ниже 0 — отказ", accepted(grade=-1), False)
check("прежнее слово — отказ", accepted(grade="take"), False)
check("цифра строкой — отказ", accepted(grade="2"), False)
check("true вместо цифры — отказ", accepted(grade=True), False)
check("без ступени — отказ", accepted(reasons=["title"]), False)
check("незнакомая причина — отказ", accepted(grade=1, reasons=["boring"]), False)
check("лишнее поле — отказ", accepted(grade=2, reviewer_id="local-user"), False)
check("заметка длиннее 1000 — отказ", accepted(grade=1, note="x" * 1001), False)
check("причин больше девяти — отказ", accepted(grade=1, reasons=["title"] * 10), False)

print()
print("коды совпадают: запрос, база, страница")
fields = ClipRatingRequest.model_fields
reason_codes = tuple(fields["reasons"].annotation.__args__[0].__args__)
check("ступени базы — 0–3", feedback_model.GRADES, (0, 1, 2, 3))
check("причины запроса = причины базы", reason_codes, feedback_model.REASONS)
check("причины ступеней — это все причины базы, у каждой своя",
      tuple(reason for grade in sorted(feedback_model.REASONS_BY_GRADE)
            for reason in feedback_model.REASONS_BY_GRADE[grade]), feedback_model.REASONS)
page = open(os.path.join(ROOT, "frontend", "src", "clipRating.js"), encoding="utf-8").read()


def page_codes(name):
    block = re.search(rf"export const {name} = \[(.*?)\];", page, re.S).group(1)
    return tuple(re.findall(r"\['([a-z_]+)'", block))


def page_grades():
    block = re.search(r"export const GRADES = \[(.*?)\];", page, re.S).group(1)
    return tuple(int(value) for value in re.findall(r"\[(\d),", block))


check("ступени страницы = ступени базы", page_grades(), feedback_model.GRADES)
check("причины сломанного: страница = база", page_codes("BROKEN_REASONS"),
      feedback_model.BROKEN_REASONS)
check("причины слабого: страница = база", page_codes("WEAK_REASONS"),
      feedback_model.WEAK_REASONS)
migration = open(os.path.join(APP, "migrations", "versions",
                              "f3c1a7e9b2d4_clip_ratings_grade.py"), encoding="utf-8").read()
check("CHECK оценки в миграции — те же ступени", "grade BETWEEN 0 AND 3" in migration, True)

print()
print("маршруты: свой человек и счётчик частоты")
routes = open(os.path.join(APP, "api", "routers", "account.py"), encoding="utf-8").read()
check("у оценки и её снятия — счётчик частоты",
      routes.count('spend(request, user, "clip-rating"'), 2)
check("скачивание по ссылке оставляет сигнал", "note_download(clip_id, user, via=\"link\")" in routes,
      True)


# --- с базой и хранилищем ----------------------------------------------------
def run_service():
    migrate = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"], cwd=APP,
        env=dict(os.environ, PYTHONIOENCODING="utf-8"),
        capture_output=True, text=True, encoding="utf-8", errors="replace")
    if migrate.returncode != 0:
        check("схема накатилась", migrate.stderr[-500:], "")
        return

    from fastapi.testclient import TestClient
    from sqlalchemy import select

    import app as webapp
    import blobs
    import cli
    from auth import passwords
    from auth.sessions import now
    from config import OUTPUT_DIR
    from db import session_factory
    from jobs import history
    from models import Clip, ClipEvent, ClipRating, Job, User
    from settings import settings

    blobs.ensure_bucket()
    folders = []

    def make_user(email):
        with session_factory()() as db:
            user = User(email=email, password_hash=passwords.hash_password("dlinnyiparol"),
                        display_name=email.split("@")[0], email_verified_at=now(),
                        accepted_terms_at=now())
            db.add(user)
            db.commit()
            return user.id

    def make_run(user_id, title, clips=(), kind="run", parent_id=None, status="done"):
        """Прогон с файлами: строки clips, объекты бакета, папка на диске."""
        with session_factory()() as db:
            job = Job(user_id=user_id, status=status, kind=kind, parent_id=parent_id,
                      platform="twitch", source_url="https://twitch.tv/videos/1", vod_id="1",
                      title=title, params={"reranker": "off"}, started_at=now(),
                      finished_at=now())
            db.add(job)
            db.flush()
            records = []
            for n, uid in enumerate(clips, 1):
                files = {}
                for kind_, name in (("horizontal", f"clip_{n}_{title}.mp4"),
                                    ("vertical", f"clip_{n}_{title}_vertical.mp4")):
                    key = blobs.key_for(user_id, job.id, name)
                    blobs.client().put_object(Bucket=bucket, Key=key, Body=b"video")
                    row = Clip(job_id=job.id, user_id=user_id, kind=kind_, storage_key=key,
                               bytes=5, title=title, candidate_id=f"cand-{uid}")
                    db.add(row)
                    db.flush()
                    files[kind_] = str(row.id)
                records.append({"uid": uid, "clip": f"clip_{n}_{title}.mp4",
                                "vertical_file": f"clip_{n}_{title}_vertical.mp4",
                                "candidate_id": f"cand-{uid}", "event_time": "0:01:00",
                                "duration_s": 1.0, "title": uid, "files": files,
                                "clip_version": {"version_id": f"v-{uid}"}})
            # Пул прогона с признаками: из него берётся снимок момента.
            pool = [{"candidate_id": f"cand-{uid}", "event_seconds": 60.0,
                     "rank_percentile": 0.5} for uid in clips]
            job.result = {"clips": records, "candidates": pool, "status": "ok",
                          "run_id": f"1-{title}"}
            db.commit()
            folder = os.path.join(OUTPUT_DIR, str(job.id))
            os.makedirs(folder, exist_ok=True)
            folders.append(folder)
            return job.id, records

    def ratings(user_id):
        with session_factory()() as db:
            return db.execute(select(ClipRating).where(ClipRating.user_id == user_id)
                              .order_by(ClipRating.clip_key)).scalars().all()

    def events(user_id, kind):
        with session_factory()() as db:
            return db.execute(select(ClipEvent).where(ClipEvent.user_id == user_id,
                                                      ClipEvent.kind == kind)
                              .order_by(ClipEvent.id)).scalars().all()

    owner_id = make_user("owner@example.com")
    other_id = make_user("other@example.com")
    quiet_id = make_user("quiet@example.com")
    try:
        mine_run, mine_clips = make_run(owner_id, "Мой", clips=("m1", "m2", "m3"))
        child, _ = make_run(owner_id, "Дорезка", kind="extend", parent_id=mine_run)
        theirs_run, theirs_clips = make_run(other_id, "Чужой", clips=("t1",))
        rate = lambda run, key: f"/api/runs/{run}/clips/{key}/rating"  # noqa: E731

        with TestClient(webapp.app) as mine, TestClient(webapp.app) as theirs, \
                TestClient(webapp.app) as guest:
            for client, email in ((mine, "owner@example.com"), (theirs, "other@example.com")):
                client.post("/api/auth/login", json={"email": email, "password": "dlinnyiparol"})

            print()
            print("оценка: отказы")
            body = {"grade": 1, "reasons": ["cut_end"], "note": ""}
            check("без входа — 401", guest.put(rate(mine_run, "m1"), json=body).status_code, 401)
            answer = theirs.put(rate(mine_run, "m1"), json=body)
            check("чужой прогон — 404 not_found",
                  (answer.status_code, answer.json()["detail"]["code"]), (404, "not_found"))
            check("чужая оценка не записалась", ratings(other_id), [])
            check("кривой идентификатор — 404",
                  mine.put(rate("nope", "m1"), json=body).status_code, 404)
            check("дорезка — не нарезка, 404", mine.put(rate(child, "m1"), json=body).status_code,
                  404)
            answer = mine.put(rate(mine_run, "nope"), json=body)
            check("несуществующий клип — 404 clip_not_found",
                  (answer.status_code, answer.json()["detail"]["code"]), (404, "clip_not_found"))
            check("ступень вне шкалы — 422",
                  mine.put(rate(mine_run, "m1"), json={"grade": 7}).status_code, 422)
            check("прежнее слово — 422",
                  mine.put(rate(mine_run, "m1"), json={"verdict": "take"}).status_code, 422)
            check("лишнее поле — 422",
                  mine.put(rate(mine_run, "m1"),
                           json={**body, "reviewer_id": "local-user"}).status_code, 422)
            check("после отказов оценок нет", ratings(owner_id), [])

            print()
            print("оценка: запись под своим человеком")
            answer = mine.put(rate(mine_run, "m1"), json={
                "grade": 1, "reasons": ["title", "cut_start", "title", "no_audio"],
                "note": "  начало срезано  "})
            check("ответ 200", answer.status_code, 200)
            saved = answer.json()["rating"]
            check("причины — только своей ступени, в порядке экрана, без повторов",
                  saved["reasons"], ["cut_start", "title"])
            check("заметка без пробелов по краям", saved["note"], "начало срезано")
            rows = ratings(owner_id)
            check("одна строка в Postgres", len(rows), 1)
            row = rows[0]
            check("с id человека, прогоном и ключом клипа",
                  (row.user_id, row.job_id, row.clip_key), (owner_id, mine_run, "m1"))
            check("и моментом с версией", (row.candidate_id, row.version_id), ("cand-m1", "v-m1"))
            with session_factory()() as db:
                moment = db.execute(select(ClipRating.moment).where(
                    ClipRating.user_id == owner_id, ClipRating.clip_key == "m1")).scalar_one()
            check("рядом с оценкой — снимок: признаки, версия, место в выдаче, прогон",
                  (moment["candidate"]["candidate_id"], moment["clip"]["clip_version"],
                   moment["position"]["clip"], moment["run"]["job_id"]),
                  ("cand-m1", {"version_id": "v-m1"}, 1, str(mine_run)))
            first_update = row.updated_at
            again = mine.put(rate(mine_run, "m1"), json={"grade": 3, "reasons": ["title"],
                                                          "note": ""}).json()["rating"]
            rows = ratings(owner_id)
            check("повторная оценка заменяет прежнюю, а не добавляет; у 3 причин нет",
                  [(r.grade, r.reasons) for r in rows], [(3, [])])
            check("время правки сдвинулось", rows[0].updated_at >= first_update, True)
            check("ответ — новая оценка", again["grade"], 3)
            # Ноль — настоящая оценка: сломанный клип, а не «не оценён».
            mine.put(rate(mine_run, "m2"), json={"grade": 0, "reasons": ["bad_video", "title"]})
            check("у сломанного — только его причины",
                  [r.reasons for r in ratings(owner_id) if r.clip_key == "m2"], [["bad_video"]])

            print()
            print("оценка в истории и в окне клипа")
            runs = {run["runId"]: run for run in mine.get("/api/runs").json()["runs"]}
            by_key = {clip["key"]: clip["rating"] for clip in runs[str(mine_run)]["clips"]}
            check("история видит оценки, и ноль — не «нет оценки»",
                  {key: (value or {}).get("grade") for key, value in by_key.items()},
                  {"m1": 3, "m2": 0, "m3": None})
            job = mine.get(f"/api/jobs/{mine_run}").json()
            check("окно клипа видит оценки",
                  [(clip.get("uid"), (clip.get("rating") or {}).get("grade"))
                   for clip in job["clips"]],
                  [("m1", 3), ("m2", 0), ("m3", None)])
            theirs_runs = theirs.get("/api/runs").json()["runs"]
            check("у другого человека чужих оценок нет",
                  [clip["rating"] for run in theirs_runs for clip in run["clips"]], [None])

            print()
            print("снятие оценки")
            check("чужой прогон — 404", theirs.delete(rate(mine_run, "m2")).status_code, 404)
            check("снять — 204", mine.delete(rate(mine_run, "m2")).status_code, 204)
            check("снять ещё раз — тоже 204", mine.delete(rate(mine_run, "m2")).status_code, 204)
            check("осталась одна оценка", [r.clip_key for r in ratings(owner_id)], ["m1"])

            print()
            print("частота")
            # Потолок ноль — любой запрос сверх него. Счётчик у человека свой:
            # отказы выше тоже засчитаны, и угадывать их число тест не должен.
            limit = settings.clip_ratings_per_hour
            settings.clip_ratings_per_hour = 0
            try:
                check("сверх потолка — 429",
                      theirs.put(rate(theirs_run, "t1"), json={"grade": 1}).status_code, 429)
                check("снятие тоже считается",
                      theirs.delete(rate(theirs_run, "t1")).status_code, 429)
            finally:
                settings.clip_ratings_per_hour = limit
            check("и ничего не записано", ratings(other_id), [])
            check("под потолком — снова можно",
                  theirs.put(rate(theirs_run, "t1"), json={"grade": 2}).status_code, 200)

            print()
            print("скачивание — сигнал «взял»")
            vertical = mine_clips[0]["files"]["vertical"]
            answer = mine.post(f"/api/clips/{vertical}/download")
            check("кнопка получает ссылку", (answer.status_code, "url" in answer.json()),
                  (200, True))
            answer = mine.get(f"/api/clips/{vertical}/download", follow_redirects=False)
            check("прямая ссылка — перенаправление", answer.status_code, 307)
            check("плеерная ссылка (/url) — не скачивание",
                  mine.get(f"/api/clips/{vertical}/url").status_code, 200)
            check("чужой файл — 404",
                  theirs.post(f"/api/clips/{vertical}/download").status_code, 404)
            got = events(owner_id, "download")
            check("два скачивания записаны",
                  [(e.job_id, e.clip_key, e.candidate_id, e.meta) for e in got],
                  [(mine_run, "m1", "cand-m1", {"file": "vertical", "via": "button"}),
                   (mine_run, "m1", "cand-m1", {"file": "vertical", "via": "link"})])
            check("чужое скачивание не записано", events(other_id, "download"), [])
            with session_factory()() as db:
                moments = db.execute(select(ClipEvent.moment).where(
                    ClipEvent.user_id == owner_id, ClipEvent.kind == "download")).scalars().all()
            check("у скачивания — снимок того же момента",
                  [(item["candidate"]["candidate_id"], item["position"]["clip"])
                   for item in moments], [("cand-m1", 1), ("cand-m1", 1)])

            print()
            print("удаление — сигнал «не взял»")
            check("удаление клипа — 204", mine.delete(f"/api/jobs/{mine_run}/clips/m3").status_code,
                  204)
            got = events(owner_id, "delete")
            check("удаление записано",
                  [(e.job_id, e.clip_key, e.candidate_id) for e in got],
                  [(mine_run, "m3", "cand-m3")])
            with session_factory()() as db:
                moment = db.execute(select(ClipEvent.moment).where(
                    ClipEvent.user_id == owner_id, ClipEvent.kind == "delete")).scalar_one()
            check("у удаления — снимок с местом клипа до удаления",
                  (moment["candidate"]["candidate_id"], moment["position"]["clip"],
                   moment["position"]["clips"]), ("cand-m3", 3, 3))
            check("отказ удаления следа не оставляет",
                  theirs.delete(f"/api/jobs/{mine_run}/clips/m1").status_code, 404)
            check("и следа нет", len(events(owner_id, "delete")), 1)

            print()
            print("сводка беты")
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                cli.beta_summary()
            text = out.getvalue()
            owner_block = text.split("owner@example.com", 1)[1].split("\n\n", 1)[0]
            check("у владельца: прогон, клипы, скачано, удалено, оценки",
                  ("прогонов: 1, клипов в истории: 2" in owner_block,
                   "скачано клипов: 1 (скачиваний: 2)" in owner_block,
                   "удалено: 1" in owner_block,
                   "оценок: 1 (3 · очень сильный: 1)" in owner_block), (True, True, True, True))
            check("у тихого — «ничего не нарезал»",
                  "ничего не нарезал" in text.split("quiet@example.com", 1)[1].split("\n\n", 1)[0],
                  True)
            check("итог по всем", "Всего: прогонов: 2" in text, True)

            print()
            print("разметка переживает удаление нарезки")
            check("удаление нарезки — 204", mine.delete(f"/api/runs/{mine_run}").status_code, 204)
            with session_factory()() as db:
                check("строки прогона нет", db.get(Job, mine_run), None)
            check("оценка осталась", [(r.job_id, r.clip_key) for r in ratings(owner_id)],
                  [(mine_run, "m1")])
            check("сигналы остались", (len(events(owner_id, "download")),
                                       len(events(owner_id, "delete"))), (2, 1))
            export = mine.get("/api/account/export").json()
            check("выгрузка данных отдаёт оценку и сигналы человека",
                  ([(row["run_id"], row["clip"], row["grade"]) for row in export["clip_ratings"]],
                   [row["kind"] for row in export["clip_events"]]),
                  ([(str(mine_run), "m1", 3)], ["download", "download", "delete"]))
            check("и ничего чужого",
                  [row["clip"] for row in theirs.get("/api/account/export").json()["clip_ratings"]],
                  ["t1"])
            check("снимков момента в выгрузке данных нет — это наша кухня",
                  any("moment" in row for row in export["clip_ratings"] + export["clip_events"]),
                  False)
            command = subprocess.run(
                [sys.executable, "cli.py", "beta-summary"], cwd=APP,
                env=dict(os.environ, PYTHONIOENCODING="utf-8"),
                capture_output=True, text=True, encoding="utf-8", errors="replace")
            check("команда cli.py beta-summary отвечает", command.returncode, 0)
            check("и после удаления нарезки считает сигналы",
                  "скачано клипов: 1 (скачиваний: 2) · удалено: 1 · оценок: 1" in command.stdout,
                  True)
            check("history.runs_for не падает без прогонов",
                  history.runs_for(type("U", (), {"id": owner_id})()), [])
    finally:
        for folder in folders:
            shutil.rmtree(folder, ignore_errors=True)


if skip_reason:
    print()
    print(f"с базой и хранилищем: пропущено — {skip_reason}")
else:
    try:
        run_service()
    finally:
        try:
            import blobs
            blobs.delete_prefix("")
            blobs.client().delete_bucket(Bucket=bucket)
        except Exception:  # noqa: BLE001
            pass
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
