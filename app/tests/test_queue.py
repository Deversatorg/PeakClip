"""Очередь: постановка, владелец, отмена, один активный прогон, уборка.

Тест работает на СВОЕЙ базе и со своим пространством ключей в Redis, а сам
пайплайн не запускает: проверяется не нарезка, а то, как задача живёт между
веб-процессом и воркером.

Пропускается без PEAKCLIP_DATABASE_URL или без Redis: на машине без них набор
тестов обязан оставаться зелёным.

    py tests/test_queue.py
"""
import os
import subprocess
import sys
import uuid

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.dirname(HERE)
sys.path.insert(0, APP)
sys.path.insert(0, os.path.join(APP, "src"))

import config  # noqa: F401,E402 — UTF-8 в консоли Windows

SOURCE_URL = os.environ.get("PEAKCLIP_DATABASE_URL", "").strip()
REDIS_URL = os.environ.get("PEAKCLIP_REDIS_URL", "").strip() or "redis://127.0.0.1:6379/15"
if not SOURCE_URL:
    print("пропущен: не задан PEAKCLIP_DATABASE_URL")
    sys.exit(0)

try:
    import redis as redis_lib
    from sqlalchemy import create_engine, text
    from sqlalchemy.engine import make_url
except ImportError as exc:  # pragma: no cover
    print(f"пропущен: нет зависимостей ({exc})")
    sys.exit(0)

try:
    redis_lib.Redis.from_url(REDIS_URL, socket_connect_timeout=2).ping()
except Exception as exc:
    print(f"пропущен: Redis недоступен ({exc})")
    sys.exit(0)

source = make_url(SOURCE_URL)
temp_name = f"peakclip_queuetest_{uuid.uuid4().hex[:8]}"
temp_url = source.set(database=temp_name).render_as_string(hide_password=False)
admin_engine = create_engine(source.set(database="postgres"), isolation_level="AUTOCOMMIT")
try:
    with admin_engine.connect() as connection:
        connection.execute(text(f'CREATE DATABASE "{temp_name}"'))
except Exception as exc:
    print(f"пропущен: не удалось создать временную базу ({exc})")
    admin_engine.dispose()
    sys.exit(0)

os.environ["PEAKCLIP_DATABASE_URL"] = temp_url
os.environ["PEAKCLIP_REDIS_URL"] = REDIS_URL
os.environ["PEAKCLIP_LAB"] = "false"
os.environ["PEAKCLIP_MAIL_BACKEND"] = "log"
os.environ["PEAKCLIP_CORS_ORIGINS"] = "http://testserver"
os.environ["PEAKCLIP_JOB_STARTS_PER_MINUTE"] = "20"

failures = []


def check(condition, message):
    if not condition:
        failures.append(message)
    return condition


