"""Прогоны, за которыми никто не вернулся.

Воркер может умереть молча: убили контейнер, кончилась память, выдернули
машину. Задача при этом остаётся в базе со статусом `running` навсегда —
и держит место единственного активного прогона пользователя, то есть человек
больше никогда ничего не запустит.

Метка `heartbeat_at` обновляется воркером по ходу работы. Если она отстала
сильнее, чем на STALE_AFTER, прогона нет: помечаем ошибкой и освобождаем
человеку возможность запустить заново. Ожидающая запись Postgres тоже может
осиротеть после потери данных Redis; при живом Redis сверяем её с RQ.

Уборка зовётся перед постановкой новой задачи и ежеминутным cleaner. Второй
путь закрывает призраков, даже если человек больше не нажимает «Запустить».
"""
import time
from datetime import timedelta

from sqlalchemy import select, update

# Шесть промежутков между стуками (HEARTBEAT_INTERVAL = 30 с).
#
# Порог выбран по тому, чего он стоит человеку. Пока прогон числится идущим,
# у него занято место единственного активного, и новый запуск отвечает 409:
# проверено на живом стеке — убитый воркер запирал человека до срабатывания
# сборщика. Десять минут ожидания за чужую аварию — это много.
#
# Ниже опускать незачем: стук идёт из отдельного потока и не зависит от того,
# чем занят прогон, — его останавливает только смерть процесса. Шестикратный
# запас закрывает паузу на сборку мусора или моргнувшую базу.
STALE_AFTER = timedelta(minutes=3)

MESSAGE = ("Прогон прервался: воркер перестал отвечать. Запустите заново — "
           "скачанное и распознанное осталось в кэше, поэтому будет быстрее.")
QUEUE_LOST_MESSAGE = ("Очередь потеряла ожидавший прогон. Запустите его заново "
                      "после восстановления сервиса; минуты записи не списаны.")


def _lost_queued_ids(db, edge):
    """Find old DB intents absent from a healthy Redis queue and worker."""
    from jobs import bus, queue
    from models import Job

    candidates = [str(job_id) for job_id in db.scalars(
        select(Job.id).where(Job.kind != "stream", Job.status == "queued", Job.queued_at < edge))]
    if not candidates:
        return []

    connection = bus.raw_client()
    if connection is None:
        return []  # An outage is not proof that RQ lost these jobs.

    from redis.exceptions import RedisError
    from rq import Queue
    from rq.exceptions import NoSuchJobError
    from rq.job import Job as RQJob, JobStatus

    try:
        waiting = Queue(queue.QUEUE_NAME, connection=connection).job_ids
        waiting = {item.decode() if isinstance(item, bytes) else str(item)
                   for item in waiting}
        lost = []
        for job_id in candidates:
            if job_id in waiting:
                continue
            try:
                rq_job = RQJob.fetch(job_id, connection=connection)
            except NoSuchJobError:
                lost.append(job_id)
                continue
            # A worker can dequeue immediately before its DB transition. RQ
            # marks it started first, so do not race that worker into error.
            if rq_job.get_status() not in (JobStatus.STARTED, JobStatus.DEFERRED,
                                           JobStatus.SCHEDULED):
                lost.append(job_id)
        return lost
    except RedisError as exc:
        print(f"queue_reconcile_skipped error_kind={type(exc).__name__}", flush=True)
        return []


def sweep_stale(db) -> int:
    """Закрыть брошенные задачи и восстановить учёт терминальных прогонов."""
    from auth.sessions import now
    from jobs import bus
    from models import Job

    finished_at = now()
    edge = finished_at - STALE_AFTER
    candidates = list(db.scalars(select(Job.id).where(
        Job.kind != "stream", Job.status == "running", Job.heartbeat_at < edge)))
    missing = [job_id for job_id in candidates if bus.worker_alive(job_id) is False]
    if missing:
        # A Redis restart can erase leases while a worker keeps running. Give
        # its one-second supervisor loop a chance to restore the lease, then
        # recheck. Unavailable Redis is not evidence of a dead worker.
        time.sleep(2)
        missing = [job_id for job_id in missing if bus.worker_alive(job_id) is False]
    # The DB heartbeat can refresh during the Redis checks. Claim only rows
    # still stale at UPDATE; concurrent sweepers cannot release twice.
    stale_ids = []
    publishing_ids = []
    if missing:
        from jobs.publication import recover_worker_lost

        # The publication manifest must be inspected under the same Job lock
        # that fences a late GPU finish. A lost renderer with staged clips is
        # handed to the CPU publisher; a run with no staged work closes now.
        for job_id in missing:
            job = db.scalar(select(Job).where(
                Job.id == job_id, Job.status == "running", Job.heartbeat_at < edge)
                .with_for_update(skip_locked=True))
            if job is None:
                continue
            if recover_worker_lost(db, job, {
                    "kind": "WorkerLost", "human": MESSAGE, "detail": ""}):
                publishing_ids.append(job_id)
            else:
                job.status = "error"
                job.error = MESSAGE
                job.error_kind = "WorkerLost"
                job.finished_at = finished_at
                stale_ids.append(job_id)
    lost_queue_ids = _lost_queued_ids(db, edge)
    lost_ids = []
    if lost_queue_ids:
        lost_ids = list(db.scalars(
            update(Job)
            .where(Job.id.in_(lost_queue_ids), Job.kind != "stream", Job.status == "queued",
                   Job.queued_at < edge)
            .values(status="error", error=QUEUE_LOST_MESSAGE,
                    error_kind="QueueLost", finished_at=finished_at)
            .returning(Job.id)
        ))
    from jobs import quota, stream_store
    for job_id in (*stale_ids, *lost_ids):
        # При аварии сервиса занятые под прогон минуты возвращаются:
        # человек не платит за потерю воркера или очереди (5.3 плана).
        quota.release(db, job_id)
        job = db.get(Job, job_id)
        if job is not None and job.kind == "extend":
            # A lost worker or queue must not leave pending clip operations
            # displayed as permanently running in the editor.
            message = MESSAGE if job_id in stale_ids else QUEUE_LOST_MESSAGE
            ops = [dict(op, state="failed", error=message)
                   if op.get("state") in ("pending", "working") else dict(op)
                   for op in (job.params or {}).get("ops") or []]
            job.params = {**(job.params or {}), "ops": ops}

    # Worker persists the terminal Job before settling usage. If that second
    # transaction transiently fails, the reserved row is recoverable from the
    # durable status/progress/result on the next sweep.
    repaired = quota.reconcile_terminal_reservations(db)

    stream_closed, streams_checked = stream_store.sweep_orphans(db)
    if stale_ids or publishing_ids or lost_ids or repaired or streams_checked:
        db.commit()
    return len(stale_ids) + len(publishing_ids) + len(lost_ids) + stream_closed
