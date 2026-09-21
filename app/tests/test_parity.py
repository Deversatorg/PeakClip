"""Контейнер и локальная установка обязаны собираться из одного и того же.

Проверяется не поведение, а то, что поведение в двух местах может разойтись,
и разойтись тихо. Это уже случилось: python_speech_features встал в образ без
scipy, модель распознавания говорящего молча выключилась, а версии numpy,
fastapi, uvicorn и ctranslate2 в контейнере и локально успели разъехаться
сами — ничего не было закреплено.

Все проверки читают файлы как текст: им не нужен ни Docker, ни сеть.

    py tests/test_parity.py
"""
import os
import re
import sys

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(APP, "src"))

import config  # noqa: F401 - UTF-8 stdout
import subtitles

failures = []


def check_true(name, condition, detail=""):
    if condition:
        print(f"  ok   {name}")
    else:
        print(f"  FAIL {name} {detail}")
        failures.append(name)


def read(name):
    with open(os.path.join(APP, name), encoding="utf-8") as f:
        return f.read()


def normalise(package):
    """Имя пакета по PEP 503: регистр, '_' и '.' не различаются."""
    return re.sub(r"[-_.]+", "-", package).lower()


def requirement_names(text):
    """Имена пакетов из requirements-файла, без версий, опций и комментариев."""
    names = []
    for line in text.splitlines():
        line = line.split("#", 1)[0].strip()
        if not line or line.startswith("-"):
            continue
        names.append(normalise(re.split(r"[\[<>=!~; ]", line, maxsplit=1)[0]))
    return names


requirement_files = sorted(n for n in os.listdir(APP)
                           if n.startswith("requirements") and n.endswith(".txt"))
pins = {}
for line in read("constraints.txt").splitlines():
    line = line.split("#", 1)[0].strip()
    if "==" in line:
        name, version = line.split("==", 1)
        pins[normalise(name)] = version.strip()

print("каждый файл зависимостей читает общий список версий")
for name in requirement_files:
    first = next((l.strip() for l in read(name).splitlines() if l.strip()), "")
    check_true(f"{name} начинается с -c constraints.txt",
               first == "-c constraints.txt", f"(первая строка: {first!r})")

print()
print("у каждого пакета есть закреплённая версия")
# Незакреплённый пакет — это пакет, который в образе и у разработчика окажется
# разной версии, как только на PyPI выйдет новая.
for name in requirement_files:
    for package in requirement_names(read(name)):
        check_true(f"{package} ({name}) закреплён", package in pins,
                   "— добавьте его в constraints.txt")

print()
print("модель говорящего получает всё, что ей нужно для импорта")
# python_speech_features не объявляет scipy. Без явной строки pip его не
# ставит, и сборка проходит без единой ошибки — ровно так модель и выключилась.
check_true("scipy указан в requirements-asd.txt",
           "scipy" in requirement_names(read("requirements-asd.txt")))

print()
print("образ ставит то же, что локальная установка")
dockerfile = read("Dockerfile")
copied = set()
for match in re.finditer(r"^COPY\s+((?:[^\n\\]|\\\n)+)", dockerfile, re.M):
    parts = match.group(1).replace("\\\n", " ").split()
    if parts and parts[0].startswith("--from"):
        continue
    copied.update(parts[:-1])
check_true("constraints.txt копируется в образ", "constraints.txt" in copied)
for name in re.findall(r"-r (requirements[\w-]*\.txt)", dockerfile):
    check_true(f"{name} копируется в образ до установки", name in copied)
check_true("сборка проверяет, что модель говорящего импортируется",
           "import onnxruntime, python_speech_features" in dockerfile)
check_true("CUDA-библиотеки видны загрузчику Linux",
           "LD_LIBRARY_PATH" in dockerfile and "nvidia/cudnn/lib" in dockerfile)
check_true("контейнеру открыт NVENC", "video" in dockerfile.split(
    "NVIDIA_DRIVER_CAPABILITIES=", 1)[-1].split("\n", 1)[0])

# Новый модуль рядом с app.py легко завести и забыть дописать в COPY: на
# машине разработчика всё работает, а контейнер падает при старте с
# «ModuleNotFoundError». Ровно так и случилось с sources.py в этапе 8.
APP_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# Файлы, которым в образе делать нечего: запуск через .bat и разбор
# исследовательских данных живут только на машине разработчика.
NOT_IN_IMAGE = {"local_mode.py"}
for name in sorted(os.listdir(APP_DIR)):
    if not name.endswith(".py") or name in NOT_IN_IMAGE:
        continue
    check_true(f"{name} копируется в образ", name in copied)

print()
print("субтитры прожигаются одним и тем же шрифтом")
font_path, family = subtitles.resolve_font(subtitles.STYLES[subtitles.DEFAULT_STYLE_ID])
check_true("шрифт проекта лежит в репозитории",
           font_path is not None and os.path.normcase(os.path.dirname(font_path))
           == os.path.normcase(subtitles.PROJECT_FONT_DIR), f"(выбран {font_path!r})")
check_true("лицензия шрифта рядом с ним",
           os.path.exists(os.path.join(subtitles.PROJECT_FONT_DIR, "OFL.txt")))
check_true("папка шрифтов копируется в образ", "assets/fonts/" in copied)

print()
print("compose даёт контейнеру GPU, CPU-вариант его снимает")
compose = read("docker-compose.yml")
cpu = read("docker-compose.cpu.yml")
check_true("основной сервис резервирует видеокарту", "driver: nvidia" in compose)
check_true("CPU-вариант снимает резервирование", "deploy: !reset" in cpu)
check_true("CPU-вариант не качает CUDA", 'WITH_GPU: "false"' in cpu)

print()
if failures:
    print(f"{len(failures)} FAILED: {', '.join(failures)}")
    sys.exit(1)
print("all checks passed")
