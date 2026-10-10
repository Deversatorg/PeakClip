"""Одноразовые токены писем: подтверждение адреса и сброс пароля.

Хранятся хешем, как и сессии, и по той же причине. Живут коротко и сгорают при
первом использовании: ссылка из письма, которая работает второй раз, — это
ссылка, которая работает и у того, кто прочитал письмо после вас.
"""
import hashlib
import secrets
from datetime import timedelta

from sqlalchemy import select

from auth.sessions import now
from models import EmailToken, User

VERIFY = "verify"
RESET = "reset"

# Подтверждение адреса живёт сутки: письмо могут открыть вечером следующего дня.
# Сброс пароля — час: это ключ от аккаунта, и лежать ему негде.
TTL = {VERIFY: timedelta(hours=24), RESET: timedelta(hours=1)}


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def hash_token(token: str) -> str:
    return _hash(token)


def issue(db, user: User, kind: str, *, revoke_previous: bool = True) -> str:
    """Новый токен. Для сброса пароля прежние ссылки гасятся сразу.

    Повторное письмо подтверждения может не дойти; вызывающий маршрут вправе
    сохранить уже доставленные ссылки до их истечения или использования.
    """
    if revoke_previous:
        db.execute(
            EmailToken.__table__.update()
            .where(EmailToken.user_id == user.id,
                   EmailToken.kind == kind,
                   EmailToken.used_at.is_(None))
            .values(used_at=now())
        )
    token = secrets.token_urlsafe(32)
    db.add(EmailToken(
        user_id=user.id,
        kind=kind,
        token_hash=_hash(token),
        expires_at=now() + TTL[kind],
    ))
    db.flush()
    return token


def consume(db, token: str, kind: str) -> User | None:
    """Проверить и погасить. None — просрочен, использован или не существует.

    Все три случая снаружи неразличимы намеренно: по разнице ответов подбирают
    существующие токены.
    """
    if not token:
        return None
    row = db.execute(
        select(EmailToken).where(EmailToken.token_hash == _hash(token),
                                 EmailToken.kind == kind).with_for_update()
    ).scalar_one_or_none()
    if row is None or row.used_at is not None or row.expires_at <= now():
        return None
    user = db.get(User, row.user_id)
    if user is None or user.deleted_at is not None:
        return None
    row.used_at = now()
    return user
