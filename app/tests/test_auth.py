"""Регистрация, вход, сессии, подтверждение адреса и сброс пароля.

Тест работает на СВОЕЙ базе: создаёт её, накатывает схему, в конце удаляет.
Гонять его по базе разработчика нельзя — он заводит пользователей и отзывает
сессии.

Без PEAKCLIP_DATABASE_URL тест пропускается с нулевым кодом: на машине без
Postgres набор тестов обязан оставаться зелёным.

    py tests/test_auth.py
"""
import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import uuid
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
from contextlib import ExitStack
from datetime import timedelta
from threading import Event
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

try:
    from sqlalchemy import create_engine, text
    from sqlalchemy.engine import make_url
except ImportError as exc:  # pragma: no cover
    print(f"пропущен: нет зависимостей базы ({exc})")
    sys.exit(0)

# Своя база — до импорта приложения: settings читаются на импорте.
source = make_url(SOURCE_URL)
temp_name = f"peakclip_authtest_{uuid.uuid4().hex[:8]}"
temp_url = source.set(database=temp_name).render_as_string(hide_password=False)
admin_engine = create_engine(source.set(database="postgres"),
                             isolation_level="AUTOCOMMIT")
try:
    with admin_engine.connect() as connection:
        connection.execute(text(f'CREATE DATABASE "{temp_name}"'))
except Exception as exc:
    print(f"пропущен: не удалось создать временную базу ({exc})")
    admin_engine.dispose()
    sys.exit(0)

os.environ["PEAKCLIP_DATABASE_URL"] = temp_url
os.environ["PEAKCLIP_LAB"] = "false"
# Способ отправки и список адресов задаются явно: сервис с аккаунтами
# отказывается стартовать с умолчаниями (см. settings.service_problems), и это
# ровно то поведение, которое тест обязан воспроизводить, а не обходить.
os.environ["PEAKCLIP_MAIL_BACKEND"] = "log"
os.environ["PEAKCLIP_CORS_ORIGINS"] = "http://testserver"
os.environ["PEAKCLIP_INVITES_REQUIRED"] = "false"  # базовый открытый сценарий ниже

failures = []


def check(condition, message):
    if not condition:
        failures.append(message)
    return condition


