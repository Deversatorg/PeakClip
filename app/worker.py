"""Воркер очереди: берёт прогоны и режет клипы, перерисовывает заголовки.

    py worker.py                 # обе очереди — на машине разработчика
    py worker.py render          # только перерисовка
    docker compose up worker render-worker    # в стеке

Почему не голая команда `rq worker`: на Windows её нет. RQ по умолчанию
ветвит процесс на каждую задачу (os.fork), а на Windows этого нет вовсе, и
команда падает. Поэтому здесь выбирается исполнитель:

    Linux (контейнер, прод) — обычный Worker с ветвлением. Каждая задача идёт
        в своём процессе, поэтому модульное состояние progress.py честно
        относится к одному прогону, а убитая задача не уносит воркер.
    Windows (разработка)    — SimpleWorker, без ветвления: задача выполняется
        прямо в этом процессе. Ограничение на одну задачу за раз здесь и так
        есть, а разработчику нужно, чтобы просто работало.
"""
import os
import sys

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
for _path in (BASE_DIR, os.path.join(BASE_DIR, "src")):
    if _path not in sys.path:
        sys.path.insert(0, _path)

from jobs import bus, queue  # noqa: E402
from settings import settings  # noqa: E402


def main():
    if not settings.database_url:
        print("Воркеру нужна база: задайте PEAKCLIP_DATABASE_URL")
        return 1
    connection = bus.raw_client()
    if connection is None:
        print("Воркеру нужна очередь: задайте PEAKCLIP_REDIS_URL")
        return 1

    # Бакет и правило жизненного цикла — при каждом старте: операция
    # идемпотентна, а отдельный шаг настройки легко забыть на новой машине.
    import blobs
    if blobs.enabled():
        blobs.ensure_bucket()

    from rq import SimpleWorker, Worker

    # Очереди — из командной строки, по порядку важности. Без аргументов
    # воркер берёт обе, перерисовку первой: на машине с одним воркером она
    # иначе не шла бы вовсе. В стеке у перерисовки свой воркер
    # (`python worker.py render`), чтобы не ждать за часовым прогоном.
    names = sys.argv[1:] or [queue.RENDER_QUEUE, queue.QUEUE_NAME]
    known = {queue.RENDER_QUEUE, queue.QUEUE_NAME}
    unknown = [name for name in names if name not in known]
    if unknown:
        print(f"Неизвестные очереди: {', '.join(unknown)}. Есть: {', '.join(sorted(known))}")
        return 1

    worker_class = SimpleWorker if os.name == "nt" else Worker
    worker = worker_class(names, connection=connection)
    # Что умеет эта машина — для /api/ready. Проверка кодировщика — пробный
    # прогон ffmpeg, поэтому один раз при старте, а не на каждый запрос.
    import encoder
    bus.register_worker(worker.name, {"nvenc": encoder.name() == "h264_nvenc",
                                      "queues": names})
    print(f"Воркер {worker_class.__name__} слушает очереди "
          f"{', '.join(repr(name) for name in names)}, кодировщик {encoder.name()}", flush=True)
    worker.work(with_scheduler=False)
    return 0


if __name__ == "__main__":
    sys.exit(main())
