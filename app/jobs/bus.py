"""Что происходит с прогоном прямо сейчас: прогресс, журнал, отмена.

Веб-процесс и воркер — разные процессы (а с этапа 9 и разные машины), поэтому
общаются они через Redis, а не через переменные. Postgres для этого не годится:
снимок прогресса обновляется несколько раз в секунду и через минуту никому не
нужен — это не данные, это состояние.

Ключи живут сутки и после этого пропадают сами. Итог прогона к тому времени
давно лежит в базе; здесь остаётся только то, на что смотрят, пока ждут.

Пакет называется jobs, а не queue: модуль `queue` есть в стандартной
библиотеке, и тень на него — источник очень странных ошибок импорта.
"""
import json
import time

from settings import settings

# Сколько строк журнала держим. Прогон печатает сотни строк, смотрят обычно
# хвост, а платить за бесконечную ленту в памяти незачем.
LOG_LIMIT = 2000
TTL_SECONDS = 24 * 3600
# A separate witness for a running worker when Postgres cannot accept its
# heartbeat. The supervisor refreshes this every second; a dead worker's key
# expires well before the DB stale threshold.
WORKER_LEASE_SECONDS = 120

_client = None
_raw_client = None
_retry_at = 0.0
_RETRY_SECONDS = 5


def _key(job_id, suffix):
    return f"job:{job_id}:{suffix}"


def client():
    """Клиент Redis или None, если адрес не задан.

    None — рабочее состояние для локального инструмента без очереди: тогда
    прогресс и журнал живут в памяти процесса, как и раньше (см. memory.py).
    """
    global _client, _retry_at
    if not settings.redis_url or time.monotonic() < _retry_at:
        return None
    if _client is None:
        try:
            import redis
            _client = redis.Redis.from_url(settings.redis_url,
                                           decode_responses=True,
                                           socket_timeout=2,
                                           socket_connect_timeout=2)
            _client.ping()
            _retry_at = 0.0
        except Exception as exc:
            print(f"Очередь: Redis недоступен ({exc})", flush=True)
            _client = None
            _retry_at = time.monotonic() + _RETRY_SECONDS
    return _client


def raw_client():
    """Клиент, отдающий байты, — для RQ.

    Библиотека очереди сама декодирует ответы Redis и на клиенте с
    `decode_responses=True` падает с «'str' object has no attribute 'decode'»
    ещё до того, как возьмёт первую задачу. Нам же удобнее строки: журнал
    читается и отдаётся как текст. Поэтому клиента два, и это единственная
    причина.
    """
    global _raw_client
    if _raw_client is None:
        if client() is None:
            return None
        import redis
        _raw_client = redis.Redis.from_url(settings.redis_url,
                                           socket_timeout=5,
                                           socket_connect_timeout=5)
    return _raw_client


def available() -> bool:
    return client() is not None


def reset():
    """Забыть клиентов — для тестов, меняющих адрес на ходу."""
    global _client, _raw_client, _retry_at
    _client, _raw_client, _retry_at = None, None, 0.0


# --- прогресс -------------------------------------------------------------

def publish_progress(job_id, snapshot):
    connection = client()
    if connection is None:
        return
    try:
        connection.set(_key(job_id, "progress"), json.dumps(snapshot, ensure_ascii=False),
                       ex=TTL_SECONDS)
    except Exception as exc:
        print(f"Очередь: снимок прогресса не записан ({exc})", flush=True)


def read_progress(job_id):
    connection = client()
    if connection is None:
        return None
    try:
        raw = connection.get(_key(job_id, "progress"))
        return json.loads(raw) if raw else None
    except Exception:
        return None


# --- журнал ---------------------------------------------------------------

def append_log(job_id, line):
    connection = client()
    if connection is None:
        return
    try:
        pipeline = connection.pipeline()
        pipeline.rpush(_key(job_id, "log"), line)
        pipeline.ltrim(_key(job_id, "log"), -LOG_LIMIT, -1)
        # Общее число строк за прогон — отдельным счётчиком. По нему клиент
        # понимает, что часть строк уже срезана, и не запрашивает то, чего нет.
        pipeline.incr(_key(job_id, "log_total"))
        pipeline.expire(_key(job_id, "log"), TTL_SECONDS)
        pipeline.expire(_key(job_id, "log_total"), TTL_SECONDS)
        pipeline.execute()
    except Exception as exc:
        print(f"Очередь: строка журнала не записана ({exc})", flush=True)