def run():
    migrate = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=APP, env=dict(os.environ, PYTHONIOENCODING="utf-8"),
        capture_output=True, text=True, encoding="utf-8", errors="replace")
    if not check(migrate.returncode == 0,
                 f"схема не накатилась:\n{migrate.stdout}\n{migrate.stderr}"):
        return

    from fastapi import HTTPException
    from fastapi.testclient import TestClient

    import app as webapp
    from api.routers import auth as auth_routes
    from api import footage_slots
    from auth import mail, passwords, ratelimit, sessions, tokens
    import footage
    from config import OUTPUT_DIR
    from db import session_factory
    from models import (AuditLog, Clip, DeletionTask, Invitation, Job, Preset, RenderRequest,
                        Session as SessionRow, UsageEvent, User)
    from jobs import cleanup, deletion_tasks, uploads, bus
    import blobs
    from settings import settings
    from sqlalchemy import select

    def reset_login_budget(address):
        digest = hashlib.sha256(address.encode("utf-8")).hexdigest()
        ratelimit.reset("login:ip:None")
        ratelimit.reset(f"login:email-ip:{digest}:None")
        ratelimit.reset(f"login:email-soft:{digest}")

    # Письма никуда не уходят: перехватываем и забираем токен из ссылки.
    sent = []
    mail._send_log = lambda to, subject, text_body: sent.append((to, subject, text_body))

    def token_from_last_letter(path, recipient=None):
        for _to, _subject, body in reversed(sent):
            if path in body and (recipient is None or _to == recipient):
                return body.split(path, 1)[1].split()[0]
        raise AssertionError(f"письмо с {path} для {recipient} не найдено")

    email = "tester@example.com"
    password = "correct horse battery"

    # The database is fresh, but repeated local runs share Redis. Clear only
    # this test's fixed rate-limit identities so an earlier run cannot suppress
    # the reset email while still returning the intentionally opaque 204.
    for key in ("signup:ip:None", "signup:invite-probe:ip:None",
                "forgot:ip:None"):
        ratelimit.reset(key)
    reset_login_budget(email)
    for address in (email, "никого@example.com"):
        digest = hashlib.sha256(address.encode("utf-8")).hexdigest()
        for key in (f"signup:email:{digest}",
                    f"forgot:email:{digest}:10m", f"forgot:email:{digest}:1h"):
            ratelimit.reset(key)

    with TestClient(webapp.app) as client:
        for schema_path in ("/openapi.json", "/docs", "/redoc"):
            schema = client.get(schema_path)
            check(schema.status_code == 404,
                  f"служебная документация не должна быть публичной: {schema_path}")
        unpublished = client.get("/api/auth/legal")
        check(unpublished.status_code == 200 and unpublished.json() == {
            "published": False, "termsVersion": None,
            "termsUrl": None, "privacyUrl": None},
            f"unpublished legal details must remain hidden: {unpublished.text}")
        # --- регистрация -------------------------------------------------
        no_terms = client.post("/api/auth/signup", json={
            "name": "Тестер", "email": email, "password": password, "terms": False})
        check(no_terms.status_code == 400 and no_terms.json()["detail"] == "terms_required",
              f"регистрация без согласия должна отбиваться: {no_terms.status_code} "
              f"{no_terms.text}")

        created = client.post("/api/auth/signup", json={
            "name": "Тестер", "email": email, "password": password, "terms": True})
        check(created.status_code == 201, f"регистрация: {created.status_code} {created.text}")
        account = created.json()
        check(account["email"] == email, "в ответе не тот адрес")
        check(account["fresh"] is True, "свежий аккаунт должен быть помечен fresh")
        check(account["emailVerified"] is False, "адрес не может быть подтверждён сразу")
        from settings import settings
        with session_factory()() as db:
            accepted = db.execute(select(User).where(User.email == email)).scalar_one()
            check(accepted.accepted_terms_version == "local-preview",
                  "локальная регистрация должна хранить local-preview")

        # The public route publishes a version only when all three values are
        # present and valid. Signup must bind the exact version in the database.
        settings.legal_terms_version = "pilot-v1"
        settings.legal_terms_url = "https://peakclip.example/terms/v1"
        settings.legal_privacy_url = "https://peakclip.example/privacy/v1"
        with TestClient(webapp.app) as legal_client:
            legal = legal_client.get("/api/auth/legal")
            check(legal.status_code == 200 and legal.json() == {
                "published": True, "termsVersion": "pilot-v1",
                "termsUrl": "https://peakclip.example/terms/v1",
                "privacyUrl": "https://peakclip.example/privacy/v1"},
                f"published legal payload: {legal.text}")
            stale = legal_client.post("/api/auth/signup", json={
                "name": "Stale", "email": "stale-terms@example.com",
                "password": password, "terms": True, "terms_version": "draft"})
            check(stale.status_code == 400 and stale.json()["detail"] == "terms_outdated",
                  f"stale legal version must be rejected: {stale.status_code} {stale.text}")
            matching = legal_client.post("/api/auth/signup", json={
                "name": "Versioned", "email": "versioned@example.com",
                "password": password, "terms": True, "terms_version": "pilot-v1"})
            check(matching.status_code == 201,
                  f"matching legal version must register: {matching.status_code} {matching.text}")
            with session_factory()() as db:
                versioned = db.execute(select(User).where(
                    User.email == "versioned@example.com")).scalar_one_or_none()
                check(versioned is not None and
                      versioned.accepted_terms_version == "pilot-v1",
                      "matching version must be stored for the account")
            if matching.status_code == 201:
                exported_version = legal_client.get("/api/account/export")
                check(exported_version.status_code == 200 and
                      exported_version.json()["account"]["accepted_terms_version"] == "pilot-v1",
                      "account export must include the accepted terms version")
        settings.legal_terms_version = ""
        settings.legal_terms_url = ""
        settings.legal_privacy_url = ""
        check(bool(sent), "письмо с подтверждением не ушло")

        # Сессия выдана сразу: человек после регистрации уже внутри.
        me = client.get("/api/auth/me")
        check(me.status_code == 200 and me.json()["email"] == email,
              f"после регистрации /me не отвечает: {me.status_code}")

        # --- адрес занят ---------------------------------------------------
        again = client.post("/api/auth/signup", json={
            "name": "Другой", "email": email.upper(), "password": password, "terms": True})
        check(again.status_code == 409 and again.json()["detail"] == "email_taken",
              f"повтор адреса (в другом регистре) должен давать email_taken: "
              f"{again.status_code} {again.text}")

        # --- прогон до подтверждения адреса --------------------------------
        job = client.post("/api/jobs", json={"url": "https://twitch.tv/videos/123"})
        check(job.status_code == 403 and job.json()["detail"] == "email_not_verified",
              f"неподтверждённый адрес не должен занимать видеокарту: "
              f"{job.status_code} {job.text}")

        # --- инвайты закрытой беты -----------------------------------------
        from contextlib import redirect_stdout
        from io import StringIO
        from urllib.parse import parse_qs, urlsplit
        from cli import invite_create

        settings.invites_required = True
        try:
            no_inv = client.post("/api/auth/signup", json={
                "name": "Инвайтер", "email": "invited@example.com", "password": password, "terms": True})
            check(no_inv.status_code == 400 and no_inv.json()["detail"] == "invite_required",
                  f"без инвайта при invites_required регистрация должна требовать инвайт: {no_inv.status_code} {no_inv.text}")

            output = StringIO()
            with redirect_stdout(output):
                invite_create("invited@example.com", hours=24)
            link = urlsplit(output.getvalue().split("Ссылка: ", 1)[1].strip())
            fragment = parse_qs(link.fragment)
            check(link.path == "/signup" and not link.query,
                  f"инвайт ведёт не на форму или отправляет код серверу: {link.path} {link.query}")
            check(fragment.get("email") == ["invited@example.com"],
                  "ссылка не содержит адрес приглашённого")
            raw_token = fragment["invite"][0]

            mismatch = client.post("/api/auth/signup", json={
                "name": "Инвайтер", "email": "wrong@example.com", "password": password, "terms": True,
                "invite_token": raw_token})
            check(mismatch.status_code == 400 and mismatch.json()["detail"] == "invite_mismatch",
                  f"инвайт с другим email должен отбиваться: {mismatch.status_code} {mismatch.text}")

            # Wrong tokens from the same shared IP must not block the real
            # recipient, while repeated token probes still have a hard cap.
            shared_ip = "198.51.100.210"
            ratelimit.reset(f"signup:invite-probe:ip:{shared_ip}")
            ratelimit.reset(f"signup:ip:{shared_ip}")
            invited_payload = {
                "name": "Инвайтер", "email": "invited@example.com",
                "password": password, "terms": True, "invite_token": raw_token,
            }
            with patch.object(auth_routes, "_client_ip", return_value=shared_ip):
                wrong_from_nat = [client.post("/api/auth/signup", json=dict(
                    invited_payload, invite_token="wrong-code")) for _ in range(10)]
                accepted_from_nat = client.post("/api/auth/signup", json=invited_payload)
            check(all(answer.status_code == 400 for answer in wrong_from_nat)
                  and accepted_from_nat.status_code == 201,
                  "неверные инвайты с общего IP не должны блокировать адресата")
            ratelimit.reset(f"signup:invite-probe:ip:{shared_ip}")
            ratelimit.reset(f"signup:ip:{shared_ip}")

            probe_ip = "198.51.100.211"
            ratelimit.reset(f"signup:invite-probe:ip:{probe_ip}")
            with patch.object(auth_routes, "_client_ip", return_value=probe_ip):
                probes = [client.post("/api/auth/signup", json=dict(
                    invited_payload, invite_token="wrong-code")) for _ in range(61)]
            check([answer.status_code for answer in probes] == [400] * 60 + [429],
                  "перебор инвайтов должен ограничиваться до чтения базы")
            ratelimit.reset(f"signup:invite-probe:ip:{probe_ip}")

            inv_used = client.post("/api/auth/signup", json={
                "name": "Инвайтер 2", "email": "invited2@example.com", "password": password, "terms": True,
                "invite_token": raw_token})
            check(inv_used.status_code == 400 and inv_used.json()["detail"] == "invite_used",
                  f"использованный инвайт должен отбиваться: {inv_used.status_code} {inv_used.text}")

            # A leaked invite for an existing address must not allow unlimited
            # password hashing just by rotating the source IP.
            with redirect_stdout(output := StringIO()):
                invite_create(email, hours=24)
            duplicate_token = parse_qs(urlsplit(output.getvalue().split("Ссылка: ", 1)[1].strip()).fragment)["invite"][0]
            email_limit_key = f"signup:email:{hashlib.sha256(email.encode()).hexdigest()}"
            ratelimit.reset(email_limit_key)
            duplicate_payload = {"name": "Повтор", "email": email.upper(),
                                 "password": password, "terms": True,
                                 "invite_token": duplicate_token}
            with patch.object(auth_routes, "_client_ip",
                              side_effect=[f"198.51.101.{i}" for i in range(1, 7)]):
                invalid = [client.post("/api/auth/signup", json=dict(
                    duplicate_payload, invite_token="wrong-code")) for _ in range(6)]
            check(all(answer.status_code == 400 for answer in invalid),
                  "неверные инвайты не должны исчерпывать лимит адресата")
            with patch.object(auth_routes, "_client_ip",
                              side_effect=[f"198.51.100.{i}" for i in range(1, 7)]), \
                 patch.object(auth_routes.passwords, "hash_password", return_value="unused") as hashed:
                repeated = [client.post("/api/auth/signup", json=duplicate_payload)
                            for _ in range(6)]
            check([answer.status_code for answer in repeated] == [409] * 5 + [429]
                  and hashed.call_count == 5,
                  "лимит регистрации по адресу должен действовать при смене IP до хеширования пароля")
            ratelimit.reset(email_limit_key)
        finally:
            settings.invites_required = False


        # --- подтверждение -------------------------------------------------
        bad = client.post("/api/auth/email/verify", json={"token": "нет такого"})
        check(bad.status_code == 400 and bad.json()["detail"] == "token_expired",
              f"чужой токен должен отбиваться: {bad.status_code}")

        verify_token = token_from_last_letter(mail.VERIFY_PATH)
        with patch.object(mail, "send_verification", return_value=False), \
             patch.object(mail, "failure_kind", return_value="unreachable"):
            failed_resend = client.post("/api/auth/email/resend")
        check(failed_resend.status_code == 502 and
              failed_resend.json()["detail"] == "mail_unreachable",
              f"ошибка повторной отправки должна быть видна: {failed_resend.status_code} "
              f"{failed_resend.text}")
        ok = client.post("/api/auth/email/verify", json={"token": verify_token})
        check(ok.status_code == 200 and ok.json() == {"email": "invited@example.com"},
              f"уже доставленная ссылка должна работать после сбоя resend: "
              f"{ok.status_code} {ok.text}")

        used_twice = client.post("/api/auth/email/verify", json={"token": verify_token})
        check(used_twice.status_code == 400,
              "ссылка подтверждения обязана сгорать после первого перехода")

        check(client.get("/api/auth/me").json()["emailVerified"] is True,
              "после подтверждения /me должен это показывать")

        main_verify_token = token_from_last_letter(mail.VERIFY_PATH, email)
        main_verified = client.post("/api/auth/email/verify",
                                    json={"token": main_verify_token})
        check(main_verified.status_code == 200 and main_verified.json() == {"email": email},
              f"основной аккаунт для теста загрузки должен быть подтверждён: "
              f"{main_verified.status_code} {main_verified.text}")

        # --- выход и вход --------------------------------------------------
        check(client.post("/api/auth/logout").status_code == 204, "выход не сработал")
        check(client.get("/api/auth/me").status_code == 401,
              "после выхода /me обязан отвечать 401")

        with TestClient(webapp.app) as signed_out:
            entered = signed_out.post("/api/auth/login",
                                      json={"email": email, "password": password})
            check(entered.status_code == 200, "вход перед общим выходом")
            logout_token = signed_out.cookies.get(sessions.COOKIE_NAME)
            with session_factory()() as db:
                row = db.execute(select(SessionRow).where(
                    SessionRow.token_hash == sessions._hash(logout_token)
                )).scalar_one()
                row.last_seen_at = sessions.now() - sessions.RENEW_AFTER - timedelta(seconds=1)
                db.commit()
            closed = signed_out.post("/api/auth/logout-all")
            session_cookies = [header for header in closed.headers.get_list("set-cookie")
                               if header.startswith(sessions.COOKIE_NAME + "=")]
            check(closed.status_code == 204 and len(session_cookies) == 1
                  and "Max-Age=0" in session_cookies[0],
                  f"общий выход после продления должен удалить куку: {session_cookies}")
            check(signed_out.get("/api/auth/me").status_code == 401,
                  "общий выход должен отозвать сессию")

        wrong = client.post("/api/auth/login", json={"email": email, "password": "не тот"})
        check(wrong.status_code == 401 and wrong.json()["detail"] == "credentials_invalid",
              f"неверный пароль: {wrong.status_code} {wrong.text}")

        unknown = client.post("/api/auth/login",
                              json={"email": "никого@example.com", "password": password})
        check(unknown.status_code == 401 and unknown.json()["detail"] == "credentials_invalid",
              "неизвестный адрес обязан отвечать тем же кодом, что и неверный пароль")

        marker = uuid.uuid4().hex
        test_ip = "2001:db8:" + ":".join(marker[i:i + 4] for i in range(0, 24, 4))
        with TestClient(webapp.app, client=(test_ip, 50000)) as session_only:
            entered_without_remember = session_only.post("/api/auth/login", json={
                "email": email, "password": password, "remember": False,
            })
            session_cookie = entered_without_remember.headers.get("set-cookie", "")
            session_token = session_only.cookies.get(sessions.COOKIE_NAME)
            check(entered_without_remember.status_code == 200
                  and sessions.COOKIE_NAME in session_cookie
                  and "Max-Age=" not in session_cookie
                  and "Expires=" not in session_cookie,
                  f"unchecked remember must issue a browser-session cookie: {session_cookie}")
            with session_factory()() as db:
                session_row = db.execute(select(SessionRow).where(
                    SessionRow.token_hash == sessions._hash(session_token)
                )).scalar_one()
                check(session_row.remember_me is False,
                      "nonpersistent preference must be stored with the session")
                expected_expiry = sessions.now() + timedelta(days=settings.session_days)
                check(abs((session_row.expires_at - expected_expiry).total_seconds()) < 5,
                      "session cookie must keep the configured server-side idle expiry")
                session_row.last_seen_at = sessions.now() - sessions.RENEW_AFTER - timedelta(seconds=1)
                db.commit()
            renewed_session = session_only.get("/api/auth/me")
            renewed_session_cookie = renewed_session.headers.get("set-cookie", "")
            check(renewed_session.status_code == 200
                  and sessions.COOKIE_NAME not in renewed_session_cookie,
                  f"session-cookie renewal must not overwrite a newer login: {renewed_session_cookie}")

        reset_login_budget(email)
        logged = client.post("/api/auth/login", json={"email": email, "password": password})
        check(logged.status_code == 200, f"вход: {logged.status_code} {logged.text}")
        active_token = client.cookies.get(sessions.COOKIE_NAME)
        ordinary_me = client.get("/api/auth/me")
        check(ordinary_me.status_code == 200, "после входа /me молчит")
        check(sessions.COOKIE_NAME not in ordinary_me.headers.get("set-cookie", ""),
              "обычный запрос не должен перевыдавать куку сессии")

        # The server extends the idle deadline, but an ordinary response must
        # never reissue an old account cookie after a concurrent login.
        with session_factory()() as db:
            session_row = db.execute(select(SessionRow).where(
                SessionRow.token_hash == sessions._hash(active_token)
            )).scalar_one()
            session_row.last_seen_at = sessions.now() - sessions.RENEW_AFTER - timedelta(seconds=1)
            session_row.expires_at = sessions.now() + timedelta(days=1)
            db.commit()

        renewed = client.get("/api/auth/me")
        renewed_cookie = renewed.headers.get("set-cookie", "")
        check(renewed.status_code == 200, "сессия должна остаться действительной при продлении")
        check(sessions.COOKIE_NAME not in renewed_cookie,
              f"обычный ответ не должен перевыдавать куку: {renewed_cookie}")
        with session_factory()() as db:
            session_row = db.execute(select(SessionRow).where(
                SessionRow.token_hash == sessions._hash(active_token)
            )).scalar_one()
            check(session_row.expires_at > sessions.now() + timedelta(days=settings.session_days - 1),
                  "серверная сессия должна продлеваться при активности")
        not_due = client.get("/api/auth/me")
        check(not_due.status_code == 200 and "set-cookie" not in not_due.headers,
              "после продления кука не должна обновляться на каждом запросе")

        # A response made under A can arrive after the browser logs in as B.
        # It must carry no A cookie that could silently switch the browser back.
        with TestClient(webapp.app) as switcher:
            first_login = switcher.post("/api/auth/login", json={
                "email": email, "password": password})
            first_token = switcher.cookies.get(sessions.COOKIE_NAME)
            check(first_login.status_code == 200 and
                  f"Max-Age={max(settings.session_days, sessions.REMEMBER_COOKIE_MAX_DAYS) * 24 * 3600}"
                  in first_login.headers.get("set-cookie", ""),
                  "remembered cookie must survive server-side idle renewal")
            with session_factory()() as db:
                row = db.execute(select(SessionRow).where(
                    SessionRow.token_hash == sessions._hash(first_token)
                )).scalar_one()
                row.last_seen_at = sessions.now() - sessions.RENEW_AFTER - timedelta(seconds=1)
                db.commit()
            delayed_a = switcher.get("/api/auth/me")
            second_login = switcher.post("/api/auth/login", json={
                "email": "invited@example.com", "password": password})
            current_b = switcher.get("/api/auth/me")
            check(delayed_a.status_code == 200
                  and sessions.COOKIE_NAME not in delayed_a.headers.get("set-cookie", "")
                  and second_login.status_code == 200
                  and current_b.status_code == 200
                  and current_b.json()["email"] == "invited@example.com",
                  "late A response must not replace B login cookie")

        # --- восстановление пароля -----------------------------------------
        for address in (email, "никого@example.com"):
            answer = client.post("/api/auth/password/forgot", json={"email": address})
            check(answer.status_code == 204,
                  f"forgot для {address} обязан отвечать 204, а ответил {answer.status_code}")

        reset_token = token_from_last_letter(mail.RESET_PATH, email)
        reset_letters = len(sent)
        # A second request for the same address (including another case)
        # must neither send another message nor revoke the first link.
        repeated = client.post("/api/auth/password/forgot", json={"email": email.upper()})
        check(repeated.status_code == 204 and len(sent) == reset_letters,
              "повтор сброса должен отвечать 204 без нового письма")
        unknown_again = client.post("/api/auth/password/forgot",
                                    json={"email": "никого@example.com"})
        check(unknown_again.status_code == 204,
              "повтор неизвестного адреса должен оставаться неотличимым")
        new_password = "новый пароль подлиннее"
        done = client.post("/api/auth/password/reset",
                           json={"token": reset_token, "password": new_password})
        check(done.status_code == 204, f"сброс пароля: {done.status_code} {done.text}")

        check(client.get("/api/auth/me").status_code == 401,
              "сброс пароля обязан выбивать все сессии, включая текущую")
        old = client.post("/api/auth/login", json={"email": email, "password": password})
        check(old.status_code == 401, "старый пароль обязан перестать работать")
        fresh = client.post("/api/auth/login", json={"email": email, "password": new_password})
        check(fresh.status_code == 200, f"вход новым паролем: {fresh.status_code}")

        # Use separate browser state and a separate account for the stale
        # credential regression so the rest of the session tests can reuse client.
        race_email = "reset-race@example.com"
        reset_login_budget(race_email)
        with session_factory()() as race_db:
            account = User(email=race_email, display_name="Reset test",
                           password_hash=passwords.hash_password(password))
            race_db.add(account)
            race_db.flush()
            account_id = account.id
            concurrent_reset = tokens.issue(race_db, account, tokens.RESET)
            race_db.commit()

        with TestClient(webapp.app) as race_browser, TestClient(webapp.app) as reset_browser:
            args = {"email": race_email, "password": password}
            reset_args = {"token": concurrent_reset, "password": new_password}
            with ExitStack() as slots:
                for _ in range(passwords.MAX_CONCURRENT_OPERATIONS):
                    slots.enter_context(passwords._operation())
                for path, body in [
                    ("/api/auth/login", args),
                    ("/api/auth/login", {**args, "email": "absent@example.com"}),
                    ("/api/auth/password/reset", reset_args),
                ]:
                    busy = race_browser.post(path, json=body)
                    check(busy.status_code == 503 and busy.headers.get("Retry-After") == "2",
                          f"Argon2 capacity must be shared by {path}: {busy.status_code}")

            verified, resume = Event(), Event()
            verify = passwords.verify_password

            def paused_verify(stored_hash, supplied):
                result = verify(stored_hash, supplied)
                verified.set()
                if not resume.wait(10):
                    raise AssertionError("login was not released")
                return result

            reset_login_budget(race_email)
            with (ThreadPoolExecutor(max_workers=1) as pool,
                  patch.object(passwords, "verify_password", side_effect=paused_verify),
                  patch.object(passwords, "needs_rehash", return_value=True) as rehash):
                login = pool.submit(race_browser.post, "/api/auth/login", json=args)
                try:
                    check(verified.wait(5), "login did not complete its first password check")
                    reset_response = reset_browser.post("/api/auth/password/reset", json=reset_args)
                    check(reset_response.status_code == 204,
                          f"reset did not commit: {reset_response.status_code}")
                finally:
                    resume.set()
                stale = login.result(timeout=10)
                check(stale.status_code == 401 and "set-cookie" not in stale.headers,
                      f"verified stale credential must not receive a session: {stale.status_code}")
                check(not rehash.called, "stale login must not reach password rehash")

        with session_factory()() as race_db:
            saved = race_db.get(User, account_id)
            check(passwords.verify_password(saved.password_hash, new_password),
                  "the replacement hash must survive the stale login")
            check(race_db.scalar(select(SessionRow.id).where(SessionRow.user_id == account_id)) is None,
                  "stale login must not insert a session row")

        # A reset link is single-use even if two requests arrive together. Hold
        # the first transaction open while the second tries to consume it.
        with session_factory()() as first_db:
            user = first_db.execute(select(User).where(User.email == email)).scalar_one()
            race_token = tokens.issue(first_db, user, tokens.RESET)
            first_db.commit()
            check(tokens.consume(first_db, race_token, tokens.RESET) is not None,
                  "первый запрос должен принять новую ссылку сброса")

            started = Event()

            def consume_again():
                with session_factory()() as second_db:
                    started.set()
                    claimed = tokens.consume(second_db, race_token, tokens.RESET)
                    second_db.commit()
                    return claimed is not None

            with ThreadPoolExecutor(max_workers=1) as pool:
                second = pool.submit(consume_again)
                check(started.wait(5), "второй запрос не начал чтение токена")
                try:
                    second.result(timeout=0.3)
                    check(False, "второй запрос прошёл до фиксации первого")
                except FutureTimeout:
                    pass
                finally:
                    first_db.commit()
                check(second.result(timeout=5) is False,
                      "ссылка сброса сработала повторно после параллельного запроса")

        # A reset link proves control of the email address, even if the user
        # never clicked the original signup verification message (M contract).
        from auth import ratelimit
        ratelimit.reset("signup:ip:None")
        ratelimit.reset("forgot:ip:None")
        with TestClient(webapp.app) as forgetful:
            lost = f"never-verified-{uuid.uuid4().hex[:8]}@example.com"
            signed = forgetful.post("/api/auth/signup", json={
                "name": "Забывший", "email": lost, "password": password, "terms": True})
            check(signed.status_code == 201, f"signup before reset: {signed.status_code}")
            check(forgetful.get("/api/auth/me").json().get("emailVerified") is False,
                  "new address must initially be unverified")
            forgetful.post("/api/auth/password/forgot", json={"email": lost})
            reset = forgetful.post("/api/auth/password/reset", json={
                "token": token_from_last_letter(mail.RESET_PATH, lost), "password": new_password})
            check(reset.status_code == 204, f"reset before verification: {reset.status_code}")
            forgetful.post("/api/auth/login", json={"email": lost, "password": new_password})
            check(forgetful.get("/api/auth/me").json().get("emailVerified") is True,
                  "reset link must verify the address")

        # --- лимит попыток ---------------------------------------------------
        reset_login_budget(email)
        codes = [client.post("/api/auth/login",
                             json={"email": email, "password": "мимо"}).status_code
                 for _ in range(8)]
        check(429 in codes, f"перебор пароля должен упираться в лимит, а коды: {codes}")

    # --- закрытые дыры (сверка 2026-09-15) ----------------------------------
    # Каждая проверка ниже соответствует пункту из раздела 5a плана: они
    # написаны после того, как ревью нашло дыру, и стоят здесь, чтобы та же
    # дыра не открылась заново.
    # Предыдущий блок нарочно упёрся в лимит попыток входа, и он общий на
    # процесс: без сброса войти здесь уже нельзя.
    from auth import ratelimit
    reset_login_budget(email)

    with TestClient(webapp.app) as guest, TestClient(webapp.app) as owner:
        # 1. Готовые клипы больше не раздаются кому попало.
        os.makedirs(OUTPUT_DIR, exist_ok=True)
        probe_dir = os.path.join(OUTPUT_DIR, "authtest_folder")
        os.makedirs(probe_dir, exist_ok=True)
        probe_file = os.path.join(probe_dir, "probe.txt")
        with open(probe_file, "w", encoding="utf-8") as handle:
            handle.write("не для посторонних")
        try:
            anonymous = guest.get("/files/authtest_folder/probe.txt")
            check(anonymous.status_code == 401,
                  f"/files отдаёт файлы без входа: {anonymous.status_code}")

            owner.post("/api/auth/login", json={"email": email, "password": new_password})
            # Вход сам по себе доступа к папке не даёт: в режиме сервиса она
            # обязана быть задачей этого человека (этап 4). Доступ владельца к
            # своей папке проверяет test_storage.py.
            foreign = owner.get("/files/authtest_folder/probe.txt")
            check(foreign.status_code == 404,
                  f"вход не даёт доступа к папке, которая не твоя задача: {foreign.status_code}")

            # Выход за пределы output не проходит даже для вошедшего. Точки
            # закодированы: обычный `../` клиент нормализует у себя, и до
            # сервера такой путь просто не доедет — проверка была бы пустой.
            escape = owner.get("/files/..%2Fsettings.py")
            check(escape.status_code == 404,
                  f"обход папки output обязан давать 404: {escape.status_code}")
        finally:
            os.remove(probe_file)
            os.rmdir(probe_dir)

        # 2. Чужой прогон не виден и не отменяется.
        # Чужой прогон: в режиме сервиса это строка в базе с другим владельцем.
        # Проверку «404 на чужое» целиком делает test_queue.py, здесь нужен
        # только сам факт, что маршрут закрыт — берём заведомо чужой
        # идентификатор.
        foreign_id = "00000000-0000-0000-0000-0000000000ff"
        foreign = owner.get(f"/api/jobs/{foreign_id}")
        check(foreign.status_code == 404,
              f"чужой прогон обязан отвечать 404: {foreign.status_code}")
        cancelled = owner.post(f"/api/jobs/{foreign_id}/cancel")
        check(cancelled.status_code == 404,
              f"чужой прогон нельзя отменить: {cancelled.status_code}")

        # 3. Запрос с чужого адреса отбивается независимо от списка CORS.
        alien = owner.post("/api/auth/logout", headers={"Origin": "https://evil.example"})
        check(alien.status_code == 403,
              f"POST с чужого Origin обязан отбиваться: {alien.status_code}")
        own = owner.post("/api/auth/logout", headers={"Origin": "http://testserver"})
        check(own.status_code == 204,
              f"POST со своего Origin обязан проходить: {own.status_code}")

    # --- что осталось в базе ------------------------------------------------
    with session_factory()() as db:
        user = db.execute(select(User).where(User.email == email)).scalar_one()
        check(user.password_hash.startswith("$argon2id$"),
              "пароль обязан храниться хешем argon2id")
        check(user.accepted_terms_at is not None, "согласие с условиями не сохранено")
        check(user.accepted_terms_version == "local-preview",
              "локальная регистрация должна сохранить версию preview")
        check(user.role == "user", "по умолчанию человек не администратор")

        rows = db.execute(select(SessionRow).where(SessionRow.user_id == user.id)).scalars().all()
        check(all(len(row.token_hash) == 64 for row in rows),
              "в базе должен лежать sha256 токена, а не сам токен")
        check(any(row.revoked_at is not None for row in rows),
              "отозванные сессии обязаны быть помечены, а не удалены")

        stored = db.execute(select(tokens.EmailToken)).scalars().all()
        check(all(item.used_at is not None or item.kind == tokens.VERIFY
                  for item in stored),
              "использованные токены писем должны быть погашены")
    # --- смена пароля и удаление аккаунта ------------------------------------
    with TestClient(webapp.app) as client:
        reset_login_budget(email)
        client.post("/api/auth/login", json={"email": email, "password": new_password})

        with session_factory()() as db:
            proof_user_id = db.execute(select(User.id).where(User.email == email)).scalar_one()
        proof_key = f"account-proof:{proof_user_id}"
        ratelimit.reset(proof_key)
        # Lower the threshold only in this test so the shared per-user budget
        # can be exercised with two failures and one blocked request.
        with patch.object(auth_routes, "_ACCOUNT_PROOF_LIMIT", 2):
            wrong = client.post("/api/auth/password/change", json={
                "current_password": "мимо", "new_password": "ещё один длинный"})
            check(wrong.status_code == 401 and wrong.json()["detail"] == "credentials_invalid",
                  f"смена пароля без текущего пароля: {wrong.status_code}")

            refused = client.post("/api/auth/account/delete", json={"password": "мимо"})
            check(refused.status_code == 401,
                  f"удаление без пароля не должно проходить: {refused.status_code}")

            limited = client.post("/api/auth/password/change", json={
                "current_password": "ещё одна догадка", "new_password": "ещё один длинный"})
            check(limited.status_code == 429 and limited.json()["detail"] == "rate_limited",
                  f"общий лимит подтверждения должен охватывать смену и удаление: "
                  f"{limited.status_code} {limited.text}")
        ratelimit.reset(proof_key)

        # Google-only accounts have no password. Knowing their public email
        # may confirm deletion, but must not allow setting a new password.
        from types import SimpleNamespace
        from fastapi import HTTPException
        passwordless = SimpleNamespace(id=uuid.uuid4(), password_hash=None,
                                       email="google-only@example.com")
        with patch.object(ratelimit, "charge", return_value=(True, "local")), \
             patch.object(ratelimit, "refund") as refunded:
            try:
                auth_routes._check_account_proof(passwordless, passwordless.email)
            except HTTPException as exc:
                check(exc.status_code == 401 and exc.detail == "credentials_invalid",
                      "email must not authorize a password change")
            else:
                check(False, "email authorized a password change")
            auth_routes._check_account_proof(
                passwordless, passwordless.email, invalid_code="confirm_mismatch",
                allow_email_proof=True)
            check(refunded.call_count == 1, "valid deletion proof should refund its attempt")

        third_password = "третий пароль подлиннее"
        changed = client.post("/api/auth/password/change", json={
            "current_password": new_password, "new_password": third_password})
        check(changed.status_code == 204, f"смена пароля: {changed.status_code} {changed.text}")
        check(client.get("/api/auth/me").status_code == 200,
              "тот, кто сменил пароль, обязан остаться внутри")

        # Удаление с неверным паролем остаётся отказом, затем правильный
        # пароль должен пройти без лимитной ошибки.
        refused = client.post("/api/auth/account/delete", json={"password": "мимо"})
        check(refused.status_code == 401,
              f"удаление без пароля не должно проходить: {refused.status_code}")

        with session_factory()() as db:
            deletion_id = db.execute(select(User.id).where(User.email == email)).scalar_one()
            old_job = Job(user_id=deletion_id, status="queued", platform="twitch",
                          source_url="https://twitch.tv/videos/private-source",
                          title="Private title", params={"url": "private-source"},
                          result={"clips": [{"title": "Private clip"}]})
            db.add(old_job)
            db.flush()
            deletion_job_id = old_job.id
            db.add(Clip(job_id=deletion_job_id, user_id=deletion_id,
                        kind="horizontal", storage_key="private/clip.mp4", bytes=12,
                        title="Private clip"))
            db.add(UsageEvent(user_id=deletion_id, job_id=deletion_job_id,
                              source_minutes=4, period="2026-10", kind="final"))
            db.add(Preset(user_id=deletion_id, name="Private preset",
                          params={"url": "private-source"}))
            db.add(Invitation(email=email, token_hash=uuid.uuid4().hex * 2,
                              expires_at=sessions.now()))
            old_render_error = ("Не удалось обработать /app/output/private/clip.mp4; "
                                "источник https://media.example/clip?token=SECRET-TOKEN")
            signed_clip = "https://media.example/clip?token=SECRET-TOKEN"
            db.add(RenderRequest(user_id=deletion_id, kind="title",
                                 args={"payload": {"clip_url": signed_clip,
                                                   "new_title": "Private edit"}},
                                 status="done", result={"results": [{"ok": False,
                                     "error": old_render_error, "refusal": old_render_error,
                                     "clip_url": signed_clip, "url": signed_clip}]}))
            db.add(AuditLog(user_id=deletion_id, action="account.link.google",
                            meta={"email": email, "provider": "google"},
                            ip="203.0.113.10"))
            unrelated_email = "unrelated@example.com"
            unrelated_user = User(email=unrelated_email, password_hash=None,
                                  display_name="Unrelated")
            db.add(unrelated_user)
            db.flush()
            unrelated_user_id = unrelated_user.id
            db.add(AuditLog(user_id=unrelated_user_id, action="account.link.google",
                            meta={"email": unrelated_email, "provider": "google"},
                            ip="203.0.113.11"))
            db.commit()
        exported = client.get("/api/account/export")
        check(exported.status_code == 200, "владелец должен выгрузить данные до удаления")
        if exported.status_code == 200:
            data = exported.json()
            check(data["presets"] and data["presets"][0]["name"] == "Private preset",
                  "выгрузка должна включать сохранённые настройки")
            check(data["sessions"] and "token_hash" not in data["sessions"][0],
                  "выгрузка должна включать устройства без секретов сессии")
            check("audit" in data and data["invitations"],
                  "выгрузка должна раскрывать журнал действий и сведения об инвайтах")
            render_text = str(data["renders"])
            check(data["renders"] and "Не удалось обработать" in render_text and
                  "Private edit" in render_text and
                  "/app/output/private/clip.mp4" not in render_text and
                  "SECRET-TOKEN" not in render_text,
                  "выгрузка не должна раскрывать старые пути и подписанные URL рендера")
        active_refused = client.post("/api/auth/account/delete", json={"password": third_password})
        check(active_refused.status_code == 409 and active_refused.json()["detail"] == "active_job",
              "активный прогон нужно завершить до удаления аккаунта")
        with session_factory()() as db:
            db.get(Job, deletion_job_id).status = "done"
            db.commit()
        prior_store = footage.STORE_DIR
        footage.STORE_DIR = tempfile.mkdtemp(prefix="peakclip-delete-footage-")
        own_footage = os.path.join(footage.STORE_DIR, "users", str(deletion_id))
        os.makedirs(own_footage)
        with open(os.path.join(own_footage, "own.mp4"), "wb") as handle:
            handle.write(b"own footage")
        original_enabled, original_delete = blobs.enabled, blobs.delete_prefix
        deleted_prefixes = []
        blobs.enabled = lambda: True
        def unavailable_storage(prefix):
            deleted_prefixes.append(prefix)
            raise RuntimeError("temporary storage outage")
        blobs.delete_prefix = unavailable_storage
        try:
            entered_upload = Event()
            finish_upload = Event()

            def held_upload(_owner, source, _title, source_digest=None, cancel_event=None):
                entered_upload.set()
                if not finish_upload.wait(10):
                    raise AssertionError("footage upload was not released")
                os.remove(source)
                return {"id": "u_test", "kind": "own", "ready": True}

            with patch.object(footage, "add_own", side_effect=held_upload):
                with ThreadPoolExecutor(max_workers=1) as pool:
                    uploading = pool.submit(client.post, "/api/footage/upload",
                                            content=b"video-bytes")
                    try:
                        if not entered_upload.wait(10):
                            refused_upload = uploading.result(timeout=20)
                            raise AssertionError(
                                "загрузка footage не дошла до обработчика: "
                                f"{refused_upload.status_code} {refused_upload.text}"
                            )
                        during_upload = client.post("/api/auth/account/delete",
                                                    json={"password": third_password})
                        check(during_upload.status_code == 503
                              and during_upload.json()["detail"] == "footage_busy",
                              "удаление не должно завершаться во время HTTP-загрузки")
                    finally:
                        finish_upload.set()
                    upload_result = uploading.result(timeout=20)
                    check(upload_result.status_code == 200,
                          "после освобождения owner lease загрузка должна завершиться")
            with footage_slots.owner_slot(str(deletion_id)):
                busy_delete = client.post("/api/auth/account/delete",
                                          json={"password": third_password})
                check(busy_delete.status_code == 503
                      and busy_delete.json()["detail"] == "footage_busy",
                      "удаление не должно обходить идущую загрузку footage")
            with session_factory()() as db:
                check(db.get(User, deletion_id).deleted_at is None,
                      "отказ при занятом footage должен оставить аккаунт живым")
            with patch.object(bus, "clear", return_value=False):
                removed = client.post("/api/auth/account/delete",
                                      json={"password": third_password})
            check(removed.status_code == 204, f"удаление аккаунта: {removed.status_code} {removed.text}")
            check(not os.path.exists(own_footage),
                  "удаление аккаунта обязано удалить и собственный footage")
            stale_request = footage_slots.capacity(SimpleNamespace(id=deletion_id))
            try:
                next(stale_request)
                check(False, "старый запрос не должен писать footage после удаления")
            except HTTPException as exc:
                check(exc.status_code == 401,
                      "старый запрос должен увидеть удалённый аккаунт под owner lease")
            with session_factory()() as db:
                surviving_job = db.get(Job, deletion_job_id)
                check(surviving_job is not None and surviving_job.source_url == ""
                      and surviving_job.params == {} and surviving_job.result is None,
                      "при сбое бакета задача остаётся только как очищенный маркер для повтора")
                check(not db.execute(select(Clip).where(Clip.user_id == deletion_id)).first(),
                      "строки файлов не должны переживать удаление аккаунта")
                check(not db.execute(select(UsageEvent).where(UsageEvent.user_id == deletion_id)).first(),
                      "учёт минут удалённого аккаунта должен быть удалён")
                check(not db.execute(select(Preset).where(Preset.user_id == deletion_id)).first(),
                      "сохранённые настройки удалённого аккаунта должны быть удалены")
                check(not db.execute(select(Invitation).where(Invitation.email == email)).first(),
                      "инвайт не должен хранить адрес удалённого аккаунта")
                deleted_audit = db.execute(select(AuditLog).where(
                    AuditLog.user_id == deletion_id)).scalars().all()
                check(deleted_audit and all(
                    row.meta.get("email") != email and row.ip is None
                    for row in deleted_audit),
                    "email и IP удалённого аккаунта не должны оставаться в журнале")
                redis_tasks = db.scalars(select(DeletionTask).where(
                    DeletionTask.user_id == deletion_id,
                    DeletionTask.job_id == deletion_job_id,
                    DeletionTask.kind == "redis",
                )).all()
                check(len(redis_tasks) == 1,
                      "ошибка очистки Redis должна оставить долговечное намерение")
                linked_audit = next((row for row in deleted_audit
                                     if row.action == "account.link.google"), None)
                check(linked_audit is not None
                      and linked_audit.meta == {"provider": "google"},
                      "удаление должно сохранить несекретные подробности старого события")
                unrelated_audit = db.execute(select(AuditLog).where(
                    AuditLog.user_id == unrelated_user_id)).scalars().all()
                check(len(unrelated_audit) == 1
                      and unrelated_audit[0].meta.get("email") == unrelated_email
                      and str(unrelated_audit[0].ip) == "203.0.113.11",
                      "удаление не должно менять журнал другого аккаунта")
            blobs.delete_prefix = lambda prefix: (deleted_prefixes.append(prefix), 1)[1]
            with patch.object(bus, "clear", return_value=False):
                cleanup.cleanup_expired()
            with session_factory()() as db:
                marker = db.get(Job, deletion_job_id)
                check(marker is not None and marker.source_url == ""
                      and marker.platform == "" and marker.started_at is None,
                      "маркер задачи нужен для уборки позднего re-render")
                try:
                    uploads._put(db, marker, "nonexistent.mp4", "late.mp4", "horizontal")
                    check(False, "поздняя перерисовка не должна заливать файл")
                except RuntimeError as exc:
                    check(str(exc) == "account_deleted",
                          "поздняя заливка должна останавливаться на удалённом аккаунте")
            check(len(deleted_prefixes) >= 2,
                  "уборка должна повторить удаление объектов после сбоя")
            with session_factory()() as db:
                db.get(User, deletion_id).deleted_at = sessions.now() - timedelta(days=91)
                db.commit()
            with patch.object(bus, "clear", return_value=False), \
                    patch.object(settings, "deleted_account_retention_days", 90):
                cleanup.cleanup_expired()
            with session_factory()() as db:
                check(db.get(Job, deletion_job_id) is None,
                      "по окончании окна поздней перерисовки маркер удаляется")
                check(db.get(User, deletion_id) is not None,
                      "надгробие аккаунта сохраняется, пока Redis не очищен")
                redis_task_id = db.scalar(select(DeletionTask.id).where(
                    DeletionTask.user_id == deletion_id,
                    DeletionTask.job_id == deletion_job_id,
                    DeletionTask.kind == "redis",
                ))
            with patch.object(bus, "clear", return_value=True), \
                    patch.object(settings, "deleted_account_retention_days", 90):
                check(deletion_tasks.process_one(redis_task_id) is not None,
                      "очистка Redis должна повториться после восстановления")
                cleanup.cleanup_deleted_accounts()
            with session_factory()() as db:
                check(db.get(User, deletion_id) is None,
                      "надгробие удаляется после успешной очистки Redis")
        finally:
            blobs.enabled, blobs.delete_prefix = original_enabled, original_delete
            shutil.rmtree(footage.STORE_DIR, ignore_errors=True)
            footage.STORE_DIR = prior_store
        check(client.get("/api/auth/me").status_code == 401,
              "после удаления сессия обязана кончиться")

        back = client.post("/api/auth/login", json={"email": email, "password": third_password})
        check(back.status_code == 401, "в удалённый аккаунт входить нельзя")

        # Адрес освободился: тупика «занят, но войти нельзя» быть не должно.
        again = client.post("/api/auth/signup", json={
            "name": "Заново", "email": email, "password": third_password, "terms": True})
        check(again.status_code == 201,
              f"после удаления адрес обязан освободиться: {again.status_code} {again.text}")

    # Письмо уходит после ответа: проверяется тем, что при полностью сломанной
    # отправке регистрация всё равно удаётся. Раньше исключение здесь
    # превращало созданный аккаунт в ошибку сервера.
    broken = mail._send_log
    mail._send_log = lambda *_args: (_ for _ in ()).throw(RuntimeError("почта легла"))
    try:
        with TestClient(webapp.app) as client:
            survived = client.post("/api/auth/signup", json={
                "name": "Стойкий", "email": "resilient@example.com",
                "password": "пароль подлиннее", "terms": True})
            check(survived.status_code == 201,
                  f"упавшая отправка письма не должна ломать регистрацию: "
                  f"{survived.status_code} {survived.text}")
    finally:
        mail._send_log = broken

    # 4 и 5 — настройки, а не маршруты: проверяются без сервера.
    from settings import Settings

    # Способ отправки задан переменной окружения этого же процесса, поэтому
    # для проверки «не задан» её надо временно убрать: иначе настройка
    # считалась бы явной, и проверка ничего бы не значила.
    saved_backend = os.environ.pop("PEAKCLIP_MAIL_BACKEND", None)
    try:
        # _env_file=None — по той же причине: на машине разработчика в app/.env
        # может стоять настоящая почта, и тогда способ отправки считался бы
        # заданным из файла, а тест падал бы только у того, кто почту настроил.
        strict = Settings(_env_file=None,
                          database_url="postgresql+psycopg://x:y@localhost/z",
                          cors_origins=["*"])
        problems = strict.service_problems()
        check(any("CORS" in problem for problem in problems),
              "звёздочка в CORS при заданной базе обязана мешать старту")
        check(any("MAIL_BACKEND" in problem for problem in problems),
              "неявный способ отправки писем при заданной базе обязан мешать старту")
    finally:
        if saved_backend is not None:
            os.environ["PEAKCLIP_MAIL_BACKEND"] = saved_backend

    # А заданный явно — не мешает.
    relaxed = Settings(database_url="postgresql+psycopg://x:y@localhost/z",
                       cors_origins=["https://peakclip.example"],
                       mail_backend="resend",
                       legal_terms_version="pilot-v1",
                       legal_terms_url="https://peakclip.example/terms/v1",
                       legal_privacy_url="https://peakclip.example/privacy/v1",
                       music_trends=False)
    check(relaxed.service_problems() == [],
          f"явно настроенный сервис не должен жаловаться: {relaxed.service_problems()}")

    https = Settings(base_url="https://peakclip.example")
    check(https.secure_cookies is True,
          "при https кука сессии обязана уходить с признаком Secure")
    check(Settings(base_url="http://localhost:8420").secure_cookies is False,
          "на локальной машине по http Secure ставить нельзя — вход перестанет работать")
    check(Settings(base_url="http://localhost:8420",
                   cookie_secure=True).secure_cookies is True,
          "явная настройка обязана быть сильнее адреса")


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

print("аккаунты: регистрация, вход, сессии, подтверждение адреса и сброс пароля работают")
