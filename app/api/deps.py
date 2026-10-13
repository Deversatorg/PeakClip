"""Кто выполняет запрос: зависимости доступа для маршрутов.

Главное правило этого файла: **аккаунты существуют ровно тогда, когда настроена
база**. Без PEAKCLIP_DATABASE_URL хранить пользователей негде, проверять некого,
и приложение остаётся тем, чем было, — локальным инструментом на одного
человека. С базой оно становится сервисом, и тогда закрыто всё, кроме здоровья,
входа, шрифта и самой страницы.

Разделение сделано так, а не «всегда требовать вход», по одной причине: иначе
нарезать клип на своей машине стало бы нельзя, не заведя почту и не подтвердив
адрес. Это сломало бы существующий способ работы ради подсистемы, которой на
той машине нет.

Приложение при старте говорит, в каком режиме оно работает (см. app.py), а
/api/health отдаёт это полем `auth`.
"""
from fastapi import Depends, HTTPException, Request

from api.errors import fail
from auth import sessions
from models import User
from settings import settings


def accounts_enabled() -> bool:
    return bool(settings.database_url)


def db_session():
    """Сессия базы на запрос. Без настроенной базы — понятный отказ."""
    if not accounts_enabled():
        raise HTTPException(503, "База не настроена: PEAKCLIP_DATABASE_URL пуст")
    from db import get_session
    yield from get_session()


def optional_user(request: Request) -> User | None:
    """Пользователь, если вошёл. Не требует входа и не требует базы."""
    if not accounts_enabled():
        return None
    from db import session_factory
    token = request.cookies.get(sessions.COOKIE_NAME)
    if not token:
        return None
    with session_factory()() as db:
        def mark_cookie_renewal(remember_me: bool):
            request.state.session_cookie_refresh = token
            request.state.session_cookie_remember_me = remember_me

        user = sessions.resolve(
            db, token,
            # The browser's cookie must live as long as the sliding database
            # session. A middleware applies it after the response is built.
            on_renew=mark_cookie_renewal,
        )
        if user is not None:
            # Сессия могла продлиться при проверке — это надо сохранить.
            db.commit()
            db.expunge(user)
            # Чей это запрос — в журнал. Идентификатор, а не адрес почты:
            # журнал не место для личных данных, а связать его с человеком
            # при разборе всё равно можно через базу (7.2 плана).
            from obs import journal
            journal.bind(user_id=str(user.id))
        return user


def current_user(request: Request) -> User | None:
    """Требует входа — но только там, где аккаунты вообще есть.

    Возвращает None в режиме локального инструмента: обработчику в этом случае
    незачем знать, чей это запрос, потому что запрос может быть только один.
    """
    if not accounts_enabled():
        return None
    user = optional_user(request)
    if user is None:
        raise HTTPException(401, "Нужно войти")
    return user


def verified_user(user: User | None = Depends(current_user)) -> User | None:
    """Для действий, которые тратят чужие ресурсы: прогон, перерисовка.

    Неподтверждённый адрес не мешает войти и осмотреться — мешает занимать
    видеокарту. Человек, закрывший вкладку до письма, должен вернуться и
    увидеть объяснение, а не стену на входе.
    """
    if user is None:
        return None
    if user.email_verified_at is None:
        raise fail("email_not_verified", 403)
    return user


def spend(request: Request, user: User | None, action: str, limit: int,
          window_seconds: int = 3600) -> tuple[str, str]:
    """Ограничение частоты для действий, которые стоят денег (8.5 плана).

    Вход защищён с этапа 2 — там считают попытки подобрать пароль. Здесь
    другое: прогон и перерисовка занимают видеокарту, а значит, стоят
    времени, электричества и места в очереди для остальных. Тариф считает
    месячный объём, но внутри месяца ничто не мешало отправить сотню запусков
    в минуту.

    Считаем по человеку, а в режиме локального инструмента — по адресу:
    там аккаунтов нет, но защита от зациклившегося скрипта не лишняя.
    """
    from auth import ratelimit
    who = str(user.id) if user is not None else (request.client.host
                                                 if request.client else "local")
    key = f"{action}:{who}"
    allowed, backend = ratelimit.charge(key, limit, window_seconds)
    if not allowed:
        raise HTTPException(429, "Слишком часто. Подождите немного и повторите.",
                            headers={"Retry-After": str(window_seconds)})
    return key, backend


def require_admin(user: User | None = Depends(current_user)) -> User | None:
    """Лаборатория. Второй замок к флагу PEAKCLIP_LAB, а не вместо него.

    Флаг отвечает за то, есть ли маршруты в сборке; роль — за то, кому они
    доступны. Забытый в проде флаг не должен сразу означать открытую наружу
    лабораторию.
    """
    if not accounts_enabled():
        return None
    if user is None or user.role != "admin":
        raise HTTPException(403, "Только для администратора")
    return user
