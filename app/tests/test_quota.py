"""Квоты: резерв, списание, возврат при аварии, отказы тарифа, граница месяца.

Тест работает на СВОЕЙ базе, которую создаёт и удаляет сам. Пайплайн не
запускается: очередь подменена на «принял и молчу», а воркер представлен теми
вызовами, которые он делает сам, — резервом при известной длительности и
итогом по окончании.

Пропускается без PEAKCLIP_DATABASE_URL.

    py tests/test_quota.py
"""
import os
import subprocess
import sys
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from threading import Barrier
from types import SimpleNamespace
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
temp_name = f"peakclip_quotatest_{uuid.uuid4().hex[:8]}"
temp_url = source.set(database=temp_name).render_as_string(hide_password=False)
admin_engine = create_engine(source.set(database="postgres"), isolation_level="AUTOCOMMIT")
with admin_engine.connect() as connection:
    connection.execute(text(f'CREATE DATABASE "{temp_name}"'))

os.environ.update({
    "PEAKCLIP_DATABASE_URL": temp_url,
    "PEAKCLIP_LAB": "false",
    "PEAKCLIP_MAIL_BACKEND": "log",
    "PEAKCLIP_CORS_ORIGINS": "http://testserver",
    # Этот тест проверяет квоты, а не часовой/минутный лимитер API.
    "PEAKCLIP_JOB_STARTS_PER_HOUR": "100",
    "PEAKCLIP_JOB_STARTS_PER_MINUTE": "100",
    # Хранилище и очередь здесь подменены; Redis нужен для лимитов HTTP-запросов.
    "PEAKCLIP_STORAGE_BUCKET": "",
    "PEAKCLIP_REDIS_URL": os.environ.get("PEAKCLIP_REDIS_URL", ""),
})

failures = []

HOUR = 3600


def check(condition, message):
    if not condition:
        failures.append(message)
    return condition


