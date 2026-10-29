"""Все тесты одной командой.

Python-тесты здесь — скрипты со своими проверками, а не набор функций для pytest:
так они читаются как рассуждение, а не как список ассертов, и запускаются
поодиночке во время работы над конкретным местом. Плата за это — «прогнать
всё» превращалось в семнадцать команд, и приёмка вида «все тесты зелёные»
на деле означала «те, что я вспомнил».

    py tests/run_all.py                     # Python и Node.js
    py tests/run_all.py framing asr         # только совпадающие по имени
    py tests/run_all.py --python-only       # контейнер без Node.js

Каждый файл запускается отдельным процессом: Python-тесты подменяют модульные
глобалы (speech.get_speech_segments, cutter.subprocess.run и прочее), и общий
процесс означал бы, что порядок запуска влияет на результат.

Вывод успешного теста не печатается — только строка с временем. Вывод
упавшего печатается целиком: именно он и нужен, а искать его в двух тысячах
строк чужого вывода не нужно никому.
"""
import argparse
import os
import subprocess
import sys
import time

# То же, что делает src/config.py для самого пайплайна, и по той же причине:
# на Windows консоль по умолчанию cp1252, а здесь печатается кириллица и вывод
# упавших тестов. Импортировать ради этого config нельзя — раннер не должен
# зависеть от того, что тестирует.
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

HERE = os.path.dirname(os.path.abspath(__file__))


def discover(patterns=(), python_only=False):
    names = sorted(f for f in os.listdir(HERE)
                   if f.startswith("test_") and
                   (f.endswith(".py") or (not python_only and f.endswith(".cjs"))))
    if not patterns:
        return names
    return [n for n in names if any(p.lower() in n.lower() for p in patterns)]


def run_one(name):
    """(успех, секунды, вывод) для одного файла."""
    started = time.time()
    # UTF-8 с обеих сторон: и как читаем мы, и как пишет сам тест. Файлы,
    # импортирующие src/config, чинят свой вывод сами, но тест, упавший ДО
    # импорта, показал бы не свою ошибку, а UnicodeEncodeError поверх неё —
    # проверено, именно так и случилось на первом же искусственном падении.
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    command = (["node", "--test", os.path.join(HERE, name)]
               if name.endswith(".cjs") else [sys.executable, os.path.join(HERE, name)])
    try:
        result = subprocess.run(
            command, capture_output=True, text=True, encoding="utf-8", errors="replace", env=env)
    except FileNotFoundError as exc:
        return False, time.time() - started, f"{exc}\nУстановите Node.js для .cjs тестов."
    return result.returncode == 0, time.time() - started, (result.stdout or "") + (result.stderr or "")


def main():
    parser = argparse.ArgumentParser(description="Запустить Python и Node.js тесты Peakclip")
    parser.add_argument("--python-only", action="store_true",
                        help="только Python; контейнер CI проверяет Node.js отдельно")
    parser.add_argument("patterns", nargs="*", help="части имён тестов")
    options = parser.parse_args()
    names = discover(options.patterns, python_only=options.python_only)
    if not names:
        print(f"Ничего не найдено по {options.patterns}")
        return 1

    width = max(len(n) for n in names)
    failed = []
    started = time.time()
    for name in names:
        ok, seconds, output = run_one(name)
        print(f"  {'ok  ' if ok else 'FAIL'}  {name:<{width}}  {seconds:5.1f} с")
        if not ok:
            failed.append((name, output))

    print(f"\n{len(names) - len(failed)} из {len(names)} прошли "
          f"за {time.time() - started:.0f} с")

    for name, output in failed:
        print("\n" + "=" * 70)
        print(f"ВЫВОД {name}")
        print("=" * 70)
        print(output.rstrip())

    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
