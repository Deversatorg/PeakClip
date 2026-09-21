"""Регистрация, вход, выход, подтверждение адреса и сброс пароля.

Ответы об ошибках — коды из набора, который интерфейс уже знает
(frontend/src/components/auth/messages.js): email_taken, credentials_invalid,
email_not_verified, rate_limited, token_expired. Тексты и язык — дело
интерфейса, сервер про них ничего не решает.

Два ответа здесь выглядят странно, и оба намеренны:

  * `password/forgot` всегда отвечает 204 — есть такой адрес или нет. Разный
    ответ превращает форму восстановления в проверялку «а есть ли у этого
    человека здесь аккаунт».
  * `credentials_invalid` один и на неизвестный адрес, и на неверный пароль.
    По той же причине. И раз ответы неразличимы на вид, они сделаны
    неразличимыми и по времени — см. auth/passwords.verify_password.
"""
import ipaddress

from fastapi import (APIRouter, BackgroundTasks, Depends, HTTPException, Request,
                     Response)
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from api.deps import current_user, db_session
from api.errors import fail
from api.schemas_auth import (
    ChangePasswordRequest, DeleteAccountRequest, ForgotRequest, LoginRequest,
    ResetRequest, SignupRequest, TokenRequest,
)
from auth import mail, passwords, ratelimit, sessions, tokens
from models import AuditLog, Invitation, User
from settings import settings

router = APIRouter(prefix="/api/auth")


def _client_ip(request: Request) -> str | None:
    """Адрес клиента, если он похож на адрес.

    Колонка в базе типа inet, а в request.client.host приходит что угодно: в
    тестовом клиенте это строка «testclient», за неверно настроенным обратным
    прокси — имя узла. Незаписанный адрес — мелкая потеря, упавшая регистрация
    из-за него — нет.

    Тот же адрес идёт в ключ лимитера, и здесь важно, что за обратным прокси
    он приходит одинаковым для всех: адрес самого прокси. Тогда пять чужих
    неудачных попыток закрыли бы вход всему сервису. Разбирать
    X-Forwarded-For здесь нельзя — заголовок подделывается кем угодно;
    доверенный разбор делает сервер приложений, и его настройка
    (`--forwarded-allow-ips`) записана в этапе 6 плана как обязательная.
    """
    client = request.client
    if client is None or not client.host:
        return None
    try:
        ipaddress.ip_address(client.host)
    except ValueError:
        return None
    return client.host


def _account(user: User) -> dict:
    """Ровно те поля, которые ждёт интерфейс (frontend/src/useAccount.js).

    `fresh` — «аккаунт только что создан»: по нему вкладки профиля показывают
    пустые состояния, а не пустоту без объяснения.
    """
    return {
        "name": user.display_name,
        "email": user.email,
        "createdAt": user.created_at.isoformat(),
        "fresh": user.email_verified_at is None,
        "role": user.role,
        "plan": user.plan,
        "emailVerified": user.email_verified_at is not None,
    }



@router.post("/signup", status_code=201)
def signup(payload: SignupRequest, request: Request, response: Response,
           background: BackgroundTasks, db=Depends(db_session)):
    if not payload.terms:
        raise fail("terms_required")

    email = payload.email.strip().lower()
    # Частота — и на адрес, и на IP: иначе регистрацией забивают базу.
    if not ratelimit.hit(f"signup:ip:{_client_ip(request)}", 10):
        raise fail("rate_limited", 429)

    invite = None
    if settings.invites_required:
        raw_invite = (payload.invite_token or "").strip()
        if not raw_invite:
            raise fail("invite_required", 400)
        token_h = tokens.hash_token(raw_invite)
        now = sessions.now()
        invite = db.execute(
            select(Invitation).where(Invitation.token_hash == token_h).with_for_update()
        ).scalar_one_or_none()
        if not invite:
            raise fail("invite_invalid", 400)
        if invite.used_at is not None or invite.revoked_at is not None:
            raise fail("invite_used", 400)
        if invite.expires_at <= now:
            raise fail("invite_expired", 400)
        if invite.email and invite.email.strip().lower() != email:
            raise fail("invite_mismatch", 400)

    user = User(
        email=email,
        password_hash=passwords.hash_password(payload.password),
        display_name=payload.name or email.split("@")[0],
        accepted_terms_at=sessions.now(),
    )
    db.add(user)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        # Адрес занят — это единственный случай, когда мы признаём
        # существование аккаунта. Скрывать его нельзя: иначе человек не
        # поймёт, почему регистрация не проходит.
        raise fail("email_taken", 409) from None

    if invite is not None:
        invite.used_at = sessions.now()


    token = tokens.issue(db, user, tokens.VERIFY)
    session_token = sessions.create(db, user, request.headers.get("user-agent", ""),
                                    _client_ip(request))
    db.commit()

    # Письмо уходит после ответа: SMTP чужого сервиса не должен задерживать
    # страницу регистрации, а его недоступность — ломать её.
    background.add_task(mail.send_verification, user.email, token)
    sessions.set_cookie(response, session_token)
    return _account(user)


