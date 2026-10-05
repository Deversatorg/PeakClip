"""Счётчики попыток: сколько раз за минуту с этого адреса и с этого IP.

Два хранилища. Redis — общий на все процессы, так и надо в проде. Память
процесса — запасной вариант, когда адрес Redis не задан: на машине разработчика
процесс один, и счётчик в нём честный.

Разница существенна, и её стоит понимать: с несколькими процессами счётчик в
памяти делится на их число, то есть лимит по факту становится во столько же раз
выше. Поэтому в проде Redis обязателен, и об этом ругается /api/ready (этап 6).
"""
import threading
import time

from settings import settings

_local_hits: dict[str, list[float]] = {}
_local_lock = threading.Lock()
_redis = None
_redis_retry_at = 0.0
_RETRY_SECONDS = 5


def _client():
    """Клиент Redis или None. Создаётся при первом обращении, не на импорте."""
    global _redis, _redis_retry_at
    if not settings.redis_url or time.monotonic() < _redis_retry_at:
        return None
    if _redis is None:
        try:
            import redis
            _redis = redis.Redis.from_url(settings.redis_url, socket_timeout=1,
                                          socket_connect_timeout=1)
            _redis.ping()
            _redis_retry_at = 0.0
        except Exception as exc:
            print(f"Лимитер: Redis недоступен ({exc}), считаю в памяти процесса",
                  flush=True)
            _redis = None
            _redis_retry_at = time.monotonic() + _RETRY_SECONDS
            return None
    return _redis


def hit(key: str, limit: int, window_seconds: int = 60) -> bool:
    """Засчитать попытку. False — лимит исчерпан.

    Упавший Redis не должен закрывать вход всем: при ошибке считаем в памяти,
    а не отказываем. Лимитер — защита от перебора, а не от работы.
    """
    allowed, _backend = charge(key, limit, window_seconds)
    return allowed


def charge(key: str, limit: int, window_seconds: int = 60) -> tuple[bool, str]:
    """Count an attempt and identify where it was stored for a possible refund."""
    global _redis, _redis_retry_at
    client = _client()
    if client is not None:
        try:
            # Обе команды одним конвейером, и срок жизни ставится всегда, а не
            # только на первой попытке. Раньше это были два отдельных вызова:
            # сбой между ними оставлял ключ вечным, и человек, у которого так
            # совпало, получал отказ во входе навсегда — сбрасывать счётчик
            # было бы некому.
            #
            # `expire(..., nx=True)` ставит срок только если его ещё нет:
            # окно отсчитывается от первой попытки, а не едет от каждой
            # следующей.
            pipeline = client.pipeline()
            pipeline.incr(key)
            pipeline.expire(key, window_seconds, nx=True)
            count = pipeline.execute()[0]
            return count <= limit, "redis"
        except Exception as exc:
            print(f"Лимитер: ошибка Redis ({exc}), считаю в памяти процесса",
                  flush=True)
            _redis = None
            _redis_retry_at = time.monotonic() + _RETRY_SECONDS

    now = time.monotonic()
    with _local_lock:
        hits = [stamp for stamp in _local_hits.get(key, ()) if now - stamp < window_seconds]
        hits.append(now)
        _local_hits[key] = hits
        # Уборка: без неё словарь растёт на каждый новый ключ и живёт вечно.
        if len(_local_hits) > 10000:
            for stale_key, stamps in list(_local_hits.items()):
                if not stamps or now - stamps[-1] > window_seconds:
                    _local_hits.pop(stale_key, None)
        return len(hits) <= limit, "local"


def refund(key: str, backend: str) -> None:
    """Undo one rejected expensive action without resetting earlier attempts."""
    if backend == "redis":
        client = _client()
        if client is not None:
            try:
                # An expired key must stay expired: DECR alone creates -1
                # without a TTL and could corrupt later rate decisions.
                client.eval(
                    "if redis.call('EXISTS', KEYS[1]) == 1 and "
                    "tonumber(redis.call('GET', KEYS[1])) > 0 then "
                    "return redis.call('DECR', KEYS[1]) end return 0", 1, key)
                return
            except Exception as exc:
                print(f"Лимитер: не удалось вернуть попытку ({type(exc).__name__})",
                      flush=True)
        return
    with _local_lock:
        hits = _local_hits.get(key)
        if hits:
            hits.pop()
            if not hits:
                _local_hits.pop(key, None)


def reset(key: str) -> None:
    """Забыть счётчик — после удачного входа перебирать уже нечего."""
    client = _client()
    if client is not None:
        try:
            client.delete(key)
        except Exception:
            pass
    with _local_lock:
        _local_hits.pop(key, None)