def run():
    migrate = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"], cwd=APP,
        env=dict(os.environ, PYTHONIOENCODING="utf-8"),
        capture_output=True, text=True, encoding="utf-8", errors="replace")
    if not check(migrate.returncode == 0, f"схема не накатилась:\n{migrate.stderr}"):
        return

    from fastapi.testclient import TestClient

    import app as webapp
    from api.routers import public
    from auth import passwords
    from auth.sessions import now
    from db import session_factory
    from jobs import queue, quota, sweeper, uploads
    from models import Job, Plan, UsageEvent, User
    from sqlalchemy import select

    # Пайплайн не запускаем: очередь принимает задачу и молчит.
    queue.enqueue = lambda job_id: True
    queue.available = lambda: True
    public.missing_tools = lambda: []  # This test never runs a media pipeline.

    # Этот набор проверяет арифметику старого общего тарифа 300/180/5/1080.
    # Пилотные 120/60/3/720 проверяет test_invited_pilot_flow.py. Явная
    # фикстура не зависит от того, какой план дала последняя миграция.
    with session_factory()() as db:
        free = db.get(Plan, "free")
        free.monthly_minutes = 300
        free.max_vod_minutes = 180
        free.max_clips = 5
        free.max_height = 1080
        db.commit()

    def make_user(email, plan="free"):
        with session_factory()() as db:
            user = User(email=email, password_hash=passwords.hash_password("dlinnyiparol"),
                        display_name=email.split("@")[0], email_verified_at=now(),
                        accepted_terms_at=now(), plan=plan)
            db.add(user)
            db.commit()
            return user.id

    # Статус по умолчанию — законченный: активный прогон у человека один
    # (уникальный индекс этапа 3), а для счёта минут статус задачи не важен —
    # воркер зовёт reserve и settle сам.
    def make_job(user_id, status="done"):
        with session_factory()() as db:
            job = Job(user_id=user_id, status=status, platform="twitch",
                      source_url="https://twitch.tv/videos/1", vod_id="1", params={})
            db.add(job)
            db.commit()
            return job.id

    def summary(user_id):
        with session_factory()() as db:
            return quota.summary(db.get(User, user_id))

    def row(job_id):
        with session_factory()() as db:
            return db.execute(select(UsageEvent).where(UsageEvent.job_id == job_id)).scalars().first()

    # Reserve is also a database-level accounting boundary. A future caller
    # must not be able to overbook an account by racing two distinct jobs.
    concurrent_user_id = make_user("concurrent@example.com")
    concurrent_jobs = [make_job(concurrent_user_id) for _ in range(2)]
    real_spent = quota._spent

    def slow_spent(db, user_id, period):
        result = real_spent(db, user_id, period)
        time.sleep(0.2)
        return result

    start_together = Barrier(2)

    def reserve_together(job_id):
        start_together.wait(timeout=5)
        return quota.reserve(job_id, concurrent_user_id, 180 * 60, {})

    from unittest.mock import patch
    with patch.object(quota, "_spent", side_effect=slow_spent):
        with ThreadPoolExecutor(max_workers=2) as pool:
            reservations = list(pool.map(reserve_together, concurrent_jobs))
    concurrent_summary = summary(concurrent_user_id)
    check(sum(result is None for result in reservations) == 1
          and concurrent_summary["reservedMinutes"] == 180,
          f"concurrent reservations overbooked quota: {reservations}, {concurrent_summary}")

    free_id = make_user("free@example.com")
    pro_id = make_user("pro@example.com", plan="pro")

    # --- счёт минут --------------------------------------------------------
    check(quota.billable_minutes(HOUR, {}) == 60, "час записи — 60 минут")
    check(quota.billable_minutes(HOUR, {"ignore_start": 600}) == 50,
          "пропущенное начало не должно списываться")
    check(quota.billable_minutes(HOUR, {"ignore_start": 300, "ignore_end": 300}) == 50,
          "пропущенный конец не должен списываться")
    check(quota.billable_minutes(61, {}) == 2, "доли минуты округляются вверх")
    for duration, start, end in ((10, 600, 0), (HOUR, 0, HOUR),
                                 (HOUR, 1800, 1800)):
        try:
            quota.billable_minutes(duration, {"ignore_start": start,
                                              "ignore_end": end})
            check(False, "пустое окно не может списывать одну минуту")
        except ValueError:
            pass
    check(quota.billable_minutes(601, {"ignore_start": 300,
                                       "ignore_end": 300}) == 1,
          "непустой остаток меньше минуты списывает одну минуту")
    check(quota.billable_minutes(HOUR, {"mode": "sequential", "ignore_start": 300}) == 60,
          "sequential не должен получать скидку за неиспользуемый ignore_start")

    # Admission must not contact a source before enqueue: the worker checks
    # the window once it knows the actual duration.
    with (patch.object(public.store, "create", return_value="not-enqueued") as create,
          patch.object(public, "fetch_youtube_metadata",
                       return_value={"title": "video", "duration": 600}) as youtube,
          patch("utils.get_vod_info", return_value=("vod", 600)) as twitch,
          patch("kick_vod.metadata", return_value={"title": "vod", "duration": 600}) as kick):
        with TestClient(webapp.app) as client:
            client.post("/api/auth/login", json={"email": "free@example.com",
                                                 "password": "dlinnyiparol"})
            sources = (
                ("youtube", "https://youtube.com/watch?v=dQw4w9WgXcQ"),
                ("twitch", "https://twitch.tv/videos/123"),
                ("kick", "https://kick.com/test_channel/videos/"
                 "a15a5db2-1319-4c7a-a185-6b1a3968ef9a"),
            )
            for platform, url in sources:
                answer = client.post("/api/jobs", json={
                    "url": url, "platform": platform, "mode": "highlights",
                    "top": 1, "candidate_count": 5, "ignore_start": 301,
                    "ignore_end": 299,
                })
                detail = answer.json().get("detail", {})
                check(answer.status_code == 202,
                      f"{platform}: постановка не должна ждать площадку: {answer.status_code} {detail}")
            check(create.call_count == 3, "все три записи должны дойти до постановки")
            check(youtube.call_count == 0 and twitch.call_count == 0
                  and kick.call_count == 0,
                  "API не должен запрашивать длительность у площадок")
            answer = client.post("/api/jobs", json={
                "url": sources[0][1], "platform": "youtube", "mode": "sequential",
                "top": 1, "candidate_count": 5, "ignore_start": 600,
                "ignore_end": 600,
            })
            check(answer.status_code == 202 and youtube.call_count == 0,
                  "sequential не использует пропуски и не запрашивает длительность ради них")

    # A service-side 503 must return the attempt; a malformed 400 must not.
    make_user("retryable-rate@example.com")
    make_user("pool-rate@example.com")
    make_user("invalid-rate@example.com")
    prior_minute = public.settings.job_starts_per_minute
    prior_hour = public.settings.job_starts_per_hour
    try:
        public.settings.job_starts_per_minute = 1
        public.settings.job_starts_per_hour = 2
        from fastapi import HTTPException
        with TestClient(webapp.app) as client:
            client.post("/api/auth/login", json={"email": "retryable-rate@example.com",
                                                 "password": "dlinnyiparol"})
            body = {"url": "https://youtube.com/watch?v=dQw4w9WgXcQ",
                    "platform": "youtube", "mode": "highlights", "top": 1,
                    "candidate_count": 5}
            with patch.object(public, "_require_pilot_open", side_effect=[
                    HTTPException(503, "pilot_paused"),
                    HTTPException(503, "pilot_paused"), None]), \
                 patch.object(public.store, "create", return_value="accepted"):
                codes = [client.post("/api/jobs", json=body).status_code for _ in range(3)]
            check(codes == [503, 503, 202], f"сервисные отказы должны вернуть попытку: {codes}")
        from sqlalchemy.exc import TimeoutError as PoolTimeout
        with TestClient(webapp.app) as client:
            client.post("/api/auth/login", json={"email": "pool-rate@example.com",
                                                 "password": "dlinnyiparol"})
            with patch.object(public.store, "create", side_effect=[
                    PoolTimeout("pool exhausted"), "accepted"]):
                codes = [client.post("/api/jobs", json=body).status_code for _ in range(2)]
            check(codes == [503, 202],
                  f"database_busy тоже должен вернуть попытку: {codes}")
        public.settings.job_starts_per_minute = 3
        public.settings.job_starts_per_hour = 10
        with TestClient(webapp.app) as client:
            client.post("/api/auth/login", json={"email": "invalid-rate@example.com",
                                                 "password": "dlinnyiparol"})
            body = {"url": "https://kick.com/test_channel/videos/"
                    "a15a5db2-1319-4c7a-a185-6b1a3968ef9a",
                    "platform": "kick", "mode": "sequential", "top": 1,
                    "candidate_count": 5}
            codes = [client.post("/api/jobs", json=body).status_code for _ in range(4)]
            check(codes == [400, 400, 400, 429], f"ошибки формы тратят попытку: {codes}")
    finally:
        public.settings.job_starts_per_minute = prior_minute
        public.settings.job_starts_per_hour = prior_hour

    start = summary(free_id)
    check(start["remainingMinutes"] == 300 and start["plan"]["id"] == "free",
          f"новый бесплатный аккаунт: {start}")

    # --- проверки до очереди ----------------------------------------------
    with TestClient(webapp.app) as client:
        client.post("/api/auth/login", json={"email": "free@example.com",
                                             "password": "dlinnyiparol"})
        base = {"url": "https://twitch.tv/videos/123", "candidate_count": 30,
                "resolution": "720p"}

        answer = client.post("/api/jobs", json={**base, "top": 6})
        if not check(answer.status_code == 402,
                     f"6 клипов на бесплатном: {answer.status_code} {answer.text}"):
            return
        detail = answer.json().get("detail", {})
        check(isinstance(detail, dict) and detail.get("code") == "plan_clips"
              and detail.get("allowed") == 5,
              f"отказ по клипам без чисел: {detail}")

        # These modes render the union of two top-N lists. Billing only top
        # would let a user request six output clips under a five-clip plan.
        with session_factory()() as db:
            free_user = db.get(User, free_id)
            for reranker, comparison in (("local_ml", False), ("heuristic", True)):
                request = SimpleNamespace(top=3, resolution="720p",
                                          reranker=reranker, comparison_mode=comparison)
                try:
                    quota.check_start(free_user, request)
                    check(False, f"{reranker}: двойной рендер обошёл предел клипов")
                except quota.QuotaError as exc:
                    check(exc.code == "plan_clips" and exc.details.get("requested") == 6,
                          f"{reranker}: отказ должен показывать шесть итоговых клипов")
            quota.check_start(free_user, SimpleNamespace(
                top=2, resolution="720p", reranker="local_ml", comparison_mode=False))
            quota.check_start(free_user, SimpleNamespace(
                top=5, resolution="720p", reranker="off", comparison_mode=True))

        # Бесплатный тариф пока берёт любое качество (миграция 9d3f6b1a4c27).
        with session_factory()() as db:
            free_user = db.get(User, free_id)
            try:
                quota.check_start(free_user, SimpleNamespace(top=5, resolution="1080p"))
                allowed = True
            except quota.QuotaError:
                allowed = False
        check(allowed, "1080p на бесплатном тарифе обязан проходить")

        # Сам потолок качества никуда не делся: вернуть его — одна команда.
        # Проверяем механизм, опустив потолок на время.
        from models import Plan
        with session_factory()() as db:
            db.get(Plan, "free").max_height = 720
            db.commit()
        try:
            answer = client.post("/api/jobs", json={**base, "top": 5, "resolution": "1080p"})
            check(answer.status_code == 402
                  and answer.json()["detail"].get("code") == "plan_resolution",
                  f"потолок качества 720p не сработал: {answer.status_code} {answer.text}")
        finally:
            with session_factory()() as db:
                db.get(Plan, "free").max_height = 1080
                db.commit()

        # 422 и 402 — разные разговоры: бессмыслица остаётся 422.
        check(client.post("/api/jobs", json={**base, "top": 99}).status_code == 422,
              "запрос вне схемы обязан отвечать 422, а не 402")

        answer = client.post("/api/jobs", json={**base, "top": 5})
        check(answer.status_code == 202, f"запуск в пределах тарифа: {answer.status_code} "
                                         f"{answer.text}")
        first_job = uuid.UUID(answer.json().get("job_id", str(uuid.uuid4())))

        shown = client.get("/api/account/quota").json()
        check(shown["remainingMinutes"] == 300 and shown["plan"]["maxClips"] == 5
              and shown["plan"]["maxHeight"] == 1080,
              f"остаток до того, как воркер узнал длину записи: {shown}")

    # --- резерв в воркере -------------------------------------------------
    check(quota.reserve(first_job, free_id, 2 * HOUR, {}) is None,
          "двухчасовая запись в остаток 300 минут обязана влезать")
    after = summary(free_id)
    check(after["reservedMinutes"] == 120 and after["remainingMinutes"] == 180,
          f"резерв не занял минуты: {after}")
    check(quota.reserve(first_job, free_id, 2 * HOUR, {}) is None
          and summary(free_id)["reservedMinutes"] == 120,
          "повторный резерв того же прогона списал минуты дважды")

    long_job = make_job(free_id)
    refusal = quota.reserve(long_job, free_id, 4 * HOUR, {})
    check(refusal and "3 ч" in refusal and "не списаны" in refusal,
          f"запись длиннее потолка тарифа: {refusal!r}")
    check(row(long_job) is None, "отказанный прогон не должен оставлять строку расхода")

    # --- итог: готово ------------------------------------------------------
    quota.settle(first_job, "done", {"stage": "done"}, clips=5, seconds=320)
    with session_factory()() as db:
        db.get(Job, first_job).status = "done"   # то, что записал бы воркер
        db.commit()
    done = row(first_job)
    check(done.kind == "final" and done.source_minutes == 120 and done.clips == 5
          and done.gpu_seconds == 320, f"готовый прогон: {done.kind} {done.source_minutes}")
    check(summary(free_id)["usedMinutes"] == 120, "готовый прогон не списал минуты")

    # --- итог: отмена списывает прочитанное -------------------------------
    cases = [
        ({"stage": "resolving"}, 0.0, "до скана"),
        ({"stage": "scanning", "scan": {"done": 15, "total": 60}}, 15.0, "четверть скана"),
        ({"stage": "cutting"}, 60.0, "после скана"),
    ]
    for snapshot, expected, label in cases:
        job_id = make_job(free_id)
        quota.reserve(job_id, free_id, HOUR, {})
        quota.settle(job_id, "cancelled", snapshot)
        got = row(job_id)
        check(got.kind == "final" and got.source_minutes == expected,
              f"отмена {label}: списано {got.source_minutes}, ожидалось {expected}")

    twitch_user = make_user("partial-twitch@example.com")
    samples = {"stage": "cutting", "source_scan": {"confirmed": 2, "total": 5}}
    for status in ("done", "cancelled", "error"):
        job_id = make_job(twitch_user)
        quota.reserve(job_id, twitch_user, HOUR, {})
        quota.settle(job_id, status, samples, clips=1 if status != "error" else 0)
        usage = row(job_id)
        expected = 0 if status == "error" else 24
        check(usage.source_minutes == expected,
              f"Twitch {status} с пробелом: {usage.source_minutes} вместо {expected}")

    # --- итог: авария возвращает всё --------------------------------------
    crashed = make_job(free_id)
    quota.reserve(crashed, free_id, HOUR, {})
    quota.settle(crashed, "error", {"stage": "cutting"})
    check(row(crashed).kind == "released" and row(crashed).source_minutes == 0,
          "упавший прогон обязан вернуть минуты целиком")

    # «Готово» без клипов — незамеченная авария (пойман на живом стеке: Twitch
    # не ответил при скачивании куска, а прогон закончился как «ok»).
    empty = make_job(free_id)
    quota.reserve(empty, free_id, HOUR, {})
    quota.settle(empty, "done", {"stage": "done"}, clips=0)
    check(row(empty).kind == "released" and row(empty).source_minutes == 0,
          "прогон без единого клипа не должен списывать минуты")

    # Воркер умер молча: прогон закрывает сборщик, и минуты тоже возвращаются.
    ghost = make_job(free_id, status="running")
    quota.reserve(ghost, free_id, HOUR, {})
    with session_factory()() as db:
        job = db.get(Job, ghost)
        job.heartbeat_at = now() - timedelta(hours=1)
        db.commit()
    with session_factory()() as db:
        sweeper.sweep_stale(db)
    check(row(ghost).kind == "released", "сборщик не вернул минуты умершего прогона")

    # A transient settlement failure happens after the worker has durably
    # recorded terminal job state. The next sweep must reconstruct the charge.
    reconcile_user_id = make_user("reconcile@example.com")
    reconcile_job = make_job(reconcile_user_id, status="running")
    quota.reserve(reconcile_job, reconcile_user_id, HOUR, {})
    with session_factory()() as db:
        job = db.get(Job, reconcile_job)
        job.status = "done"
        job.started_at = now() - timedelta(seconds=12)
        job.finished_at = now()
        job.progress = {"stage": "done"}
        job.result = {"clips": [{"id": 1}, {"id": 2}]}
        db.commit()
    from unittest.mock import patch
    import progress
    from jobs import runner
    with patch.object(quota, "settle", side_effect=RuntimeError("temporary database error")), \
         patch.object(progress, "snapshot", return_value={"stage": "done"}):
        runner._settle(reconcile_job, "done", {"clips": [{}, {}]}, 12)
    check(row(reconcile_job).kind == "reserved",
          "one-shot settlement failure leaves a durable reservation to reconcile")
    with session_factory()() as db:
        sweeper.sweep_stale(db)
    reconciled = row(reconcile_job)
    check(reconciled.kind == "final" and reconciled.source_minutes == 60
          and reconciled.clips == 2 and reconciled.gpu_seconds >= 11,
          f"sweeper settles terminal job from saved result: {reconciled.kind}")

    # A quota read must repair the same failure before showing a stale limit.
    read_user_id = make_user("reconcile-read@example.com")
    read_job = make_job(read_user_id, status="running")
    quota.reserve(read_job, read_user_id, HOUR, {})
    with session_factory()() as db:
        job = db.get(Job, read_job)
        job.status = "error"
        job.finished_at = now()
        db.commit()
    read_summary = summary(read_user_id)
    check(row(read_job).kind == "released" and read_summary["reservedMinutes"] == 0,
          f"quota read must release stranded minutes before responding: {read_summary}")

    # Итог без резерва (отказ тарифа случился раньше) ничего не записывает.
    quota.settle(long_job, "error", {})
    check(row(long_job) is None, "итог без резерва завёл строку расхода")

    # --- запись больше остатка -------------------------------------------
    # Потрачено 120 + 15 + 60 = 195, в остатке 105 минут.
    tight_job = make_job(free_id)
    refusal = quota.reserve(tight_job, free_id, 2 * HOUR, {})
    check(refusal and "в остатке 1 ч 45 мин" in refusal and "не списаны" in refusal,
          f"запись больше остатка: {refusal!r}")
    check(row(tight_job) is None, "отказ по остатку не должен занимать минуты")

    # --- остаток кончился -------------------------------------------------
    # Ещё 105 минут — и ноль.
    last = make_job(free_id)
    check(quota.reserve(last, free_id, 105 * 60, {}) is None, "последние 105 минут")
    quota.settle(last, "done", {"stage": "done"}, clips=1)
    check(summary(free_id)["remainingMinutes"] == 0, f"остаток: {summary(free_id)}")

    with TestClient(webapp.app) as client:
        client.post("/api/auth/login", json={"email": "free@example.com",
                                             "password": "dlinnyiparol"})
        answer = client.post("/api/jobs", json={"url": "https://twitch.tv/videos/5",
                                                "top": 5, "candidate_count": 30,
                                                "resolution": "720p"})
        detail = answer.json().get("detail", {}) if answer.status_code == 402 else {}
        check(answer.status_code == 402 and detail.get("code") == "quota_exhausted",
              f"исчерпанный остаток должен отбиваться до очереди: {answer.status_code}")
        check(detail.get("resetsAt", "").startswith(quota.resets_at(quota.period_of()).date().isoformat()),
              f"отказ без даты сброса: {detail}")

    # --- режим разработчика ----------------------------------------------
    # Переключатель DEV виден любому посетителю, поэтому заголовок сам по
    # себе ничего не снимает: нужно разрешение сервера.
    from settings import settings

    def request(dev):
        return SimpleNamespace(headers={quota.DEV_HEADER: "1"} if dev else {})

    regular = SimpleNamespace(role="user")
    admin = SimpleNamespace(role="admin")
    settings.dev_unlimited = False
    check(not quota.unlimited(regular, request(True)),
          "обычный пользователь снял лимиты одним заголовком DEV")
    check(quota.unlimited(admin, request(True)), "администратор в DEV обязан быть без лимитов")
    check(not quota.unlimited(admin, request(False)),
          "без DEV лимиты действуют и для администратора")
    # Экспериментальная модель умного отбора — за тем же замком.
    check(not quota.dev_options(regular, request(True)),
          "обычный пользователь выбрал graded v3 одним заголовком DEV")
    check(quota.dev_options(admin, request(True)), "администратор в DEV выбирает модель")
    check(not quota.dev_options(admin, request(False)), "без DEV модель не выбирается и админом")
    settings.dev_unlimited = True
    try:
        check(quota.dev_options(regular, request(True)),
              "на машине разработчика DEV открывает выбор модели любому вошедшему")
    finally:
        settings.dev_unlimited = False

    dev_body = {"url": "https://twitch.tv/videos/7", "top": 20, "candidate_count": 40,
                "resolution": "1080p"}
    with TestClient(webapp.app) as client:
        client.post("/api/auth/login", json={"email": "free@example.com",
                                             "password": "dlinnyiparol"})
        dev = {quota.DEV_HEADER: "1"}
        answer = client.post("/api/jobs", json=dev_body, headers=dev)
        check(answer.status_code == 402,
              f"без разрешения сервера DEV не должен снимать лимиты: {answer.status_code}")
        staged_body = {**dev_body, "top": 2, "candidate_count": 12,
                       "reranker": "local_ml_only", "model_track": "staged_v3"}
        answer = client.post("/api/jobs", json=staged_body, headers=dev)
        check(answer.status_code == 403,
              f"graded v3 без разрешения сервера: {answer.status_code} {answer.text}")
        allowed = client.get("/api/model/status?track=staged_v3", headers=dev).json()
        check(allowed.get("allowed") is False,
              f"форма должна заранее знать, что graded v3 этому человеку нельзя: {allowed}")

        settings.dev_unlimited = True
        try:
            shown = client.get("/api/account/quota", headers=dev).json()
            check(shown.get("unlimited") is True, f"остаток в DEV: {shown}")
            check(client.get("/api/account/quota").json().get("unlimited") is False,
                  "без заголовка DEV лимиты обязаны вернуться")
            # Остаток исчерпан, клипов и качества больше тарифа — и всё равно 202.
            answer = client.post("/api/jobs", json=dev_body, headers=dev)
            check(answer.status_code == 202,
                  f"DEV на машине разработчика: {answer.status_code} {answer.text}")
            dev_job = uuid.UUID(answer.json().get("job_id", str(uuid.uuid4())))
        finally:
            settings.dev_unlimited = False

    with session_factory()() as db:
        params = db.get(Job, dev_job).params if db.get(Job, dev_job) else {}
    check(params.get("unmetered") is True, f"флаг «без счёта» не доехал до воркера: {params}")
    before = summary(free_id)["usedMinutes"]
    check(quota.reserve(dev_job, free_id, 6 * HOUR, params) is None,
          "шестичасовая запись в DEV обязана проходить без потолков")
    quota.settle(dev_job, "done", {"stage": "done"}, clips=20, seconds=600)
    got = row(dev_job)
    # 355, а не 360: по умолчанию формы пропускаются первые 5 минут записи
    # (ignore_start=300), и они не считаются и здесь.
    check(got.kind == "unmetered_final" and got.source_minutes == 355 and got.clips == 20,
          f"прогон в DEV обязан записываться для замеров: {got.kind} {got.source_minutes}")
    check(summary(free_id)["usedMinutes"] == before,
          "прогон в DEV съел остаток тарифа")
    with session_factory()() as db:
        db.get(Job, dev_job).status = "done"
        db.commit()

    # An unmetered run can also lose its final usage transaction. Repair it
    # once; retrying reconciliation must not multiply the cancellation fraction.
    unmetered_job = make_job(free_id, status="running")
    check(quota.reserve(unmetered_job, free_id, HOUR, {"unmetered": True}) is None,
          "DEV reservation for the interrupted run")
    initial_minutes = row(unmetered_job).source_minutes
    with session_factory()() as db:
        job = db.get(Job, unmetered_job)
        job.status = "cancelled"
        job.started_at = now() - timedelta(seconds=20)
        job.finished_at = now()
        job.progress = {"stage": "scanning", "scan": {"done": 1, "total": 2}}
        db.commit()
    with session_factory()() as db:
        check(quota.reconcile_terminal_reservations(db, free_id) == 1,
              "cancelled DEV run was not reconciled")
        db.commit()
    settled = row(unmetered_job)
    check(settled.kind == "unmetered_final"
          and settled.source_minutes == round(initial_minutes * 0.5, 1),
          f"DEV cancellation accounting after recovery: {settled.kind} {settled.source_minutes}")
    with session_factory()() as db:
        check(quota.reconcile_terminal_reservations(db, free_id) == 0,
              "already settled DEV run was reconciled again")
        db.commit()
    check(row(unmetered_job).source_minutes == settled.source_minutes,
          "second reconciliation changed cancelled DEV minutes")
    check(summary(free_id)["usedMinutes"] == before,
          "recovered DEV run consumed the regular plan")

    # --- граница месяца ---------------------------------------------------
    # Прошлый месяц в остаток текущего не входит.
    with session_factory()() as db:
        db.add(UsageEvent(user_id=pro_id, source_minutes=2900, period="2000-01", kind="final"))
        db.commit()
    check(summary(pro_id)["remainingMinutes"] == 3000,
          "расход прошлого месяца съел остаток текущего")
    check(quota.period_of(datetime(2026, 12, 31, 23, 59, tzinfo=timezone.utc)) == "2026-12",
          "месяц считается по UTC")
    check(quota.resets_at("2026-12") == datetime(2027, 1, 1, tzinfo=timezone.utc),
          "декабрь обязан сбрасываться первого января следующего года")

    # --- платный тариф ----------------------------------------------------
    pro_job = make_job(pro_id)
    check(quota.reserve(pro_job, pro_id, 6 * HOUR, {}) is None,
          "шестичасовая запись на платном тарифе обязана проходить")
    with session_factory()() as db:
        free_expiry = uploads._expires_at(db, free_id) - now()
        pro_expiry = uploads._expires_at(db, pro_id) - now()
    check(timedelta(days=6, hours=23) < free_expiry <= timedelta(days=7),
          f"срок хранения бесплатного: {free_expiry}")
    check(timedelta(days=29, hours=23) < pro_expiry <= timedelta(days=30),
          f"срок хранения платного: {pro_expiry}")

    # --- шлагбаум воркера останавливает прогон -----------------------------
    import progress
    from jobs.runner import _QuotaGate
    refused_job = make_job(free_id, status="running")
    progress.reset()
    gate = _QuotaGate(str(refused_job), free_id, {})
    progress.bind(vod_gate=gate)
    try:
        progress.set_vod("Стрим", 2 * HOUR)
        check(gate.failure_kind == "QuotaRefused" and "Нужно" in gate.refused
              and progress.is_cancelled(),
              "отказ тарифа обязан останавливать прогон тем же путём, что и отмена")
    finally:
        progress.bind(None, None)
        progress.reset()
    with session_factory()() as db:
        db.get(Job, refused_job).status = "error"
        db.commit()

    unknown_job = make_job(free_id)
    progress.reset()
    gate = _QuotaGate(str(unknown_job), free_id, {})
    progress.bind(vod_gate=gate)
    try:
        progress.set_vod("Неизвестная запись", None)
        check(gate.failure_kind == "UnknownDuration" and progress.is_cancelled(),
              "неизвестная длительность не должна проходить мимо резерва")
    finally:
        progress.bind(None, None)
        progress.reset()

    # Если площадка между постановкой и работой сообщила меньшую длину,
    # шлагбаум останавливает прогон понятным отказом, не как сбой базы.
    shortened_job = make_job(free_id)
    progress.reset()
    gate = _QuotaGate(str(shortened_job), free_id,
                      {"mode": "highlights", "ignore_start": 300})
    progress.bind(vod_gate=gate)
    try:
        progress.set_vod("Короткая запись", 300)
        check(gate.failure_kind == "SourceWindowEmpty" and progress.is_cancelled()
              and "Пропущенные" in gate.refused,
              "укороченная запись должна отказать без ложной ошибки базы")
    finally:
        progress.bind(None, None)
        progress.reset()

    # The real worker, not POST /jobs, owns the duration check. Each source
    # reaches the same quota gate and finishes as a visible error without a
    # minute reservation when its skip window consumes the whole recording.
    from jobs import runner
    from tempfile import TemporaryDirectory
    for platform in ("youtube", "twitch", "kick"):
        owner_id = make_user(f"empty-{platform}@example.com")
        job_id = make_job(owner_id, status="queued")
        with session_factory()() as db:
            job = db.get(Job, job_id)
            job.platform = platform
            job.params = {"platform": platform, "mode": "highlights", "ignore_start": 300}
            db.commit()

        def empty_window_pipeline(*_args):
            progress.set_vod("Короткая запись", 300)
            progress.check_cancelled()
            raise AssertionError("пайплайн не должен резать пустое окно")

        with TemporaryDirectory() as output_dir, \
             patch.object(runner, "job_output_dir", return_value=output_dir), \
             patch.object(runner, "_run_pipeline", side_effect=empty_window_pipeline), \
             patch.object(runner, "_facts", return_value={}):
            runner.run_job(str(job_id))
        with session_factory()() as db:
            job = db.get(Job, job_id)
            usage = db.execute(select(UsageEvent).where(
                UsageEvent.job_id == job_id)).scalar_one_or_none()
            check(job.status == "error" and job.error_kind == "SourceWindowEmpty"
                  and "Уменьшите пропуски" in job.error and usage is None,
                  f"{platform}: пустое окно должно дать понятную ошибку без резерва")

    # Сбой базы в момент резерва не должен запускать бесплатную обработку.
    failed_job = make_job(free_id)
    progress.reset()
    gate = _QuotaGate(str(failed_job), free_id, {})
    progress.bind(vod_gate=gate)
    try:
        with patch.object(quota, "reserve", side_effect=RuntimeError("database unavailable")):
            progress.set_vod("Стрим", HOUR)
        check(gate.refused and gate.failure_kind == "QuotaUnavailable"
              and progress.is_cancelled(),
              "сбой резерва обязан закрывать шлагбаум до нарезки")
    finally:
        progress.bind(None, None)
        progress.reset()


try:
    run()
finally:
    try:
        import db as db_module
        db_module.reset()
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

print("квоты: резерв, списание, возврат при аварии, отказы тарифа и граница месяца работают")