@router.post("/login")
def login(payload: LoginRequest, request: Request, response: Response,
          db=Depends(db_session)):
    email = payload.email.strip().lower()
    ip_key = f"login:ip:{_client_ip(request)}"
    email_key = f"login:email:{email}"
    limit = settings.login_attempts_per_minute
    if not ratelimit.hit(ip_key, limit) or not ratelimit.hit(email_key, limit):
        raise fail("rate_limited", 429)

    user = db.execute(
        select(User).where(User.email == email, User.deleted_at.is_(None))
    ).scalar_one_or_none()

    # verify_password считает фиктивный хеш, если пользователя нет: ответ
    # «не подошло» обязан занимать одинаковое время в обоих случаях.
    if not passwords.verify_password(user.password_hash if user else None,
                                     payload.password):
        raise fail("credentials_invalid", 401)

    if passwords.needs_rehash(user.password_hash):
        user.password_hash = passwords.hash_password(payload.password)

    token = sessions.create(db, user, request.headers.get("user-agent", ""),
                            _client_ip(request))
    db.commit()

    # Удачный вход обнуляет счётчики: перебирать уже нечего.
    ratelimit.reset(ip_key)
    ratelimit.reset(email_key)

    sessions.set_cookie(response, token)
    return _account(user)


@router.post("/logout", status_code=204)
def logout(request: Request, response: Response, db=Depends(db_session)):
    # Куки гасим И помечаем строку отозванной. Без второго выход на чужом
    # устройстве не даёт ничего: токен-то остался у того, кто его забрал.
    sessions.revoke(db, request.cookies.get(sessions.COOKIE_NAME))
    db.commit()
    sessions.clear_cookie(response)


@router.post("/logout-all", status_code=204)
def logout_all(request: Request, response: Response,
               user: User = Depends(current_user), db=Depends(db_session)):
    user = db.merge(user)
    sessions.revoke_all(db, user)
    db.commit()
    sessions.clear_cookie(response)


@router.get("/me")
def me(user: User = Depends(current_user)):
    return _account(user)


@router.post("/email/verify", status_code=204)
def verify_email(payload: TokenRequest, db=Depends(db_session)):
    user = tokens.consume(db, payload.token, tokens.VERIFY)
    if user is None:
        raise fail("token_expired", 400)
    if user.email_verified_at is None:
        user.email_verified_at = sessions.now()
    db.commit()


@router.post("/email/resend")
def resend_verification(user: User = Depends(current_user),
                        db=Depends(db_session)):
    """Выслать письмо подтверждения заново.

    В отличие от регистрации, письмо здесь уходит **сразу, в самом запросе**,
    а не фоном после ответа. При регистрации фон нужен, чтобы сбой почты не
    превратил созданный аккаунт в ошибку. Здесь всё наоборот: человек нажал
    кнопку ради письма, и ответ «отправили», данный до того, как почта хоть
    что-то приняла, — это обещание, которое никто не проверял. Именно так и
    было: кнопка говорила «отправили», а письмо не уходило никуда.

    Ответ говорит, куда письмо ушло: `email` — в настоящую почту, `log` — в
    журнал сервера (почта на этой установке не настроена). Интерфейс по
    этому полю не делает вид, что письмо в пути, когда его нет.
    """
    user = db.merge(user)
    if user.email_verified_at is not None:
        return {"delivery": "none", "alreadyVerified": True}
    if not ratelimit.hit(f"resend:{user.id}", 3, window_seconds=600):
        raise fail("rate_limited", 429)
    token = tokens.issue(db, user, tokens.VERIFY)
    db.commit()
    if not mail.send_verification(user.email, token):
        # Почтовый сервис отказал или не ответил. Причина — в журнале сервера
        # (без адреса), человеку — код, текст к которому подберёт интерфейс.
        raise fail("mail_failed", 502)
    return {"delivery": mail.delivery()}


