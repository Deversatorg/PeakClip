"""Окружение Alembic.

Адрес базы берётся из settings, а не из alembic.ini. Один источник правды на
приложение и на миграции: разъехавшись, они дают самый неприятный вид ошибки —
схему накатили не туда, где её ждут.
"""
import os
import sys

from alembic import context
from sqlalchemy import engine_from_config, pool

APP_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _path in (APP_DIR, os.path.join(APP_DIR, "src")):
    if _path not in sys.path:
        sys.path.insert(0, _path)

from db import Base  # noqa: E402
from settings import settings  # noqa: E402

import models  # noqa: E402,F401  — регистрирует все таблицы в Base.metadata

config = context.config

if not settings.database_url:
    raise SystemExit(
        "Не задан PEAKCLIP_DATABASE_URL — миграциям некуда накатываться.\n"
        "Пример: postgresql+psycopg://peakclip:peakclip@localhost:5432/peakclip"
    )
# Пароль попадает в конфигурацию Alembic, а оттуда — в сообщения об ошибках,
# поэтому знаки процента экранируются, а не подставляются как есть.
config.set_main_option("sqlalchemy.url", settings.database_url.replace("%", "%%"))

target_metadata = Base.metadata


def run_migrations_offline():
    """Сгенерировать SQL без подключения: `alembic upgrade head --sql`."""
    context.configure(
        url=settings.database_url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
        compare_server_default=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online():
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            # Без этого изменение типа колонки автогенерация не заметит, и
            # миграция молча окажется неполной.
            compare_type=True,
            compare_server_default=True,
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