def read_log(job_id, start=0):
    """Строки журнала начиная с номера `start`. Возвращает (строки, сколько всего).

    Клиент присылает то число, которое получил в прошлый раз, и получает
    только новое: раньше весь журнал уезжал в каждый ответ, а опрос идёт раз
    в 1.2 секунды — к концу прогона это сотни килобайт на каждый опрос.
    """
    connection = client()
    if connection is None:
        return [], 0
    try:
        total = int(connection.get(_key(job_id, "log_total")) or 0)
        length = connection.llen(_key(job_id, "log"))
        # Номер самой старой строки, которая ещё жива после подрезки.
        oldest = total - length
        start = max(int(start or 0), oldest)
        if start >= total:
            return [], total
        lines = connection.lrange(_key(job_id, "log"), start - oldest, -1)
        return lines, total
    except Exception:
        return [], 0


# --- отмена ---------------------------------------------------------------

def request_cancel(job_id):
    connection = client()
    if connection is None:
        return False
    try:
        return bool(connection.set(_key(job_id, "cancel"), "1", ex=TTL_SECONDS))
    except Exception as exc:
        print(f"Очередь: отмена не записана ({exc})", flush=True)
        return False


def is_cancelled(job_id) -> bool:
    connection = client()
    if connection is None:
        return False
    try:
        return connection.exists(_key(job_id, "cancel")) == 1
    except Exception:
        # Redis моргнул — считаем, что отмены не было. Ошибочно остановить
        # прогон хуже, чем ошибочно его продолжить: продолжение чинится
        # повторным нажатием, а потерянные полчаса работы — нет.
        return False


def clear(job_id):
    """Убрать всё про задачу; вернуть False, если Redis не подтвердил очистку."""
    connection = client()
    if connection is None:
        return False
    try:
        connection.delete(_key(job_id, "progress"), _key(job_id, "log"),
                          _key(job_id, "log_total"), _key(job_id, "cancel"))
        return True
    except Exception:
        return False


def touch_worker(job_id) -> bool:
    """Refresh an ephemeral worker lease independently of Postgres."""
    connection = client()
    if connection is None:
        return False
    try:
        return bool(connection.set(_key(job_id, "worker_alive"), "1",
                                   ex=WORKER_LEASE_SECONDS))
    except Exception:
        return False


def worker_alive(job_id) -> bool | None:
    """True/False for a readable Redis; None when configured Redis is down."""
    if not settings.redis_url:
        # Local mode has no worker lease by design. Keep DB-only stale-job
        # recovery working there; an outage of configured Redis is different.
        return False
    connection = client()
    if connection is None:
        return None
    try:
        return bool(connection.exists(_key(job_id, "worker_alive")))
    except Exception:
        return None


# --- что умеет воркер -------------------------------------------------------
#
# /api/ready должен сказать, есть ли у воркеров видеокарта: без NVENC нарезка
# работает, но в разы медленнее, и узнавать об этом по жалобам на скорость —
# поздно. Веб-процесс видит воркеров только через Redis, поэтому воркер при
# старте записывает сюда, что у него есть. Запись старого воркера остаётся в
# хеше, но читается только для живых (их список даёт сама RQ).

WORKER_CAPS_KEY = "workers:caps"


def register_worker(name, caps):
    connection = client()
    if connection is None:
        return
    try:
        connection.hset(WORKER_CAPS_KEY, name, json.dumps(caps, ensure_ascii=False))
    except Exception as exc:
        print(f"Очередь: возможности воркера не записаны ({exc})", flush=True)


def worker_caps():
    """{имя воркера: {что умеет}}."""
    connection = client()
    if connection is None:
        return {}
    try:
        return {name: json.loads(raw) for name, raw in connection.hgetall(WORKER_CAPS_KEY).items()}
    except Exception:
        return {}
