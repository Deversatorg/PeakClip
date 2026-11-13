"""Приглашение → подтверждение → квота → очередь → изоляция → отмена.

Тест использует отдельную временную базу и подменяет только доставку письма и
GPU-очередь. Реальные Postgres/API/сессии/проверки владельца остаются на месте.
"""
import os
import subprocess
import sys
import tempfile
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, redirect_stdout
from io import StringIO
from threading import Barrier
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from sqlalchemy import create_engine, select, text
from sqlalchemy.engine import make_url

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [APP, os.path.join(APP, "src")]

source_url = os.environ.get("PEAKCLIP_DATABASE_URL", "").strip()
if not source_url:
    print("пропущен: нужен PEAKCLIP_DATABASE_URL")
    sys.exit(0)

source = make_url(source_url)
name = f"peakclip_pilotflow_{uuid.uuid4().hex[:8]}"
output_tmp = tempfile.TemporaryDirectory(prefix="peakclip-pilotflow-")
admin = create_engine(source.set(database="postgres"), isolation_level="AUTOCOMMIT")
with admin.connect() as connection:
    connection.execute(text(f'CREATE DATABASE "{name}"'))

os.environ.update({
    "PEAKCLIP_DATABASE_URL": source.set(database=name).render_as_string(hide_password=False),
    "PEAKCLIP_BASE_URL": "http://localhost:8420",
    "PEAKCLIP_CORS_ORIGINS": "http://testserver",
    "PEAKCLIP_MAIL_BACKEND": "log",
    "PEAKCLIP_INVITES_REQUIRED": "true",
    "PEAKCLIP_LAB": "false",
    "PEAKCLIP_STORAGE_BUCKET": "",
    "PEAKCLIP_OUTPUT_DIR": output_tmp.name,
    "PEAKCLIP_JOB_STARTS_PER_MINUTE": "20",
    "PEAKCLIP_QUEUE_MAX_WAITING": "4",
})


def render_headers():
    return {"Idempotency-Key": f"test-render-{uuid.uuid4().hex}"}


