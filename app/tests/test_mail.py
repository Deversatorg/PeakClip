"""Отправка писем по SMTP: шифрование, вход, заголовки, внятные отказы.

    py tests/test_mail.py

Настоящего почтового сервера здесь нет: вместо smtplib.SMTP подставляется
поддельный, который записывает, что с ним делали. Так проверяется главное —
что приложение говорит с сервером в правильном порядке (поздороваться,
включить шифрование, войти, отдать письмо) и что при отказе в журнал попадает
понятная причина, а адрес получателя не попадает вовсе.

Живую отправку через настоящий SMTP-сервер проверяет запуск на стеке, а не
этот файл: сеть в тестах — источник случайных падений.
"""
import contextlib
import io
import os
import smtplib
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.dirname(HERE)
sys.path.insert(0, APP)
sys.path.insert(0, os.path.join(APP, "src"))

import config  # noqa: F401,E402 — UTF-8 в консоли Windows
from auth import mail  # noqa: E402
from settings import Settings, settings  # noqa: E402

failures = []


def check(condition, message):
    if not condition:
        failures.append(message)


class _FakeSock:
    timeout = None

    def settimeout(self, value):
        self.timeout = value


class FakeSMTP:
    """Почтовый сервер, который только запоминает, что с ним делали."""

    instances = []
    fail_login = False
    fail_connect = False
    # Сколько ближайших соединений оборвать, прежде чем пустить: так
    # проверяется повтор при нестабильной связи.
    flaky_connects = 0
    # Оборвать связь уже ПОСЛЕ того, как письмо принято, — на прощании.
    drop_after_send = False
    # Сервер отказывается принять само письмо (554) — это ответ, а не обрыв.
    reject_data = False
    attempts = 0

    def __init__(self, host="", port=0, timeout=None, context=None):
        # Как у настоящего smtplib: без адреса объект создаётся, но не
        # соединяется, а соединение — отдельным connect(). Именно так делает
        # приложение, чтобы у соединения было своё, короткое ожидание.
        self.timeout = timeout
        self.connect_timeout = timeout
        self.sock = None
        self.calls = []
        self.sent = []
        self.host, self.port = host, port
        if host:
            self.connect(host, port)

    def connect(self, host, port):
        FakeSMTP.attempts += 1
        if FakeSMTP.fail_connect:
            raise OSError("Connection timed out")
        if FakeSMTP.flaky_connects > 0:
            FakeSMTP.flaky_connects -= 1
            raise TimeoutError("timed out")
        self.host, self.port = host, port
        self.sock = _FakeSock()
        FakeSMTP.instances.append(self)
        return 220, b"ready"

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.calls.append("quit")
        if FakeSMTP.drop_after_send and self.sent:
            raise smtplib.SMTPServerDisconnected("Connection unexpectedly closed")
        return False

    def ehlo(self):
        self.calls.append("ehlo")

    def starttls(self, context=None):
        self.calls.append("starttls")

    def login(self, user, password):
        if FakeSMTP.fail_login:
            raise smtplib.SMTPAuthenticationError(535, b"Username and Password not accepted")
        self.calls.append(("login", user, password))

    def send_message(self, message):
        if FakeSMTP.reject_data:
            raise smtplib.SMTPDataError(554, b"Message rejected")
        self.calls.append("send")
        self.sent.append(message)


class FakeSSL(FakeSMTP):
    pass


smtplib.SMTP = FakeSMTP
smtplib.SMTP_SSL = FakeSSL
# Паузы между попытками в тесте не нужны: проверяется порядок, а не часы.
# Одна нулевая пауза на все попытки — заодно проверяется, что пауз может быть
# меньше, чем попыток, и отправка от этого не падает.
mail.SMTP_PAUSES = (0,)

TO = "someone@example.com"


def configure(**values):
    for key, value in values.items():
        setattr(settings, key, value)


def send():
    """Отправить и вернуть (результат, что напечатано в журнал)."""
    FakeSMTP.instances.clear()
    FakeSMTP.attempts = 0
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        ok = mail.send_verification(TO, "TOKEN123")
    return ok, out.getvalue()


