"""Письма: подтверждение адреса и сброс пароля.

Два способа отправки. `log` печатает письмо в журнал целиком, вместе со
ссылкой, — этого достаточно, чтобы пройти весь путь регистрации и сброса
пароля, не заводя внешний сервис. `resend` шлёт настоящее письмо.

Способ выбирается настройкой PEAKCLIP_MAIL_BACKEND, а не кодом: переход на
настоящую почту — это ключ в .env, а не правка приложения.

Отправка не должна задерживать ответ и тем более ронять запрос: человек,
которому не ушло письмо, всё равно зарегистрирован, и сказать ему «попробуйте
ещё раз» неправильно. Поэтому ошибка отправки пишется в журнал, а запрос
завершается успехом; повторить письмо можно кнопкой.
"""
import json
import urllib.error
import urllib.request

from settings import settings

VERIFY_PATH = "/verify-email?token="
RESET_PATH = "/reset-password?token="


def _send(to: str, subject: str, text: str) -> bool:
    """Отправка не имеет права поднять исключение наружу.

    Письмо уходит уже после того, как аккаунт создан и зафиксирован в базе.
    Исключение отсюда превратило бы удачную регистрацию в ошибку сервера:
    человек увидел бы отказ, повторная попытка ответила бы «адрес занят», а
    войти он не может — он же не знает, что аккаунт создан. Поэтому любая
    беда при отправке остаётся в журнале, а письмо можно запросить заново
    кнопкой (POST /api/auth/email/resend).
    """
    try:
        if settings.mail_backend == "resend":
            return _send_resend(to, subject, text)
        _send_log(to, subject, text)
        return True
    except Exception as exc:  # noqa: BLE001 — граница подсистемы, см. docstring
        print(f"ПОЧТА: письмо не отправлено ({type(exc).__name__}: {exc})", flush=True)
        return False


def delivery() -> str:
    """Куда на этой установке уходят письма: `email` или `log`.

    Нужно интерфейсу, чтобы не говорить «отправили, проверьте почту», когда
    письмо на самом деле напечатано в журнал сервера и до почты не дойдёт.
    """
    return "email" if settings.mail_backend == "resend" else "log"


def _send_log(to: str, subject: str, text: str) -> None:
    line = "=" * 60
    print(f"\n{line}\nПИСЬМО (режим log, настоящая отправка выключена)\n"
          f"Кому:  {to}\nТема:  {subject}\n\n{text}\n{line}\n", flush=True)


def _send_resend(to: str, subject: str, text: str) -> bool:
    if not settings.resend_api_key:
        print("ПОЧТА: выбран resend, но не задан PEAKCLIP_RESEND_API_KEY — "
              "письмо не отправлено", flush=True)
        return False
    payload = json.dumps({
        "from": settings.mail_from, "to": [to], "subject": subject, "text": text,
    }).encode("utf-8")
    request = urllib.request.Request(
        "https://api.resend.com/emails", data=payload, method="POST",
        headers={"Authorization": f"Bearer {settings.resend_api_key}",
                 "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return 200 <= response.status < 300
    except urllib.error.HTTPError as exc:
        # Resend отказал и объяснил почему — это объяснение и есть весь
        # разбор: «домен не подтверждён», «с тестового адреса можно писать
        # только себе», «неверный ключ». Раньше в журнал попадало голое
        # «HTTP Error 403: Forbidden», и понять по нему было нечего.
        try:
            reason = json.loads(exc.read().decode("utf-8", "replace")).get("message", "")
        except Exception:  # noqa: BLE001 — разбор причины не должен ронять разбор
            reason = ""
        # Адрес получателя Resend вставляет в текст сам; в журнал он не идёт.
        reason = reason.replace(to, "<адрес>")
        print(f"ПОЧТА: Resend отказал ({exc.code}): {reason or exc.reason}", flush=True)
        return False
    except (urllib.error.URLError, TimeoutError) as exc:
        # Адрес в журнал не пишем: журналы живут дольше, чем нужно.
        print(f"ПОЧТА: не удалось отправить письмо ({exc})", flush=True)
        return False


def send_verification(to: str, token: str) -> bool:
    link = f"{settings.base_url.rstrip('/')}{VERIFY_PATH}{token}"
    return _send(to, "Peakclip: подтвердите адрес почты",
                 "Здравствуйте!\n\n"
                 "Чтобы закончить регистрацию в Peakclip, подтвердите адрес:\n\n"
                 f"{link}\n\n"
                 "Ссылка действует сутки. Если вы не регистрировались — просто "
                 "не отвечайте на это письмо, аккаунт останется неподтверждённым.")


def send_password_reset(to: str, token: str) -> bool:
    link = f"{settings.base_url.rstrip('/')}{RESET_PATH}{token}"
    return _send(to, "Peakclip: сброс пароля",
                 "Здравствуйте!\n\n"
                 "Кто-то запросил сброс пароля для этого адреса. Новый пароль "
                 "можно задать здесь:\n\n"
                 f"{link}\n\n"
                 "Ссылка действует час и сработает один раз. Если это были не "
                 "вы — ничего делать не нужно, пароль останется прежним.")
