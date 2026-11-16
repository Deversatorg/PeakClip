"""Дорезка и замена клипов (план управления клипами, этап 5).

Своя база Postgres (как test_storage.py), без хранилища и без очереди:
постановка в очередь подменена, воркер дорезки идёт в этом же процессе, а
нарезка клипа подменена — она пишет файлы в папку прогона и отдаёт запись,
как настоящая. Проверяется всё, что решает, какой набор клипов человек
увидит: лимиты, отказы, место заменённого клипа, судьба упавшей операции,
нажатие во время работы, расширение пула, отмена, сборщик зависших.

    py tests/test_extend.py
"""
import csv
import os
import shutil
import subprocess
import sys
import uuid
from datetime import timedelta
from unittest.mock import patch

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.dirname(HERE)
sys.path.insert(0, APP)
sys.path.insert(0, os.path.join(APP, "src"))

import config  # noqa: F401,E402 — UTF-8 в консоли Windows

SOURCE_URL = os.environ.get("PEAKCLIP_DATABASE_URL", "").strip()
if not SOURCE_URL:
    print("пропущен: не задан PEAKCLIP_DATABASE_URL")
    sys.exit(0)

from sqlalchemy import create_engine, text  # noqa: E402
from sqlalchemy.engine import make_url  # noqa: E402

source = make_url(SOURCE_URL)
temp_name = f"peakclip_extendtest_{uuid.uuid4().hex[:8]}"
admin_engine = create_engine(source.set(database="postgres"), isolation_level="AUTOCOMMIT")
with admin_engine.connect() as connection:
    connection.execute(text(f'CREATE DATABASE "{temp_name}"'))
os.environ.update({
    "PEAKCLIP_DATABASE_URL": source.set(database=temp_name).render_as_string(hide_password=False),
    "PEAKCLIP_LAB": "false",
    "PEAKCLIP_MAIL_BACKEND": "log",
    "PEAKCLIP_CORS_ORIGINS": "http://testserver",
    "PEAKCLIP_STORAGE_BUCKET": "",
})

failures = []


def check(name, got, expected):
    if got == expected:
        print(f"  ok   {name}")
    else:
        print(f"  FAIL {name}: получено {got!r}, ожидалось {expected!r}")
        failures.append(name)


def cand(cid, start, rank):
    return {"candidate_id": cid, "clip_start": start, "clip_end": start + 30,
            "event_seconds": start + 10, "rank_score": rank, "time": f"0:{start // 60:02d}:00"}


