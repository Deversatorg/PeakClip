"""Числа для Prometheus (7.4 плана).

Устройство выбрано осознанно: **ничего не копится в памяти процесса, всё
считается в момент запроса**. Prometheus приходит раз в минуту, спрашивает
`/metrics`, а модуль идёт в Postgres, Redis и бакет и отвечает.

Почему не счётчики в памяти, как принято у библиотеки prometheus_client.
У API три рабочих процесса (`uvicorn --workers 3`), и счётчик в памяти
означал бы три разных ответа на один и тот же вопрос в зависимости от того,
какой процесс ответил на запрос Prometheus. Лечится это отдельным режимом с
общей папкой файлов — то есть ещё одним механизмом, который надо
сопровождать. А считать нам всё равно нечего: прогоны и так лежат строками в
базе, очередь — в Redis. Числа не надо накапливать, их надо посчитать.

Отсюда и выбор типов. Всё, что считается по окну «за сутки», объявлено
gauge, а не counter: counter обязан только расти, а окно по определению
уезжает. Единственные настоящие counter здесь — итоги прогонов за всё время.

Наружу это не смотрит: порт API не опубликован, а Caddy на `/metrics`
отвечает 404 (см. Caddyfile).
"""
import re
import time

WINDOW_HOURS = 24
_DB_DUMP_KEY = re.compile(r"backups/db/peakclip-\d{8}T\d{6}Z\.dump\Z")


def render() -> str:
    """Весь ответ `/metrics` — текст в формате Prometheus."""
    out = _Writer()
    out.gauge("peakclip_up", 1, "Процесс API отвечает")
    started = time.monotonic()
    _jobs(out)
    _queue(out)
    _storage(out)
    _backups(out)
    out.gauge("peakclip_metrics_build_seconds", round(time.monotonic() - started, 3),
              "Сколько заняло собрать этот ответ")
    return out.text()


class _Writer:
    """Формат Prometheus без зависимости от библиотеки: три строки на метрику."""

    def __init__(self):
        self.lines = []
        self.declared = set()

    def _declare(self, name, kind, help_text):
        if name in self.declared:
            return
        self.declared.add(name)
        self.lines.append(f"# HELP {name} {help_text}")
        self.lines.append(f"# TYPE {name} {kind}")

    def gauge(self, name, value, help_text="", **labels):
        self._declare(name, "gauge", help_text or name)
        self.lines.append(f"{name}{_labels(labels)} {_number(value)}")

    def counter(self, name, value, help_text="", **labels):
        self._declare(name, "counter", help_text or name)
        self.lines.append(f"{name}{_labels(labels)} {_number(value)}")

    def text(self):
        return "\n".join(self.lines) + "\n"


def _labels(labels):
    if not labels:
        return ""
    inside = ",".join(f'{key}="{_escape(value)}"' for key, value in sorted(labels.items()))
    return "{" + inside + "}"


def _escape(value):
    return str(value).replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ")


def _number(value):
    if isinstance(value, bool):
        return "1" if value else "0"
    return repr(float(value)) if isinstance(value, float) else str(value)


# --- прогоны ----------------------------------------------------------------