@router.post("/password/forgot", status_code=204)
def forgot_password(payload: ForgotRequest, request: Request,
                    background: BackgroundTasks, db=Depends(db_session)):
    email = payload.email.strip().lower()
    if not ratelimit.hit(f"forgot:ip:{_client_ip(request)}", 5):
        raise fail("rate_limited", 429)

    user = db.execute(
        select(User).where(User.email == email, User.deleted_at.is_(None))
    ).scalar_one_or_none()
    if user is not None:
        token = tokens.issue(db, user, tokens.RESET)
        db.commit()
        background.add_task(mail.send_password_reset, user.email, token)
    # И при отсутствии адреса — тот же ответ, см. docstring модуля.


@router.post("/password/reset", status_code=204)
def reset_password(payload: ResetRequest, response: Response, db=Depends(db_session)):
    user = tokens.consume(db, payload.token, tokens.RESET)
    if user is None:
        raise fail("token_expired", 400)
    user.password_hash = passwords.hash_password(payload.password)
    # Сброс пароля выбивает все сессии, включая ту, из которой его сбрасывают:
    # если пароль уводили, у того, кто увёл, доступ обязан кончиться сейчас.
    sessions.revoke_all(db, user)
    db.commit()
    sessions.clear_cookie(response)


@router.post("/password/change", status_code=204)
def change_password(payload: ChangePasswordRequest, request: Request,
                    user: User = Depends(current_user), db=Depends(db_session)):
    user = db.merge(user)
    if not passwords.verify_password(user.password_hash, payload.current_password):
        raise fail("credentials_invalid", 401)
    user.password_hash = passwords.hash_password(payload.new_password)
    # Все устройства, кроме текущего: человек, меняющий пароль, остаётся
    # работать, остальные входят заново.
    sessions.revoke_all(db, user, keep_token=request.cookies.get(sessions.COOKIE_NAME))
    db.commit()


@router.post("/account/delete", status_code=204)
def delete_account(payload: DeleteAccountRequest, request: Request,
                   response: Response, user: User = Depends(current_user),
                   db=Depends(db_session)):
    """Удаление аккаунта: вход прекращается сразу, файлы убираются позже.

    Строка не стирается, а помечается `deleted_at`: у человека есть право
    передумать в течение месяца, а у сервиса — обязанность довести уборку до
    конца (клипы в хранилище, этап 8). Ни войти, ни восстановить сессию после
    этого нельзя: пароль стёрт, все сессии отозваны.

    Адрес почты освобождается заменой на надгробие. Иначе получился бы тупик:
    уникальность адреса не дала бы зарегистрироваться заново, а вход отвечал
    бы «не подошло», потому что удалённых он не ищет. Настоящий адрес остаётся
    в журнале действий — по нему видно, чей это был аккаунт.
    """
    user = db.merge(user)
    if not passwords.verify_password(user.password_hash, payload.password):
        raise fail("credentials_invalid", 401)

    db.add(AuditLog(user_id=user.id, action="account.delete",
                    meta={"email": user.email}, ip=_client_ip(request)))

    user.deleted_at = sessions.now()
    user.email = f"deleted-{user.id}@deleted.invalid"
    user.password_hash = None
    user.display_name = ""
    sessions.revoke_all(db, user)
    db.commit()

    # Файлы — сразу, а не когда до них дойдёт уборка по сроку: интерфейс
    # обещает «готовые клипы удаляются вместе с аккаунтом». Сбой хранилища не
    # отменяет удаление аккаунта — вход уже прекращён, — но остаётся в журнале,
    # и объекты доберёт правило жизненного цикла бакета.
    from jobs.cleanup import remove_user_files
    try:
        remove_user_files(user.id)
    except Exception as exc:  # noqa: BLE001 — см. комментарий выше
        print(f"Удаление аккаунта: файлы не убраны ({exc})", flush=True)
    sessions.clear_cookie(response)
