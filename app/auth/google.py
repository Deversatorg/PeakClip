"""Вход через Google: OAuth 2.0 Authorization Code с PKCE.

Весь обмен идёт на сервере: браузер видит только переход в Google и обратно,
ни код, ни токены до него не доходят. Код меняется на токены прямым запросом
сервера к Google, секрет клиента живёт только в настройках.

Два слоя защиты у перехода туда-обратно:

  * `state` — случайная строка, которая уходит в Google и возвращается в
    адресе возврата. Её копия лежит в куке, поставленной перед переходом.
    Совпали — значит возврат начат этим же браузером, а не подсунут ссылкой
    с чужого сайта (иначе злоумышленник мог бы «войти» человека в свой
    аккаунт и смотреть, что тот нарежет).
  * PKCE — одноразовый секрет, хеш которого уходит в Google вместе с
    переходом, а сам секрет — только при обмене кода. Перехваченный по дороге
    код без секрета бесполезен.

Подпись id_token не проверяется, и это не небрежность. Токен приходит не из
браузера, а в ответе на наш собственный запрос к token endpoint Google по TLS —
для этого случая стандарт OpenID Connect (Core 1.0, 3.1.3.7, п. 6) прямо
разрешает полагаться на TLS вместо подписи. Проверяются адресат (`aud` —
наш клиент), издатель и срок: без них токен, выписанный Google другому
приложению, подошёл бы и нам.
"""
import base64
import hashlib
import json
import secrets
import time
from urllib.parse import urlencode

import requests

from settings import settings

AUTHORIZE_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
ISSUERS = {"https://accounts.google.com", "accounts.google.com"}
PROVIDER = "google"

# Кука с состоянием перехода. Живёт десять минут — на выбор аккаунта в Google
# этого хватает с запасом, а висеть дольше ей незачем. Путь — только маршруты
# Google, чтобы кука не ездила с каждым запросом к API.
STASH_COOKIE = "peakclip_oauth"
STASH_PATH = "/api/auth/google"
STASH_SECONDS = 600


class GoogleError(Exception):
    """Отказ входа через Google. `code` — код ошибки, который знает интерфейс."""

    def __init__(self, code):
        super().__init__(code)
        self.code = code


def redirect_uri() -> str:
    return settings.base_url.rstrip("/") + "/api/auth/google/callback"


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def safe_next(value: str | None) -> str:
    """Куда вернуть человека после входа — только в пределах своего сайта.

    Путь приходит из адреса, то есть его может написать кто угодно. Без
    проверки `?next=https://чужой-сайт` превратил бы вход в открытый редирект:
    ссылка «войти в Peakclip», уводящая на поддельную страницу.
    `//чужой-сайт` — тот же внешний адрес, только без схемы.
    """
    if not value or not value.startswith("/") or value.startswith("//") or "\\" in value:
        return "/"
    # Окно входа — не место назначения: после входа ему незачем открываться.
    if value.split("?", 1)[0] in ("/login", "/signup"):
        return "/"
    return value


def begin(next_path: str | None) -> tuple[str, str]:
    """Адрес перехода в Google и значение куки с состоянием."""
    state = secrets.token_urlsafe(24)
    verifier = secrets.token_urlsafe(48)
    challenge = _b64(hashlib.sha256(verifier.encode("ascii")).digest())
    query = urlencode({
        "client_id": settings.google_client_id,
        "redirect_uri": redirect_uri(),
        "response_type": "code",
        "scope": "openid email profile",
        "state": state,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        # Выбор аккаунта каждый раз: иначе на машине с несколькими Google-
        # аккаунтами вход молча брал бы последний, и выйти «в другой» было бы
        # нельзя, не разлогинившись в самом Google.
        "prompt": "select_account",
    })
    stash = _b64(json.dumps({"s": state, "v": verifier, "n": safe_next(next_path)},
                            separators=(",", ":")).encode("utf-8"))
    return f"{AUTHORIZE_URL}?{query}", stash


def read_stash(raw: str | None) -> dict | None:
    if not raw:
        return None
    try:
        padded = raw + "=" * (-len(raw) % 4)
        data = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")))
    except (ValueError, TypeError):
        return None
    if not isinstance(data, dict) or not all(isinstance(data.get(k), str) for k in "svn"):
        return None
    return {"state": data["s"], "verifier": data["v"], "next": safe_next(data["n"])}


def state_matches(stash: dict | None, state: str | None) -> bool:
    if not stash or not state:
        return False
    # Байты, а не строки: state приходит из адреса, то есть его пишет кто
    # угодно, а compare_digest на строке с не-ASCII символами падает с
    # TypeError — подставленный «state=чужой» ронял бы возврат в 500.
    return secrets.compare_digest(stash["state"].encode("utf-8"), state.encode("utf-8"))


def exchange(code: str, verifier: str) -> dict:
    """Обменять код на данные пользователя. Ошибка — GoogleError('google_failed')."""
    try:
        response = requests.post(TOKEN_URL, data={
            "code": code,
            "client_id": settings.google_client_id,
            "client_secret": settings.google_client_secret,
            "redirect_uri": redirect_uri(),
            "grant_type": "authorization_code",
            "code_verifier": verifier,
        }, timeout=10)
    except requests.RequestException as exc:
        print(f"Google: обмен кода не удался ({exc})", flush=True)
        raise GoogleError("google_failed") from exc
    if response.status_code != 200:
        # Тело ответа Google — в журнал: там причина (неверный секрет, адрес
        # возврата не совпал с указанным в консоли). Человеку она ничего не даст.
        print(f"Google: обмен кода отклонён ({response.status_code}): "
              f"{response.text[:300]}", flush=True)
        raise GoogleError("google_failed")
    try:
        id_token = response.json()["id_token"]
    except (ValueError, KeyError) as exc:
        raise GoogleError("google_failed") from exc
    return claims(id_token)


def claims(id_token: str, now: float | None = None) -> dict:
    """Полезная нагрузка id_token после проверки адресата, издателя и срока.

    Почему без проверки подписи — см. docstring модуля.
    """
    try:
        payload = id_token.split(".")[1]
        data = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    except (IndexError, ValueError, TypeError) as exc:
        raise GoogleError("google_failed") from exc
    now = time.time() if now is None else now
    audience = data.get("aud")
    audiences = audience if isinstance(audience, list) else [audience]
    if settings.google_client_id not in audiences:
        raise GoogleError("google_failed")
    if data.get("iss") not in ISSUERS:
        raise GoogleError("google_failed")
    # Минута допуска на расхождение часов между нашим сервером и Google.
    if not isinstance(data.get("exp"), (int, float)) or data["exp"] < now - 60:
        raise GoogleError("google_failed")
    if not data.get("sub"):
        raise GoogleError("google_failed")
    return data


def email_verified(data: dict) -> bool:
    # Google присылает bool, но в старых ответах встречалась строка "true".
    value = data.get("email_verified")
    return value is True or value == "true"
