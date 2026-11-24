"""Хеширование паролей.

argon2id. Параметры подобраны замером на этой машине (RTX 3050 Ti Laptop,
Python 3.13, argon2-cffi 25.1), медиана из семи проверок:

    проходов  память    verify
    3         64 МиБ     49 мс   <- умолчание argon2-cffi, вдвое ниже цели
    4         64 МиБ     68 мс
    6         64 МиБ    106 мс
    5         96 МиБ    113 мс   <- выбрано
    6         96 МиБ    137 мс
    4        128 МиБ    128 мс
    3        192 МиБ    149 мс

Цель — 100–250 мс на проверку: быстрее дешевеет перебор, медленнее вход
начинает ощущаться задержкой. Взят вариант ближе к нижней границе намеренно:
сервер под нагрузкой и с более слабым процессором будет считать дольше, и
запас нужен именно там, а не здесь.

Память важна не меньше проходов и умножается на число одновременных операций.
Общий для всех маршрутов семафор ограничивает этот пик в каждом процессе API.

Старые хеши не ломаются: `needs_rehash` замечает смену параметров, и при
ближайшем удачном входе хеш пересчитывается (см. login в api/routers/auth.py).
"""
from contextlib import contextmanager
from threading import BoundedSemaphore

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError, VerificationError

TIME_COST = 5
MEMORY_COST = 96 * 1024  # КиБ
PARALLELISM = 4
MAX_CONCURRENT_OPERATIONS = 2
_slots = BoundedSemaphore(MAX_CONCURRENT_OPERATIONS)

# Нижняя граница совпадает с validation.js на стороне интерфейса. Верхняя нужна
# не от жадности: argon2 честно прожуёт мегабайтную строку, потратив на это
# процессор, и это бесплатный способ его занять.
MIN_LENGTH = 8
MAX_LENGTH = 128

_hasher = PasswordHasher(time_cost=TIME_COST, memory_cost=MEMORY_COST,
                         parallelism=PARALLELISM)

# Хеш заведомо недостижимого пароля. Нужен для входа по несуществующему адресу:
# ответ обязан быть неотличим не только на вид, но и по времени, иначе перебор
# адресов делается секундомером.
_DUMMY_HASH = _hasher.hash("password-that-nobody-has-" + "x" * 32)


class PasswordWorkBusy(RuntimeError):
    """All Argon2 slots in this API process are occupied."""


@contextmanager
def _operation():
    if not _slots.acquire(blocking=False):
        raise PasswordWorkBusy
    try:
        yield
    finally:
        _slots.release()


def hash_password(password: str) -> str:
    with _operation():
        return _hasher.hash(password)


def verify_password(stored_hash: str | None, password: str) -> bool:
    """Проверка с одинаковым временем ответа для любого исхода.

    `stored_hash=None` — это аккаунт без пароля (вход через Twitch или Google)
    либо несуществующий человек. В обоих случаях считаем фиктивный хеш и
    отвечаем «нет»: ветка «пользователя нет» не должна возвращаться быстрее.
    """
    with _operation():
        try:
            _hasher.verify(stored_hash or _DUMMY_HASH, password)
        except (VerifyMismatchError, VerificationError, InvalidHashError):
            return False
    return bool(stored_hash)


def needs_rehash(stored_hash: str) -> bool:
    """Параметры сменились — пересчитать хеш при ближайшем удачном входе."""
    try:
        return _hasher.check_needs_rehash(stored_hash)
    except InvalidHashError:
        return True
