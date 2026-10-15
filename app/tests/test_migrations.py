"""Схема накатывается, откатывается и накатывается снова.

Проверяется не «миграция написана», а «миграцией можно пользоваться»: откат
обязан работать так же, как накат, иначе неудачный выкат чинится руками в
боевой базе.

Тест создаёт СВОЮ базу и удаляет её за собой. Гонять его по базе разработчика
нельзя: downgrade base — это удаление всех таблиц, и «проверка» стоила бы всех
данных.

Без PEAKCLIP_DATABASE_URL тест пропускается с нулевым кодом возврата: на машине
без Postgres набор тестов обязан оставаться зелёным, иначе его перестанут
запускать целиком.

    py tests/test_migrations.py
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

URL = os.environ.get("PEAKCLIP_DATABASE_URL", "").strip()
if not URL:
    print("пропущен: не задан PEAKCLIP_DATABASE_URL (Postgres не нужен для остальных тестов)")
    sys.exit(0)

try:
    from sqlalchemy import create_engine, text
    from sqlalchemy.engine import make_url
except ImportError as exc:  # pragma: no cover — окружение без requirements-db.txt
    print(f"пропущен: нет зависимостей базы ({exc})")
    sys.exit(0)

failures = []
# Семнадцать таблиц приложения плюс alembic_version.
TABLES = 18


def check(condition, message):
    if not condition:
        failures.append(message)
    return condition


def alembic(command, database_url):
    """Запускает alembic отдельным процессом — так же, как это делает деплой."""
    env = dict(os.environ, PEAKCLIP_DATABASE_URL=database_url, PYTHONIOENCODING="utf-8")
    return subprocess.run([sys.executable, "-m", "alembic", *command],
                          cwd=APP, env=env, capture_output=True, text=True,
                          encoding="utf-8", errors="replace")


def table_count(database_url):
    engine = create_engine(database_url, poolclass=None)
    try:
        with engine.connect() as connection:
            return connection.execute(text(
                "SELECT count(*) FROM information_schema.tables "
                "WHERE table_schema = 'public'")).scalar()
    finally:
        engine.dispose()


source = make_url(URL)
temp_name = f"peakclip_migtest_{uuid.uuid4().hex[:8]}"
# CREATE DATABASE не выполняется внутри транзакции, отсюда AUTOCOMMIT.
admin = create_engine(source.set(database="postgres"),
                      isolation_level="AUTOCOMMIT")
temp_url = source.set(database=temp_name)

try:
    with admin.connect() as connection:
        connection.execute(text(f'CREATE DATABASE "{temp_name}"'))
except Exception as exc:
    print(f"пропущен: не удалось создать временную базу ({exc})")
    admin.dispose()
    sys.exit(0)

try:
    up = alembic(["upgrade", "head"], temp_url.render_as_string(hide_password=False))
    check(up.returncode == 0, f"upgrade head упал:\n{up.stdout}\n{up.stderr}")

    after_upgrade = table_count(temp_url.render_as_string(hide_password=False))
    # Seventeen application tables plus alembic_version.
    check(after_upgrade == TABLES,
          f"после наката таблиц {after_upgrade}, ожидалось {TABLES}")
    probe = create_engine(temp_url)
    with probe.connect() as connection:
        user_columns = {row[0]: row[1] for row in connection.execute(text(
            "SELECT column_name, is_nullable FROM information_schema.columns "
            "WHERE table_schema = 'public' AND table_name = 'users'"))}
    probe.dispose()
    check(user_columns.get("accepted_terms_version") == "YES",
          "legal acceptance migration must add a nullable users version column")

    probe = create_engine(temp_url)
    with probe.connect() as connection:
        job_columns = {row[0]: (row[1], row[2]) for row in connection.execute(text(
            "SELECT column_name, is_nullable, column_default FROM information_schema.columns "
            "WHERE table_schema = 'public' AND table_name = 'jobs'"))}
        edit_claim_columns = {row[0]: row[1] for row in connection.execute(text(
            "SELECT column_name, is_nullable FROM information_schema.columns "
            "WHERE table_schema = 'public' AND table_name = 'run_edit_claims'"))}
        render_columns = {row[0]: row[1] for row in connection.execute(text(
            "SELECT column_name, is_nullable FROM information_schema.columns "
            "WHERE table_schema = 'public' AND table_name = 'render_requests'"))}
    probe.dispose()
    check(job_columns.get("retention_state", (None, None))[0] == "NO" and
          "live" in str(job_columns.get("retention_state", (None, None))[1]),
          "run retention state must be non-null and default to live")
    check(job_columns.get("retention_claim_token", (None,))[0] == "YES" and
          job_columns.get("retention_claim_until", (None,))[0] == "YES",
          "run retention claim fields must be nullable")
    check(edit_claim_columns == {"run_id": "NO", "render_id": "NO",
                                 "kind": "NO", "created_at": "NO"},
          f"run edit claim columns: {edit_claim_columns}")
    check(render_columns.get("id") == "NO" and
          render_columns.get("user_id") == "NO" and
          render_columns.get("status") == "NO" and
          render_columns.get("result") == "YES",
          f"render request columns: {render_columns}")

    down = alembic(["downgrade", "base"], temp_url.render_as_string(hide_password=False))
    check(down.returncode == 0, f"downgrade base упал:\n{down.stdout}\n{down.stderr}")

    after_downgrade = table_count(temp_url.render_as_string(hide_password=False))
    # Остаётся только alembic_version: это её собственная бухгалтерия.
    check(after_downgrade == 1,
          f"после отката таблиц {after_downgrade}, ожидалась 1 (alembic_version)")

    again = alembic(["upgrade", "head"], temp_url.render_as_string(hide_password=False))
    check(again.returncode == 0, f"повторный upgrade head упал:\n{again.stdout}\n{again.stderr}")
    check(table_count(temp_url.render_as_string(hide_password=False)) == TABLES,
          "повторный накат не восстановил схему")

    # Тарифы — не только таблица, но и стартовые цифры: без строки «free»
    # каждый новый аккаунт упирался бы во внешний ключ при регистрации.
    probe = create_engine(temp_url)
    with probe.connect() as connection:
        plans = dict(connection.execute(text("SELECT id, monthly_minutes FROM plans")).all())
        free = connection.execute(text("""
            SELECT monthly_minutes, max_vod_minutes, max_clips,
                   max_height, retention_days FROM plans WHERE id = 'free'
        """)).one()
    probe.dispose()
    check(plans == {"free": 120, "pro": 3000}, f"стартовые тарифы: {plans}")
    check(tuple(free) == (120, 60, 3, 720, 7), f"пределы пилота: {tuple(free)}")

    # Ручную настройку пилота миграция не должна перезаписывать при откате и
    # повторном накате (проверка безопасного обновления действующей базы).
    probe = create_engine(temp_url)
    with probe.begin() as connection:
        connection.execute(text("UPDATE plans SET monthly_minutes = 130 WHERE id = 'free'"))
    probe.dispose()
    one_down = alembic(["downgrade", "e71f83a21b40"],
                       temp_url.render_as_string(hide_password=False))
    check(one_down.returncode == 0, f"откат пилотных миграций упал: {one_down.stderr}")
    one_up = alembic(["upgrade", "head"], temp_url.render_as_string(hide_password=False))
    check(one_up.returncode == 0, f"повтор пилотной миграции упал: {one_up.stderr}")
    probe = create_engine(temp_url)
    with probe.connect() as connection:
        custom_limit = connection.execute(text(
            "SELECT monthly_minutes FROM plans WHERE id = 'free'")).scalar()
    probe.dispose()
    check(custom_limit == 130, f"миграция перезаписала ручной предел: {custom_limit}")

    # Схема в базе совпадает с моделями: autogenerate на свежей базе обязан
    # находить пустоту. Иначе модель поменяли, а миграцию не написали — и
    # расхождение всплыло бы на деплое.
    empty = alembic(["check"], temp_url.render_as_string(hide_password=False))
    check(empty.returncode == 0,
          "модели разошлись со схемой — нужна новая ревизия "
          f"(alembic revision --autogenerate):\n{empty.stdout}\n{empty.stderr}")
finally:
    try:
        with admin.connect() as connection:
            connection.execute(text(
                "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                f"WHERE datname = '{temp_name}'"))
            connection.execute(text(f'DROP DATABASE IF EXISTS "{temp_name}"'))
    finally:
        admin.dispose()

if failures:
    print("ПРОВАЛЫ:")
    for line in failures:
        print(" -", line)
    sys.exit(1)

print("миграции: накат, откат и повторный накат работают; схема совпадает с моделями")
