"""Общие кирпичики моделей: тип идентификатора, метки времени, JSON.

Собраны в одном месте, потому что разъехаться им нельзя: две таблицы с
по-разному устроенным `created_at` — это два разных ответа на вопрос «когда»,
и выяснится это в момент, когда понадобится их сравнить.
"""
import uuid
from datetime import datetime

from sqlalchemy import DateTime, func
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

# Ключи генерирует Python (uuid4), а не база. Так строку можно собрать и знать
# её идентификатор до вставки, и не нужно расширение pgcrypto ради gen_random_uuid.
UUID_PK = UUID(as_uuid=True)


def uuid_pk() -> Mapped[uuid.UUID]:
    return mapped_column(UUID_PK, primary_key=True, default=uuid.uuid4)


def now_column() -> Mapped[datetime]:
    # timestamptz, а не naive: у сервиса пользователи в разных поясах, и
    # «время без пояса» превращается в ошибку через полгода, когда кто-нибудь
    # сравнит две такие метки.
    return mapped_column(DateTime(timezone=True), nullable=False,
                         server_default=func.now())


def updated_column() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), nullable=False,
                         server_default=func.now(), onupdate=func.now())


def ts_column(nullable=True) -> Mapped[datetime | None]:
    return mapped_column(DateTime(timezone=True), nullable=nullable)


# Параметры прогона и прочие подвижные наборы полей. JSONB, а не JSON: по нему
# работают индексы и операторы, а стоит он столько же.
JSON_COLUMN = JSONB