# --- обычный путь: порт 587, шифрование по ходу разговора --------------------

configure(mail_backend="smtp", smtp_host="smtp.gmail.com", smtp_port=587,
          smtp_username="me@gmail.com", smtp_password="app-pass",
          smtp_security="starttls", mail_from="Peakclip <me@gmail.com>")
ok, log = send()
check(ok, f"письмо не ушло: {log}")
server = FakeSMTP.instances[-1] if FakeSMTP.instances else None
check(server is not None and type(server) is FakeSMTP, "не тот вид соединения для starttls")
if server:
    check((server.host, server.port) == ("smtp.gmail.com", 587), f"не тот сервер: {server.host}")
    # Порядок — не придирка: пароль, отданный до включения шифрования, идёт по
    # сети открытым текстом.
    order = [c if isinstance(c, str) else c[0] for c in server.calls]
    check(order.index("starttls") < order.index("login"),
          f"пароль отдан до шифрования: {order}")
    check(("login", "me@gmail.com", "app-pass") in server.calls, "вход не выполнен")
    # Два ожидания: короткое на соединение (при потерях ответ либо приходит
    # сразу, либо не придёт вовсе) и длинное на разговор после него.
    check(server.connect_timeout == mail.CONNECT_TIMEOUT,
          f"ожидание соединения {server.connect_timeout}, ожидалось {mail.CONNECT_TIMEOUT}")
    check(server.sock is not None and server.sock.timeout == mail.SMTP_TIMEOUT,
          "после соединения разговор не получил своё, более долгое ожидание")
    check(server.sent, "письмо не отдано серверу")
    if server.sent:
        message = server.sent[0]
        check(message["To"] == TO, f"получатель: {message['To']}")
        check("me@gmail.com" in message["From"], f"отправитель: {message['From']}")
        check("подтвердите" in message["Subject"], f"тема: {message['Subject']}")
        check(message["Message-ID"] and "gmail.com" in message["Message-ID"],
              f"нет идентификатора письма: {message['Message-ID']}")
        check(message["Date"], "нет даты письма")
        check("TOKEN123" in message.get_content(), "в письме нет ссылки с токеном")
check(mail.delivery() == "email", "smtp считается журналом, а не почтой")
check(mail.failure_kind() is None, "после удачной отправки остался признак неудачи")


# --- порт 465: шифрование с первой секунды ------------------------------------

configure(smtp_security="ssl", smtp_port=465, smtp_host="smtp.yandex.ru")
ok, log = send()
server = FakeSMTP.instances[-1] if FakeSMTP.instances else None
check(ok and server is not None and type(server) is FakeSSL, "для ssl нужен SMTP_SSL")
check(server is not None and "starttls" not in server.calls,
      "поверх уже зашифрованного соединения не включают шифрование второй раз")


# --- свой сервер без шифрования и без входа -----------------------------------

configure(smtp_security="none", smtp_port=1025, smtp_host="mailpit",
          smtp_username="", smtp_password="")
ok, log = send()
server = FakeSMTP.instances[-1] if FakeSMTP.instances else None
check(ok, f"письмо на свой сервер не ушло: {log}")
check(server is not None and not any(isinstance(c, tuple) for c in server.calls),
      "без логина вход выполнять не нужно")


# --- отказы: понятная причина и ни слова об адресе получателя ------------------

configure(smtp_security="starttls", smtp_port=587, smtp_host="smtp.gmail.com",
          smtp_username="me@gmail.com", smtp_password="wrong")
FakeSMTP.fail_login = True
ok, log = send()
FakeSMTP.fail_login = False
check(not ok, "неверный пароль выдан за успех")
check("пароль приложения" in log,
      f"в журнале нет подсказки про пароль приложения: {log!r}")
