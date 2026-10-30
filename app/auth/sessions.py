"""Сессии входа: выдача, проверка, отзыв и куки.

В базе лежит не токен, а его sha256. Для сверки хеша достаточно, для
предъявления — нет: утёкший дамп базы не должен давать вход.

Почему непрозрачный токен, а не JWT: отзыв. «Выйти на всех устройствах»,
отзыв при смене пароля и список устройств — всё это запросы к таблице. JWT
потребовал бы ровно такой же таблицы плюс подпись сверху, то есть больше кода
при том же результате.
"""
import hashlib
import secrets
from datetime import datetime, timedelta, timezone

from sqlalchemy import select, update

from models import Session, User
from settings import settings

COOKIE_NAME = "peakclip_session"
# Раз в сутки, а не на каждый запрос: страница опрашивает прогресс раз в 1.2 с,
# и продление на каждом запросе означало бы запись в базу с той же частотой.
RENEW_AFTER = timedelta(days=1)
# A remembered browser cookie outlives the server's idle expiry. The server
# still rejects it after session_days of inactivity. This avoids setting the
# authentication cookie from delayed background requests: their late responses
# could otherwise overwrite a newer account's login cookie in the browser.
REMEMBER_COOKIE_MAX_DAYS = 365


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def now() -> datetime:
    return datetime.now(timezone.utc)


def create(db, user: User, user_agent: str = "", ip: str | None = None,
           remember_me: bool = True) -> str:
    """Новая сессия. Возвращает токен — единственный раз, когда он существует."""
    token = secrets.token_urlsafe(32)
    db.add(Session(
        user_id=user.id,
        token_hash=_hash(token),
        user_agent=(user_agent or "")[:400],
        ip=ip,
        expires_at=now() + timedelta(days=settings.session_days),
        remember_me=remember_me,
    ))
    db.flush()
    return token


def resolve(db, token: str | None) -> User | None:
    """Пользователь по токену куки, либо None.

    Просроченная и отозванная сессии неотличимы от несуществующей: наружу это
    один и тот же ответ «войдите заново».
    """
    if not token:
        return None
    session = db.execute(
        select(Session).where(Session.token_hash == _hash(token))
    ).scalar_one_or_none()
    if session is None or session.revoked_at is not None:
        return None
    if session.expires_at <= now():
        return None

    user = db.get(User, session.user_id)
    if user is None or user.deleted_at is not None:
        return None

    renewed = now() - session.last_seen_at >= RENEW_AFTER
    if renewed:
        renewed_at = now()
        session.last_seen_at = renewed_at
        session.expires_at = renewed_at + timedelta(days=settings.session_days)
    return user


def revoke(db, token: str | None) -> None:
    if not token:
        return
    db.execute(
        update(Session)
        .where(Session.token_hash == _hash(token), Session.revoked_at.is_(None))
        .values(revoked_at=now())
    )


def revoke_all(db, user: User, keep_token: str | None = None) -> int:
    """Выйти на всех устройствах. `keep_token` оставляет текущее.

    Используется и при смене пароля: тот, кто увёл пароль, должен потерять
    доступ в тот же момент, а не через месяц жизни своей сессии.
    """
    condition = [Session.user_id == user.id, Session.revoked_at.is_(None)]
    if keep_token:
        condition.append(Session.token_hash != _hash(keep_token))
    result = db.execute(update(Session).where(*condition).values(revoked_at=now()))
    return result.rowcount or 0


def set_cookie(response, token: str, remember_me: bool = True) -> None:
    """Use a session cookie when the person clears «Запомнить меня»."""
    options = {}
    if remember_me:
        options["max_age"] = max(settings.session_days, REMEMBER_COOKIE_MAX_DAYS) * 24 * 3600
    response.set_cookie(
        COOKIE_NAME,
        token,
        httponly=True,
        # Решение про Secure принимает settings: явная настройка, а если её
        # нет — адрес сервиса. Умолчания «выключено» здесь больше нет.
        secure=settings.secure_cookies,
        # Lax, а не Strict: по ссылке из письма-подтверждения человек должен
        # попадать уже вошедшим. Межсайтовые POST куки при Lax не получают —
        # это и есть защита от подделки запросов, вместе с проверкой Origin.
        samesite="lax",
        path="/",
        **options,
    )


def clear_cookie(response) -> None:
    response.delete_cookie(COOKIE_NAME, path="/")
