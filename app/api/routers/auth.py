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
import hashlib
import ipaddress
from urllib.parse import quote

from fastapi import (APIRouter, BackgroundTasks, Depends, HTTPException, Request,
                     Response)
from fastapi.responses import RedirectResponse
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError

from api.deps import current_user, db_session
from api.errors import fail
from api.schemas_auth import (
    ChangePasswordRequest, DeleteAccountRequest, ForgotRequest, LoginRequest,
    ResetRequest, SignupRequest, TokenRequest,
)
from auth import google, mail, passwords, ratelimit, sessions, tokens
from models import AuditLog, Invitation, Job, OAuthAccount, PilotFeedback, RenderRequest, User
from settings import settings

router = APIRouter(prefix="/api/auth")
_ACCOUNT_PROOF_LIMIT = 10
_ACCOUNT_PROOF_WINDOW_SECONDS = 600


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


def _account(user: User, db=None) -> dict:
    """Ровно те поля, которые ждёт интерфейс (frontend/src/useAccount.js).

    `fresh` — «аккаунт только что создан»: по нему вкладки профиля показывают
    пустые состояния, а не пустоту без объяснения.

    `hasPassword` — у аккаунта, созданного входом через Google, пароля нет:
    сменить его нечего, а удаление подтверждается адресом почты.

    Привязанные входы читаются запросом, а не через связь user.oauth_accounts:
    пользователь из current_user отсоединён от сессии базы (deps.optional_user),
    и ленивая загрузка связи на нём падает.
    """
    providers = []
    if db is not None:
        providers = sorted(set(db.execute(
            select(OAuthAccount.provider).where(OAuthAccount.user_id == user.id)
        ).scalars()))
    return {
        "name": user.display_name,
        "email": user.email,
        "createdAt": user.created_at.isoformat(),
        "fresh": user.email_verified_at is None,
        "role": user.role,
        "plan": user.plan,
        "emailVerified": user.email_verified_at is not None,
        "hasPassword": user.password_hash is not None,
        "providers": providers,
    }


def _check_account_proof(user: User, supplied: str,
                         *, invalid_code: str = "credentials_invalid",
                         allow_email_proof: bool = False) -> None:
    """Throttle authenticated password/email proofs shared by sensitive actions.

    A stolen session must not turn password change or account deletion into an
    unlimited online password oracle. Count attempts before verification so
    concurrent guesses are bounded too; refund a successful proof so normal
    account maintenance does not consume the failure budget.
    """
    key = f"account-proof:{user.id}"
    allowed, backend = ratelimit.charge(
        key, _ACCOUNT_PROOF_LIMIT, window_seconds=_ACCOUNT_PROOF_WINDOW_SECONDS)
    if not allowed:
        raise fail("rate_limited", 429)

    if user.password_hash is None:
        valid = allow_email_proof and supplied.strip().lower() == user.email
    else:
        valid = passwords.verify_password(user.password_hash, supplied)
    if not valid:
        raise fail(invalid_code, 401)

    ratelimit.refund(key, backend)


def _lock_live_user(db, user_id):
    return db.execute(select(User).where(
        User.id == user_id, User.deleted_at.is_(None),
    ).with_for_update().execution_options(populate_existing=True)).scalar_one_or_none()