def run():
    migrated = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"], cwd=APP,
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    assert migrated.returncode == 0, migrated.stdout + migrated.stderr

    from fastapi.testclient import TestClient
    import app as webapp
    from api import footage_slots
    from api.routers import public
    from auth import mail
    from cli import invite_create
    from db import session_factory
    from jobs import queue
    from models import Job, Plan, RenderRequest, User
    from auth.sessions import now
    from settings import settings

    sent = []
    mail._send_log = lambda to, subject, body: sent.append((to, body))
    enqueued = []
    queue.available = lambda: True
    queue.enqueue = lambda job_id: (enqueued.append(str(job_id)), True)[1]
    queue.stop = lambda _job_id: True
    # The queue is stubbed and no media is processed in this API scenario.
    # Keep it runnable on hosts without ffmpeg/ffprobe/yt-dlp as well as CI.
    public.missing_tools = lambda: []
    # API теперь сверяет окно highlights с длительностью площадки до очереди.
    # Здесь запись синтетическая, и работа с площадкой не проверяется.
    import utils
    utils.get_vod_info = lambda _url: ("pilot VOD", 3600)

    with session_factory()() as db:
        free = db.get(Plan, "free")
        free.monthly_minutes = 120
        free.max_vod_minutes = 60
        free.max_clips = 3
        free.max_height = 720
        db.commit()

    def invitation(email):
        output = StringIO()
        with redirect_stdout(output):
            invite_create(email, hours=24)
        link = urlsplit(output.getvalue().split("Ссылка: ", 1)[1].strip())
        assert link.path == "/signup" and not link.query
        return parse_qs(link.fragment)["invite"][0]

    def signup(client, email, token):
        result = client.post("/api/auth/signup", json={
            "name": "Pilot", "email": email, "password": "good pilot password",
            "terms": True, "invite_token": token,
        })
        assert result.status_code == 201, result.text
        assert result.json()["emailVerified"] is False
        assert sent[-1][0] == email
        verify = sent[-1][1].split(mail.VERIFY_PATH, 1)[1].split()[0]
        return verify

    # Redis persists between runs. Give this invocation its own test client IP
    # so a quick rerun cannot consume the previous run's 10/min signup limit.
    marker = uuid.uuid4().hex
    client_ip = "2001:db8:" + ":".join(marker[i:i + 4] for i in range(0, 24, 4))
    def pilot_client():
        return TestClient(webapp.app, client=(client_ip, 50000))

    with pilot_client() as first, pilot_client() as second:
        missing = first.post("/api/auth/signup", json={
            "email": "first@example.com", "password": "good pilot password",
            "terms": True,
        })
        assert missing.status_code == 400 and missing.json()["detail"] == "invite_required"

        first_token = invitation("first@example.com")
        verify = signup(first, "first@example.com", first_token)
        reused = second.post("/api/auth/signup", json={
            "email": "first@example.com", "password": "good pilot password",
            "terms": True, "invite_token": first_token,
        })
        assert reused.status_code == 400 and reused.json()["detail"] == "invite_used"

        payload = {"url": "https://twitch.tv/videos/123", "platform": "twitch",
                   "resolution": "720p", "candidate_count": 15, "top": 3}
        before = first.post("/api/jobs", json=payload)
        assert before.status_code == 403 and before.json()["detail"] == "email_not_verified"
        # Source previews can run yt-dlp inside an API worker. An invited but
        # unverified account must not occupy those shared slots either.
        with patch.object(public, "fetch_youtube_metadata") as youtube_probe, \
                patch("utils.get_vod_info") as twitch_probe, \
                patch("kick_vod.metadata") as kick_probe:
            for path, url in (
                ("/api/youtube/info", "https://youtu.be/dQw4w9WgXcQ"),
                ("/api/twitch/info", "https://twitch.tv/videos/123"),
                ("/api/kick/info", "https://kick.com/test_channel/videos/a15a5db2-1319-4c7a-a185-6b1a3968ef9a"),
            ):
                preview_before = first.get(path, params={"url": url})
                assert preview_before.status_code == 403, preview_before.text
                assert preview_before.json()["detail"] == "email_not_verified"
            youtube_probe.assert_not_called()
            twitch_probe.assert_not_called()
            kick_probe.assert_not_called()
        # Catalog browsing is allowed before verification, but neither its
        # background warmup nor a direct teaser GET may start FFmpeg work.
        with patch.object(public.footage, "warm_teasers") as warm, \
                patch.object(public.footage, "teaser_path") as teaser:
            catalog_before = first.get("/api/footage")
            assert catalog_before.status_code == 200, catalog_before.text
            warm.assert_not_called()
            teaser_before = first.get("/api/footage/p_sample/teaser")
            assert teaser_before.status_code == 403, teaser_before.text
            assert teaser_before.json()["detail"] == "email_not_verified"
            teaser.assert_not_called()
        # This GET runs FFmpeg when a clip exists, so verification must be
        # checked before even looking up the requested clip.
        frame_before = first.get("/api/clips/subtitles/frame",
                                 params={"clip": "missing", "t": 0})
        assert frame_before.status_code == 403, frame_before.text
        assert frame_before.json()["detail"] == "email_not_verified"
        verified = first.post("/api/auth/email/verify", json={"token": verify})
        assert verified.status_code == 200 and verified.json() == {"email": "first@example.com"}

        # Deleting an insert must not race an upload/teaser or a queued render
        # that may still read its working copy. Use a stub only for the final
        # filesystem removal; auth, Redis owner lease and Postgres are real.
        with session_factory()() as db:
            footage_owner = db.execute(select(User.id).where(
                User.email == "first@example.com")).scalar_one()
        with patch.object(public.footage, "remove_own") as remove_insert:
            with footage_slots.owner_slot(str(footage_owner)):
                busy_insert = first.delete("/api/footage/u_missing")
                assert busy_insert.status_code == 503, busy_insert.text
                assert busy_insert.json()["detail"] == "footage_busy"
            remove_insert.assert_not_called()

            render_id = uuid.uuid4()
            with session_factory()() as db:
                db.add(RenderRequest(id=render_id, user_id=footage_owner,
                                     kind="title", args={"payload": []},
                                     status="pending"))
                db.commit()
            busy_render = first.delete("/api/footage/u_missing")
            assert busy_render.status_code == 409, busy_render.text
            assert busy_render.json()["detail"] == "footage_render_busy"
            remove_insert.assert_not_called()

            with session_factory()() as db:
                db.get(RenderRequest, render_id).status = "done"
                db.commit()
            removed_insert = first.delete("/api/footage/u_missing")
            assert removed_insert.status_code == 200, removed_insert.text
            remove_insert.assert_called_once_with(str(footage_owner), "u_missing")

        with patch.object(public.footage, "warm_teasers") as warm:
            catalog_after = first.get("/api/footage")
            assert catalog_after.status_code == 200, catalog_after.text
            warm.assert_called_once()

        quota = first.get("/api/account/quota")
        assert quota.status_code == 200
        assert quota.json()["plan"]["monthlyMinutes"] == 120
        assert quota.json()["plan"]["maxVodMinutes"] == 60
        assert quota.json()["plan"]["maxClips"] == 3

        # Reject all new disk-growing work before a Job or upload is created.
        settings.min_free_disk_gib = 1
        try:
            with patch("disk_capacity.shutil.disk_usage",
                       return_value=SimpleNamespace(free=0)):
                blocked = first.post("/api/jobs", json=payload)
                assert blocked.status_code == 503, blocked.text
                assert blocked.json()["detail"] == "disk_space_low"
                assert blocked.headers["retry-after"] == "300"
                readiness = first.get("/api/ready")
                assert readiness.status_code == 503
                assert readiness.json()["checks"]["disk"] is False
                assert "free" not in readiness.text and "output" not in readiness.text
                for path, body in (
                    ("/api/clips/rerender-title-batch", {"items": []}),
                    ("/api/clips/restore-title", {"clip_url": "clip.mp4"}),
                    ("/api/clips/switch-version", {"clip_url": "clip.mp4", "version_id": "v1"}),
                    ("/api/footage/p_sample/prepare", None),
                    ("/api/footage/upload", b"test"),
                ):
                    headers = render_headers() if path.startswith("/api/clips/rerender-") else None
                    refusal = (first.post(path, json=body, headers=headers) if isinstance(body, dict)
                               else first.post(path, content=body or b""))
                    assert refusal.status_code == 503, (path, refusal.text)
                    assert refusal.json()["detail"] == "disk_space_low"
                assert enqueued == []
        finally:
            settings.min_free_disk_gib = 0

        assert first.get("/api/ready").json()["checks"]["disk"] is True

        # Dev-only media enrichment must not be reachable through the API on
        # the invite pilot, where Ollama is not deployed.
        ollama = first.post("/api/jobs", json={
            **payload, "reranker": "ollama", "candidate_count": 200})
        assert ollama.status_code == 400, ollama.text
        assert ollama.json()["detail"] == "ollama_requires_lab"
        assert enqueued == []

        over = first.post("/api/jobs", json={**payload, "top": 4})
        assert over.status_code == 402 and over.json()["detail"]["code"] == "plan_clips"
        doubled = first.post("/api/jobs", json={
            **payload, "top": 2, "comparison_mode": True, "reranker": "heuristic"})
        assert doubled.status_code == 402, doubled.text
        assert doubled.json()["detail"]["code"] == "plan_clips"
        assert doubled.json()["detail"]["requested"] == 4
        assert enqueued == []
        created = first.post("/api/jobs", json=payload)
        assert created.status_code == 202, created.text
        job_id = created.json()["job_id"]
        assert job_id in enqueued
        settings.pilot_paused = True
        try:
            assert first.get("/api/health").json()["pilotPaused"] is True
            blocked = first.post("/api/jobs", json=payload)
            assert blocked.status_code == 503 and blocked.json()["detail"] == "pilot_paused"
            paused_posts = (
                ("/api/clips/rerender-title", {"clip_url": "clip.mp4", "new_title": "Pilot"}),
                ("/api/clips/rerender-title-batch", {"items": []}),
                ("/api/clips/restore-title", {"clip_url": "clip.mp4"}),
                ("/api/clips/switch-version", {"clip_url": "clip.mp4", "version_id": "v1"}),
                ("/api/clips/rerender-framing", {"clip_url": "clip.mp4", "mode": "auto"}),
                ("/api/footage/link", {"url": "https://youtube.com/watch?v=123"}),
            )
            for path, body in paused_posts:
                headers = render_headers() if path.startswith("/api/clips/rerender-") else None
                refusal = first.post(path, json=body, headers=headers)
                assert refusal.status_code == 503, (path, refusal.text)
                assert refusal.json()["detail"] == "pilot_paused"
            for path, body in (
                (f"/api/jobs/{job_id}/clips", {"count": 1}),
                (f"/api/jobs/{job_id}/clips/pilot-clip/replace", {}),
            ):
                refusal = first.post(path, json=body)
                assert refusal.status_code == 503, (path, refusal.text)
                assert refusal.json()["detail"] == "pilot_paused"
            prepare = first.post("/api/footage/p_sample/prepare")
            assert prepare.status_code == 503 and prepare.json()["detail"] == "pilot_paused"
            upload = first.post("/api/footage/upload", content=b"test")
            assert upload.status_code == 503 and upload.json()["detail"] == "pilot_paused"
            assert enqueued == [job_id]
            assert first.get(f"/api/jobs/{job_id}").status_code == 200
        finally:
            settings.pilot_paused = False
        # Both routes touch local clip files and may publish older versions to S3.
        with patch.object(public.rerender, "restore", return_value={"ok": True}) as restore, \
                patch("jobs.rerender_framing.switch_version", return_value={"ok": True}) as switch:
            for index in range(12):
                path = ("/api/clips/restore-title" if index % 2 == 0
                        else "/api/clips/switch-version")
                attempt = first.post(path, json={"clip_url": "clip.mp4", "version_id": "v1"})
                assert attempt.status_code == 200, (index, attempt.text)
            blocked_switch = first.post("/api/clips/switch-version", json={
                "clip_url": "clip.mp4", "version_id": "v1"})
            assert blocked_switch.status_code == 429, blocked_switch.text
            assert restore.call_count == 6 and switch.call_count == 6
        footage_slots.KEY_PREFIX = f"test-invited-footage:{uuid.uuid4().hex}"
        with footage_slots.slot(), footage_slots.slot():
            saturated = first.post("/api/footage/upload", content=b"test")
            assert saturated.status_code == 503
            assert saturated.json()["detail"] == "footage_busy"
        active = first.get("/api/account/active-job")
        assert active.status_code == 200 and active.json()["job"]["jobId"] == job_id
        assert active.json()["job"]["status"] == "queued"

        second_token = invitation("second@example.com")
        second_verify = signup(second, "second@example.com", second_token)
        verified = second.post("/api/auth/email/verify", json={"token": second_verify})
        assert verified.status_code == 200 and verified.json() == {"email": "second@example.com"}

        # A shared browser profile can otherwise replay A's cached media URL
        # after B signs in, without sending B's cookie through the owner check.
        owned_media = os.path.join(output_tmp.name, "owned-footage.jpg")
        with open(owned_media, "wb") as media:
            media.write(b"private footage")
        for path_method, suffix in (
            ("thumb_path", "thumb"),
            ("preview_path", "preview"),
            ("teaser_path", "teaser"),
        ):
            with patch.object(public.footage, path_method, return_value=owned_media):
                media_response = first.get(f"/api/footage/u_private/{suffix}")
            assert media_response.status_code == 200, (suffix, media_response.text)
            assert media_response.headers["cache-control"] == "private, no-store", suffix
            with patch.object(public.footage, path_method, return_value=owned_media):
                preset_response = first.get(f"/api/footage/p_public/{suffix}")
            assert preset_response.status_code == 200, (suffix, preset_response.text)
            assert preset_response.headers["cache-control"] == (
                "private, max-age=86400" if suffix == "teaser" else "private, max-age=3600")

        # Exercise the invited owner's completed-run journey and file boundary,
        # rather than inferring it from separate account and storage tests.
        with session_factory()() as db:
            owner_id = db.execute(select(User.id).where(
                User.email == "first@example.com")).scalar_one()
            finished_id = uuid.uuid4()
            clip_url = f"/files/{finished_id}/pilot-clip.txt"
            db.add(Job(
                id=finished_id, user_id=owner_id, status="done", platform="twitch",
                source_url=payload["url"], title="Pilot completed run",
                params={"resolution": "720p", "vertical": "off", "reranker": "off"},
                progress={"vod": {"title": "Pilot completed run", "duration": 60}},
                result={"status": "ok", "clips": [{
                    "candidate_id": "pilot-clip", "clip": "pilot-clip.txt",
                    "event_time": "0:10", "duration_s": 15, "title": "Pilot clip",
                    "url": clip_url, "vertical_mode": "off",
                }]},
                started_at=now(), finished_at=now(),
            ))
            db.commit()
        clip_dir = os.path.join(output_tmp.name, str(finished_id))
        os.makedirs(clip_dir)
        with open(os.path.join(clip_dir, "pilot-clip.txt"), "w", encoding="utf-8") as clip:
            clip.write("owned pilot clip")

        mine = first.get("/api/runs")
        assert mine.status_code == 200 and len(mine.json()["runs"]) == 1
        assert mine.json()["runs"][0]["runId"] == str(finished_id)
        assert mine.json()["runs"][0]["clips"][0]["url"] == clip_url
        assert second.get("/api/runs").json()["runs"] == []
        assert first.get(f"/api/runs/{finished_id}").status_code == 200
        assert second.get(f"/api/runs/{finished_id}").status_code == 404
        owned_file = first.get(clip_url)
        assert owned_file.status_code == 200 and owned_file.text == "owned pilot clip"
        assert first.head(clip_url).status_code == 200
        assert second.get(clip_url).status_code == 404
        assert second.head(clip_url).status_code == 404

        assert second.get(f"/api/jobs/{job_id}").status_code == 404
        assert second.get("/api/account/active-job").json() == {"job": None}
        assert second.post(f"/api/jobs/{job_id}/cancel").status_code == 404
        assert first.get(f"/api/jobs/{job_id}").status_code == 200
        assert first.post(f"/api/jobs/{job_id}/cancel").status_code == 200
        assert first.get("/api/account/active-job").json() == {"job": None}
        assert first.post("/api/auth/logout").status_code == 204
        assert first.get(f"/api/jobs/{job_id}").status_code == 401
        assert first.get("/api/account/active-job").status_code == 401

        # Пять приглашённых: один GPU-прогон уже идёт, четыре ждут. Даже если
        # остальные запустят задания одновременно, очередь не переполнится.
        assert first.post("/api/auth/login", json={
            "email": "first@example.com", "password": "good pilot password",
        }).status_code == 200
        running = first.post("/api/jobs", json=payload)
        assert running.status_code == 202, running.text
        with session_factory()() as db:
            row = db.get(Job, uuid.UUID(running.json()["job_id"]))
            row.status = "running"
            row.heartbeat_at = now()
            db.commit()
        active = first.get("/api/account/active-job").json()["job"]
        assert active["jobId"] == running.json()["job_id"] and active["status"] == "running"

        waiting = second.post("/api/jobs", json=payload)
        assert waiting.status_code == 202, waiting.text
        with ExitStack() as stack:
            clients = {}
            for number in range(3, 7):
                client = stack.enter_context(pilot_client())
                email = f"pilot{number}@example.com"
                verify = signup(client, email, invitation(email))
                verified = client.post("/api/auth/email/verify", json={"token": verify})
                assert verified.status_code == 200
                assert verified.json() == {"email": email}
                clients[number] = client

            start = Barrier(len(clients))
            enqueued_before = len(enqueued)

            def launch(number):
                start.wait(timeout=15)
                return number, clients[number].post("/api/jobs", json=payload)

            with ThreadPoolExecutor(max_workers=len(clients)) as pool:
                attempts = dict(pool.map(launch, clients))

            accepted = [response.json()["job_id"] for response in attempts.values()
                        if response.status_code == 202]
            rejected = [number for number, response in attempts.items()
                        if response.status_code == 503]
            assert len(accepted) == 3, {n: r.text for n, r in attempts.items()}
            assert len(rejected) == 1, {n: r.text for n, r in attempts.items()}
            refusal = attempts[rejected[0]]
            assert refusal.json()["detail"] == "queue_full", refusal.text
            assert refusal.headers.get("Retry-After")
            assert set(enqueued[enqueued_before:]) == set(accepted)
            assert len(enqueued) - enqueued_before == 3

            with session_factory()() as db:
                queued_ids = set(db.scalars(select(Job.id).where(
                    Job.status == "queued")).all())
                assert queued_ids == {uuid.UUID(waiting.json()["job_id"]),
                                      *(uuid.UUID(job_id) for job_id in accepted)}
                freed = db.get(Job, uuid.UUID(accepted[0]))
                freed.status = "cancelled"
                freed.finished_at = now()
                db.commit()

            retry = clients[rejected[0]].post("/api/jobs", json=payload)
            assert retry.status_code == 202, retry.text
            assert retry.json()["job_id"] in enqueued
            with session_factory()() as db:
                assert len(db.scalars(select(Job.id).where(
                    Job.status == "queued")).all()) == 4


try:
    run()
finally:
    try:
        import db
        db.reset()
    except ImportError:
        pass
    with admin.connect() as connection:
        connection.execute(text(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
            f"WHERE datname = '{name}'"))
        connection.execute(text(f'DROP DATABASE IF EXISTS "{name}"'))
    admin.dispose()
    output_tmp.cleanup()

print("путь приглашённого пользователя: ok")
