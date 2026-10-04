"""Прогоны, за которыми никто не вернулся.

Воркер может умереть молча: убили контейнер, кончилась память, выдернули
машину. Задача при этом остаётся в базе со статусом `running` навсегда —
и держит место единственного активного прогона пользователя, то есть человек
больше никогда ничего не запустит.

Метка `heartbeat_at` обновляется воркером по ходу работы. Если она отстала
сильнее, чем на STALE_AFTER, прогона нет: помечаем ошибкой и освобождаем
человеку возможность запустить заново.

Отдельного планировщика ради этого не заводим: уборка зовётся перед
постановкой новой задачи. Момент подходящий — именно тогда призрак и мешает.
"""
from datetime import timedelta

from sqlalchemy import select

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


def sweep_stale(db) -> int:
    """Закрыть брошенные задачи и восстановить учёт терминальных прогонов."""
    from auth.sessions import now
    from models import Job

    edge = now() - STALE_AFTER
    stale = db.execute(
        select(Job).where(Job.status == "running", Job.heartbeat_at < edge)
    ).scalars().all()
    from jobs import quota
    for job in stale:
        job.status = "error"
        job.error = MESSAGE
        # Отдельная причина в метриках: смерть воркера — это не падение
        # пайплайна, и лечится она не там (7.4 плана, разбор падений).
        job.error_kind = "WorkerLost"
        job.finished_at = now()
        # Воркер умер — это авария сервиса, и занятые под прогон минуты
        # возвращаются: человек не платит за нашу аварию (5.3 плана).
        quota.release(db, job.id)

    # Worker persists the terminal Job before settling usage. If that second
    # transaction transiently fails, the reserved row is recoverable from the
    # durable status/progress/result on the next sweep.
    repaired = quota.reconcile_terminal_reservations(db)

    if stale or repaired:
        db.commit()
    return len(stale)
