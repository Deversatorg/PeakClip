"""Журнал: одна строка — одна запись, и у каждой есть `job_id` (7.2 плана).

Задача этапа: собрать историю одного прогона из двух процессов. Человек нажал
кнопку в API, задачу взял воркер, прогон упал — это три записи в двух разных
контейнерах, и связать их может только общий ключ. Ключ — `job_id`.

Два вида вывода, переключаются настройкой `PEAKCLIP_LOG_FORMAT`:

    text (умолчание)  как было: строка как строка. Машина разработчика, где
                      журнал читают глазами в терминале.
    json              одна строка — один объект с полями. Прод: так журнал
                      разбирается поиском и не рассыпается на многострочных
                      стеках.

Почему не structlog, как предлагал план. Пакет добавил бы зависимость в образ
ради одного: собрать словарь и напечатать его как JSON. Здесь это тридцать
строк на стандартной библиотеке, а образ и без того тяжёлый — в нём CUDA и
модели распознавания речи. Если понадобятся процессоры, привязки и прочее
устройство structlog, переехать можно: наружу этот модуль отдаёт три функции.

Что сюда не попадает: токены сессий, ссылки из писем, подписанные ссылки на
клипы. Журнал доступа вымарывает опасные параметры адреса (api/logs.py), а
всё остальное этот модуль не собирает в принципе — он пишет то, что ему дали.
"""
import contextvars
import json
import logging
import sys
import time

# Что известно про текущий прогон или запрос. contextvars, а не глобальные
# переменные: у воркера задача одна на процесс, а у API запросы идут
# одновременно, и в обычной переменной они перемешались бы.
_context = contextvars.ContextVar("peakclip_log_context", default={})

_component = "app"
_json_mode = False
_configured = False


class _JsonFormatter(logging.Formatter):
    """Запись журнала как один объект в одну строку."""

    def format(self, record):
        payload = {
            "ts": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(record.created)),
            "level": record.levelname.lower(),
            "component": _component,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        payload.update(_context.get())
        extra = getattr(record, "fields", None)
        if extra:
            payload.update(extra)
        if record.exc_info:
            # Стек — одним полем, а не отдельными строками: иначе одна ошибка
            # превращается в двадцать записей, между которыми вклинится чужая.
            payload["error_detail"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False)


def configure(component: str, json_mode: bool | None = None) -> None:
    """Настроить журнал процесса. Зовётся один раз при старте API и воркера."""
    global _component, _json_mode, _configured
    _component = component
    if json_mode is None:
        from settings import settings
        json_mode = settings.log_format == "json"
    _json_mode = bool(json_mode)

    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(_JsonFormatter() if _json_mode
                         else logging.Formatter("%(message)s"))
    root = logging.getLogger()
    for existing in list(root.handlers):
        root.removeHandler(existing)
    root.addHandler(handler)
    root.setLevel(logging.INFO)

    # uvicorn ставит свои обработчики при старте и своим форматом; в json-режиме
    # они дали бы вперемешку объекты и обычные строки.
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        logger = logging.getLogger(name)
        logger.handlers = [handler]
        logger.propagate = False
    _configured = True


def bind(**fields) -> None:
    """Добавить поля ко всем следующим записям этого прогона или запроса."""
    current = dict(_context.get())
    current.update({key: value for key, value in fields.items() if value is not None})
    _context.set(current)


def clear() -> None:
    _context.set({})


def event(name: str, **fields) -> None:
    """Событие приложения: `event("job_started", queue="gpu")`.

    В текстовом режиме печатается по-человечески, в json — полями.
    """
    logger = logging.getLogger("peakclip")
    if _json_mode:
        logger.info(name, extra={"fields": dict(fields, event=name)})
        return
    tail = " ".join(f"{key}={value}" for key, value in fields.items())
    logger.info(f"{name} {tail}".rstrip())


def exception(name: str, exc: BaseException, **fields) -> None:
    """Упавший прогон: событие вместе со стеком.

    В json-режиме стек уезжает одним полем записи — иначе одно падение
    превращается в два десятка строк, между которыми вклинится вывод соседней
    задачи, и собрать его обратно будет нечем. В текстовом режиме печатается
    как раньше: на своей машине стек читают глазами, сверху вниз.
    """
    logger = logging.getLogger("peakclip")
    if _json_mode:
        logger.error(name, exc_info=exc, extra={"fields": dict(fields, event=name)})
        return
    import traceback
    event(name, **fields)
    traceback.print_exception(type(exc), exc, exc.__traceback__)


def line(text: str) -> None:
    """Строка вывода пайплайна.

    Пайплайн рассказывает о себе обычным `print` — их там сотни, и переписывать
    их на logging план предлагал ещё в этапе 3; тогда это отложили, чтобы не
    смешивать с переносом прогона в другой процесс, и это решение остаётся в
    силе. Строки перехватываются и проходят здесь: в текстовом режиме — как
    были, в json — записью с `job_id`, иначе журнал прода не связать с прогоном.
    """
    if not _json_mode:
        print(text, flush=True)
        return
    logging.getLogger("peakclip.run").info(text, extra={"fields": {"event": "run_output"}})


def json_mode() -> bool:
    return _json_mode
