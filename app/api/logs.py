"""Что не должно попадать в журналы (этап 6.9).

Журнал доступа uvicorn пишет адрес запроса целиком, вместе со строкой
параметров. Ссылки из писем открываются как

    GET /verify-email?token=...      подтверждение адреса
    GET /reset-password?token=...    сброс пароля

и токен из них — это ключ от чужого аккаунта: кто читает журнал, тот
сбрасывает пароль. Поэтому значения опасных параметров вымарываются до
того, как строка уйдёт в журнал. Остальной адрес остаётся: по нему разбирают,
что происходило.
"""
import logging
import re

# Параметры, значение которых — секрет или чужие данные: токены из писем,
# ссылка на запись (в ней бывают личные параметры площадки) и адрес клипа —
# у редактора это подписанная ссылка на хранилище, открывающая файл.
SENSITIVE = ("token", "code", "url", "password", "clip")
_PATTERN = re.compile(r"([?&](?:%s)=)[^&#\s]*" % "|".join(SENSITIVE), re.IGNORECASE)


def redact(path):
    """«/reset-password?token=abc» → «/reset-password?token=***»."""
    return _PATTERN.sub(r"\1***", path)


class RedactQuery(logging.Filter):
    """Фильтр для журнала uvicorn.access: вымарывает опасные параметры.

    uvicorn передаёт в запись кортеж (адрес клиента, метод, путь с
    параметрами, версия HTTP, код ответа); меняется только путь.
    """

    def filter(self, record):
        args = record.args
        if isinstance(args, tuple) and len(args) >= 3 and isinstance(args[2], str):
            record.args = args[:2] + (redact(args[2]),) + args[3:]
        return True


def install():
    """Повесить фильтр на журнал доступа. Повторный вызов ничего не удваивает."""
    access = logging.getLogger("uvicorn.access")
    if not any(isinstance(item, RedactQuery) for item in access.filters):
        access.addFilter(RedactQuery())
