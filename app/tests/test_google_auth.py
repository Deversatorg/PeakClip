"""Вход через Google: переход, возврат, привязка и защита от подделок.

Как и test_auth, работает на СВОЕЙ базе: создаёт её, накатывает схему, в конце
удаляет. Сам Google не вызывается: ответ token endpoint подменён, id_token
собирается здесь же. Проверяется всё, что решает наш сервер, — state, адресат
токена, привязка к существующему аккаунту, ловушка с неподтверждённым адресом,
открытый редирект и удаление аккаунта без пароля.

Без PEAKCLIP_DATABASE_URL тест пропускается с нулевым кодом.

    py tests/test_google_auth.py
"""
import base64
import json
import os
import subprocess
import sys
import time
import uuid
from contextlib import redirect_stdout
from io import StringIO
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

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

source = make_url(SOURCE_URL)
temp_name = f"peakclip_googletest_{uuid.uuid4().hex[:8]}"
temp_url = source.set(database=temp_name).render_as_string(hide_password=False)
admin_engine = create_engine(source.set(database="postgres"), isolation_level="AUTOCOMMIT")
try:
    with admin_engine.connect() as connection:
        connection.execute(text(f'CREATE DATABASE "{temp_name}"'))
except Exception as exc:
    print(f"пропущен: не удалось создать временную базу ({exc})")
    admin_engine.dispose()
    sys.exit(0)

CLIENT_ID = "test-client.apps.googleusercontent.com"
os.environ["PEAKCLIP_DATABASE_URL"] = temp_url
os.environ["PEAKCLIP_INVITES_REQUIRED"] = "false"  # существующий сценарий открытого сервиса
os.environ["PEAKCLIP_LAB"] = "false"
os.environ["PEAKCLIP_MAIL_BACKEND"] = "log"
os.environ["PEAKCLIP_CORS_ORIGINS"] = "http://testserver"
os.environ["PEAKCLIP_BASE_URL"] = "http://localhost:8420"
os.environ["PEAKCLIP_GOOGLE_CLIENT_ID"] = CLIENT_ID
os.environ["PEAKCLIP_GOOGLE_CLIENT_SECRET"] = "test-secret"

failures = []


def check(condition, message):
    if not condition:
        failures.append(message)
    return condition


def b64(data) -> str:
    raw = json.dumps(data).encode() if isinstance(data, dict) else data
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def id_token(sub, email, verified=True, aud=CLIENT_ID, name="Тестер Google",
             iss="https://accounts.google.com", exp=None):
    payload = {"sub": sub, "email": email, "email_verified": verified, "aud": aud,
               "iss": iss, "exp": exp if exp is not None else time.time() + 3600,
               "name": name}
    return f"{b64({'alg': 'RS256'})}.{b64(payload)}.{b64(b'signature')}"


