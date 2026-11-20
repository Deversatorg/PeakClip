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
# Twenty application tables from both branches, three stream tables and alembic_version.
TABLES = 24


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

    # The P and M branches share an ancestor. A downgrade from the merge head
    # to an M-only revision would also unwind P, so verify the M-only rollback
    # on its own branch and then reapply the full merged head.
    url = temp_url.render_as_string(hide_password=False)
    step = alembic(["downgrade", "base"], url)
    check(step.returncode == 0, f"подготовка ветки M упала:\n{step.stdout}\n{step.stderr}")
    step = alembic(["upgrade", "f3c1a7e9b2d4"], url)
    check(step.returncode == 0, f"накат ветки M упал:\n{step.stdout}\n{step.stderr}")
    beta_tables = table_count(url)
    check(beta_tables == 14, f"ветка M должна содержать 14 таблиц, получено {beta_tables}")

    # Оценки беты (d41f7a2c9e63): шаг назад убирает ровно две её таблицы и
    # ничего больше, шаг вперёд возвращает их.
    step = alembic(["downgrade", "c5e9a1f3b7d2"], url)
    check(step.returncode == 0, f"откат оценок беты упал:\n{step.stdout}\n{step.stderr}")
    check(table_count(url) == beta_tables - 2, "откат оценок беты убрал не две таблицы")
    step = alembic(["upgrade", "f3c1a7e9b2d4"], url)
    check(step.returncode == 0, f"повторный накат оценок беты упал:\n{step.stdout}\n{step.stderr}")

    # Снимок момента (b7e2c4f19a85): шаг назад убирает только колонки moment,
    # таблицы и строки оценок остаются.
    def moment_columns():
        probe = create_engine(temp_url)
        with probe.connect() as connection:
            found = sorted(connection.execute(text(
                "SELECT table_name FROM information_schema.columns "
                "WHERE column_name = 'moment' AND table_name IN ('clip_ratings', 'clip_events')"
            )).scalars())
        probe.dispose()
        return found

    check(moment_columns() == ["clip_events", "clip_ratings"], "нет колонок снимка момента")
    step = alembic(["downgrade", "d41f7a2c9e63"], url)
    check(step.returncode == 0, f"откат снимка момента упал:\n{step.stdout}\n{step.stderr}")
    check(moment_columns() == [] and table_count(url) == beta_tables,
          "откат снимка момента убрал не только колонки")
    step = alembic(["upgrade", "f3c1a7e9b2d4"], url)
    check(step.returncode == 0 and moment_columns() == ["clip_events", "clip_ratings"],
          f"повторный накат снимка момента не вернул колонки:\n{step.stdout}\n{step.stderr}")

    from sqlalchemy.exc import IntegrityError

    probe = create_engine(temp_url)
    user_id, job_id = uuid.uuid4(), uuid.uuid4()

    def refused(statement, **params):
        try:
            with probe.begin() as connection:
                connection.execute(text(statement), params)
        except IntegrityError:
            return True
        return False

    def ratings_by(column):
        with probe.connect() as connection:
            return dict(connection.execute(text(
                f"SELECT clip_key, {column} FROM clip_ratings")).all())

    with probe.begin() as connection:
        connection.execute(text("INSERT INTO users (id, email, display_name, role, plan) "
                                "VALUES (:id, 'beta@example.com', '', 'user', 'free')"),
                           {"id": user_id})

    # Шкала 0–3 (f3c1a7e9b2d4): слова прежних оценок переносятся цифрами,
    # обратный шаг сводит цифры к словам — строки не теряются ни в одну сторону.
    step = alembic(["downgrade", "b7e2c4f19a85"], url)
    check(step.returncode == 0, f"откат шкалы 0–3 упал:\n{step.stdout}\n{step.stderr}")
    worded = ("INSERT INTO clip_ratings (id, user_id, job_id, clip_key, candidate_id, version_id, "
              "verdict, reasons, note) VALUES (:id, :user, :job, :key, '', '', :verdict, '[]', '')")
    with probe.begin() as connection:
        for key, verdict in (("w1", "take"), ("w2", "meh"), ("w3", "miss")):
            connection.execute(text(worded), {"id": uuid.uuid4(), "user": user_id,
                                              "job": job_id, "key": key, "verdict": verdict})
    step = alembic(["upgrade", "f3c1a7e9b2d4"], url)
    check(step.returncode == 0, f"накат шкалы 0–3 упал:\n{step.stdout}\n{step.stderr}")
    check(ratings_by("grade") == {"w1": 2, "w2": 1, "w3": 1},
          f"слова перенеслись не теми цифрами: {ratings_by('grade')}")
    with probe.begin() as connection:
        connection.execute(text("UPDATE clip_ratings SET grade = 3 WHERE clip_key = 'w1'"))
        connection.execute(text("UPDATE clip_ratings SET grade = 0 WHERE clip_key = 'w3'"))
    step = alembic(["downgrade", "b7e2c4f19a85"], url)
    check(step.returncode == 0 and ratings_by("verdict") == {"w1": "take", "w2": "meh",
                                                              "w3": "miss"},
          f"обратный шаг свёл цифры не к тем словам:\n{step.stderr}")
    step = alembic(["upgrade", "f3c1a7e9b2d4"], url)
    check(step.returncode == 0, f"повторный накат шкалы 0–3 упал:\n{step.stdout}\n{step.stderr}")
    with probe.begin() as connection:
        connection.execute(text("DELETE FROM clip_ratings"))

    # Ступень оценки и «одна оценка на клип» держит сама база, а не только код:
    # разметка беты — это данные для обучения, и кривая строка в них дороже
    # отказа при записи.
    rating = ("INSERT INTO clip_ratings (id, user_id, job_id, clip_key, candidate_id, version_id, "
              "grade, reasons, note) VALUES (:id, :user, :job, 'k1', '', '', :grade, '[]', '')")
    with probe.begin() as connection:
        connection.execute(text(rating), {"id": uuid.uuid4(), "user": user_id, "job": job_id,
                                          "grade": 0})
    check(refused(rating, id=uuid.uuid4(), user=user_id, job=uuid.uuid4(), grade=4),
          "база приняла ступень выше 3")
    check(refused(rating, id=uuid.uuid4(), user=user_id, job=uuid.uuid4(), grade=-1),
          "база приняла ступень ниже 0")
    check(refused(rating, id=uuid.uuid4(), user=user_id, job=job_id, grade=2),
          "база приняла вторую оценку того же клипа")
    check(refused("INSERT INTO clip_events (user_id, job_id, clip_key, candidate_id, kind, meta) "
                  "VALUES (:user, :job, '', '', 'like', '{}')", user=user_id, job=job_id),
          "база приняла сигнал незнакомого вида")
    probe.dispose()
    step = alembic(["upgrade", "head"], url)
    check(step.returncode == 0 and table_count(url) == TABLES,
          f"возврат к объединённой схеме упал:\n{step.stdout}\n{step.stderr}")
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
