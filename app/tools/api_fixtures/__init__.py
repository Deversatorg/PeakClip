"""Сценарии снятия эталонов ответов API (app/tools/capture_api_fixtures.py).

Чтобы добавить маршруты: положить модуль со сценариями рядом (имя — область
эталонов: `auth.py`, `runs.py`, ...) и запустить скрипт. Модуль подхватывается
сам, скрипт и движок не правятся. Образец — `clips.py`.
"""
import importlib
import pkgutil

SERVICE_MODULES = {"engine", "world"}


def load_scenarios():
    """Импортировать все модули-сценарии пакета: они регистрируют себя сами."""
    names = sorted(info.name for info in pkgutil.iter_modules(__path__)
                   if info.name not in SERVICE_MODULES)
    for name in names:
        importlib.import_module(f"{__name__}.{name}")
    return names
