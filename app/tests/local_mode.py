"""Режим локального инструмента для тестов, которым не нужны аккаунты.

Аккаунты в приложении появляются вместе с базой: есть PEAKCLIP_DATABASE_URL —
есть вход, закрытые маршруты и требование настроить почту и список адресов
(см. app/api/deps.py и settings.service_problems). Это правильно для сервиса и
мешает тестам, которые проверяют пайплайн, кадрирование или разметку: у них в
окружении может оказаться адрес базы разработчика, и приложение поднимется
сервисом либо откажется стартовать.

Поэтому каждый тест объявляет режим сам, одной строкой ДО импорта app:

    import local_mode; local_mode.enable()

Тесты, которым нужен именно сервис (test_auth, test_migrations), эту функцию
не зовут и заводят себе отдельную базу.
"""
import os


def enable():
    """Убрать адрес базы из окружения: приложение станет локальным инструментом."""
    os.environ.pop("PEAKCLIP_DATABASE_URL", None)
    # TestClient uses Host: testserver. Permit that synthetic host explicitly
    # in tests; the application default still accepts only loopback names.
    os.environ["PEAKCLIP_LOCAL_ALLOWED_HOSTS"] = "testserver"
    try:
        from settings import settings
        settings.database_url = ""
        settings.local_allowed_hosts = "testserver"
    except Exception:
        pass