def run():
    migrate = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=APP, env=dict(os.environ, PYTHONIOENCODING="utf-8"),
        capture_output=True, text=True, encoding="utf-8", errors="replace")
    if not check(migrate.returncode == 0,
                 f"схема не накатилась:\n{migrate.stdout}\n{migrate.stderr}"):
        return

    from fastapi.testclient import TestClient

    import app as webapp
    from auth import google, mail
    from db import session_factory
    from models import OAuthAccount, User
    from settings import settings
    from sqlalchemy import func, select

    mail._send_log = lambda *_args: None

    # Ответ token endpoint Google подменяется: какой id_token вернёт «Google»,
    # решает сам тест.
    next_token = {"value": None}
    exchanged = []

    def fake_post(url, data=None, timeout=None):
        exchanged.append(data)
        return SimpleNamespace(status_code=200, text="",
                               json=lambda: {"id_token": next_token["value"]})

    google.requests.post = fake_post

    # The provider may echo submitted values in an error response. Keep its
    # body out of logs even when token exchange fails.
    marker = "private-code-do-not-log"
    google.requests.post = lambda *_args, **_kwargs: SimpleNamespace(
        status_code=400, text=marker)
    captured = StringIO()
    with redirect_stdout(captured):
        try:
            google.exchange(marker, "verifier")
            check(False, "отказ Google принят как успешный вход")
        except google.GoogleError:
            pass
    check(marker not in captured.getvalue(),
          "тело отказа Google с кодом попало в журнал")
    google.requests.post = fake_post

    def users_count():
        with session_factory()() as db:
            return db.execute(select(func.count()).select_from(User)).scalar_one()

    def sign_in(client, token, next_path="/history"):
        """Весь путь: переход в Google, затем возврат с кодом."""
        start = client.get(f"/api/auth/google/start?next={next_path}", follow_redirects=False)
        state = parse_qs(urlparse(start.headers["location"]).query)["state"][0]
        next_token["value"] = token
        return client.get(f"/api/auth/google/callback?code=abc&state={state}",
                          follow_redirects=False)

    with TestClient(webapp.app) as client:
        check(client.get("/api/health").json().get("google") is True,
              "health обязан сказать интерфейсу, что вход через Google есть")

        # --- переход в Google -----------------------------------------------
        start = client.get("/api/auth/google/start?next=/history", follow_redirects=False)
        check(start.status_code == 303, f"старт: {start.status_code}")
        target = urlparse(start.headers.get("location", ""))
        query = parse_qs(target.query)
        check(f"{target.scheme}://{target.netloc}{target.path}" == google.AUTHORIZE_URL,
              f"старт ведёт не в Google: {start.headers.get('location')}")
        check(query.get("code_challenge_method") == ["S256"], "нет PKCE в переходе")
        check(query.get("redirect_uri") == ["http://localhost:8420/api/auth/google/callback"],
              f"адрес возврата: {query.get('redirect_uri')}")
        check(google.STASH_COOKIE in start.cookies, "нет куки с состоянием перехода")

        # --- подделанный или устаревший возврат -----------------------------
        forged = client.get("/api/auth/google/callback?code=abc&state=чужой",
                            follow_redirects=False)
        check(forged.headers.get("location") == "/login?auth_error=google_state",
              f"чужой state обязан отбиваться: {forged.headers.get('location')}")
        check(not exchanged, "с чужим state код не должен меняться у Google")

        cancelled = client.get("/api/auth/google/callback?error=access_denied",
                               follow_redirects=False)
        check(cancelled.headers.get("location") == "/login?auth_error=google_denied",
              f"отмена на странице Google: {cancelled.headers.get('location')}")

        # --- новый человек --------------------------------------------------
        before = users_count()
        done = sign_in(client, id_token("g-100", "New.Person@Example.com"))
        check(done.status_code == 303 and done.headers.get("location") == "/history",
              f"вход должен вернуть туда, откуда начинали: {done.status_code} "
              f"{done.headers.get('location')}")
        check(exchanged and exchanged[-1].get("code_verifier"),
              "при обмене кода не ушёл секрет PKCE")
        me = client.get("/api/auth/me").json()
        check(me.get("email") == "new.person@example.com", f"адрес: {me.get('email')}")
        check(me.get("emailVerified") is True, "адрес из Google уже подтверждён")
        check(me.get("hasPassword") is False, "у аккаунта из Google нет пароля")
        check(me.get("providers") == ["google"], f"привязки: {me.get('providers')}")
        check(users_count() == before + 1, "должен появиться ровно один аккаунт")

        # Google сам по себе не даёт право создать аккаунт в закрытом пилоте.
        settings.invites_required = True
        try:
            denied = sign_in(client, id_token("g-uninvited", "uninvited@example.com"))
            check(denied.headers.get("location") == "/login?auth_error=google_invite_required",
                  f"Google обошёл инвайт: {denied.headers.get('location')}")
            check(users_count() == before + 1, "отклонённый Google-вход создал аккаунт")
            allowed = sign_in(client, id_token("g-100", "new.person@example.com"))
            check(allowed.headers.get("location") == "/history",
                  "существующий аккаунт должен входить через Google и в закрытом пилоте")
        finally:
            settings.invites_required = False

        # Повторный вход тем же Google-аккаунтом — тот же профиль.
        client.post("/api/auth/logout")
        sign_in(client, id_token("g-100", "new.person@example.com"))
        check(users_count() == before + 1, "повторный вход не должен заводить второй аккаунт")
        check(client.get("/api/auth/me").status_code == 200, "повторный вход не удался")

        # --- открытый редирект ----------------------------------------------
        client.post("/api/auth/logout")
        evil = sign_in(client, id_token("g-100", "new.person@example.com"),
                       next_path="https://evil.example/steal")
        check(evil.headers.get("location") == "/",
              f"внешний адрес после входа — открытый редирект: {evil.headers.get('location')}")
        evil2 = sign_in(client, id_token("g-100", "new.person@example.com"),
                        next_path="//evil.example")
        check(evil2.headers.get("location") == "/",
              f"//хост — тот же внешний адрес: {evil2.headers.get('location')}")

        # --- токен не для нас и неподтверждённый адрес -----------------------
        client.post("/api/auth/logout")
        foreign = sign_in(client, id_token("g-200", "x@example.com", aud="чужое-приложение"))
        check(foreign.headers.get("location") == "/login?auth_error=google_failed",
              f"токен другому приложению обязан отбиваться: {foreign.headers.get('location')}")
        stale = sign_in(client, id_token("g-200", "x@example.com", exp=time.time() - 3600))
        check(stale.headers.get("location") == "/login?auth_error=google_failed",
              "просроченный токен обязан отбиваться")
        unverified = sign_in(client, id_token("g-300", "u@example.com", verified=False))
        check(unverified.headers.get("location") == "/login?auth_error=google_unverified",
              f"неподтверждённый адрес: {unverified.headers.get('location')}")

    # --- ловушка: адрес заранее занят чужим паролем -----------------------------
    # Кто-то зарегистрировал адрес владельца со своим паролем и не подтвердил его.
    with TestClient(webapp.app) as squatter, TestClient(webapp.app) as owner:
        victim = "victim@example.com"
        squat = squatter.post("/api/auth/signup", json={
            "name": "Захватчик", "email": victim, "password": "пароль захватчика",
            "terms": True})
        check(squat.status_code == 201, f"регистрация захватчика: {squat.status_code}")

        linked = sign_in(owner, id_token("g-400", victim), next_path="/")
        check(linked.headers.get("location") == "/", f"вход владельца: {linked.headers}")
        me = owner.get("/api/auth/me").json()
        check(me.get("providers") == ["google"] and me.get("emailVerified") is True,
              f"профиль должен привязаться и стать подтверждённым: {me}")
        check(me.get("hasPassword") is False,
              "пароль, поставленный до подтверждения адреса, обязан стираться")
        check(squatter.get("/api/auth/me").status_code == 401,
              "сессия того, кто занял адрес, обязана отозваться")
        relogin = squatter.post("/api/auth/login",
                                json={"email": victim, "password": "пароль захватчика"})
        check(relogin.status_code == 401,
              f"старый пароль к чужому адресу не должен подходить: {relogin.status_code}")

    # --- удаление аккаунта без пароля --------------------------------------------
    with TestClient(webapp.app) as client:
        sign_in(client, id_token("g-500", "leaver@example.com"), next_path="/")
        with session_factory()() as db:
            first_id = db.execute(select(User.id).where(
                User.email == "leaver@example.com")).scalar_one()

        wrong = client.post("/api/auth/account/delete", json={"password": "other@example.com"})
        check(wrong.status_code == 401 and wrong.json().get("detail") == "confirm_mismatch",
              f"чужой адрес не должен подтверждать удаление: {wrong.status_code} {wrong.text}")
        gone = client.post("/api/auth/account/delete", json={"password": "Leaver@Example.com "})
        check(gone.status_code == 204, f"удаление по адресу: {gone.status_code} {gone.text}")
        with session_factory()() as db:
            links = db.execute(select(func.count()).select_from(OAuthAccount).where(
                OAuthAccount.user_id == first_id)).scalar_one()
        check(links == 0, "привязка к Google обязана уходить вместе с аккаунтом")

        # Тот же Google-аккаунт после удаления — новый профиль, а не воскресший.
        sign_in(client, id_token("g-500", "leaver@example.com"), next_path="/")
        with session_factory()() as db:
            fresh_id = db.execute(select(User.id).where(
                User.email == "leaver@example.com",
                User.deleted_at.is_(None))).scalar_one_or_none()
        check(fresh_id is not None and fresh_id != first_id,
              "после удаления вход через Google обязан заводить новый аккаунт")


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

print("вход через Google: переход, возврат, привязка и защита от подделок работают")