check(TO not in log, "адрес получателя попал в журнал")
# Неверный пароль повтором не лечится: второй раз ответят то же самое, а
# человек у кнопки ждал бы втрое дольше ради того же отказа.
check(FakeSMTP.attempts == 1, f"неверный пароль повторялся: {FakeSMTP.attempts} попыток")
check(mail.failure_kind() == "refused",
      f"неверный пароль — это отказ сервера, а не обрыв связи: {mail.failure_kind()}")

FakeSMTP.fail_connect = True
ok, log = send()
FakeSMTP.fail_connect = False
check(not ok, "недоступный сервер выдан за успех")
check("smtp.gmail.com" in log and TO not in log, f"журнал при недоступном сервере: {log!r}")
check(FakeSMTP.attempts == mail.SMTP_ATTEMPTS,
      f"при недоступном сервере попыток {FakeSMTP.attempts}, ожидалось {mail.SMTP_ATTEMPTS}")
# До сервера не достучались — это не «сервис отказал». Человеку это разные
# ответы: повтор через минуту здесь поможет, а при отказе — нет.
check(mail.failure_kind() == "unreachable",
      f"недоступный сервер назван отказом: {mail.failure_kind()}")
check("пропадает связь" in log, f"в журнале не сказано, что дело в связи: {log!r}")


# --- нестабильная связь: повтор спасает письмо ---------------------------------
#
# Ровно то, что нашлось на машине разработчика: до серверов Google из пяти
# соединений проходили одно-три. Два обрыва подряд не должны превращаться в
# «письмо не ушло», если третья попытка проходит.

configure(smtp_password="app-pass")
FakeSMTP.flaky_connects = 2
ok, log = send()
FakeSMTP.flaky_connects = 0
check(ok, f"письмо не ушло после двух обрывов, хотя третья попытка прошла: {log!r}")
check(FakeSMTP.attempts == 3, f"попыток {FakeSMTP.attempts}, ожидалось 3")

# Связь оборвалась уже после того, как сервер принял письмо. Повтор здесь —
# второе одинаковое письмо у человека, поэтому это успех, а не повод пробовать.
FakeSMTP.drop_after_send = True
ok, log = send()
FakeSMTP.drop_after_send = False
check(ok, "обрыв на прощании после принятого письма выдан за неудачу")
check(FakeSMTP.attempts == 1,
      f"письмо, уже принятое сервером, отправлялось повторно: {FakeSMTP.attempts} попыток")

# Сервер отказался принять само письмо. В Python это тоже OSError, и именно
# поэтому такой отказ раньше мог уйти в ветку «обрыв связи» и повторяться
# впустую, а человеку говорилось бы «пропадает связь».
FakeSMTP.reject_data = True
ok, log = send()
FakeSMTP.reject_data = False
check(not ok, "отказ сервера принять письмо выдан за успех")
check(FakeSMTP.attempts == 1, f"отказ в письме повторялся: {FakeSMTP.attempts} попыток")
check(mail.failure_kind() == "refused",
      f"отказ сервера назван обрывом связи: {mail.failure_kind()}")

configure(smtp_host="")
ok, log = send()
check(not ok and "PEAKCLIP_SMTP_HOST" in log, f"без сервера: {log!r}")


# --- настройка без сервера — предупреждение при старте ------------------------

incomplete = Settings(database_url="postgresql://x", mail_backend="smtp",
                      smtp_host="", smtp_username="", smtp_password="")
check(any("PEAKCLIP_SMTP_HOST" in w for w in incomplete.service_warnings()),
      "неполная настройка SMTP не вызывает предупреждения при старте")


# --- журнал и Resend по-прежнему отличаются от настоящей почты ----------------

configure(mail_backend="log")
check(mail.delivery() == "log", "журнал выдан за настоящую почту")
configure(mail_backend="resend")
check(mail.delivery() == "email", "Resend выдан за журнал")


if failures:
    print("ПРОВАЛЫ:")
    for line in failures:
        print(" -", line)
    sys.exit(1)

print("почта по SMTP: шифрование до пароля, вход, заголовки письма, "
      "понятные отказы без адреса получателя в журнале")
