"""Чтобы `pytest tests` видел скриптовые тесты, а не один файл из семнадцати.

Тесты здесь написаны скриптами со своими проверками (см. run_all.py — почему
именно так). Для pytest это модули без единой функции `test_*`, поэтому он
собирал из всей папки только `test_youtube_analyzer.py`, который случайно
оказался на unittest. «Все тесты зелёные» под pytest означало пять проверок из
нескольких сотен — хуже, чем ничего, потому что выглядело как приёмка.

Здесь каждый файл становится одним элементом pytest, который запускает его
отдельным процессом и смотрит на код возврата — ровно то же, что делает
run_all.py. Тела проверок переписывать не нужно.

Хук именно `pytest_pycollect_makemodule`, и это не вкусовщина. Первая версия
использовала `pytest_collect_file`, и она была тихо сломана: этот хук не
firstresult, поэтому pytest создавал И мой элемент, И свой обычный Module —
а Module для сбора ИМПОРТИРУЕТ файл, то есть выполняет весь скрипт целиком.
Каждый тест проходил дважды: прогон через pytest занимал 33 секунды против
21 у run_all. На упавшем тесте это вылезало уже громко — импорт натыкался на
`sys.exit(1)` и валил pytest с INTERNALERROR вместо отчёта о падении.

`pytest_pycollect_makemodule` заменяет собой создание Module, а не добавляется
к нему, поэтому импорта не происходит вовсе.
"""
import os
import subprocess
import sys

import pytest

# На Windows pytest печатает кириллицу в отчёте о падении экранированной
# (`это...`) — его вывод идёт в консоль с cp1252. Починить это
# отсюда нельзя: терминальный писатель pytest берёт кодировку раньше, чем
# грузится conftest (пробовал — не помогает). Лечится на запуске:
#
#     PYTHONIOENCODING=utf-8 py -m pytest tests
#
# У `py tests/run_all.py` этой беды нет, он сам себе хозяин.


@pytest.hookimpl(tryfirst=True)
def pytest_pycollect_makemodule(module_path, parent):
    """Вместо «импортировать модуль и поискать функции» — «запустить скрипт»."""
    return ScriptFile.from_parent(parent, path=module_path)


class ScriptFailed(Exception):
    """Вывод упавшего скрипта — он и есть отчёт, разбирать его не нужно."""


class ScriptFile(pytest.File):
    def collect(self):
        yield ScriptItem.from_parent(self, name=self.path.stem)


class ScriptItem(pytest.Item):
    def runtest(self):
        result = subprocess.run(
            [sys.executable, str(self.path)],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            env=_utf8_env())
        if result.returncode != 0:
            raise ScriptFailed((result.stdout or "") + (result.stderr or ""))

    def repr_failure(self, excinfo, style=None):
        if isinstance(excinfo.value, ScriptFailed):
            return str(excinfo.value).rstrip()
        return super().repr_failure(excinfo, style=style)

    def reportinfo(self):
        return self.path, 0, self.name


def _utf8_env():
    """Вывод дочернего процесса — в UTF-8, независимо от того, что делает сам тест.

    Тесты печатают кириллицу, а у процесса с перехваченным выводом на Windows
    кодировка по умолчанию cp1252. Файлы, импортирующие src/config, чинят это
    сами, но полагаться на это нельзя: тест, упавший ДО импорта, показал бы не
    свою ошибку, а UnicodeEncodeError поверх неё.
    """
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    return env