def run():
    from unittest.mock import patch

    migrate = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=APP, env=dict(os.environ, PYTHONIOENCODING="utf-8"),
        capture_output=True, text=True, encoding="utf-8", errors="replace")
    if not check(migrate.returncode == 0,
                 f"схема не накатилась:\n{migrate.stdout}\n{migrate.stderr}"):
        return

    from fastapi.testclient import TestClient

    import app as webapp
    from api.routers import public as public_router
    from auth.sessions import now
    from db import session_factory
    from jobs import bus, queue, service, store
    from models import Clip, Job, User
    from settings import settings
    from sqlalchemy import func, select

    # Пайплайн не запускаем: очередь подменяется на «принял и молчу».
    # Media binaries are only needed by the real worker, never by this queue test.
    public_router.missing_tools = lambda: []
    enqueued = []
    queue.enqueue = lambda job_id: (enqueued.append(str(job_id)), True)[1]
    queue.available = lambda: True

    def make_user(email, verified=True):
        with session_factory()() as db:
            from auth import passwords
            user = User(email=email, password_hash=passwords.hash_password("dlinnyiparol"),
                        display_name=email.split("@")[0],
                        email_verified_at=now() if verified else None,
                        accepted_terms_at=now())
            db.add(user)
            db.commit()
            return str(user.id)

    first = make_user("first@example.com")
    second = make_user("second@example.com")

    def login(client, email):
        answer = client.post("/api/auth/login",
                             json={"email": email, "password": "dlinnyiparol"})
        check(answer.status_code == 200, f"вход {email}: {answer.status_code}")

    def post_render(client, path, *, json, headers=None):
        request_headers = dict(headers or {})
        request_headers.setdefault("Idempotency-Key", f"test-render-{uuid.uuid4().hex}")
        return client.post(path, json=json, headers=request_headers)

    # 720p: аккаунты теста на бесплатном тарифе, а 1080p в нём — отказ 402
    # (этап 5). Здесь проверяется очередь, а не тариф — тариф в test_quota.py.
    payload = {"url": "https://twitch.tv/videos/123", "top": 1, "candidate_count": 5,
               "resolution": "720p"}

    with TestClient(webapp.app) as one, TestClient(webapp.app) as two:
        login(one, "first@example.com")
        login(two, "second@example.com")

        queue.available = lambda: False
        try:
            unavailable = one.post("/api/jobs", json=payload)
            check(unavailable.status_code == 503 and
                  unavailable.json().get("detail") == "queue_unavailable",
                  "недоступная очередь должна возвращать стабильный код для интерфейса")
        finally:
            queue.available = lambda: True

        # --- постановка ------------------------------------------------------
        created = one.post("/api/jobs", json=payload)
        check(created.status_code == 202,
              f"задача обязана приниматься как 202: {created.status_code} {created.text}")
        if created.status_code != 202:
            return
        job_id = created.json()["job_id"]
        check(job_id in enqueued, "задача не попала в очередь")
        check(uuid.UUID(job_id), "идентификатор задачи обязан быть uuid")

        with session_factory()() as db:
            row = db.get(Job, uuid.UUID(job_id))
            check(row is not None and row.status == "queued",
                  "задача обязана лежать в базе со статусом queued")
            check(str(row.user_id) == first, "у задачи не тот владелец")
            check(row.params.get("top") == 1, "параметры прогона не сохранены")

        # --- один активный прогон на человека --------------------------------
        again = one.post("/api/jobs", json=payload)
        check(again.status_code == 409,
              f"второй прогон того же человека обязан отбиваться 409: {again.status_code}")

        # А другому человеку очередь не мешает.
        other = two.post("/api/jobs", json=payload)
        check(other.status_code == 202,
              f"прогон второго человека не должен зависеть от первого: {other.status_code}")
        other_id = other.json()["job_id"]

        # --- чужое не видно и не отменяется ----------------------------------
        check(two.get(f"/api/jobs/{job_id}").status_code == 404,
              "чужая задача обязана отвечать 404")
        check(two.post(f"/api/jobs/{job_id}/cancel").status_code == 404,
              "чужую задачу нельзя отменить")
        check(one.get(f"/api/jobs/{job_id}").status_code == 200,
              "свою задачу человек видеть обязан")

        # --- прогресс и журнал из Redis --------------------------------------
        bus.append_log(job_id, "первая строка")
        bus.append_log(job_id, "вторая строка")
        bus.publish_progress(job_id, {"stage": "scanning", "percent": 12})

        state = one.get(f"/api/jobs/{job_id}").json()
        check(state["log_lines"] == ["первая строка", "вторая строка"],
              f"журнал не пришёл: {state['log_lines']}")
        check(state["log_total"] == 2, f"счётчик строк: {state['log_total']}")
        check(state["progress"].get("stage") == "scanning",
              f"прогресс не пришёл: {state['progress']}")

        # Продолжение с середины: заново старое не присылается.
        bus.append_log(job_id, "третья строка")
        tail = one.get(f"/api/jobs/{job_id}?log_from=2").json()
        check(tail["log_lines"] == ["третья строка"],
              f"журнал кусками не работает: {tail['log_lines']}")

        # Старые записи могли попасть в Redis до фильтрации worker stdout.
        # Публичный ответ обязан очищать их и при чтении.
        bus.append_log(job_id, "media https://usher.ttvnw.net/hls/demo.m3u8?sig=OLD-SECRET: HTTP 403")
        old_line = one.get(f"/api/jobs/{job_id}?log_from=3").json()["log_lines"]
        check(len(old_line) == 1 and "OLD-SECRET" not in old_line[0]
              and "HTTP 403" in old_line[0],
              f"старая запись раскрыла подписанную ссылку: {old_line}")

        # --- отмена ----------------------------------------------------------
        cancelled = one.post(f"/api/jobs/{job_id}/cancel")
        check(cancelled.status_code == 200 and cancelled.json()["ok"] is True,
              f"отмена своей задачи: {cancelled.status_code} {cancelled.text}")
        with session_factory()() as db:
            row = db.get(Job, uuid.UUID(job_id))
            check(row.status == "cancelled",
                  f"стоявшая в очереди задача обязана стать cancelled: {row.status}")
            row.params = {**row.params, "unmetered": True}
            db.commit()
        retry = one.get(f"/api/jobs/{job_id}").json()["job"]["retry_params"]
        check(retry.get("url") == payload["url"] and retry.get("resolution") == "720p"
              and "unmetered" not in retry,
              "повтору нужны настройки формы, но служебный unmetered не должен выходить в API")

        # После отмены место освободилось.
        third = one.post("/api/jobs", json=payload)
        check(third.status_code == 202,
              f"после отмены можно запускать снова: {third.status_code} {third.text}")
        third_id = third.json()["job_id"]

        # --- отмена идущего прогона ставит флаг, а не убивает базу ------------
        with session_factory()() as db:
            row = db.get(Job, uuid.UUID(third_id))
            row.status = "running"
            row.heartbeat_at = now()
            db.commit()
        with patch.object(bus, "request_cancel", return_value=False):
            refused_cancel = one.post(f"/api/jobs/{third_id}/cancel")
        check(refused_cancel.status_code == 503 and
              refused_cancel.json().get("detail") == "cancel_unavailable" and
              refused_cancel.headers.get("Retry-After") == "5" and
              not bus.is_cancelled(third_id),
              "при отказе Redis отмена идущего прогона должна быть повторяемой, не ложной")
        one.post(f"/api/jobs/{third_id}/cancel")
        check(bus.is_cancelled(third_id),
              "отмена идущего прогона обязана выставлять флаг для воркера")

        # Worker holds the Job row while claiming it. Cancellation must wait
        # for that commit, then see "running" and leave the Redis cancel flag
        # intact. Reading stale "queued" would clear the flag after queue.stop.
        from concurrent.futures import ThreadPoolExecutor
        from threading import Event
        from jobs import service
        make_user("pickup-race@example.com")
        with TestClient(webapp.app) as racing:
            login(racing, "pickup-race@example.com")
            race_launch = racing.post("/api/jobs", json=payload)
            if check(race_launch.status_code == 202,
                     f"запуск для гонки отмены: {race_launch.status_code} {race_launch.text}"):
                race_id = race_launch.json()["job_id"]
                entered_lookup, completed_lookup = Event(), Event()
                original_lookup = service._job_or_none

                def observe_lookup(*args, **kwargs):
                    entered_lookup.set()
                    found = original_lookup(*args, **kwargs)
                    completed_lookup.set()
                    return found

                with session_factory()() as claiming, \
                     patch.object(service, "_job_or_none", side_effect=observe_lookup), \
                     ThreadPoolExecutor(max_workers=1) as pool:
                    claimed = claiming.get(Job, uuid.UUID(race_id), with_for_update=True)
                    claimed.status = "running"
                    claiming.flush()
                    pending_cancel = pool.submit(racing.post, f"/api/jobs/{race_id}/cancel")
                    check(entered_lookup.wait(5), "отмена не дошла до чтения задачи")
                    check(not completed_lookup.wait(0.2),
                          "отмена прочитала queued во время захвата задачи worker")
                    claiming.commit()
                    raced_cancel = pending_cancel.result(timeout=5)
                check(raced_cancel.status_code == 200 and raced_cancel.json().get("ok"),
                      f"отмена после захвата worker: {raced_cancel.status_code} {raced_cancel.text}")
                check(bus.is_cancelled(race_id),
                      "отмена после захвата worker не должна стирать флаг отмены")

        # --- идемпотентность и ограничение ёмкости ---------------------------
        idemp_key = f"key-{uuid.uuid4().hex}"
        idemp_res = one.post("/api/jobs", json=payload, headers={"Idempotency-Key": idemp_key})
        if idemp_res.status_code == 202:
            idemp_id = idemp_res.json()["job_id"]
            idemp_again = one.post("/api/jobs", json=payload, headers={"Idempotency-Key": idemp_key})
            check(idemp_again.status_code == 202 and idemp_again.json()["job_id"] == idemp_id,
                  f"повторный запуск с тем же Idempotency-Key обязан возвращать тот же job_id: {idemp_again.text}")

        settings.queue_max_waiting = 0
        try:
            full = two.post("/api/jobs", json=payload)
            check(full.status_code == 503 and
                  full.json().get("detail") == "queue_full" and
                  full.headers.get("Retry-After") == "30",
                  f"при переполнении очереди должен возвращаться 503: {full.status_code} {full.text}")
        finally:
            settings.queue_max_waiting = 10

        # --- уборка за умершим воркером --------------------------------------
        from datetime import timedelta
        with session_factory()() as db:
            row = db.get(Job, uuid.UUID(other_id))
            row.status = "running"
            row.heartbeat_at = now() - timedelta(hours=1)
            row.result = {"clips": [{"clip": "swept.mp4", "url": f"/files/{other_id}/swept.mp4"}]}
            db.commit()
        check(bus.worker_alive(other_id) is False,
              "до запуска воркера Redis не должен показывать живую аренду")
        check(bus.touch_worker(other_id) and bus.worker_alive(other_id) is True,
              "воркер должен обновлять аренду в Redis")
        with session_factory()() as db:
            check(service.sweep_stale(db) == 0 and
                  db.get(Job, uuid.UUID(other_id)).status == "running",
                  "живой воркер при старом heartbeat БД не должен стать WorkerLost")
        bus.client().delete(bus._key(other_id, "worker_alive"))
        with patch.object(bus, "worker_alive", return_value=True):
            with session_factory()() as db:
                check(service.sweep_stale(db) == 0 and
                      db.get(Job, uuid.UUID(other_id)).status == "running",
                      "живой воркер при старом heartbeat БД не должен стать WorkerLost")
        with patch.object(bus, "worker_alive", return_value=None):
            with session_factory()() as db:
                check(service.sweep_stale(db) == 0 and
                      db.get(Job, uuid.UUID(other_id)).status == "running",
                      "при недоступном Redis живого воркера нельзя объявлять потерянным")
        with session_factory()() as db:
            swept = service.sweep_stale(db)
            check(swept >= 1, "брошенный прогон обязан быть закрыт сборщиком")
            row = db.get(Job, uuid.UUID(other_id))
            check(row.status == "error" and row.error,
                  f"брошенный прогон: статус {row.status}, причина «{row.error}»")
        with TestClient(webapp.app) as swept_owner:
            login(swept_owner, "second@example.com")
            check(swept_owner.get(f"/api/jobs/{other_id}").json()["clips"] == [],
                  "сборщик не отдаёт клипы ошибочного прогона")
            swept_runs = swept_owner.get("/api/runs").json()["runs"]
            check(next(item for item in swept_runs if item["runId"] == other_id)["clips"] == [],
                  "сборщик скрывает клипы и в истории")

        # Место снова свободно — человек не заперт навсегда.
        recovered = two.post("/api/jobs", json=payload)
        check(recovered.status_code == 202,
              "после уборки второй человек обязан снова запускать прогоны")
        recovered_id = recovered.json().get("job_id") if recovered.status_code == 202 else None

        # A long Postgres outage leaves the DB heartbeat stale. If Redis then
        # restarts and loses its lease, the live supervisor must restore that
        # lease before the cleaner decides this worker has died.
        from threading import Event, Thread, current_thread
        from sqlalchemy.exc import OperationalError
        from models import UsageEvent
        from jobs import quota, runner
        import db as db_module

        outage_owner = make_user("db-redis-recovery@example.com")
        with session_factory()() as db:
            outage_job = Job(user_id=uuid.UUID(outage_owner), status="running",
                             platform="twitch", source_url=payload["url"],
                             vod_id="123", title="DB outage recovery",
                             params=payload, started_at=now() - timedelta(minutes=4),
                             heartbeat_at=now() - timedelta(minutes=4))
            db.add(outage_job)
            db.commit()
            outage_id = outage_job.id
        check(quota.reserve(outage_id, outage_owner, 60, payload) is None,
              "прогон для отказа БД не занял минуты")
        outage_seen, stop_supervisor = Event(), Event()
        db_attempts = []
        real_session_factory = db_module.session_factory

        def unavailable_to_supervisor():
            if current_thread().name == "test-db-outage-supervisor":
                db_attempts.append(True)
                if len(db_attempts) >= 2:
                    outage_seen.set()
                raise OperationalError("SELECT jobs", {}, OSError("db unavailable"))
            return real_session_factory()

        with patch.object(db_module, "session_factory", side_effect=unavailable_to_supervisor), \
             patch.object(runner, "STATUS_POLL_INTERVAL", 1), \
             patch.object(runner, "HEARTBEAT_INTERVAL", 1):
            supervisor = Thread(target=runner._supervisor,
                                args=(outage_id, stop_supervisor),
                                name="test-db-outage-supervisor", daemon=True)
            supervisor.start()
            try:
                check(outage_seen.wait(5), "наблюдатель не пережил два отказа БД")
                check(bus.worker_alive(outage_id) is True,
                      "наблюдатель перестал обновлять Redis при отказе БД")
                bus.client().delete(bus._key(outage_id, "worker_alive"))
                with session_factory()() as db:
                    swept = service.sweep_stale(db)
                    row = db.get(Job, outage_id)
                    usage = db.execute(select(UsageEvent).where(
                        UsageEvent.job_id == outage_id)).scalar_one()
                    check(swept == 0 and row.status == "running"
                          and usage.kind == "reserved",
                          "после потери Redis-метки живой прогон ошибочно закрыт или возвращён резерв")
                check(bus.worker_alive(outage_id) is True,
                      "наблюдатель не восстановил Redis-метку после перезапуска")
            finally:
                stop_supervisor.set()
                supervisor.join(timeout=5)
                check(not supervisor.is_alive(), "наблюдатель не остановился")

        completed_after_outage = {"clips": [{"clip": "recovered.mp4"}], "status": "ok"}
        with patch.object(runner, "_facts", return_value={}):
            check(runner._finish(outage_id, "done", {"kind": "", "human": "", "detail": ""},
                                 completed_after_outage, payload),
                  "после восстановления БД не сохранился итог живого прогона")
        quota.settle(outage_id, "done", clips=1, seconds=1.0)
        with session_factory()() as db:
            row = db.get(Job, outage_id)
            usage = db.execute(select(UsageEvent).where(
                UsageEvent.job_id == outage_id)).scalar_one()
            check(row.status == "done" and usage.kind == "final",
                  "после восстановления БД резерв не стал фактическим расходом")

        # --- перерисовка заголовка уходит в свою очередь ----------------------
        # Прожиг здесь не выполняется: воркера нет, задача остаётся в очереди.
        # Проверяется стык — отказы до очереди, 202 и опрос только своим.
        from config import OUTPUT_DIR
        folder = os.path.join(OUTPUT_DIR, job_id)
        os.makedirs(folder, exist_ok=True)
        rendered.append(folder)
        with open(os.path.join(folder, "clip_1.mp4"), "wb") as fh:
            fh.write(b"\0")
        with session_factory()() as db:
            row = db.get(Job, uuid.UUID(job_id))
            # A service clip is published with its retained media row. Without
            # it, the API must reject the file left on disk before cleanup.
            clip = Clip(job_id=row.id, user_id=row.user_id, kind="horizontal",
                        storage_key=f"users/{first}/runs/{job_id}/clip_1.mp4",
                        bytes=1, expires_at=now() + timedelta(days=1))
            db.add(clip)
            db.flush()
            row.result = {"clips": [{"clip": "clip_1.mp4",
                                     "files": {"horizontal": str(clip.id)}}]}
            db.commit()
        item = {"clip_url": f"/files/{job_id}/clip_1.mp4", "new_title": "Новое название"}

        # A path that starts with an owned run must not escape into another
        # user's run after normalization, including through a symlink.
        other_folder = os.path.join(OUTPUT_DIR, other_id)
        os.makedirs(other_folder, exist_ok=True)
        rendered.append(other_folder)
        other_file = os.path.join(other_folder, "private.mp4")
        with open(other_file, "wb") as fh:
            fh.write(b"private")
        from jobs.file_access import output_file
        traversal = f"{job_id}/../{other_id}/private.mp4"
        check(output_file(traversal, expected_folder=job_id) is None,
              "путь собственного прогона не должен выходить в чужую папку")
        check(post_render(one, "/api/clips/rerender-title", json={
            **item, "clip_url": f"/files/{traversal}"}).status_code == 404,
            "перерисовка не должна читать чужой файл через ../")
        from api.routers.public import clip_file
        from fastapi import HTTPException
        from types import SimpleNamespace
        try:
            clip_file(traversal, user=SimpleNamespace(id=uuid.UUID(first)))
        except HTTPException as exc:
            check(exc.status_code == 404,
                  "маршрут файлов не должен отдавать чужой файл через ../")
        else:
            check(False, "маршрут файлов отдал чужой файл через ../")
        link = os.path.join(folder, "linked.mp4")
        try:
            os.symlink(other_file, link)
        except OSError:
            pass  # Windows without Developer Mode cannot create symlinks.
        else:
            check(output_file(f"{job_id}/linked.mp4", expected_folder=job_id) is None,
                  "символическая ссылка не должна обходить папку прогона")
        check(output_file(f"{job_id}/clip_1.mp4", expected_folder=job_id)
              == os.path.realpath(os.path.join(folder, "clip_1.mp4")),
              "обычный файл своего прогона остаётся доступен")

        check(post_render(two, "/api/clips/rerender-title", json=item).status_code == 404,
              "чужой клип обязан отбиваться до очереди")
        check(post_render(one, "/api/clips/rerender-title",
                       json={**item, "new_title": "  "}).status_code == 400,
              "пустое название обязано отбиваться до очереди")
        enormous_batch = post_render(one, "/api/clips/rerender-title-batch",
                                  json={"items": [item] * 21})
        check(enormous_batch.status_code == 422,
              "абсолютный предел пакета должен сработать ещё в схеме запроса")
        # One batch is one RQ job, so an unbounded list would monopolize the
        # GPU despite the per-hour request limit. Pilot free permits 3 clips.
        oversized_batch = post_render(one, "/api/clips/rerender-title-batch",
                                   json={"items": [item] * 4})
        detail = oversized_batch.json().get("detail")
        check(oversized_batch.status_code == 402 and isinstance(detail, dict)
              and detail.get("code") == "plan_clips" and detail.get("allowed") == 3,
              "пакет сверх тарифа должен получить 402 до постановки в RQ")
        if oversized_batch.status_code == 202:
            queue.render_queue().remove(oversized_batch.json()["render_id"])
        from auth import ratelimit
        ratelimit.reset(f"render-batch:{first}")

        # A service without Redis must fail closed. Otherwise each API worker
        # runs FFmpeg itself and bypasses the pilot GPU queue entirely.
        from unittest.mock import patch
        from jobs import rerender, rerender_framing
        with patch.object(queue, "available", return_value=False), \
             patch.object(rerender, "burn", return_value={"ok": True}) as direct_title, \
             patch.object(rerender, "attempt", return_value={"ok": True}) as direct_batch, \
             patch.object(rerender_framing, "locate_and_validate"), \
             patch.object(rerender_framing, "render_framing", return_value={"ok": True}) as direct_framing:
            unavailable = [
                post_render(one, "/api/clips/rerender-title", json=item),
                post_render(one, "/api/clips/rerender-title-batch", json={"items": [item]}),
                post_render(one, "/api/clips/rerender-framing",
                            json={"clip_url": item["clip_url"], "mode": "blur"}),
            ]
            check(all(res.status_code == 503 and
                      res.json().get("detail") == "render_queue_unavailable" and
                      res.headers.get("Retry-After") == "30" for res in unavailable),
                  "без Redis все перерисовки сервиса обязаны вернуть 503")
            check(not direct_title.called and not direct_batch.called and
                  not direct_framing.called,
                  "без Redis API не должен запускать FFmpeg напрямую")
        with patch.object(queue, "enqueue_render",
                          side_effect=redis_lib.exceptions.ConnectionError("test outage")), \
             patch.object(rerender, "burn", return_value={"ok": True}) as direct_title:
            enqueue_failed = post_render(one, "/api/clips/rerender-title", json=item)
            check(enqueue_failed.status_code == 503 and
                  enqueue_failed.json().get("detail") == "render_queue_unavailable" and
                  not direct_title.called,
                  "разрыв Redis при постановке не должен запускать FFmpeg в API")

        from auth import ratelimit
        ratelimit.reset(f"render:{first}")
        previous_render_hour = settings.renders_per_hour
        settings.renders_per_hour = 2
        previous_render_limit = settings.render_queue_max_waiting
        previous_per_user = settings.render_queue_max_per_user
        settings.render_queue_max_waiting = 2
        settings.render_queue_max_per_user = 2

        # An Idempotency-Key replay must return the durable request before it
        # reaches quota, rate limiting, target validation, or a second RQ job.
        from auth import ratelimit
        from models import RenderRequest
        import hashlib
        from sqlalchemy import delete
        ratelimit.reset(f"render:{first}")
        def finish_synthetic_render(render_ids=None):
            """RQ-only capacity probes never execute a worker; finish their DB rows."""
            from sqlalchemy import update
            from jobs import run_edit_claims
            with session_factory()() as db:
                query = select(RenderRequest.id).where(
                    RenderRequest.status.in_(("pending", "queued", "running")))
                if render_ids is not None:
                    query = query.where(RenderRequest.id.in_(
                        [uuid.UUID(str(render_id)) for render_id in render_ids]))
                ids = list(db.scalars(query))
                if ids:
                    db.execute(update(RenderRequest).where(
                        RenderRequest.id.in_(ids)).values(
                            status="done", result={"results": []}))
                    db.commit()
            for render_id in ids:
                run_edit_claims.release(render_id)

        same_key = f"render-same-{uuid.uuid4()}"
        same_headers = {"Idempotency-Key": same_key}
        same_payload = {**item, "new_title": "Idempotent title"}
        queued_before = len(queue.render_queue().job_ids)
        first_render = one.post("/api/clips/rerender-title", json=same_payload,
                                headers=same_headers)
        first_render_id = first_render.json().get("render_id") if first_render.status_code == 202 else None
        same_render = one.post("/api/clips/rerender-title", json=same_payload,
                               headers=same_headers)
        check(first_render.status_code == 202 and same_render.status_code == 202
              and same_render.json().get("render_id") == first_render_id,
              "одинаковый ключ и тело должны вернуть тот же render_id")
        check(first_render_id is not None
              and len(queue.render_queue().job_ids) == queued_before + 1,
              "повтор render не должен создавать вторую задачу RQ")
        changed_body = one.post("/api/clips/rerender-title",
                                json={**same_payload, "new_title": "Different title"},
                                headers=same_headers)
        changed_route = one.post("/api/clips/rerender-framing",
                                 json={"clip_url": item["clip_url"], "mode": "blur"},
                                 headers=same_headers)
        check(changed_body.status_code == 409 and changed_route.status_code == 409,
              "ключ нельзя повторно использовать с другим телом или маршрутом")
        check(len(queue.render_queue().job_ids) == queued_before + 1,
              "конфликт ключа не должен создавать задачи RQ")
        rate_uses = redis_lib.Redis.from_url(REDIS_URL).get(f"render:{first}")
        check(int(rate_uses or 0) == 1,
              "повтор idempotency key не должен расходовать ещё один лимит рендера")
        if first_render_id:
            queue.render_queue().remove(first_render_id)
            from jobs import run_edit_claims
            run_edit_claims.release(first_render_id)
            with session_factory()() as db:
                db.execute(delete(RenderRequest).where(
                    RenderRequest.id == uuid.UUID(first_render_id)))
                db.commit()

        # A transient DB failure before the worker can mark the request running
        # leaves a FAILED RQ job beside a still-queued durable request. Replaying
        # the same key must resume that exact job, without another admission.
        from rq.job import Job as RQJob, JobStatus
        from rq.registry import FailedJobRegistry
        ratelimit.reset(f"render:{first}")
        failed_headers = {"Idempotency-Key": f"render-failed-{uuid.uuid4()}"}
        admitted = one.post("/api/clips/rerender-title", json=same_payload,
                            headers=failed_headers)
        failed_id = admitted.json().get("render_id") if admitted.status_code == 202 else None
        check(failed_id is not None, "render для проверки повторной доставки принят")
        if failed_id:
            target = queue.render_queue()
            failed_job = RQJob.fetch(failed_id, connection=target.connection)
            original_args = failed_job.args
            target.remove(failed_id)
            failed_job.set_status(JobStatus.FAILED)
            failed_registry = FailedJobRegistry(target.name, connection=target.connection)
            failed_registry.add(failed_job, ttl=600)
            with session_factory()() as db:
                failed_row = db.get(RenderRequest, uuid.UUID(failed_id))
                check(failed_row is not None and failed_row.status == "queued",
                      "сбой до начала worker оставляет durable request в очереди")
            failed_poll = one.get(f"/api/renders/{failed_id}")
            check(failed_poll.status_code == 200
                  and failed_poll.json().get("status") == "error"
                  and failed_poll.json().get("retryable") is True,
                  "API должен сообщить браузеру, что тот же запрос можно повторить")
            replayed = one.post("/api/clips/rerender-title", json=same_payload,
                                headers=failed_headers)
            replayed_job = RQJob.fetch(failed_id, connection=target.connection)
            check(replayed.status_code == 202
                  and replayed.json().get("render_id") == failed_id
                  and target.job_ids.count(failed_id) == 1
                  and replayed_job.get_status() == JobStatus.QUEUED
                  and failed_id not in failed_registry.get_job_ids()
                  and replayed_job.args == original_args,
                  "повтор должен вернуть ту же упавшую задачу RQ в очередь")
            replay_again = one.post("/api/clips/rerender-title", json=same_payload,
                                    headers=failed_headers)
            check(replay_again.status_code == 202
                  and replay_again.json().get("render_id") == failed_id
                  and target.job_ids.count(failed_id) == 1,
                  "повтор после восстановления не должен ставить задачу второй раз")
            with session_factory()() as db:
                durable_count = db.scalar(select(func.count()).select_from(
                    RenderRequest).where(RenderRequest.id == uuid.UUID(failed_id)))
            rate_uses = redis_lib.Redis.from_url(REDIS_URL).get(f"render:{first}")
            check(durable_count == 1 and int(rate_uses or 0) == 1,
                  "восстановление не создаёт новый запрос и не списывает лимит ещё раз")
            target.remove(failed_id)
            replayed_job.delete()
            from jobs import run_edit_claims
            run_edit_claims.release(failed_id)
            with session_factory()() as db:
                db.execute(delete(RenderRequest).where(
                    RenderRequest.id == uuid.UUID(failed_id)))
                db.commit()

        # RQ can also terminate after begin(), or cancel/stop an admission
        # before begin(). A terminal RQ task must not retain the durable edit
        # claim for two hours and block the owner's next render.
        from jobs import run_edit_claims
        from models import RunEditClaim
        settings.render_queue_max_per_user = 1
        for terminal, durable in ((JobStatus.FAILED, "running"),
                                  (JobStatus.STOPPED, "queued"),
                                  (JobStatus.CANCELED, "queued")):
            ratelimit.reset(f"render:{first}")
            terminal_headers = {"Idempotency-Key": f"terminal-{uuid.uuid4()}"}
            terminal_admission = one.post("/api/clips/rerender-title",
                                          json=same_payload, headers=terminal_headers)
            terminal_id = (terminal_admission.json().get("render_id")
                           if terminal_admission.status_code == 202 else None)
            check(terminal_id is not None,
                  f"render для проверки конечного RQ-состояния {terminal} принят")
            if not terminal_id:
                continue
            target = queue.render_queue()
            terminal_job = RQJob.fetch(terminal_id, connection=target.connection)
            if durable == "running":
                with session_factory()() as db:
                    row = db.get(RenderRequest, uuid.UUID(terminal_id))
                    row.status = "running"
                    row.started_at = now()
                    db.commit()
            if terminal == JobStatus.CANCELED:
                terminal_job.cancel()
            else:
                target.remove(terminal_id)
                terminal_job.set_status(terminal)
                FailedJobRegistry(target.name, connection=target.connection).add(
                    terminal_job, ttl=600)
            terminal_poll = one.get(f"/api/renders/{terminal_id}")
            with session_factory()() as db:
                terminal_row = db.get(RenderRequest, uuid.UUID(terminal_id))
                retained_claim = db.execute(select(RunEditClaim.run_id).where(
                    RunEditClaim.render_id == uuid.UUID(terminal_id))).first()
                check(terminal_poll.status_code == 200
                      and terminal_poll.json().get("status") == "error"
                      and terminal_row is not None and terminal_row.status == "error"
                      and terminal_row.finished_at is not None
                      and retained_claim is None,
                      f"конечная RQ-задача {terminal} должна сразу освободить удержание")
            fresh_render = post_render(one, "/api/clips/rerender-title",
                                       json=same_payload)
            fresh_id = (fresh_render.json().get("render_id")
                        if fresh_render.status_code == 202 else None)
            check(fresh_id is not None,
                  f"после {terminal} пользователь может запустить новую перерисовку")
            for old_or_new in (terminal_id, fresh_id):
                if not old_or_new:
                    continue
                target.remove(old_or_new)
                RQJob.fetch(old_or_new, connection=target.connection).delete()
                run_edit_claims.release(old_or_new)
                with session_factory()() as db:
                    db.execute(delete(RenderRequest).where(
                        RenderRequest.id == uuid.UUID(old_or_new)))
                    db.commit()
        settings.render_queue_max_per_user = 2
        ratelimit.reset(f"render:{first}")

        # Redis can accept the admission record in PostgreSQL and then lose
        # the enqueue reply. A retry must dispatch that same row and ID.
        recovery_key = f"render-recover-{uuid.uuid4()}"
        recovery_headers = {"Idempotency-Key": recovery_key}
        original_dispatch = queue._dispatch_render_locked
        dispatch_calls = []

        def lose_first_enqueue_reply(target, render_id):
            dispatch_calls.append(str(render_id))
            if len(dispatch_calls) == 1:
                raise redis_lib.exceptions.ConnectionError("enqueue reply lost")
            return original_dispatch(target, render_id)

        with patch.object(queue, "_dispatch_render_locked",
                          side_effect=lose_first_enqueue_reply):
            uncertain_render = one.post("/api/clips/rerender-title", json=same_payload,
                                        headers=recovery_headers)
            with session_factory()() as db:
                recovery_row = db.execute(select(RenderRequest).where(
                    RenderRequest.user_id == uuid.UUID(first),
                    RenderRequest.key_hash == hashlib.sha256(
                        recovery_key.encode("utf-8")).hexdigest())).scalar_one_or_none()
                recovery_id = str(recovery_row.id) if recovery_row is not None else None
                check(recovery_row is not None and recovery_row.status == "pending",
                      "перед разрывом ответа запрос должен быть сохранён в PostgreSQL")
            recovered_render = one.post("/api/clips/rerender-title", json=same_payload,
                                        headers=recovery_headers)
        check(uncertain_render.status_code == 503 and recovered_render.status_code == 202
              and recovered_render.json().get("render_id") == recovery_id
              and dispatch_calls == [recovery_id, recovery_id],
              "повтор после сбоя enqueue должен поставить в RQ ту же строку PostgreSQL")

        # The durable worker state owns the result. A duplicate RQ delivery
        # sees `done`, skips FFmpeg, and remains pollable after Redis expires
        # or removes its job record.
        from jobs import rerender
        worker_calls = []
        worker_result = {"ok": True, "clip_url": same_payload["clip_url"], "files": {}}
        with patch.object(rerender, "render_owner", return_value=object()), \
             patch.object(rerender, "attempt", side_effect=lambda *_args: (
                 worker_calls.append("rendered"), worker_result)[1]):
            worker_first = rerender.run_batch([same_payload], first, recovery_id)
            worker_duplicate = rerender.run_batch([same_payload], first, recovery_id)
        check(worker_first == {"results": [worker_result]} and worker_duplicate == {}
              and worker_calls == ["rendered"],
              "повторная доставка завершённого render не должна повторять прожиг")
        queue.render_queue().remove(recovery_id)
        from rq.exceptions import NoSuchJobError
        from rq.job import Job as RQJob
        RQJob.fetch(recovery_id, connection=queue.render_queue().connection).delete()
        try:
            RQJob.fetch(recovery_id, connection=queue.render_queue().connection)
            rq_record_absent = False
        except NoSuchJobError:
            rq_record_absent = True
        finished_without_redis_job = one.get(f"/api/renders/{recovery_id}")
        check(rq_record_absent and finished_without_redis_job.status_code == 200
              and finished_without_redis_job.json().get("status") == "done"
              and finished_without_redis_job.json().get("results") == [worker_result],
              "завершённый render должен читаться из PostgreSQL без RQ записи")
        exported_renders = one.get("/api/account/export").json().get("renders", [])
        check(any(row.get("id") == recovery_id and row.get("status") == "done"
                  for row in exported_renders),
              "выгрузка аккаунта должна включать сохранённые перерисовки")

        # Redis may accept the job but lose its acknowledgement. A second POST
        # must discover that exact RQ ID and never append another queue entry.
        ratelimit.reset(f"render:{first}")
        accepted_key = f"render-ack-lost-{uuid.uuid4()}"
        accepted_headers = {"Idempotency-Key": accepted_key}
        target = queue.render_queue()
        real_enqueue = target.enqueue
        before_ack_loss = len(target.job_ids)
        def accepted_without_reply(*args, **kwargs):
            real_enqueue(*args, **kwargs)
            raise redis_lib.exceptions.ConnectionError("enqueue acknowledgement lost")
        with patch.object(target, "enqueue", side_effect=accepted_without_reply):
            ack_lost = one.post("/api/clips/rerender-title", json=same_payload,
                                headers=accepted_headers)
        with session_factory()() as db:
            accepted_row = db.execute(select(RenderRequest).where(
                RenderRequest.user_id == uuid.UUID(first),
                RenderRequest.key_hash == hashlib.sha256(
                    accepted_key.encode("utf-8")).hexdigest())).scalar_one_or_none()
            accepted_id = str(accepted_row.id) if accepted_row else None
            check(accepted_row is not None and accepted_row.status == "pending",
                  "lost Redis acknowledgement leaves a committed pending row")
        if accepted_id:
            pending_poll = one.get(f"/api/renders/{accepted_id}")
            check(pending_poll.status_code == 200 and
                  pending_poll.json().get("status") == "queued",
                  "pending DB admission should reflect its accepted RQ job")
        ack_replay = one.post("/api/clips/rerender-title", json=same_payload,
                              headers=accepted_headers)
        check(ack_lost.status_code == 503 and ack_replay.status_code == 202
              and ack_replay.json().get("render_id") == accepted_id
              and len(target.job_ids) == before_ack_loss + 1,
              "потерянный ответ Redis после принятия не должен дублировать RQ задачу")
        if accepted_id:
            target.remove(accepted_id)
            finish_synthetic_render([accepted_id])

        # An abandoned admission cannot hold the run forever; terminal
        # metadata follows the pilot's 90-day history period.
        from jobs import render_requests
        from models import RunEditClaim
        orphan_id, old_result_id = uuid.uuid4(), uuid.uuid4()
        with session_factory()() as db:
            db.add(RenderRequest(id=orphan_id, user_id=uuid.UUID(first),
                                 kind="title", args={"payload": same_payload},
                                 status="pending", created_at=now() - timedelta(hours=3)))
            db.add(RunEditClaim(run_id=uuid.UUID(job_id), render_id=orphan_id))
            db.add(RenderRequest(id=old_result_id, user_id=uuid.UUID(first),
                                 kind="title", args={"payload": same_payload},
                                 status="done", result={"results": []},
                                 created_at=now() - timedelta(days=91),
                                 finished_at=now() - timedelta(days=91)))
            db.commit()
        render_cleanup = render_requests.cleanup(now(), 90)
        with session_factory()() as db:
            orphan = db.get(RenderRequest, orphan_id)
            check(orphan is not None and orphan.status == "error" and
                  db.get(RunEditClaim, (uuid.UUID(job_id), orphan_id)) is None and
                  db.get(RenderRequest, old_result_id) is None and
                  render_cleanup["failed"] >= 1 and render_cleanup["pruned"] >= 1,
                  "orphan render claims and expired result metadata must be cleaned")

        ratelimit.reset(f"render:{first}")
        accepted = post_render(one, "/api/clips/rerender-title", json=item)
        check(accepted.status_code == 202 and accepted.json().get("render_id"),
              f"перерисовка в сервисе обязана уходить в очередь: "
              f"{accepted.status_code} {accepted.text}")
        render_id = accepted.json().get("render_id", "")
        check(queue.render_queue().name == queue.RENDER_QUEUE
              and render_id in queue.render_queue().job_ids,
              "перерисовка встала не в свою очередь")
        from models import RunEditClaim
        with session_factory()() as db:
            claims = db.scalars(select(RunEditClaim).where(
                RunEditClaim.render_id == uuid.UUID(render_id))).all()
            check(len(claims) == 1 and str(claims[0].run_id) == job_id,
                  "принятая перерисовка должна удерживать прогон в PostgreSQL")
        blocked_delete = one.delete(f"/api/runs/{job_id}")
        check(blocked_delete.status_code == 409 and
              (blocked_delete.json().get("detail") or {}).get("code") == "render_pending",
              "ручное удаление должно учитывать долговечное удержание перерисовки")

        polled = one.get(f"/api/renders/{render_id}")
        check(polled.status_code == 200 and polled.json().get("status") == "queued",
              f"опрос своей перерисовки: {polled.status_code} {polled.text}")
        check(two.get(f"/api/renders/{render_id}").status_code == 404,
              "чужую перерисовку опрашивать нельзя: в итоге подписанные ссылки")
        check(one.get(f"/api/renders/{uuid.uuid4()}").status_code == 404,
              "несуществующая перерисовка обязана отвечать 404")

        with patch.object(bus, "raw_client", return_value=None):
            outage = one.get(f"/api/renders/{render_id}")
            check(outage.status_code == 503 and
                  outage.json().get("detail") == "render_queue_unavailable" and
                  outage.headers.get("Retry-After") == "30",
                  "потеря Redis во время опроса не должна выглядеть как исчезнувшая задача")
        from rq.job import Job as RQJob
        with TestClient(webapp.app, raise_server_exceptions=False) as outage_client:
            login(outage_client, "first@example.com")
            with patch.object(RQJob, "fetch",
                              side_effect=redis_lib.exceptions.ConnectionError("test outage")):
                outage = outage_client.get(f"/api/renders/{render_id}")
                check(outage.status_code == 503 and
                      outage.json().get("detail") == "render_queue_unavailable",
                      "ошибка чтения статуса из Redis должна быть временным отказом")
        recovered = one.get(f"/api/renders/{render_id}")
        check(recovered.status_code == 200 and recovered.json().get("status") == "queued",
              "после восстановления опрос должен снова найти принятую задачу")

        before = len(queue.render_queue().job_ids)
        batch = post_render(one, "/api/clips/rerender-title-batch", json={"items": [item, item]})
        check(batch.status_code == 202 and batch.json().get("render_id"),
              f"пакет — одна задача очереди: {batch.status_code} {batch.text}")
        check(len(queue.render_queue().job_ids) == before + 1,
              "пакет обязан ставиться одной задачей, а не задачей на клип")
        saturated = post_render(one, "/api/clips/rerender-title", json=item)
        check(saturated.status_code == 503 and
              saturated.json().get("detail") == "render_queue_full" and
              saturated.headers.get("Retry-After") == "120" and
              len(queue.render_queue().job_ids) == 2,
              "полная очередь перерисовок должна отказать без третьей задачи")
        try:
            queue.enqueue_framing_render({}, second)
            framing_full = False
        except queue.RenderQueueFull:
            framing_full = True
        check(framing_full, "кадрирование должно делить тот же предел очереди")
        queue.render_queue().remove(render_id)
        finish_synthetic_render([render_id])
        available_again = post_render(one, "/api/clips/rerender-title", json=item)
        check(available_again.status_code == 202 and
              len(queue.render_queue().job_ids) == 2,
              "после взятия задачи место освобождается, а отказ 503 не расходует часовой лимит")
        missing_key = f"render-refund-missing:{uuid.uuid4()}"
        ratelimit.refund(missing_key, "redis")
        check(not redis_lib.Redis.from_url(REDIS_URL).exists(missing_key),
              "возврат после истечения окна не должен создавать вечный отрицательный счётчик")
        settings.render_queue_max_waiting = previous_render_limit
        settings.render_queue_max_per_user = previous_per_user
        settings.renders_per_hour = previous_render_hour

        # Several API handlers can arrive together. Admission uses a shared
        # Redis lock, so they cannot all observe the same free slot.
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier
        queue.render_queue().empty()
        finish_synthetic_render()
        from jobs import rerender
        worker_render = queue.enqueue_render([item], first)
        with patch.object(rerender, "render_owner", return_value=object()), \
             patch.object(rerender, "attempt", return_value={"ok": True}):
            check(rerender.run_batch([item], first, worker_render)["results"] == [{"ok": True}],
                  "воркер должен выполнить принятую перерисовку")
        with session_factory()() as db:
            check(db.scalar(select(RunEditClaim.render_id).where(
                RunEditClaim.render_id == uuid.UUID(worker_render))) is None,
                "завершившийся воркер должен освободить удержание прогона")
        queue.render_queue().remove(worker_render)
        settings.render_queue_max_waiting = 1
        barrier = Barrier(4)
        def submit_concurrently(index):
            barrier.wait(timeout=5)
            try:
                # Capacity-only probe: the second user has no file in this
                # fixture; a real API request validates ownership first.
                return queue.enqueue_render([{"new_title": "test"}],
                                            first if index % 2 else second)
            except queue.RenderQueueFull:
                return None
        try:
            with ThreadPoolExecutor(max_workers=4) as pool:
                admitted = list(pool.map(submit_concurrently, range(4)))
            check(sum(value is not None for value in admitted) == 1 and
                  len(queue.render_queue().job_ids) == 1,
                  "одновременные запросы не должны переполнить очередь")
        finally:
            settings.render_queue_max_waiting = previous_render_limit

        queue.render_queue().empty()
        finish_synthetic_render()
        ratelimit.reset(f"render:{first}")
        settings.render_queue_max_waiting = 3
        settings.render_queue_max_per_user = 1
        settings.renders_per_hour = 2
        try:
            own_first = post_render(one, "/api/clips/rerender-title", json=item)
            own_again = post_render(one, "/api/clips/rerender-title", json=item)
            check(own_first.status_code == 202 and own_again.status_code == 503 and
                  own_again.json().get("detail") == "render_already_queued" and
                  own_again.headers.get("Retry-After") == "120",
                  "один аккаунт не должен занимать несколько мест ожидания")
            other_render = queue.enqueue_render([{"new_title": "test"}], second)
            check(other_render and len(queue.render_queue().job_ids) == 2,
                  "второй приглашённый сохраняет свободное место в очереди")
            if own_first.status_code == 202:
                queue.render_queue().remove(own_first.json()["render_id"])
                finish_synthetic_render([own_first.json()["render_id"]])
            own_retry = post_render(one, "/api/clips/rerender-title", json=item)
            check(own_retry.status_code == 202,
                  "после освобождения своего места повторная попытка проходит")
        finally:
            settings.render_queue_max_waiting = previous_render_limit
            settings.render_queue_max_per_user = previous_per_user
            settings.renders_per_hour = previous_render_hour

        # Перерисовка клипа ждёт в очереди — переключать его версию нельзя:
        # подмена главных файлов под прожигом путала бы итог.
        switched = one.post("/api/clips/switch-version",
                            json={"clip_url": item["clip_url"], "version_id": "v1"})
        check(switched.status_code == 409,
              f"версию клипа под перерисовкой переключать нельзя: "
              f"{switched.status_code} {switched.text}")

    # --- отмена в ту же секунду, когда воркер берёт задачу ------------------
    # Раньше обе стороны читали «queued» без блокировки: отмена писала
    # cancelled и стирала флаг, воркер поверх писал running — отменённый
    # прогон шёл дальше. Воркер держит строку (как runner.run_job), отмена
    # обязана его дождаться и пойти мягким путём.
    import threading
    racer = make_user("racer@example.com")
    with session_factory()() as db:
        race = Job(user_id=uuid.UUID(racer), status="queued", platform="twitch",
                   source_url="https://twitch.tv/videos/7", params={})
        db.add(race)
        db.commit()
        race_id = str(race.id)
    racer_user = type("Racer", (), {"id": uuid.UUID(racer)})()
    answer = {}
    with session_factory()() as worker_db:
        row = worker_db.get(Job, uuid.UUID(race_id), with_for_update=True)
        pressed = threading.Thread(
            target=lambda: answer.update(service.cancel(race_id, racer_user) or {}))
        pressed.start()
        pressed.join(1.0)
        check(pressed.is_alive(), "отмена обязана ждать воркера, взявшего задачу")
        row.status = "running"
        row.started_at = row.heartbeat_at = now()
        worker_db.commit()
    pressed.join(10)
    with session_factory()() as db:
        row = db.get(Job, uuid.UUID(race_id))
        check(row.status == "running",
              f"взятая воркером задача не должна перетираться отменой: {row.status}")
    check(answer.get("ok") is True, f"отмена обязана быть принята: {answer}")
    check(bus.is_cancelled(race_id), "флаг отмены обязан остаться для воркера")

    with session_factory()() as db:
        total = len(db.execute(select(Job)).scalars().all())
        # The M branch adds its own accepted run alongside P's recovery run.
        check(total == 7, f"задач в базе: {total}, ожидалось 7 после объединения сценариев")

    # Deletion and render admission share the owner row lock. Pause deletion
    # after it has the lock, then attempt to enqueue a render of that run.
    # The late render must not be accepted after the run is removed.
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    import time
    entered_delete, release_delete, started_enqueue = Event(), Event(), Event()
    original_touches = queue.render_touches
    queue.render_queue().empty()
    # The queue-capacity probes above deliberately remove RQ jobs without
    # executing their workers. Simulate their claim release before the next
    # test checks manual deletion of this run.
    from sqlalchemy import delete, update
    from models import RenderRequest
    with session_factory()() as db:
        db.execute(delete(RunEditClaim).where(RunEditClaim.run_id == uuid.UUID(job_id)))
        db.execute(update(RenderRequest).where(
            RenderRequest.user_id == uuid.UUID(first),
            RenderRequest.status.in_(("pending", "queued", "running"))
        ).values(status="done", result={"results": []}))
        db.commit()
    def pause_touches(*args):
        entered_delete.set()
        release_delete.wait(timeout=5)
        return original_touches(*args)
    queue.render_touches = pause_touches
    try:
        with TestClient(webapp.app) as deleting_client, ThreadPoolExecutor(max_workers=2) as pool:
            login(deleting_client, "first@example.com")
            deletion = pool.submit(deleting_client.delete, f"/api/runs/{job_id}")
            check(entered_delete.wait(timeout=5),
                  "удаление не дошло до проверки RQ под блокировкой аккаунта")
            def enqueue_during_delete():
                started_enqueue.set()
                try:
                    queue.enqueue_render([item], first)
                except queue.RenderTargetDeleted:
                    return "deleted"
                return "accepted"
            late_render = pool.submit(enqueue_during_delete)
            started_enqueue.wait(timeout=5)
            time.sleep(0.1)
            check(not late_render.done(),
                  "новая перерисовка прошла, пока удаление держало блокировку")
            release_delete.set()
            check(deletion.result(timeout=10).status_code == 204,
                  "удаление прогона должно завершиться после проверки RQ")
            check(late_render.result(timeout=10) == "deleted",
                  "после удаления нельзя принять перерисовку старого файла")
    finally:
        release_delete.set()
        queue.render_touches = original_touches

    # Сбой загрузки оставляет запись для уборки, но скрывает клип от человека.
    if recovered_id:
        from unittest.mock import patch
        from jobs import quota, runner

        partial = {"clips": [{"clip": "ready.mp4", "url": f"/files/{recovered_id}/ready.mp4",
                              "files": {"horizontal": "stored-ready"}}]}
        failure = runner.IncompleteUpload(partial, 1, ["missing.mp4: upload failed"])
        output_dir = runner.job_output_dir(recovered_id)
        rendered.append(output_dir)
        os.makedirs(output_dir, exist_ok=True)
        with open(os.path.join(output_dir, "ready.mp4"), "wb") as handle:
            handle.write(b"partial clip")
        quota.reserve(recovered_id, second, 60, payload)
        with patch.object(runner, "_run_pipeline", side_effect=failure), \
             patch.object(runner, "_facts", return_value={}):
            runner.run_job(recovered_id)
        with session_factory()() as db:
            row = db.get(Job, uuid.UUID(recovered_id))
            check(row.status == "error" and row.error_kind == "IncompleteUpload",
                  "частичная загрузка не должна выглядеть завершённой задачей")
            check(len((row.result or {}).get("clips") or []) == 1,
                  "запись клипа остаётся для штатной уборки")
            from models import UsageEvent
            usage = db.execute(select(UsageEvent).where(
                UsageEvent.job_id == uuid.UUID(recovered_id))).scalars().first()
            check(usage is not None and usage.kind == "released",
                  "ошибка возвращает резерв минут")
            from models import ClipEvent, ClipRating
            media = Clip(job_id=row.id, user_id=row.user_id, kind="horizontal",
                         storage_key=f"users/{second}/runs/{recovered_id}/ready.mp4",
                         bytes=12, expires_at=now() + timedelta(days=1))
            db.add(media)
            db.flush()
            row.result = {**row.result, "clips": [{**row.result["clips"][0],
                           "files": {"horizontal": str(media.id)}}]}
            db.add(ClipRating(user_id=row.user_id, job_id=row.id, clip_key="ready.mp4",
                              grade=2, moment={"run": {"params": {}}}))
            db.add(ClipEvent(user_id=row.user_id, job_id=row.id, clip_key="ready.mp4",
                             kind="download", moment={"run": {"params": {}}}))
            orphan_id = uuid.uuid4()
            db.add(ClipRating(user_id=row.user_id, job_id=orphan_id, clip_key="archived.mp4",
                              grade=2, moment={"run": {"params": {}}}))
            db.commit()
            media_id = str(media.id)
        from jobs import beta_export, links, rerender
        with session_factory()() as db:
            check(not links._clip_rows(db, [media_id], second),
                  "новую подписанную ссылку на ошибочный клип не выписать")
        check(all(str(item["job_id"]) != recovered_id for group in beta_export.load_beta()[:2]
                  for item in group),
              "ошибочный клип не входит в обучение и сигналы скачивания")
        check(any(item["job_id"] == orphan_id for item in beta_export.load_beta()[0]),
              "оценка удалённого успешного прогона остаётся в обучении")
        with TestClient(webapp.app) as invited:
            login(invited, "second@example.com")
            state = invited.get(f"/api/jobs/{recovered_id}").json()
            check(state["status"] == "error" and state["clips"] == []
                  and not state.get("partial"),
                  "ошибочный прогон виден без клипов и признака частичного успеха")
            runs = invited.get("/api/runs").json()["runs"]
            run = next(item for item in runs if item["runId"] == recovered_id)
            check(run["clips"] == [] and run["errorMessage"],
                  "история сохраняет ошибку, но скрывает клипы")
            check(invited.get(f"/api/runs/{recovered_id}").json()["clips"] == [],
                  "один прогон истории не отдаёт клипы")
            check(invited.get(f"/files/{recovered_id}/ready.mp4").status_code == 404,
                  "локальный файл ошибочного прогона закрыт")
            check(invited.delete(f"/api/jobs/{recovered_id}/clips/ready.mp4").status_code == 404,
                  "операция над скрытым клипом отвечает как чужой")
            check(invited.get(f"/api/jobs/{recovered_id}/moments").status_code == 404,
                  "пул моментов ошибочного прогона закрыт")
            check(invited.post(f"/api/jobs/{recovered_id}/clips", json={"count": 1}).status_code == 404,
                  "дорезка ошибочного прогона закрыта")
            check(invited.post(f"/api/jobs/{recovered_id}/clips/ready.mp4/replace",
                               json={}).status_code == 404,
                  "замена ошибочного клипа закрыта")
            check(invited.get("/api/clips/source", params={
                "clip": f"/files/{recovered_id}/ready.mp4"}).status_code == 404,
                  "исходник ошибочного клипа закрыт")
            check(invited.put(f"/api/runs/{recovered_id}/clips/ready.mp4/favorite",
                              json={"favorite": True}).status_code == 404,
                  "звезду скрытому клипу поставить нельзя")
            check(invited.put(f"/api/runs/{recovered_id}/clips/ready.mp4/rating",
                              json={"grade": 2}).status_code == 404,
                  "оценка скрытого клипа недоступна")
        try:
            rerender._find_clip(f"/files/{recovered_id}/ready.mp4",
                                type("UserRef", (), {"id": uuid.UUID(second)})())
            check(False, "ошибочный клип нельзя перерисовать")
        except rerender.RerenderError as exc:
            check(exc.status == 404, "перерисовка скрытого клипа отвечает 404")
        for terminal in ("done", "cancelled"):
            with session_factory()() as db:
                db.get(Job, uuid.UUID(recovered_id)).status = terminal
                db.commit()
            with TestClient(webapp.app) as invited:
                login(invited, "second@example.com")
                check(len(invited.get(f"/api/jobs/{recovered_id}").json()["clips"]) == 1,
                      f"{terminal} по-прежнему показывает готовый клип")
                check(invited.get(f"/files/{recovered_id}/ready.mp4").status_code == 200,
                      f"{terminal} по-прежнему отдаёт файл")
        with session_factory()() as db:
            db.get(Job, uuid.UUID(recovered_id)).status = "error"
            db.commit()
        with TestClient(webapp.app) as invited:
            login(invited, "second@example.com")
            check(invited.delete(f"/api/runs/{recovered_id}").status_code == 204,
                  "ошибочный прогон можно удалить из истории")
        check(all(str(item["job_id"]) != recovered_id for group in beta_export.load_beta()[:2]
                  for item in group),
              "после удаления ошибочного прогона его оценки не становятся сиротами обучения")

        # Pipeline может закончиться без единого файла: пустые кандидаты и
        # несработавшая нарезка — два разных объяснения для пользователя.
        for pipeline_status, reason in (("empty", "NoMoments"),
                                        ("ok", "NoClipsProduced")):
            with TestClient(webapp.app) as invited:
                login(invited, "second@example.com")
                created = invited.post("/api/jobs", json=payload)
                check(created.status_code == 202,
                      f"повторный запуск после ошибки: {created.status_code} {created.text}")
                if created.status_code != 202:
                    continue
                empty_id = created.json()["job_id"]
                quota.reserve(empty_id, second, 60, payload)
                rendered.append(runner.job_output_dir(empty_id))
                result = {"clips": [], "status": pipeline_status,
                          "output_dir": runner.job_output_dir(empty_id)}
                with patch.object(runner, "_run_pipeline", return_value=result), \
                     patch.object(runner, "_facts", return_value={}):
                    runner.run_job(empty_id)
                state = invited.get(f"/api/jobs/{empty_id}").json()
                check(state["status"] == "error" and state["error"],
                      f"ноль клипов ({pipeline_status}) должен объясняться как ошибка")
                with session_factory()() as db:
                    from models import UsageEvent
                    usage = db.execute(select(UsageEvent).where(
                        UsageEvent.job_id == uuid.UUID(empty_id))).scalars().first()
                    row = db.get(Job, uuid.UUID(empty_id))
                    check(row.error_kind == reason,
                          f"неверная причина нулевого результата: {row.error_kind}")
                    check(usage is not None and usage.kind == "released",
                          "за нулевой результат нельзя списывать минуты")

        with TestClient(webapp.app) as invited:
            login(invited, "second@example.com")
            created = invited.post("/api/jobs", json=payload)
            check(created.status_code == 202,
                  f"запуск для проверки недоступной квоты: {created.status_code} {created.text}")
            if created.status_code == 202:
                outage_id = created.json()["job_id"]
                rendered.append(runner.job_output_dir(outage_id))

                def needs_quota(*_args):
                    import progress
                    progress.set_vod("Запись", 3600)
                    progress.check_cancelled()
                    raise AssertionError("нарезка не должна начаться без резерва")

                from jobs import quota
                with patch.object(runner, "_run_pipeline", side_effect=needs_quota), \
                     patch.object(quota, "reserve",
                                  side_effect=RuntimeError("private database detail")), \
                     patch.object(runner, "_facts", return_value={}):
                    runner.run_job(outage_id)
                state = invited.get(f"/api/jobs/{outage_id}").json()
                with session_factory()() as db:
                    row = db.get(Job, uuid.UUID(outage_id))
                    check(row.status == "error" and row.error_kind == "QuotaUnavailable",
                          "сбой резерва не остановил задание с правильной причиной")
                check("private database detail" not in str(state),
                      "техническая причина сбоя квоты не должна попасть в ответ или журнал пользователя")

        # The queue may wait while other work fills the disk. The worker must
        # recheck capacity and skip the pipeline even after API admission.
        with TestClient(webapp.app) as invited:
            login(invited, "second@example.com")
            created = invited.post("/api/jobs", json=payload)
            check(created.status_code == 202,
                  f"запуск для проверки места: {created.status_code} {created.text}")
            if created.status_code == 202:
                low_id = created.json()["job_id"]
                rendered.append(runner.job_output_dir(low_id))
                from disk_capacity import DiskCapacityError
                with patch.object(runner, "require_free_disk",
                                  side_effect=DiskCapacityError("output", 1, 0)), \
                     patch.object(runner, "_run_pipeline") as pipeline:
                    runner.run_job(low_id)
                pipeline.assert_not_called()
                with session_factory()() as db:
                    row = db.get(Job, uuid.UUID(low_id))
                    check(row.status == "error" and row.error_kind == "DiskCapacityError",
                          "воркер должен отказать до скачивания при малом месте")

        # An unavailable output mount can fail before the pipeline starts.
        # The worker must still finish the job and release its quota hold.
        with TestClient(webapp.app) as invited:
            login(invited, "second@example.com")
            created = invited.post("/api/jobs", json=payload)
            check(created.status_code == 202,
                  f"запуск для проверки папки результата: {created.status_code} {created.text}")
            if created.status_code == 202:
                missing_dir_id = created.json()["job_id"]
                quota.reserve(missing_dir_id, second, 60, payload)
                with patch.object(runner, "job_output_dir",
                                  side_effect=OSError("output volume unavailable")), \
                     patch.object(runner, "_run_pipeline") as pipeline:
                    runner.run_job(missing_dir_id)
                pipeline.assert_not_called()
                with session_factory()() as db:
                    row = db.get(Job, uuid.UUID(missing_dir_id))
                    check(row.status == "error" and row.error_kind == "OSError",
                          "сбой создания папки оставил прогон активным")
                    from models import UsageEvent
                    hold = db.execute(select(UsageEvent).where(
                        UsageEvent.job_id == uuid.UUID(missing_dir_id))).scalars().first()
                    check(hold is not None and hold.kind == "released",
                          "сбой создания папки не снял резерв минут")

        # A completed render must survive a brief Postgres outage precisely
        # when its terminal result is written. Keep the worker witness live
        # until the retry commits, then settle the reserved minutes.
        for committed_before_reply_loss in (False, True):
            with TestClient(webapp.app) as invited:
                login(invited, "second@example.com")
                created = invited.post("/api/jobs", json=payload)
                check(created.status_code == 202,
                      f"запуск для проверки финальной записи: {created.status_code} {created.text}")
                if created.status_code != 202:
                    continue
                finish_id = created.json()["job_id"]
                quota.reserve(finish_id, second, 60, payload)
                from sqlalchemy.exc import OperationalError
                real_finish = runner._finish
                stop_events, attempts = [], []

                def observe_supervisor(_job_id, stop):
                    stop_events.append(stop)
                    stop.wait(timeout=10)

                def transient_finish(*args, **kwargs):
                    attempts.append(stop_events[0].is_set() if stop_events else None)
                    if len(attempts) == 1:
                        if committed_before_reply_loss:
                            real_finish(*args, **kwargs)
                        raise OperationalError("UPDATE jobs", {}, OSError("db unavailable"))
                    return real_finish(*args, **kwargs)

                completed = {"clips": [{"clip": "ready.mp4", "title": "Ready"}],
                             "status": "ok"}
                with patch.object(runner, "_supervisor", side_effect=observe_supervisor), \
                     patch.object(runner, "_run_pipeline", return_value=completed), \
                     patch.object(runner, "_finish", side_effect=transient_finish), \
                     patch.object(runner, "_facts", return_value={}):
                    runner.run_job(finish_id)
                with session_factory()() as db:
                    row = db.get(Job, uuid.UUID(finish_id))
                    usage = db.execute(select(UsageEvent).where(
                        UsageEvent.job_id == uuid.UUID(finish_id))).scalars().first()
                    check(row.status == "done" and
                          (row.result or {}).get("clips") == completed["clips"],
                          "краткий отказ БД потерял готовый результат")
                    check(usage is not None and usage.kind == "final",
                          "после восстановления БД не учтены минуты")
                check(attempts == [False, False],
                      f"воркер прекратил отмечаться живым до финальной записи: {attempts}")

        # Redis can disappear between the availability check and RQ enqueue.
        # The failed attempt must not strand the user's only active job.
        with TestClient(webapp.app, raise_server_exceptions=False) as invited:
            login(invited, "second@example.com")
            with patch.object(queue, "enqueue", side_effect=ConnectionError("private redis detail")):
                failed = invited.post("/api/jobs", json=payload)
            check(failed.status_code == 503,
                  f"сбой Redis при постановке должен дать 503: {failed.status_code}")
            check("private redis detail" not in failed.text,
                  "детали Redis не должны попадать в ответ")
            with session_factory()() as db:
                latest = db.execute(select(Job).where(Job.user_id == uuid.UUID(second))
                                    .order_by(Job.queued_at.desc())).scalars().first()
                check(latest is not None and latest.status == "error"
                      and latest.error_kind == "QueueUnavailable",
                      "сбой Redis оставил задание активным в базе")
                check(latest is not None and latest.finished_at is not None,
                      "отказ постановки должен иметь время завершения для очистки истории")
                failed_id = str(latest.id) if latest is not None else None
            if failed_id:
                with patch.object(runner, "_run_pipeline") as pipeline:
                    runner.run_job(failed_id)
                pipeline.assert_not_called()
            retried = invited.post("/api/jobs", json=payload)
            check(retried.status_code == 202,
                  f"после восстановления очереди запуск должен работать: {retried.status_code}")
            if retried.status_code == 202:
                invited.post(f"/api/jobs/{retried.json()['job_id']}/cancel")

            def accepted_without_reply(job_id):
                with session_factory()() as db:
                    row = db.get(Job, uuid.UUID(str(job_id)))
                    row.status = "running"
                    db.commit()
                raise ConnectionError("reply lost after worker pickup")

            with patch.object(queue, "enqueue", side_effect=accepted_without_reply):
                uncertain = invited.post("/api/jobs", json=payload)
            check(uncertain.status_code == 202,
                  "если воркер уже взял задание, потерянный ответ Redis не должен закрывать его")
            if uncertain.status_code == 202:
                with session_factory()() as db:
                    row = db.get(Job, uuid.UUID(uncertain.json()["job_id"]))
                    check(row.status == "running", "принятый воркером прогон должен остаться активным")

        # A 503 after the DB commit is not an accepted launch. Retrying the
        # same key must enqueue a fresh job and refund the failed admission.
        failed_owner = make_user("idemp-enqueue-failed@example.com")
        with TestClient(webapp.app) as invited:
            login(invited, "idemp-enqueue-failed@example.com")
            key = f"failed-enqueue-{uuid.uuid4().hex}"
            prior_limit = settings.job_starts_per_minute
            settings.job_starts_per_minute = 1
            try:
                with patch.object(queue, "enqueue", side_effect=ConnectionError("redis down")):
                    failed = invited.post("/api/jobs", json=payload,
                                          headers={"Idempotency-Key": key})
                check(failed.status_code == 503,
                      f"сбой постановки с ключом должен дать 503: {failed.status_code}")
                with session_factory()() as db:
                    old = db.execute(select(Job).where(
                        Job.user_id == uuid.UUID(failed_owner))).scalar_one()
                    failed_id = str(old.id)
                    check(old.status == "error" and old.error_kind == "QueueUnavailable",
                          "непоставленное задание должно завершиться с QueueUnavailable")
                    check(old.finished_at is not None,
                          "непоставленное задание должно истекать по сроку истории")
                retried = invited.post("/api/jobs", json=payload,
                                       headers={"Idempotency-Key": key})
                check(retried.status_code == 202
                      and retried.json().get("job_id") != failed_id,
                      "тот же ключ после 503 должен создать новый прогон даже при лимите 1/мин")
                if retried.status_code == 202:
                    fresh_id = retried.json()["job_id"]
                    replay = invited.post("/api/jobs", json=payload,
                                          headers={"Idempotency-Key": key})
                    check(replay.status_code == 202
                          and replay.json().get("job_id") == fresh_id,
                          "повтор успешного запуска должен вернуть новый принятый прогон")
                    with session_factory()() as db:
                        old = db.get(Job, uuid.UUID(failed_id))
                        check(old.idempotency_key_hash is None,
                              "ключ ошибочного прогона должен освободиться для повтора")
                    invited.post(f"/api/jobs/{fresh_id}/cancel")
            finally:
                settings.job_starts_per_minute = prior_limit

        # Pilot allows only one start per minute. Retrying a lost HTTP reply
        # with the same key is a lookup, not another GPU start or rate-limit hit.
        make_user("idemp@example.com")
        with TestClient(webapp.app) as invited:
            login(invited, "idemp@example.com")
            prior_limit = settings.job_starts_per_minute
            settings.job_starts_per_minute = 1
            try:
                key = f"pilot-{uuid.uuid4().hex}"
                first_try = invited.post("/api/jobs", json=payload,
                                         headers={"Idempotency-Key": key})
                check(first_try.status_code == 202,
                      f"первый запуск с ключом: {first_try.status_code}")
                if first_try.status_code == 202:
                    same = invited.post("/api/jobs", json=payload,
                                        headers={"Idempotency-Key": key})
                    check(same.status_code == 202
                          and same.json()["job_id"] == first_try.json()["job_id"],
                          f"повтор того же запуска при лимите 1/мин: {same.status_code}")
                    settings.pilot_paused = True
                    try:
                        paused_retry = invited.post("/api/jobs", json=payload,
                                                   headers={"Idempotency-Key": key})
                        check(paused_retry.status_code == 202
                              and paused_retry.json()["job_id"] == first_try.json()["job_id"],
                              "пауза пилота не должна прятать уже принятый запуск")
                    finally:
                        settings.pilot_paused = False
                    different = invited.post("/api/jobs", json={**payload, "top": 2},
                                             headers={"Idempotency-Key": key})
                    check(different.status_code == 409
                          and different.json().get("detail") == "idempotency_conflict",
                          "тот же ключ с другими параметрами должен отвечать 409")
            finally:
                settings.job_starts_per_minute = prior_limit

        # The DB commit can survive a lost API reply even when its Redis
        # idempotency write does not. A finished first job must still be the
        # answer to the same key; otherwise the retry starts a second GPU run.
        import hashlib
        owner_id = make_user("idemp-lost-reply@example.com")
        with TestClient(webapp.app) as invited:
            login(invited, "idemp-lost-reply@example.com")
            key = f"lost-reply-{uuid.uuid4().hex}"
            first_try = invited.post("/api/jobs", json=payload,
                                     headers={"Idempotency-Key": key})
            check(first_try.status_code == 202, "первый запуск перед потерей Redis-ключа")
            if first_try.status_code == 202:
                job_id = first_try.json()["job_id"]
                key_hash = hashlib.sha256(key.encode("utf-8")).hexdigest()
                bus.raw_client().delete(f"idempotency:job:{owner_id}:{key_hash}")
                with session_factory()() as db:
                    row = db.get(Job, uuid.UUID(job_id))
                    row.status = "done"
                    row.finished_at = now()
                    db.commit()
                queued_before_retry = len(enqueued)
                settings.pilot_paused = True
                try:
                    with patch.object(queue, "available", return_value=False):
                        retry = invited.post("/api/jobs", json=payload,
                                             headers={"Idempotency-Key": key})
                finally:
                    settings.pilot_paused = False
                check(retry.status_code == 202 and retry.json().get("job_id") == job_id,
                      "потерянный Redis-ключ и пауза не должны создавать второй прогон")
                with session_factory()() as db:
                    count = db.scalar(select(func.count()).select_from(Job).where(
                        Job.user_id == uuid.UUID(owner_id)))
                check(count == 1 and len(enqueued) == queued_before_retry,
                      "повтор с тем же ключом не должен создавать или ставить вторую задачу")
                different = invited.post("/api/jobs", json={**payload, "top": 2},
                                         headers={"Idempotency-Key": key})
                check(different.status_code == 409
                      and different.json().get("detail") == "idempotency_conflict",
                      "Postgres должен отвергать тот же ключ с другим запросом")
                with session_factory()() as db:
                    row = db.get(Job, uuid.UUID(job_id))
                    row.idempotency_expires_at = now() - timedelta(seconds=1)
                    db.commit()
                new_launch = invited.post("/api/jobs", json=payload,
                                          headers={"Idempotency-Key": key})
                check(new_launch.status_code == 202
                      and new_launch.json().get("job_id") != job_id,
                      "через 24 часа ключ можно использовать для нового прогона")
                with session_factory()() as db:
                    old = db.get(Job, uuid.UUID(job_id))
                    check(old.idempotency_key_hash is None,
                          "истёкший hash ключа нужно убрать из старой истории")

        # Both API processes can miss the early read. The owner lock and the
        # unique DB key must then make the second request a replay, not a 429
        # or another job, even with a one-start-per-minute pilot limit.
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier
        make_user("idemp-race@example.com")
        with TestClient(webapp.app) as first_client, TestClient(webapp.app) as second_client:
            login(first_client, "idemp-race@example.com")
            login(second_client, "idemp-race@example.com")
            race_key = f"race-{uuid.uuid4().hex}"
            barrier = Barrier(2)
            original_lookup = store.idempotent_job

            def racing_lookup(user, key_hash, request_hash):
                result = original_lookup(user, key_hash, request_hash)
                barrier.wait(timeout=10)
                return result

            prior_limit = settings.job_starts_per_minute
            settings.job_starts_per_minute = 1
            try:
                with patch.object(store, "idempotent_job", side_effect=racing_lookup):
                    with ThreadPoolExecutor(max_workers=2) as pool:
                        left = pool.submit(first_client.post, "/api/jobs", json=payload,
                                           headers={"Idempotency-Key": race_key})
                        right = pool.submit(second_client.post, "/api/jobs", json=payload,
                                            headers={"Idempotency-Key": race_key})
                        results = [left.result(timeout=15), right.result(timeout=15)]
                check(all(result.status_code == 202 for result in results)
                      and results[0].json().get("job_id") == results[1].json().get("job_id"),
                      f"одновременный повтор ключа должен вернуть одно задание: "
                      f"{[result.status_code for result in results]}")
            finally:
                settings.job_starts_per_minute = prior_limit

        # A Redis data loss can leave a durable queued DB row without its RQ
        # job. Wait through a short outage, then free the account to retry.
        make_user("lost-queue@example.com")
        with TestClient(webapp.app) as invited:
            login(invited, "lost-queue@example.com")
            accepted = invited.post("/api/jobs", json=payload)
            check(accepted.status_code == 202, "проверка потерянной очереди: задача принята")
            if accepted.status_code == 202:
                lost_id = accepted.json()["job_id"]
                with session_factory()() as db:
                    row = db.get(Job, uuid.UUID(lost_id))
                    row.queued_at = now() - timedelta(minutes=4)
                    db.commit()
                with patch.object(bus, "raw_client", return_value=None):
                    with session_factory()() as db:
                        service.sweep_stale(db)
                        check(db.get(Job, uuid.UUID(lost_id)).status == "queued",
                              "при недоступном Redis ожидающую задачу нельзя объявлять потерянной")
                with session_factory()() as db:
                    service.sweep_stale(db)
                    row = db.get(Job, uuid.UUID(lost_id))
                    check(row.status == "error" and row.error_kind == "QueueLost",
                          "после потери записи RQ старый queued-прогон должен освободить аккаунт")
                visible = invited.get(f"/api/jobs/{lost_id}")
                check(visible.status_code == 200 and
                      visible.json().get("error_code") == "queue_lost",
                      "пользователь должен получить переводимый код потерянной очереди")
                retry = invited.post("/api/jobs", json=payload)
                check(retry.status_code == 202,
                      "после очистки потерянной очереди человек должен повторить прогон")
                if retry.status_code == 202:
                    invited.post(f"/api/jobs/{retry.json()['job_id']}/cancel")

        make_user("waiting-queue@example.com")
        with TestClient(webapp.app) as invited:
            login(invited, "waiting-queue@example.com")
            accepted = invited.post("/api/jobs", json=payload)
            check(accepted.status_code == 202, "проверка живой очереди: задача принята")
            if accepted.status_code == 202:
                waiting_id = accepted.json()["job_id"]
                queue.queue().enqueue("jobs.runner.run_job", waiting_id, job_id=waiting_id)
                with session_factory()() as db:
                    row = db.get(Job, uuid.UUID(waiting_id))
                    row.queued_at = now() - timedelta(minutes=4)
                    db.commit()
                with session_factory()() as db:
                    service.sweep_stale(db)
                    check(db.get(Job, uuid.UUID(waiting_id)).status == "queued",
                          "долгое ожидание в живой RQ не должно выглядеть потерей задания")

        # An edit is a separate RQ job, not a row in Job. Account deletion
        # must wait for it instead of returning success while GPU work remains.
        queue.render_queue().empty()
        deleting_id = make_user("render-delete@example.com")
        with TestClient(webapp.app) as deleting:
            login(deleting, "render-delete@example.com")
            pending_render = queue.enqueue_render([{"new_title": "test"}], deleting_id)
            refused = deleting.post("/api/auth/account/delete",
                                   json={"password": "dlinnyiparol"})
            check(refused.status_code == 409 and
                  refused.json().get("detail") == "active_job",
                  "удаление аккаунта обязано ждать своей перерисовки в RQ")
            queue.render_queue().remove(pending_render)
            refused_pending = deleting.post("/api/auth/account/delete",
                                           json={"password": "dlinnyiparol"})
            check(refused_pending.status_code == 409 and
                  refused_pending.json().get("detail") == "active_job",
                  "PostgreSQL admission must block deletion after a lost RQ entry")
            finish_synthetic_render([pending_render])
            from rq.job import JobStatus
            from rq.registry import StartedJobRegistry
            running_id = queue.enqueue_render([{"new_title": "test"}], deleting_id)
            running_job = RQJob.fetch(running_id, connection=queue.render_queue().connection)
            queue.render_queue().remove(running_id)
            running_job.set_status(JobStatus.STARTED)
            registry = StartedJobRegistry(queue.RENDER_QUEUE,
                                          connection=queue.render_queue().connection)
            import time
            execution_key = f"{running_id}:{uuid.uuid4()}"
            registry.connection.zadd(registry.key, {execution_key: time.time() + 30})
            refused_running = deleting.post("/api/auth/account/delete",
                                           json={"password": "dlinnyiparol"})
            check(refused_running.status_code == 409,
                  "удаление аккаунта обязано ждать уже выполняемую перерисовку")
            registry.connection.zrem(registry.key, execution_key)
            running_job.set_status(JobStatus.FINISHED)
            # These RQ jobs are synthetic: their worker did not run to mark
            # the durable admission terminal. Simulate that completion too.
            from models import RenderRequest
            from sqlalchemy import update
            with session_factory()() as db:
                db.execute(update(RenderRequest).where(
                    RenderRequest.user_id == uuid.UUID(deleting_id),
                    RenderRequest.status.in_(("pending", "queued", "running"))
                ).values(status="done", result={"results": []}))
                db.commit()
            with patch.object(queue, "render_queue", return_value=None):
                outage = deleting.post("/api/auth/account/delete",
                                       json={"password": "dlinnyiparol"})
                check(outage.status_code == 503,
                      "при недоступной очереди нельзя подтвердить безопасное удаление")
            removed = deleting.post("/api/auth/account/delete",
                                    json={"password": "dlinnyiparol"})
            check(removed.status_code == 204,
                  "после завершения перерисовки аккаунт должен удаляться")
            with session_factory()() as db:
                check(db.execute(select(RenderRequest.id).where(
                    RenderRequest.user_id == uuid.UUID(deleting_id))).first() is None,
                    "удаление аккаунта должно убрать сохранённые параметры и результаты render")
            from jobs import rerender, rerender_framing
            with patch.object(rerender, "attempt") as late_title, \
                 patch.object(rerender_framing, "render_framing") as late_framing:
                try:
                    rerender.run_batch([{"new_title": "test"}], deleting_id)
                except rerender.RerenderError:
                    pass
                rerender_framing.run_framing({"mode": "blur"}, deleting_id)
                check(not late_title.called and not late_framing.called,
                      "запоздалый RQ-воркер не должен писать файлы удалённого аккаунта")
            try:
                queue.enqueue_render([{"new_title": "test"}], deleting_id)
                admitted_after_delete = True
            except queue.RenderOwnerDeleted:
                admitted_after_delete = False
            check(not admitted_after_delete,
                  "запоздалый API-запрос не должен поставить перерисовку удалённого аккаунта")

        # Hold deletion after it locks User, before it reads RQ. A concurrent
        # render admission must wait for the commit and then see the tombstone.
        race_id = make_user("render-delete-race@example.com")
        with TestClient(webapp.app) as racing:
            login(racing, "render-delete-race@example.com")
            from concurrent.futures import TimeoutError as FutureTimeout
            from threading import Event
            checking, release = Event(), Event()
            original_check = queue.has_active_render
            def pause_check(user_id):
                if str(user_id) == race_id:
                    checking.set()
                    if not release.wait(5):
                        raise RuntimeError("deletion race test timed out")
                return original_check(user_id)
            with patch.object(queue, "has_active_render", side_effect=pause_check):
                with ThreadPoolExecutor(max_workers=2) as pool:
                    deleting_future = pool.submit(
                        racing.post, "/api/auth/account/delete",
                        json={"password": "dlinnyiparol"})
                    reached = checking.wait(5)
                    check(reached, "удаление не дошло до проверки RQ")
                    if reached:
                        admitting_future = pool.submit(
                            queue.enqueue_render, [{"new_title": "test"}], race_id)
                        try:
                            admitting_future.result(timeout=0.25)
                            check(False, "постановка обошла блокировку удаляемого аккаунта")
                        except FutureTimeout:
                            pass
                        except queue.RenderOwnerDeleted:
                            check(False, "постановка увидела удаление до его завершения")
                    release.set()
                    deleted = deleting_future.result(timeout=5)
                    check(deleted.status_code == 204,
                          "удаление должно завершиться после проверки очереди")
                    if reached:
                        try:
                            admitting_future.result(timeout=5)
                            check(False, "после удаления нельзя принять параллельную перерисовку")
                        except queue.RenderOwnerDeleted:
                            pass


rendered = []

try:
    run()
finally:
    import shutil
    for path in rendered:
        shutil.rmtree(path, ignore_errors=True)
    try:
        import db as db_module
        db_module.reset()
    except Exception:
        pass
    try:
        redis_lib.Redis.from_url(REDIS_URL).flushdb()
    except Exception:
        pass
    with admin_engine.connect() as connection:
        connection.execute(text(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
            f"WHERE datname = '{temp_name}'"))
        connection.execute(text(f'DROP DATABASE IF EXISTS "{temp_name}"'))
    admin_engine.dispose()

if failures:
    print("ПРОВАЛЫ:")
    for line in failures:
        print(" -", line)
    sys.exit(1)

print("очередь: постановка, владелец, журнал кусками, отмена и уборка работают")