def _jobs(out):
    """Всё, что видно по таблице задач: итоги, падения, деградации, стадии."""
    from settings import settings
    if not settings.database_url:
        return
    from sqlalchemy import text as sql
    from db import session_factory

    window = f"now() - interval '{WINDOW_HOURS} hours'"
    from obs.stream_metrics import render_stream

    with session_factory()() as db:
        render_stream(out, db)
        # Итоги за всё время — единственные настоящие counter здесь. Метка
        # kind отделяет дорезки клипов (extend) от прогонов: и то и другое
        # занимает карту, но это разная работа. Панели суммируют по меткам,
        # поэтому новая метка их не ломает.
        for status, kind, count in db.execute(sql(
                "SELECT status, kind, count(*) FROM jobs GROUP BY status, kind")):
            out.counter("peakclip_jobs_total", count,
                        "Прогонов по итоговому состоянию за всё время", status=status, kind=kind)

        # Сейчас в работе — по этому числу видно, занята ли карта.
        for status, kind, count in db.execute(sql(
                "SELECT status, kind, count(*) FROM jobs "
                "WHERE status IN ('queued','running','publishing') GROUP BY status, kind")):
            out.gauge("peakclip_jobs_active", count,
                      "Прогоны, которые ещё не закончились", status=status, kind=kind)

        # Причины падений: «CalledProcessError» и «WorkerLost» — разные беды,
        # и лечатся они в разных местах. Ради этого разделения и заведена
        # колонка error_kind: без неё падения сливаются в одно число.
        for kind, count in db.execute(sql(
                f"SELECT coalesce(nullif(error_kind,''),'unknown'), count(*) "
                f"FROM jobs WHERE status='error' AND finished_at > {window} "
                f"GROUP BY 1 ORDER BY 2 DESC LIMIT 20")):
            out.gauge("peakclip_job_failures_window", count,
                      f"Падения по причинам за {WINDOW_HOURS} ч", kind=kind)

        # Тихие деградации (7.5). Норма для процессорного кодирования — ноль:
        # не ноль значит, что контейнер потерял видеокарту, и сервис стал
        # втрое медленнее, никому об этом не сказав.
        #
        # Здесь и ниже — только прогоны (kind='run'): дорезка режет один-два
        # клипа без скана записи, и её время и стадии смазали бы средние.
        row = db.execute(sql(
            f"SELECT count(*) FILTER (WHERE facts->>'cpu_encoded' = 'true'), "
            f"       count(*) FILTER (WHERE coalesce(facts->>'degradation_reason','') <> ''), "
            f"       count(*) FILTER (WHERE facts->>'asr' = 'false'), "
            f"       count(*) "
            f"FROM jobs WHERE finished_at > {window} AND kind = 'run'")).first()
        cpu, degraded, no_asr, total = (row or (0, 0, 0, 0))
        out.gauge("peakclip_runs_window", total or 0,
                  f"Законченных прогонов за {WINDOW_HOURS} ч")
        out.gauge("peakclip_runs_cpu_encoded_window", cpu or 0,
                  "Прогоны, кодировавшие на процессоре: норма — ноль")
        out.gauge("peakclip_runs_degraded_window", degraded or 0,
                  "Прогоны с непустой причиной деградации")
        out.gauge("peakclip_runs_without_asr_window", no_asr or 0,
                  "Прогоны без распознавания речи: клипы без субтитров и автоназваний")

        # Сколько занимает каждая стадия. Числа уже считает timings.py — до
        # этапа 7 они печатались в отчёт прогона и умирали вместе с ним.
        for stage, seconds, runs in db.execute(sql(
                f"SELECT key, avg((value->>0)::float), count(*) "
                f"FROM jobs, jsonb_each(coalesce(timings->'stages','{{}}'::jsonb)) "
                f"WHERE finished_at > {window} AND kind = 'run' AND jsonb_typeof(value) = 'array' "
                f"GROUP BY key")):
            out.gauge("peakclip_stage_seconds_avg", round(float(seconds or 0), 2),
                      "Среднее время стадии прогона", stage=stage)
            out.gauge("peakclip_stage_runs_window", runs,
                      "Прогонов, где эта стадия встретилась", stage=stage)

        # Прогон целиком: по нему видно замедление раньше, чем по очереди.
        row = db.execute(sql(
            f"SELECT avg((timings->>'elapsed')::float) FROM jobs "
            f"WHERE finished_at > {window} AND kind = 'run' AND timings ? 'elapsed'")).first()
        if row and row[0]:
            out.gauge("peakclip_run_seconds_avg", round(float(row[0]), 1),
                      "Среднее время прогона целиком")

        # Сколько ждёт самый старый в очереди. Именно ожидание, а не длина:
        # очередь из трёх часовых прогонов честнее описывается временем.
        row = db.execute(sql(
            "SELECT extract(epoch from now() - min(queued_at)) FROM jobs "
            "WHERE status = 'queued' AND kind <> 'stream'")).first()
        out.gauge("peakclip_queue_wait_seconds", round(float((row and row[0]) or 0), 1),
                  "Сколько ждёт самый старый прогон в очереди")

        row = db.execute(sql(
            "SELECT count(*), extract(epoch from now() - min(render_finished_at)) "
            "FROM jobs WHERE status = 'publishing'")).first()
        out.gauge("peakclip_publication_jobs", (row and row[0]) or 0,
                  "Прогоны, ожидающие подтверждения файлов в хранилище")
        out.gauge("peakclip_publication_oldest_seconds",
                  round(float((row and row[1]) or 0), 1),
                  "Возраст самого старого незавершённого сохранения файлов")

        # Если quota.settle не записал итог после завершения job, резерв
        # продолжает отнимать минуты у пользователя. Пять минут даём на
        # завершение транзакций, затем это уже задача для оператора.
        row = db.execute(sql(
            "SELECT count(*) FROM usage_events u JOIN jobs j ON j.id = u.job_id "
            "WHERE u.kind = 'reserved' AND j.status IN ('done','error','cancelled') "
            "AND j.finished_at < now() - interval '5 minutes'"
        )).first()
        out.gauge("peakclip_quota_unsettled", (row and row[0]) or 0,
                  "Завершённые задания с неосвобождённым резервом минут")


# --- очередь и воркеры --------------------------------------------------------

