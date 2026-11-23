"""Воркер очереди: берёт прогоны и режет клипы, перерисовывает заголовки.

    py worker.py                 # обе очереди — на машине разработчика
    py worker.py render          # только перерисовка
    py worker.py stream render gpu   # один воркер пилота лайв-нарезки
    docker compose up worker                  # в пилотном прод-стеке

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
from datetime import datetime, timezone

from redis.exceptions import RedisError
from rq import SimpleWorker, Worker
from rq.exceptions import NoSuchJobError

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
for _path in (BASE_DIR, os.path.join(BASE_DIR, "src")):
    if _path not in sys.path:
        sys.path.insert(0, _path)

from jobs import bus, queue  # noqa: E402
from obs import journal  # noqa: E402
from settings import settings  # noqa: E402


class StreamQueueOrder:
    """Alternate short jobs and admit the oldest GPU job after its wait limit."""

    _last_short_queue = None

    def _prioritize(self):
        targets = {target.name: target for target in self.queues}
        short = [name for name in (queue.RENDER_QUEUE, queue.STREAM_QUEUE) if name in targets]
        if short and short[0] == self._last_short_queue:
            short.reverse()
        gpu = targets.get(queue.QUEUE_NAME)
        order = [targets[name] for name in short]
        if gpu is not None:
            if not order or self._gpu_overdue(gpu):
                order.insert(0, gpu)
            else:
                order.append(gpu)
        self._ordered_queues = order

    def _gpu_overdue(self, gpu):
        try:
            ids = gpu.get_job_ids(0, 1)
            if ids:
                oldest = self.job_class.fetch(ids[0], connection=self.connection)
                if oldest.enqueued_at is not None:
                    queued = oldest.enqueued_at
                    if queued.tzinfo is None:
                        queued = queued.replace(tzinfo=timezone.utc)
                    return (datetime.now(timezone.utc) - queued).total_seconds() >= settings.gpu_starvation_seconds
        except (RedisError, NoSuchJobError):
            pass
        return False

    def reorder_queues(self, reference_queue):
        if reference_queue.name in (queue.RENDER_QUEUE, queue.STREAM_QUEUE):
            self._last_short_queue = reference_queue.name
        self._prioritize()

    def dequeue_job_and_maintain_ttl(self, timeout, max_idle_time=None):
        self._prioritize()
        return super().dequeue_job_and_maintain_ttl(timeout, max_idle_time)


class StreamWorker(StreamQueueOrder, Worker):
    pass


class StreamSimpleWorker(StreamQueueOrder, SimpleWorker):
    pass


def capabilities(names):
    """Что эта машина умеет — для /api/ready и оповещений (7.5 плана).

    Все три проверки про одно и то же свойство проекта: нехватка чего-либо не
    роняет прогон, а делает его хуже. Без NVENC кодирование идёт на
    процессоре и занимает в разы больше; без faster-whisper не будет ни
    субтитров, ни автоназваний; без модели говорящего умное кадрирование
    работает заметно хуже. На своей машине это видно по времени и по клипу, в
    сервисе — никак: очередь просто станет медленнее, и никто не поймёт
    почему.

    Проверки разовые, при старте: определение кодировщика — это пробный
    запуск ffmpeg, а загрузка моделей и вовсе секунды.
    """
    caps = {"queues": names}
    import encoder
    caps["encoder"] = encoder.name()
    caps["nvenc"] = caps["encoder"] == "h264_nvenc"
    try:
        import speech
        caps["asr"] = speech.is_available()
    except Exception as exc:  # noqa: BLE001 — воркер важнее самоописания
        caps["asr"] = False
        caps["asr_problem"] = str(exc)[:200]
    try:
        import framing
        caps["faces"] = framing.faces_available()
    except Exception:  # noqa: BLE001
        caps["faces"] = False
    try:
        import asd
        caps["asd"] = asd.available()
    except Exception:  # noqa: BLE001
        caps["asd"] = False
    return caps


def main():
    journal.configure("worker")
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

    # Очереди — из командной строки, по порядку важности. Без аргументов
    # воркер берёт обе, перерисовку первой: на машине с одним воркером она
    # иначе не шла бы вовсе. Пилотный прод-стек явно передаёт `render gpu`,
    # чтобы правки готовых клипов не ждали следующего полного анализа;
    # GPU-операции при этом не совпадают по времени.
    # Отдельный render-worker включается только после замера параллельности.
    names = sys.argv[1:] or [queue.RENDER_QUEUE, queue.QUEUE_NAME]
    known = {queue.RENDER_QUEUE, queue.QUEUE_NAME, queue.STREAM_QUEUE}
    unknown = [name for name in names if name not in known]
    if unknown:
        print(f"Неизвестные очереди: {', '.join(unknown)}. Есть: {', '.join(sorted(known))}")
        return 1

    if queue.STREAM_QUEUE in names:
        if not settings.stream_host_id:
            print("Для очереди stream задайте PEAKCLIP_STREAM_HOST_ID")
            return 1
        worker_class = StreamSimpleWorker if os.name == "nt" else StreamWorker
    else:
        worker_class = SimpleWorker if os.name == "nt" else Worker
    worker = worker_class(names, connection=connection)
    caps = capabilities(names)
    bus.register_worker(worker.name, caps)
    journal.event("worker_started", worker=worker.name, queues=",".join(names),
                  encoder=caps.get("encoder", ""), asr=caps.get("asr"),
                  faces=caps.get("faces"), asd=caps.get("asd"))
    if not caps.get("nvenc"):
        # Это и есть тихая деградация во плоти: прогоны пойдут, просто в разы
        # медленнее. Говорим вслух при старте — метрика и оповещение ловят то
        # же самое на стороне сервиса.
        journal.line(f"ВНИМАНИЕ: NVENC недоступен, кодирование пойдёт на процессоре "
                     f"({caps.get('encoder')}) — это в разы дольше.")
    # Через журнал, а не print: в проде строка должна стать такой же записью,
    # как все остальные, иначе разбор журнала спотыкается о чужой формат.
    journal.line(f"Воркер {worker_class.__name__} слушает очереди "
                 f"{', '.join(repr(name) for name in names)}, "
                 f"кодировщик {caps.get('encoder')}")
    worker.work(with_scheduler=False)
    return 0


if __name__ == "__main__":
    sys.exit(main())