def run():
    migrate = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"], cwd=APP,
        env=dict(os.environ, PYTHONIOENCODING="utf-8"),
        capture_output=True, text=True, encoding="utf-8", errors="replace")
    if migrate.returncode != 0:
        check("схема накатилась", migrate.returncode, 0)
        print((migrate.stderr or migrate.stdout)[-1000:])
        return

    from fastapi.testclient import TestClient
    from sqlalchemy import select

    import app as webapp
    import cutter
    from auth import passwords
    from auth.sessions import now
    from auth import ratelimit
    from config import OUTPUT_DIR
    from db import session_factory
    from jobs import extend, moment_pool, queue, service, sweeper
    from models import Job, Plan, UsageEvent, User
    from settings import settings

    with session_factory()() as db:
        # The invited pilot migrates free to three clips. Exercise the richer
        # add/replace matrix under an explicit five-clip test plan instead of
        # silently depending on the pre-pilot free default.
        db.get(Plan, "free").max_clips = 5
        user = User(email="owner@example.com", password_hash=passwords.hash_password("dlinnyiparol"),
                    display_name="owner", email_verified_at=now(), accepted_terms_at=now())
        db.add(user)
        db.commit()
        user_id = user.id

    folders = []

    def make_run(clip_ids, pool, **result_extra):
        """Готовый прогон: клипы с файлами в папке, пул моментов."""
        job_id = uuid.uuid4()
        folder = os.path.join(OUTPUT_DIR, str(job_id))
        os.makedirs(folder, exist_ok=True)
        folders.append(folder)
        clips = []
        for n, cid in enumerate(clip_ids, 1):
            name = f"clip_{n}_0-0{n}-00_Клип {cid}"
            for suffix in (".mp4", ".clean.mp4", ".ass"):
                with open(os.path.join(folder, name + suffix), "w") as fh:
                    fh.write("x")
            clips.append({"uid": f"uid-{cid}", "clip": name + ".mp4", "candidate_id": cid,
                          "title": f"Клип {cid}", "language": "ru"})
        with open(os.path.join(folder, "clips.csv"), "w", encoding="utf-8-sig", newline="") as fh:
            writer = csv.DictWriter(fh, fieldnames=["clip", "title", "candidate_id"])
            writer.writeheader()
            for clip in clips:
                writer.writerow({k: clip[k] for k in ("clip", "title", "candidate_id")})
        with session_factory()() as db:
            db.add(Job(id=job_id, user_id=user_id, status="done", platform="twitch",
                       source_url="https://www.twitch.tv/videos/1", vod_id="1", title="Стрим",
                       params={"max_duration": 30, "vertical": "off", "top": len(clip_ids)},
                       result={"clips": clips, "candidates": pool, "status": "ok", **result_extra},
                       started_at=now(), finished_at=now()))
            db.commit()
        return job_id, folder

    def result_of(job_id):
        with session_factory()() as db:
            return dict(db.get(Job, job_id).result or {})

    def extension_of(job_id):
        with session_factory()() as db:
            row = db.execute(select(Job).where(Job.parent_id == job_id)
                             .order_by(Job.queued_at.desc())).scalars().first()
            return (str(row.id), row.status, list((row.params or {}).get("ops") or [])) if row else None

    # --- подмены: очередь и нарезка ---------------------------------------------
    enqueued = []
    queue.enqueue = lambda job_id, func="jobs.runner.run_job": enqueued.append((job_id, func)) or True

    cut_calls = []
    behaviour = {}

    def fake_create_clips(url, timestamps, output_dir=None, used_titles=None, write_index=True,
                          language=None, **kw):
        moment = timestamps[0]
        cid = moment["candidate_id"]
        cut_calls.append({"cid": cid, "token": moment.get("file_token"), "write_index": write_index,
                          "used_titles": list(used_titles or []), "language": language})
        action = behaviour.pop(cid, None)
        if callable(action):
            action()
        elif action == "fail":
            raise RuntimeError("скачивание упало")
        elif action == "cancel":
            raise InterruptedError("отмена")
        name = f"clip_{moment['file_token']}_{moment['time'].replace(':', '-')}_Новый {cid}"
        with open(os.path.join(output_dir, name + ".mp4"), "w") as fh:
            fh.write("x")
        return [{"clip": name + ".mp4", "vertical_file": "", "candidate_id": cid,
                 "title": f"Новый {cid}", "duration_s": 30, "event_time": moment["time"],
                 "subtitle_lines": 3}]

    cutter.create_clips = fake_create_clips

    pool = [cand(f"c{n}", n * 300, 100 - n) for n in range(1, 9)]

    with TestClient(webapp.app) as client:
        client.post("/api/auth/login", json={"email": "owner@example.com", "password": "dlinnyiparol"})

        print("отказы до постановки")
        rate_key = f"clip-ops:{user_id}"
        ratelimit.reset(rate_key)
        parent, folder = make_run(["c1", "c2", "c3"], pool)
        url = f"/api/jobs/{parent}/clips"

        def code(answer):
            body = answer.json()
            detail = body.get("detail")
            return answer.status_code, (detail.get("code") if isinstance(detail, dict) else detail)

        with patch.object(ratelimit, "_client", return_value=None):
            check("больше клипов, чем даёт тариф (3 + 3 > 5) — 402",
                  code(client.post(url, json={"count": 3})), (402, "plan_clips"))
            check("занятый момент вручную — 409",
                  code(client.post(url, json={"candidate_id": "c1"})), (409, "moment_unavailable"))
            check("выбранный момент — это один клип — 400",
                  client.post(url, json={"count": 2, "candidate_id": "c4"}).status_code, 400)
            check("заменить несуществующий клип — 404",
                  code(client.post(f"{url}/nope/replace", json={})), (404, "clip_not_found"))
        check("rejected clip operations refund their hourly rate-limit charge",
              len(ratelimit._local_hits.get(rate_key, [])), 0)

        other, _ = make_run(["c1"], pool)
        with session_factory()() as db:
            db.get(Job, other).status = "running"
            db.commit()
        check("у человека идёт другой прогон — 409 busy",
              code(client.post(url, json={"count": 1})), (409, "busy"))
        check("сам прогон ещё идёт — 409 run_active",
              code(client.post(f"/api/jobs/{other}/clips", json={"count": 1})), (409, "run_active"))
        with session_factory()() as db:
            db.get(Job, other).status = "done"
            db.commit()
        cancelled_run, _ = make_run(["c1"], pool)
        with session_factory()() as db:
            db.get(Job, cancelled_run).status = "cancelled"
            db.commit()
        cancelled_answer = client.post(f"/api/jobs/{cancelled_run}/clips",
                                       json={"count": 1})
        check("отменённый прогон нельзя дорезать", code(cancelled_answer),
              (404, "not_found"))
        check("отменённый прогон не предлагает моменты для дорезки",
              client.get(f"/api/jobs/{cancelled_run}/moments").status_code, 404)
        # If the old implementation accepted this request, remove its queued
        # child so the rest of this suite still tests the original run.
        with session_factory()() as db:
            for child in db.execute(select(Job).where(Job.parent_id == cancelled_run)).scalars():
                db.delete(child)
            db.commit()
        enqueued.clear()
        ratelimit.reset(rate_key)
        for extra, expected in (({"comparison": {"comparison_id": "x"}}, "comparison"),
                                ({"ranking_groups": {"mode": "chat_ml_union"}}, "union")):
            special, _ = make_run(["c1"], pool, **extra)
            check(f"{expected} — 409", code(client.post(f"/api/jobs/{special}/clips",
                                                        json={"count": 1})), (409, expected))
        seq_pool = [{**cand("p1", 0, 0), "mode": "sequential", "part_number": 1}]
        seq_run, _ = make_run(["p1"], seq_pool)
        check("«подряд» части не заменяются — 409",
              code(client.post(f"/api/jobs/{seq_run}/clips/uid-p1/replace", json={})),
              (409, "sequential_replace"))
        check("ничего не поставлено в очередь", enqueued, [])

        print()
        print("общая ёмкость GPU-очереди")
        with session_factory()() as db:
            waiting_owner = User(email="waiting@example.com",
                                 password_hash=passwords.hash_password("dlinnyiparol"),
                                 display_name="waiting", email_verified_at=now(),
                                 accepted_terms_at=now())
            db.add(waiting_owner)
            db.flush()
            waiting = Job(user_id=waiting_owner.id, kind="run", status="queued",
                          platform="twitch", source_url="https://www.twitch.tv/videos/2")
            db.add(waiting)
            db.commit()
            waiting_id = waiting.id
        with patch.object(settings, "queue_max_waiting", 1):
            check("дорезка не обходит общий предел ожидания",
                  code(client.post(url, json={"count": 1})), (503, "queue_full"))
        check("отказ не создал дорезку", extension_of(parent), None)
        with session_factory()() as db:
            db.delete(db.get(Job, waiting_id))
            db.commit()

        print()
        print("постановка и приписывание к ждущей дорезке")
        ratelimit.reset(rate_key)
        with patch.object(ratelimit, "_client", return_value=None):
            answer = client.post(url, json={"count": 2})
        check("accepted clip operation consumes one hourly rate-limit slot",
              len(ratelimit._local_hits.get(rate_key, [])), 1)
        check("202 и две операции", (answer.status_code, len(answer.json()["ops"])), (202, 2))
        extension_id = answer.json()["extension_id"]
        check("в очередь поставлена дорезка", enqueued, [(extension_id, queue.EXTEND_FUNC)])
        answer = client.post(f"{url}/uid-c1/replace", json={})
        check("замена дописана в ту же дорезку, вторая задача не заведена",
              (answer.status_code, answer.json()["extension_id"], len(enqueued)),
              (202, extension_id, 1))
        check("тот же клип второй раз — 409 clip_busy",
              code(client.post(f"{url}/uid-c1/replace", json={})), (409, "clip_busy"))
        check("удалить заменяемый клип — 409 clip_busy",
              code(client.delete(f"{url}/uid-c1")), (409, "clip_busy"))
        check("ещё один клип сверх тарифа: 3 + 2 в работе + 1 > 5 — 402",
              code(client.post(url, json={"count": 1})), (402, "plan_clips"))
        ops = client.get(f"/api/jobs/{parent}").json()["extension"]["ops"]
        check("страница видит операции", [(op["op"], op["state"]) for op in ops],
              [("add", "pending"), ("add", "pending"), ("replace", "pending")])

        print()
        print("воркер: добавление, сбой одной операции, замена, нажатие во время работы")
        # Второе добавление падает один раз; во время замены человек жмёт
        # «Ещё клип» — операция должна попасть в эту же дорезку.
        behaviour["c5"] = "fail"

        with session_factory()() as db:
            owner = db.get(User, user_id)
            db.expunge(owner)

        def click_during_cut():
            accepted = extend.request_ops(parent, owner, [{"op": "add"}])
            check("нажатие во время работы приписано к идущей дорезке",
                  accepted["extension_id"], extension_id)

        behaviour["c6"] = click_during_cut
        extend.run_extend(extension_id)

        ext = extension_of(parent)
        check("дорезка закончена", ext[1], "done")
        check("операции: добавлено, упало, заменено, добавлено после нажатия; "
              "упавший момент повторно не берётся",
              [(op["op"], op["state"], op["candidate_id"]) for op in ext[2]],
              [("add", "done", "c4"), ("add", "failed", "c5"), ("replace", "done", "c6"),
               ("add", "done", "c7")])
        check("у упавшей — понятная причина",
              ext[2][1]["error"], "Клип не нарезался. Попробуйте ещё раз.")
        result = result_of(parent)
        check("замена встала на место заменённого, добавленные — в конец",
              [c["candidate_id"] for c in result["clips"]], ["c6", "c2", "c3", "c4", "c7"])
        check("момент заменённого клипа — в отвергнутых", result.get("rejected"), ["c1"])
        check("счётчик операций прогона", result.get("ops_used"), 3)
        new = [c for c in result["clips"] if c.get("added_by") == "extend"]
        # Пул записал момент в операцию (_choose), но выбирал не человек: по
        # этой пометке оценки беты отделяют выбор метода от выбора человека.
        check("моменты этой дорезки выбрал пул, не человек",
              ({c.get("picked_by") for c in new}, {op.get("chosen") for op in ext[2]}),
              ({"pool"}, {False}))
        check("операция с моментом от человека помечена chosen",
              (extend._new_op("add", None, "c9")["chosen"], extend._new_op("add")["chosen"]),
              (True, False))
        check("у новых клипов свой uid и ссылка на файл",
              all(c.get("uid") and c.get("url", "").startswith(f"/files/{parent}/") for c in new), True)
        check("операции знают, какой клип получился",
              {op["result_uid"] for op in ext[2] if op["state"] == "done"} == {c["uid"] for c in new},
              True)
        on_disk = set(os.listdir(folder))
        check("файлы заменённого клипа удалены", any(n.startswith("clip_1_") for n in on_disk), False)
        check("файлы новых клипов на месте",
              all(c["clip"] in on_disk for c in new), True)
        check("имя файла — по моменту, а не по порядку",
              all(call["token"] and call["token"].startswith("x") for call in cut_calls), True)
        check("индекс папки не перезаписывался нарезкой",
              {call["write_index"] for call in cut_calls}, {False})
        with open(os.path.join(folder, "clips.csv"), encoding="utf-8-sig", newline="") as fh:
            rows = [row["candidate_id"] for row in csv.DictReader(fh)]
        check("clips.csv: прежние строки целы, заменённая убрана, новые дописаны",
              sorted(rows), ["c2", "c3", "c4", "c6", "c7"])
        check("названия набора переданы, чтобы не повторяться",
              "Клип c2" in cut_calls[0]["used_titles"], True)
        check("язык прогона передан, повторного определения нет",
              {call["language"] for call in cut_calls}, {"ru"})
        with session_factory()() as db:
            usage = db.execute(select(UsageEvent)
                               .where(UsageEvent.job_id == uuid.UUID(extension_id))).scalar_one()
        check("учёт: минут ноль, без счёта, клипов 3",
              (usage.kind, usage.source_minutes, usage.clips), ("unmetered_final", 0.0, 3))

        print()
        print("лимит операций на прогон")
        check("5 клипов в наборе — ещё один не добавить",
              code(client.post(url, json={"count": 1})), (402, "plan_clips"))
        client.post(f"{url}/uid-c2/replace", json={})
        client.post(f"{url}/uid-c3/replace", json={})
        check("операций уже 3 + 2 = 5 — шестая не принимается",
              code(client.post(f"{url}/{new[0]['uid']}/replace", json={})), (402, "plan_clip_ops"))
        queued_ext = extension_of(parent)
        cancel = client.post(f"/api/jobs/{queued_ext[0]}/cancel")
        check("ждущую дорезку можно отменить", cancel.json().get("status"), "cancelled")
        extend.run_extend(queued_ext[0])
        check("отменённая до старта не запускается", extension_of(parent)[1], "cancelled")

        print()
        print("пул кончился: расширение и исчерпание")
        full, _ = make_run(["c1", "c2"], pool[:2])
        widened = cand("w1", 5000, 1)
        moment_pool.widen = lambda *a, **kw: [{**widened, "widened": True}]
        ext_id = client.post(f"/api/jobs/{full}/clips", json={"count": 1}).json()["extension_id"]
        extend.run_extend(ext_id)
        result = result_of(full)
        check("найденный момент дописан в пул прогона",
              [c["candidate_id"] for c in result["candidates"]], ["c1", "c2", "w1"])
        check("клип из расширенного пула помечен «слабее»",
              [(c["candidate_id"], c.get("weak")) for c in result["clips"]][-1], ("w1", True))
        moment_pool.widen = lambda *a, **kw: []
        ext_id = client.post(f"/api/jobs/{full}/clips", json={"count": 1}).json()["extension_id"]
        extend.run_extend(ext_id)
        ext = extension_of(full)
        check("моментов больше нет — операция не удалась, дорезка — ошибка",
              (ext[1], ext[2][0]["state"], ext[2][0]["error"]),
              ("error", "failed", "Больше моментов в записи нет"))

        print()
        print("отмена посреди нарезки")
        third, _ = make_run(["c1"], pool)
        ext_id = client.post(f"/api/jobs/{third}/clips", json={"count": 2}).json()["extension_id"]
        behaviour["c2"] = "cancel"
        extend.run_extend(ext_id)
        ext = extension_of(third)
        check("дорезка отменена, обе операции — «не удалось»",
              (ext[1], [op["state"] for op in ext[2]]), ("cancelled", ["failed", "failed"]))
        check("набор прогона не тронут", [c["candidate_id"] for c in result_of(third)["clips"]], ["c1"])

        print()
        print("сборщик зависших")
        fourth, _ = make_run(["c1"], pool)
        ext_id = client.post(f"/api/jobs/{fourth}/clips", json={"count": 1}).json()["extension_id"]
        with session_factory()() as db:
            row = db.get(Job, uuid.UUID(ext_id))
            row.status = "running"
            row.heartbeat_at = now() - timedelta(minutes=10)
            row.params = {"ops": [dict(op, state="working") for op in row.params["ops"]]}
            db.commit()
            sweeper.sweep_stale(db)
        ext = extension_of(fourth)
        check("умерший воркер: дорезка — ошибка, операция — «не удалось»",
              (ext[1], ext[2][0]["state"]), ("error", "failed"))

        print()
        print("ответ Redis потерян при постановке")
        fifth, _ = make_run(["c1"], pool)
        original_enqueue = queue.enqueue
        try:
            queue.enqueue = lambda *_args, **_kwargs: (_ for _ in ()).throw(
                ConnectionError("Redis reply lost"))
            check("API возвращает временный отказ",
                  code(client.post(f"/api/jobs/{fifth}/clips", json={"count": 1},
                                   headers={"Idempotency-Key": "queue-refusal-retry"})),
                  (503, "queue"))
        finally:
            queue.enqueue = original_enqueue
        failed = extension_of(fifth)
        check("запись и операция закрыты после неясного ответа",
              (failed[1], failed[2][0]["state"]), ("error", "failed"))
        with session_factory()() as db:
            failed_row = db.get(Job, uuid.UUID(failed[0]))
            check("отклонённая дорезка имеет срок завершения для очистки",
                  failed_row.finished_at is not None, True)
            # Older extension rows may contain diagnostic text written before
            # public error redaction. The parent job view must sanitize both
            # the summary and each operation when reading them back.
            failed_row.error = "Ошибка /app/output/private/clip.mp4"
            failed_row.params = {**failed_row.params, "ops": [
                {**op, "error": "media https://cdn.example/clip.mp4?token=secret"}
                for op in failed_row.params["ops"]]}
            db.commit()
        legacy_view = client.get(f"/api/jobs/{fifth}").json()["extension"]
        check("старый путь дорезки скрыт в ответе",
              "/app/output/private/clip.mp4" in legacy_view["error"], False)
        check("старая подписанная ссылка операции скрыта в ответе",
              "https://cdn.example/clip.mp4?token=secret" in legacy_view["ops"][0]["error"], False)
        exported_runs = client.get("/api/account/export").json()["runs"]
        exported_extension = next(row for row in exported_runs if row["id"] == failed[0])
        check("выгрузка аккаунта очищает ошибку операции дорезки",
              "https://cdn.example/clip.mp4?token=secret" in
              exported_extension["params"]["ops"][0]["error"], False)
        with session_factory()() as db:
            parent_row = db.get(Job, fifth)
            clips = [dict(clip) for clip in parent_row.result["clips"]]
            clips[0]["subtitle_error"] = "ffmpeg /app/output/private/burn.ass failed"
            clips[0]["subtitles"] = {
                "error": "media https://cdn.example/burn.ass?token=secret"}
            parent_row.result = {**parent_row.result, "clips": clips}
            db.commit()
        legacy_clip = client.get(f"/api/jobs/{fifth}").json()["clips"][0]
        check("старый путь ошибки субтитров скрыт в ответе задания",
              "/app/output/private/burn.ass" in legacy_clip["subtitle_error"], False)
        check("старая ссылка ошибки субтитров скрыта в ответе задания",
              "https://cdn.example/burn.ass?token=secret" in
              legacy_clip["subtitles"]["error"], False)
        extend.run_extend(failed[0])
        check("поздняя копия в RQ не запускает отклонённую дорезку",
              extension_of(fifth)[1], "error")
        retried = client.post(f"/api/jobs/{fifth}/clips", json={"count": 1},
                              headers={"Idempotency-Key": "queue-refusal-retry"})
        check("ошибка очереди допускает retry с тем же ключом",
              retried.status_code, 202)
        if retried.status_code == 202:
            extend.run_extend(retried.json()["extension_id"])

        print()
        print("потерянный ответ API: durable replay и конфликт ключа")
        sixth, _ = make_run(["c1"], pool)
        replay_url = f"/api/jobs/{sixth}/clips"
        replay_key = "clip-add-replay-test"
        ratelimit.reset(rate_key)
        with patch.object(ratelimit, "_client", return_value=None):
            first = client.post(replay_url, json={"count": 1},
                                headers={"Idempotency-Key": replay_key})
            repeated = client.post(replay_url, json={"count": 1},
                                   headers={"Idempotency-Key": replay_key})
            conflict = client.post(replay_url, json={"count": 2},
                                   headers={"Idempotency-Key": replay_key})
        check("повтор возвращает исходный 202 и те же ops",
              (repeated.status_code, repeated.json()), (first.status_code, first.json()))
        check("потерянный ответ не добавил вторую op",
              len(extension_of(sixth)[2]), 1)
        check("replay возвращает затраченный лимит частоты",
              len(ratelimit._local_hits.get(rate_key, [])), 1)
        check("тот же ключ с другим телом безопасно конфликтует",
              code(conflict), (409, "idempotency_conflict"))
        with session_factory()() as db:
            from models import ExtensionRequest
            key_hash = extend.idempotency_for(sixth, [{"op": "add"}], replay_key)[0]
            request_row = db.query(ExtensionRequest).filter_by(key_hash=key_hash).one()
            request_row.created_at = now() - timedelta(hours=25)
            request_row.key_expires_at = now() - timedelta(seconds=1)
            db.commit()
        with patch.object(ratelimit, "_client", return_value=None):
            expired_key_retry = client.post(replay_url, json={"count": 1},
                                            headers={"Idempotency-Key": replay_key})
        check("после окна 24ч тот же ключ допускает новую операцию",
              (expired_key_retry.status_code, len(extension_of(sixth)[2])), (202, 2))
        if expired_key_retry.status_code == 202:
            extend.run_extend(expired_key_retry.json()["extension_id"])

        seventh, _ = make_run(["c1"], pool)
        durable_url = f"/api/jobs/{seventh}/clips"
        durable_headers = {"Idempotency-Key": "replay-after-extension-finished"}
        queued_before_durable = len(enqueued)
        accepted_after_finish = client.post(durable_url, json={"count": 1},
                                            headers=durable_headers)
        extend.run_extend(accepted_after_finish.json()["extension_id"])
        replay_after_finish = client.post(durable_url, json={"count": 1},
                                          headers=durable_headers)
        check("receipt переживает завершение extension",
              (replay_after_finish.status_code, replay_after_finish.json()),
              (accepted_after_finish.status_code, accepted_after_finish.json()))
        check("после завершения replay не создаёт новый extension",
              len(enqueued), queued_before_durable + 1)
        with session_factory()() as db:
            key_hash = extend.idempotency_for(sixth, [{"op": "add"}], replay_key)[0]
            receipt = db.query(ExtensionRequest).filter_by(key_hash=key_hash).one()
            receipt.key_expires_at = now() - timedelta(seconds=1)
            db.commit()
        removed = extend.cleanup_requests(now())
        with session_factory()() as db:
            check("scheduled cleaner удаляет истёкший receipt",
                  db.query(ExtensionRequest).filter_by(key_hash=key_hash).count(), 0)
        check("cleanup возвращает число удалённых ключей", removed, 1)

    for path in folders:
        shutil.rmtree(path, ignore_errors=True)


try:
    run()
finally:
    try:
        import db as db_module
        db_module.reset()
    except Exception:  # noqa: BLE001
        pass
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