def _queue(out):
    from settings import settings
    if not settings.redis_url:
        return
    from jobs import bus
    from jobs.queue import QUEUE_NAME, RENDER_QUEUE, STREAM_QUEUE
    from obs.stream_metrics import drain_wait_seconds

    connection = bus.raw_client()
    if connection is None:
        return
    try:
        from rq import Queue, Worker
        queues = {name: Queue(name, connection=connection) for name in (QUEUE_NAME, RENDER_QUEUE, STREAM_QUEUE)}
        for name, target in queues.items():
            out.gauge("peakclip_queue_depth", target.count, "Задач в очереди", queue=name)
        out.gauge("peakclip_stream_drain_queue_wait_seconds", drain_wait_seconds(queues[STREAM_QUEUE]),
                  "Возраст старейшего ожидающего задания drain")
        caps = bus.worker_caps()
        counts = dict.fromkeys(queues, 0)
        able = dict.fromkeys(queues, 0)
        for worker in Worker.all(connection=connection):
            own = caps.get(worker.name) or {}
            for name in worker.queue_names():
                if name in counts:
                    counts[name] += 1
                    able[name] += 1 if own.get("nvenc") else 0
        for name in counts:
            out.gauge("peakclip_workers", counts[name],
                      "Живых воркеров на очереди", queue=name)
            # Воркер без NVENC — это работающий, но медленный воркер. Разница
            # между «нет воркера» и «воркер без карты» существенная: в первом
            # случае ничего не происходит, во втором происходит медленно.
            out.gauge("peakclip_workers_nvenc", able[name],
                      "Из них с аппаратным кодировщиком", queue=name)
    except Exception:  # noqa: BLE001 — метрики не повод отвечать пятисоткой
        out.gauge("peakclip_queue_readable", 0, "Удалось ли прочитать очередь")
        return
    out.gauge("peakclip_queue_readable", 1, "Удалось ли прочитать очередь")


# --- хранилище ----------------------------------------------------------------

def _storage(out):
    """Сколько занято и сколько объектов. Это статья счёта, а не любопытство."""
    from settings import settings
    if not settings.database_url:
        return
    from sqlalchemy import text as sql
    from db import session_factory
    with session_factory()() as db:
        row = db.execute(sql(
            "SELECT coalesce(sum(bytes),0), count(*) FROM clips")).first()
        deletions = db.execute(sql(
            "SELECT count(*), coalesce(extract(epoch from now() - min(created_at)),0) "
            "FROM deletion_tasks")).first()
    out.gauge("peakclip_storage_bytes", (row and row[0]) or 0,
              "Занято готовыми клипами")
    out.gauge("peakclip_storage_objects", (row and row[1]) or 0,
              "Объектов в хранилище")
    out.gauge("peakclip_deletions_pending", (deletions and deletions[0]) or 0,
              "Удаления файлов, ожидающие повтора")
    out.gauge("peakclip_deletion_oldest_seconds", round(float(
        (deletions and deletions[1]) or 0)),
        "Возраст самого старого незавершённого удаления")


def _backups(out):
    """Возраст самого свежего дампа базы.

    Бэкап ломается тихо и обнаруживается ровно в тот день, когда понадобился.
    Проверять надо не его содержимое (это делает restore-check.sh раз в
    месяц), а сам факт: вчерашний дамп доехал до хранилища или нет.
    """
    import blobs
    from settings import settings
    if not blobs.enabled():
        return
    try:
        answer = blobs.client().list_objects_v2(
            Bucket=settings.storage_bucket, Prefix="backups/db/peakclip-", MaxKeys=1000)
    except Exception:  # noqa: BLE001
        # An unreadable bucket is not an empty metric: the backup alert uses
        # backup_present=0 to wake operators, while this gauge tells them why.
        out.gauge("peakclip_backup_readable", 0, "Удалось ли проверить бакет дампов")
        out.gauge("peakclip_backup_present", 0, "Есть ли хоть один дамп базы")
        return
    if answer.get("IsTruncated"):
        # We cannot identify the newest dump from an incomplete S3 listing.
        out.gauge("peakclip_backup_readable", 0, "Удалось ли проверить бакет дампов")
        out.gauge("peakclip_backup_present", 0, "Есть ли хоть один дамп базы")
        return
    out.gauge("peakclip_backup_readable", 1, "Удалось ли проверить бакет дампов")
    newest = None
    for item in answer.get("Contents", []):
        if not _DB_DUMP_KEY.fullmatch(item.get("Key", "")):
            continue
        stamp = item.get("LastModified")
        if stamp and (newest is None or stamp > newest):
            newest = stamp
    if newest is None:
        # Ни одного дампа: возраст неизвестен, но сказать об этом надо —
        # молчащая метрика выглядит как «всё хорошо».
        out.gauge("peakclip_backup_present", 0, "Есть ли хоть один дамп базы")
        return
    out.gauge("peakclip_backup_present", 1, "Есть ли хоть один дамп базы")
    out.gauge("peakclip_backup_age_seconds",
              round(time.time() - newest.timestamp(), 0),
              "Сколько времени прошло с последнего дампа базы")
