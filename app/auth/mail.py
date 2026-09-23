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
import threading
import time
import urllib.error
import urllib.request
from email.message import EmailMessage
from email.utils import formatdate, make_msgid, parseaddr

from settings import settings

# Сколько ждать почтовый сервер и сколько раз пробовать.
#
# Повторы появились после проверки на машине разработчика: интернет там то
# есть, то нет — до роутера пинг доходит весь, а за ним теряется до 70%
# пакетов, и новые соединения рвутся с любым сервером, не только с почтой.
# Почта спотыкается первой, потому что открывает новое соединение на каждое
# письмо. Одна неудачная попытка превращала «отправить ещё раз» в «письмо не
# ушло», хотя через пару секунд оно бы ушло.
#
# Поэтому ожидание разделено надвое. Соединиться — CONNECT_TIMEOUT: при
# потерях почти каждая неудача — это ответ, который так и не пришёл, и ждать
# его десять секунд бессмысленно, лучше быстро попробовать снова. Разговор с
# сервером после соединения — SMTP_TIMEOUT: он длиннее, потому что шифрование
# и вход на плохой связи честно идут медленнее, а оборванный на середине
# разговор хуже медленного.
#
# Повторяется только обрыв связи. Неверный пароль и отказ в получателе — нет:
# второй раз ответят то же самое.
#
# Отправка идёт внутри запроса «отправить письмо ещё раз», и человек смотрит
# на кнопку, поэтому общий предел на попытки соединиться — около 35 секунд:
# пять попыток по пять секунд и паузы между ними.
CONNECT_TIMEOUT = 5
SMTP_TIMEOUT = 20
SMTP_ATTEMPTS = 5
SMTP_PAUSES = (1, 2, 3, 4)

# Почему не ушло последнее письмо этого потока: `unreachable` — до сервера не
# достучались, `refused` — сервер ответил отказом. Маршруту повторной отправки
# это нужно, чтобы не говорить «почтовый сервис отказал», когда он ничего не
# отказывал: до него просто не дошли. Своё значение у каждого потока — запросы
# обслуживаются параллельно, и чужая неудача не должна попасть в чужой ответ.
_outcome = threading.local()


def failure_kind() -> str | None:
    """`unreachable`, `refused` или None, если последнее письмо ушло."""
    return getattr(_outcome, "kind", None)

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
    _outcome.kind = None
    try:
        if settings.mail_backend == "resend":
            return _send_resend(to, subject, text)
        if settings.mail_backend == "smtp":
            return _send_smtp(to, subject, text)
        _send_log(to, subject, text)
        return True
    except Exception as exc:  # noqa: BLE001 — граница подсистемы, см. docstring
        _outcome.kind = "refused"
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
        _outcome.kind = "refused"
        print(f"ПОЧТА: Resend отказал ({exc.code}): {reason or exc.reason}", flush=True)
        return False
    except (urllib.error.URLError, TimeoutError) as exc:
        # Адрес в журнал не пишем: журналы живут дольше, чем нужно.
        _outcome.kind = "unreachable"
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
        _outcome.kind = "refused"
        print("ПОЧТА: выбран smtp, но не задан PEAKCLIP_SMTP_HOST — "
              "письмо не отправлено", flush=True)
        return False

    message = _build_message(to, subject, text)
    last_error = None
    for attempt in range(SMTP_ATTEMPTS):
        if attempt:
            time.sleep(_pause(attempt))
        delivered = {"sent": False}
        # Порядок веток важен. В Python все ошибки smtplib — наследники
        # OSError, поэтому ветка «обрыв связи» по OSError стоит последней:
        # стоя раньше, она забирала бы себе и неверный пароль, и отказ
        # сервера принять письмо — и повторяла бы их впустую.
        try:
            _deliver_once(message, delivered)
            return True
        except (smtplib.SMTPAuthenticationError, smtplib.SMTPRecipientsRefused) as exc:
            # Неверный пароль и отказ в получателе повтором не лечатся:
            # второй раз ответят то же самое.
            return _report(exc, to)
        except (smtplib.SMTPConnectError, smtplib.SMTPServerDisconnected) as exc:
            # Сервер оборвал разговор или сказал «сейчас не могу» — это про
            # связь и загрузку, а не про письмо: имеет смысл попробовать снова.
            if delivered["sent"]:
                # Письмо сервер уже принял, а связь оборвалась на прощании.
                # Повторять нельзя — человек получил бы два одинаковых письма.
                return True
            last_error = exc
        except smtplib.SMTPException as exc:
            # Сервер ответил отказом на само письмо — повтор ответит тем же.
            return _report(exc, to)
        except OSError as exc:
            # Сеть: соединение не открылось или оборвалось.
            if delivered["sent"]:
                return True
            last_error = exc
    # Сама ошибка здесь часто вводит в заблуждение: сначала пробуется адрес
    # IPv6, которого у контейнера нет, и последней остаётся «Network is
    # unreachable», хотя на деле не ответил адрес IPv4. Поэтому главная строка
    # — про то, что не ответил сервер, а подробность идёт следом.
    print(f"ПОЧТА: {SMTP_ATTEMPTS} попыток подряд не достучались до "
          f"{settings.smtp_host}:{settings.smtp_port} — сервер не отвечает или "
          f"пропадает связь с интернетом", flush=True)
    return _report(last_error, to)


def _pause(attempt: int) -> float:
    """Пауза перед попыткой номер `attempt` (считая с нуля).

    Если попыток настроено больше, чем пауз, последняя пауза повторяется, а
    не роняет отправку на выходе за список: число попыток и список пауз правят
    в разное время, и разъехаться им проще простого.
    """
    if not SMTP_PAUSES:
        return 0
    return SMTP_PAUSES[min(attempt - 1, len(SMTP_PAUSES) - 1)]


def _deliver_once(message, delivered):
    """Одна попытка: соединиться, зашифроваться, войти, отдать письмо."""
    context = ssl.create_default_context()
    # Объект создаётся без адреса, а соединение — отдельно: так у соединения
    # своё короткое ожидание (CONNECT_TIMEOUT), а у разговора после него —
    # своё, длиннее (SMTP_TIMEOUT). Конструктор с адресом дал бы одно на всё.
    if settings.smtp_security == "ssl":
        server = smtplib.SMTP_SSL(timeout=CONNECT_TIMEOUT, context=context)
    else:
        server = smtplib.SMTP(timeout=CONNECT_TIMEOUT)
    server.connect(settings.smtp_host, settings.smtp_port)
    server.timeout = SMTP_TIMEOUT
    if server.sock is not None:
        server.sock.settimeout(SMTP_TIMEOUT)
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

    Заодно запоминает вид отказа (см. failure_kind): не достучались или
    сервер ответил «нет». Для человека это разные разговоры.
    """
    # Ошибки smtplib — тоже OSError, поэтому сначала отсекаются ответы самого
    # сервера, и только потом всё прочее считается сетью.
    if isinstance(exc, (smtplib.SMTPConnectError, smtplib.SMTPServerDisconnected)):
        network = True
    elif isinstance(exc, smtplib.SMTPException):
        network = False
    else:
        network = isinstance(exc, OSError)
    _outcome.kind = "unreachable" if network else "refused"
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
