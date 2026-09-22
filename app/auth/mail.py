"""Письма: подтверждение адреса и сброс пароля.

Три способа отправки. `log` печатает письмо в журнал целиком, вместе со
ссылкой, — этого достаточно, чтобы пройти весь путь регистрации и сброса
пароля, не заводя внешний сервис. `resend` шлёт настоящее письмо через Resend.
`smtp` — через любой почтовый сервис по обычному протоколу SMTP (Gmail,
Яндекс, сервис рассылок, свой почтовый сервер): приложение не привязано к
одной компании, и сменить её — значит поменять строчки настроек.

Способ выбирается настройкой PEAKCLIP_MAIL_BACKEND, а не кодом: переход на
настоящую почту — это ключ в .env, а не правка приложения.

Отправка не должна задерживать ответ и тем более ронять запрос: человек,
которому не ушло письмо, всё равно зарегистрирован, и сказать ему «попробуйте
ещё раз» неправильно. Поэтому ошибка отправки пишется в журнал, а запрос
завершается успехом; повторить письмо можно кнопкой.
"""
import json
import smtplib
import ssl
import time
import urllib.error
import urllib.request
from email.message import EmailMessage
from email.utils import formatdate, make_msgid, parseaddr

from settings import settings

# Сколько ждать почтовый сервер и сколько раз пробовать.
#
# Повторы появились после проверки на машине разработчика: связь с серверами
# Google там то есть, то нет — из пяти попыток соединиться проходили одна-три,
# при том что Twitch отвечал всегда. Одна неудачная попытка превращала
# «отправить ещё раз» в «письмо не ушло», хотя через пару секунд оно бы ушло.
#
# Повторяется только обрыв связи. Неверный пароль и отказ в получателе — нет:
# второй раз ответят то же самое.
#
# Отправка идёт внутри запроса «отправить письмо ещё раз», и человек смотрит
# на кнопку, поэтому общий предел — около полуминуты: три попытки по десять
# секунд и паузы между ними.
SMTP_TIMEOUT = 10
SMTP_ATTEMPTS = 3
SMTP_PAUSES = (2, 4)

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
        if settings.mail_backend == "smtp":
            return _send_smtp(to, subject, text)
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
    return "log" if settings.mail_backend == "log" else "email"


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


def _build_message(to: str, subject: str, text: str) -> EmailMessage:
    """Письмо по всем правилам, а не голый текст.

    Дата и идентификатор письма — не формальность: без них почтовые сервисы
    охотнее считают письмо спамом, а Gmail без Message-ID и вовсе
    переписывает его сам. Кодировка — UTF-8 целиком, включая тему: она по-русски.
    """
    message = EmailMessage()
    message["From"] = settings.mail_from
    message["To"] = to
    message["Subject"] = subject
    message["Date"] = formatdate(localtime=False)
    domain = parseaddr(settings.mail_from)[1].rpartition("@")[2] or "localhost"
    message["Message-ID"] = make_msgid(domain=domain)
    message.set_content(text, charset="utf-8")
    return message


def _send_smtp(to: str, subject: str, text: str) -> bool:
    """Отдать письмо почтовому серверу по SMTP.

    Как в почтовом отделении: подойти к окошку (адрес и порт сервера),
    договориться о шифровании, показать пропуск (логин и пароль) и отдать
    конверт. Доставку дальше делает сам сервер.
    """
    if not settings.smtp_host:
        print("ПОЧТА: выбран smtp, но не задан PEAKCLIP_SMTP_HOST — "
              "письмо не отправлено", flush=True)
        return False

    message = _build_message(to, subject, text)
    last_error = None
    for attempt in range(SMTP_ATTEMPTS):
        if attempt:
            time.sleep(SMTP_PAUSES[attempt - 1])
        delivered = {"sent": False}
        try:
            _deliver_once(message, delivered)
            return True
        except (smtplib.SMTPAuthenticationError, smtplib.SMTPRecipientsRefused) as exc:
            # Неверный пароль и отказ в получателе повтором не лечатся:
            # второй раз ответят то же самое.
            return _report(exc, to)
        except (smtplib.SMTPConnectError, smtplib.SMTPServerDisconnected,
                OSError) as exc:
            if delivered["sent"]:
                # Письмо сервер уже принял, а связь оборвалась на прощании.
                # Повторять нельзя — человек получил бы два одинаковых письма.
                return True
            last_error = exc
        except smtplib.SMTPException as exc:
            return _report(exc, to)
    print(f"ПОЧТА: {SMTP_ATTEMPTS} попытки подряд не достучались до "
          f"{settings.smtp_host}:{settings.smtp_port}", flush=True)
    return _report(last_error, to)


def _deliver_once(message, delivered):
    """Одна попытка: соединиться, зашифроваться, войти, отдать письмо."""
    context = ssl.create_default_context()
    if settings.smtp_security == "ssl":
        server = smtplib.SMTP_SSL(settings.smtp_host, settings.smtp_port,
                                  timeout=SMTP_TIMEOUT, context=context)
    else:
        server = smtplib.SMTP(settings.smtp_host, settings.smtp_port,
                              timeout=SMTP_TIMEOUT)
    with server:
        server.ehlo()
        if settings.smtp_security == "starttls":
            server.starttls(context=context)
            server.ehlo()
        if settings.smtp_username:
            server.login(settings.smtp_username, settings.smtp_password)
        server.send_message(message)
        delivered["sent"] = True


def _report(exc, to) -> bool:
    """Причина отказа — в журнал, понятными словами и без адреса получателя.

    Всегда возвращает False: вызывается только на отказе, а вызывающему
    удобно закончить одной строкой `return _report(...)`.
    """
    if isinstance(exc, smtplib.SMTPAuthenticationError):
        # Самая частая ошибка настройки, поэтому — отдельно и словами. У Gmail
        # и Яндекса обычный пароль от почты сюда не подходит: нужен отдельный
        # «пароль приложения».
        print(f"ПОЧТА: сервер {settings.smtp_host} не принял логин или пароль "
              f"({exc.smtp_code}). Для Gmail и Яндекса нужен пароль приложения, "
              f"а не пароль от почты.", flush=True)
    elif isinstance(exc, smtplib.SMTPRecipientsRefused):
        # Адрес в журнал не пишем: журналы живут дольше, чем нужно.
        print("ПОЧТА: сервер отказался принять получателя", flush=True)
    else:
        # Сюда попадает и закрытый порт: у многих хостеров исходящая почта на
        # 25-м порту заблокирована, а отказ выглядит как таймаут соединения.
        # Сервер иногда повторяет адрес получателя в тексте отказа.
        reason = str(exc).replace(to, "<адрес>")
        print(f"ПОЧТА: не удалось отправить через {settings.smtp_host}:"
              f"{settings.smtp_port} ({type(exc).__name__}: {reason})", flush=True)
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