@router.post("/signup", status_code=201)
def signup(payload: SignupRequest, request: Request, response: Response,
           background: BackgroundTasks, db=Depends(db_session)):
    if not payload.terms:
        raise fail("terms_required")
    if settings.legal_published and payload.terms_version != settings.legal_terms_version:
        raise fail("terms_outdated")
    accepted_terms_version = (
        settings.legal_terms_version if settings.legal_published else "local-preview")

    email = payload.email.strip().lower()
    client_ip = _client_ip(request)
    invite = None
    if settings.invites_required:
        # Bound token lookups without letting invalid guesses exhaust the
        # smaller signup budget for everyone behind the same NAT.
        if not ratelimit.hit(f"signup:invite-probe:ip:{client_ip}", 60):
            raise fail("rate_limited", 429)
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

    # Charge actual signups only after invite validation, before hashing the
    # password or creating a user. Open signup keeps the same 10/min IP cap.
    if not ratelimit.hit(f"signup:ip:{client_ip}", 10):
        raise fail("rate_limited", 429)

    # In the closed pilot, an unknown invite must not be able to throttle a
    # legitimate recipient. Charge the address only after validating the code.
    email_key = hashlib.sha256(email.encode("utf-8")).hexdigest()
    if not ratelimit.hit(f"signup:email:{email_key}", 5, window_seconds=600):
        raise fail("rate_limited", 429)

    user = User(
        email=email,
        password_hash=passwords.hash_password(payload.password),
        display_name=payload.name or email.split("@")[0],
        accepted_terms_at=sessions.now(),
        accepted_terms_version=accepted_terms_version,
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
    client_ip = _client_ip(request)
    ip_key = f"login:ip:{client_ip}"
    email_hash = hashlib.sha256(email.encode("utf-8")).hexdigest()
    pair_key = f"login:email-ip:{email_hash}:{client_ip}"
    email_key = f"login:email-soft:{email_hash}"
    limit = settings.login_attempts_per_minute
    # The IP budget survives a successful login: otherwise one known password
    # resets the budget for guesses at every other account behind that IP.
    # Pairing the ordinary email limit with IP prevents attackers on other
    # networks from locking the account owner out. The larger email-wide cap
    # still bounds distributed guesses without making five failures fatal.
    ip_allowed, ip_backend = ratelimit.charge(ip_key, limit)
    if not ip_allowed:
        raise fail("rate_limited", 429)
    pair_allowed, pair_backend = ratelimit.charge(pair_key, limit)
    if (not pair_allowed or not ratelimit.hit(email_key, max(50, limit * 20),
                                             window_seconds=600)):
        raise fail("rate_limited", 429)

    user = db.execute(
        select(User).where(User.email == email, User.deleted_at.is_(None))
    ).scalar_one_or_none()

    # verify_password считает фиктивный хеш, если пользователя нет: ответ
    # «не подошло» обязан занимать одинаковое время в обоих случаях.
    verified_hash = user.password_hash if user is not None else None
    if not passwords.verify_password(verified_hash, payload.password):
        raise fail("credentials_invalid", 401)

    # The password can change while Argon2 runs. Refresh the ORM identity
    # under the same lock password changes take before revoking sessions.
    user = _lock_live_user(db, user.id)
    if user is None or user.password_hash != verified_hash:
        raise fail("credentials_invalid", 401)

    if passwords.needs_rehash(user.password_hash):
        try:
            user.password_hash = passwords.hash_password(payload.password)
        except passwords.PasswordWorkBusy:
            # The current hash has been verified and can be upgraded on a later login.
            pass

    token = sessions.create(db, user, request.headers.get("user-agent", ""),
                            _client_ip(request), remember_me=payload.remember)
    db.commit()

    # Return only this successful attempt, retaining every earlier failure.
    # The email-wide soft cap deliberately still counts all attempts.
    ratelimit.refund(ip_key, ip_backend)
    ratelimit.refund(pair_key, pair_backend)
    sessions.set_cookie(response, token, remember_me=payload.remember)
    return _account(user, db)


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
def me(user: User = Depends(current_user), db=Depends(db_session)):
    return _account(user, db)


@router.post("/email/verify")
def verify_email(payload: TokenRequest, db=Depends(db_session)):
    user = tokens.consume(db, payload.token, tokens.VERIFY)
    if user is None:
        raise fail("token_expired", 400)
    if user.email_verified_at is None:
        user.email_verified_at = sessions.now()
    db.commit()
    return {"email": user.email}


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
    # A failed resend must not invalidate a link the user already received.
    # Verification links remain individually one-use and expire after 24 h.
    token = tokens.issue(db, user, tokens.VERIFY, revoke_previous=False)
    db.commit()
    if not mail.send_verification(user.email, token):
        # Два разных разговора с человеком. `mail_unreachable` — до почтового
        # сервиса не достучались (пропадает связь): повторить через минуту
        # имеет смысл. `mail_failed` — сервис ответил отказом: повтор не
        # поможет, чинить надо настройку. Раньше оба случая назывались
        # «почтовый сервис отказал», и при обрыве связи это было неправдой.
        # Подробности — в журнале сервера (без адреса).
        code = "mail_unreachable" if mail.failure_kind() == "unreachable" else "mail_failed"
        raise fail(code, 502)
    return {"delivery": mail.delivery()}


@router.post("/password/forgot", status_code=204)
def forgot_password(payload: ForgotRequest, request: Request,
                    background: BackgroundTasks, db=Depends(db_session)):
    email = payload.email.strip().lower()
    if not ratelimit.hit(f"forgot:ip:{_client_ip(request)}", 5):
        raise fail("rate_limited", 429)

    # Limit each address across IPs. Keep the same 204 for registered and
    # unknown addresses, and leave the previous reset link valid during the
    # cooldown. The digest keeps email addresses out of Redis key names.
    email_key = hashlib.sha256(email.encode("utf-8")).hexdigest()
    if not ratelimit.hit(f"forgot:email:{email_key}:10m", 1, window_seconds=600):
        return
    if not ratelimit.hit(f"forgot:email:{email_key}:1h", 3, window_seconds=3600):
        return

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
    if user is not None:
        user = _lock_live_user(db, user.id)
    if user is None:
        raise fail("token_expired", 400)
    user.password_hash = passwords.hash_password(payload.password)
    # Ссылка сброса пришла письмом на этот адрес — владение им доказано так же,
    # как ссылкой подтверждения. Без этого человек, так и не открывший первое
    # письмо, после сброса снова упирался в «подтвердите адрес» перед нарезкой.
    if user.email_verified_at is None:
        user.email_verified_at = sessions.now()
    # Сброс пароля выбивает все сессии, включая ту, из которой его сбрасывают:
    # если пароль уводили, у того, кто увёл, доступ обязан кончиться сейчас.
    sessions.revoke_all(db, user)
    db.commit()
    sessions.clear_cookie(response)


@router.post("/password/change", status_code=204)
def change_password(payload: ChangePasswordRequest, request: Request,
                    user: User = Depends(current_user), db=Depends(db_session)):
    verified_hash = user.password_hash
    _check_account_proof(user, payload.current_password)
    user = _lock_live_user(db, user.id)
    if user is None or user.password_hash != verified_hash:
        raise fail("credentials_invalid", 401)
    user.password_hash = passwords.hash_password(payload.new_password)
    # Все устройства, кроме текущего: человек, меняющий пароль, остаётся
    # работать, остальные входят заново.
    sessions.revoke_all(db, user, keep_token=request.cookies.get(sessions.COOKIE_NAME))
    db.commit()


# --- вход через Google --------------------------------------------------------
#
# Как устроен сам обмен — в auth/google.py. Здесь — что делать с человеком,
# которого Google подтвердил.


def _back_with_error(code: str) -> RedirectResponse:
    """Вернуть на окно входа с кодом ошибки. Текст подберёт интерфейс."""
    response = RedirectResponse(f"/login?auth_error={quote(code)}", status_code=303)
    response.delete_cookie(google.STASH_COOKIE, path=google.STASH_PATH)
    return response


def _google_user(db, data: dict, ip: str | None) -> User:
    """Найти, привязать или завести аккаунт по данным Google.

    Три случая, по порядку:

      1. Этот Google-аккаунт уже привязан — вход в тот профиль.
      2. Есть профиль с тем же адресом — привязка. Только если Google
         подтвердил адрес: иначе владелец Google-аккаунта с чужим адресом
         получил бы доступ к чужому профилю.
      3. Нет ни того, ни другого — новый профиль, адрес сразу подтверждён.

    Во втором случае есть ловушка. Кто-то мог зарегистрировать чужой адрес с
    паролем и так и не подтвердить его: письмо ушло владельцу, а не ему. Если
    настоящий владелец потом входит через Google, привязка без оговорок
    оставила бы тому человеку рабочий пароль к уже подтверждённому аккаунту.
    Поэтому у неподтверждённого профиля при привязке пароль стирается, а его
    сессии отзываются: доказал владение адресом только Google-вход.
    """
    sub = str(data["sub"])
    link = db.execute(select(OAuthAccount).where(
        OAuthAccount.provider == google.PROVIDER,
        OAuthAccount.provider_user_id == sub)).scalar_one_or_none()
    if link is not None:
        user = db.get(User, link.user_id)
        if user is not None and user.deleted_at is None:
            return user
        # Привязка к удалённому профилю осталась с тех времён, когда удаление
        # её не убирало. Такой профиль не воскрешаем — заводим новый.
        db.delete(link)
        db.flush()

    email = str(data.get("email") or "").strip().lower()
    if not email or not google.email_verified(data):
        raise google.GoogleError("google_unverified")

    user = db.execute(select(User).where(
        User.email == email, User.deleted_at.is_(None),
    ).with_for_update().execution_options(populate_existing=True)).scalar_one_or_none()
    if user is None:
        # Google подтверждает адрес, но не факт приглашения. В закрытом пилоте
        # сначала регистрируются по инвайту; затем Google можно привязать.
        if settings.invites_required:
            raise google.GoogleError("google_invite_required")
        if settings.legal_published:
            # Google sign-in has no legal-version acknowledgement parameter.
            # Public deployments must not create an account through this path.
            raise google.GoogleError("terms_required")
        name = str(data.get("name") or "").strip() or email.split("@")[0]
        user = User(email=email, password_hash=None, display_name=name[:80],
                    email_verified_at=sessions.now(),
                    # Локальный preview без опубликованных документов; публичный
                    # сервис выше блокирует создание через Google.
                    accepted_terms_at=sessions.now(),
                    accepted_terms_version="local-preview")
        db.add(user)
        db.flush()
        action = "account.create.google"
    else:
        if user.email_verified_at is None:
            user.password_hash = None
            sessions.revoke_all(db, user)
            user.email_verified_at = sessions.now()
        action = "account.link.google"

    db.add(OAuthAccount(user_id=user.id, provider=google.PROVIDER, provider_user_id=sub))
    db.add(AuditLog(user_id=user.id, action=action, meta={"email": email}, ip=ip))
    db.flush()
    return user


@router.get("/google/start")
def google_start(request: Request, next: str | None = None):
    """Переход в Google. Состояние перехода — в короткоживущей куке."""
    if not settings.google_enabled:
        return _back_with_error("google_off")
    target, stash = google.begin(next)
    response = RedirectResponse(target, status_code=303)
    response.set_cookie(
        google.STASH_COOKIE, stash, max_age=google.STASH_SECONDS, httponly=True,
        secure=settings.secure_cookies,
        # Lax, а не Strict: возврат из Google — переход верхнего уровня с
        # чужого сайта, и Strict куку на нём не отдал бы.
        samesite="lax", path=google.STASH_PATH)
    return response


@router.get("/google/callback")
def google_callback(request: Request, code: str | None = None,
                    state: str | None = None, error: str | None = None,
                    db=Depends(db_session)):
    if not settings.google_enabled:
        return _back_with_error("google_off")
    # Человек нажал «Отмена» на странице Google.
    if error:
        return _back_with_error("google_denied")

    stash = google.read_stash(request.cookies.get(google.STASH_COOKIE))
    if not code or not google.state_matches(stash, state):
        # Кука истекла (десять минут на странице Google) или возврат начат не
        # этим браузером. Во втором случае это и есть попытка подделки.
        return _back_with_error("google_state")

    ip = _client_ip(request)
    if not ratelimit.hit(f"google:ip:{ip}", 20):
        return _back_with_error("rate_limited")

    try:
        data = google.exchange(code, stash["verifier"])
        user = _google_user(db, data, ip)
        token = sessions.create(db, user, request.headers.get("user-agent", ""), ip)
        db.commit()
    except google.GoogleError as exc:
        db.rollback()
        return _back_with_error(exc.code)
    except IntegrityError:
        # Два входа одним аккаунтом одновременно: второй упёрся в уникальность.
        # Повторное нажатие найдёт привязку первого.
        db.rollback()
        return _back_with_error("google_failed")

    response = RedirectResponse(stash["next"], status_code=303)
    sessions.set_cookie(response, token)
    response.delete_cookie(google.STASH_COOKIE, path=google.STASH_PATH)
    return response


@router.post("/account/delete", status_code=204)
def delete_account(payload: DeleteAccountRequest, request: Request,
                   response: Response, user: User = Depends(current_user),
                   db=Depends(db_session)):
    # Uploads, link downloads, preparation and teaser generation hold the
    # same owner lease until their last filesystem write. If any is active,
    # leave the account intact so deletion can be retried safely.
    from api.footage_slots import owner_slot

    with owner_slot(str(user.id)):
        return _delete_account_locked(payload, request, response, user, db)


def _delete_account_locked(payload: DeleteAccountRequest, request: Request,
                           response: Response, user: User, db):
    """Удаление аккаунта: вход прекращается сразу, очистка повторяется при сбое.

    Строка помечается `deleted_at` как маркер для повторной уборки. Ни войти,
    ни восстановить сессию после этого нельзя: пароль стёрт, сессии удалены.

    Адрес почты освобождается заменой на надгробие. Иначе получился бы тупик:
    уникальность адреса не дала бы зарегистрироваться заново, а вход отвечал
    бы «не подошло», потому что удалённых он не ищет. Журнал действий остаётся
    привязан к user_id, но email и IP удаляются из его записей.
    """
    # Та же блокировка строки, что и при постановке новой задачи. Удаление
    # не должно соревноваться с запросом, который ещё ставит её в очередь.
    user = db.execute(select(User).where(User.id == user.id).with_for_update()).scalar_one()
    active = db.execute(select(Job.id).where(
        Job.user_id == user.id, Job.status.in_(("queued", "running", "publishing")))
        .limit(1)).first()
    if active:
        raise fail("active_job", 409)
    if user.password_hash is None:
        # Аккаунт из входа через Google: пароля нет и не было. Подтверждение —
        # собственный адрес почты: его помнит владелец, а случайное нажатие
        # или чужая открытая вкладка его не наберут.
        _check_account_proof(user, payload.password, invalid_code="confirm_mismatch",
                             allow_email_proof=True)
    else:
        _check_account_proof(user, payload.password)

    # A direct version switch/restore is not represented by a Job or RQ row.
    # It holds this nonblocking advisory lock until its S3 writes finish.
    from jobs.edit_lock import try_user_edit_lock
    if not try_user_edit_lock(db, user.id):
        raise fail("active_job", 409)

    # Renders have no Job row: they live in RQ. Never remove a user's files
    # while a queued or running render can still write another version.
    from jobs import queue
    from redis.exceptions import RedisError
    try:
        if queue.has_active_render(user.id):
            raise fail("active_job", 409)
    except (queue.RenderQueueUnavailable, RedisError) as exc:
        raise HTTPException(503, "render_queue_unavailable",
                            headers={"Retry-After": "30"}) from exc

    # Keep the event history under the tombstone user ID, but remove direct
    # identifiers from older rows and avoid writing them to the deletion event.
    # Assignment is required for SQLAlchemy JSON columns to persist changes.
    for entry in db.execute(
            select(AuditLog).where(AuditLog.user_id == user.id)).scalars():
        if isinstance(entry.meta, dict) and "email" in entry.meta:
            entry.meta = {key: value for key, value in entry.meta.items()
                          if key != "email"}
        entry.ip = None
    db.add(AuditLog(user_id=user.id, action="account.delete",
                    meta={}, ip=None))

    # Приглашение хранит адрес отдельно от строки пользователя. После
    # надгробия его уже нельзя найти по email, поэтому убираем сейчас.
    db.execute(delete(Invitation).where(Invitation.email == user.email))

    # Привязки к Google — сразу: иначе следующий вход тем же Google-аккаунтом
    # нашёл бы удалённый профиль вместо того, чтобы завести новый.
    db.execute(delete(OAuthAccount).where(OAuthAccount.user_id == user.id))
    db.execute(delete(PilotFeedback).where(PilotFeedback.user_id == user.id))
    db.execute(delete(RenderRequest).where(RenderRequest.user_id == user.id))
    user.deleted_at = sessions.now()
    user.email = f"deleted-{user.id}@deleted.invalid"
    user.password_hash = None
    user.display_name = ""
    sessions.revoke_all(db, user)
    db.commit()

    # Файлы чистим сразу. Сбой бакета не отменяет закрытие аккаунта: локальные
    # файлы и данные в БД очищаются сейчас, а часовая уборка повторит бакет.
    from jobs.cleanup import remove_user_files
    try:
        remove_user_files(user.id)
    except Exception as exc:  # noqa: BLE001 — см. комментарий выше
        print(f"Удаление аккаунта: файлы не убраны ({exc})", flush=True)
    sessions.clear_cookie(response)
