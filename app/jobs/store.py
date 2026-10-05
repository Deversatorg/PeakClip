"""Одна дверь к прогонам: очередь или память процесса.

Маршрут не должен знать, где живёт задача. Знает это только здесь, и правило
ровно то же, что у аккаунтов: **есть база — есть очередь и история; нет базы —
локальный инструмент на один прогон**.

Так сделано, чтобы обещание из этапа 2 осталось правдой. Запуск `py app.py` на
машине без Postgres по-прежнему режет клипы, не требуя ни Redis, ни воркера, —
а сервис с базой получает всё, ради чего этап 3 и затевался: прогон переживает
перезапуск веб-процесса, второй человек не видит чужого журнала и не может
отменить чужую работу.
"""
from settings import settings


def service_mode() -> bool:
    return bool(settings.database_url)


def _backend():
    if service_mode():
        from jobs import service
        return service
    from jobs import local
    return local


def create(req, user, unmetered=False):
    return _backend().create(req, user, unmetered=unmetered)


def view(job_id, user, log_from=0):
    return _backend().view(job_id, user, log_from)


def cancel(job_id, user):
    return _backend().cancel(job_id, user)


def mark_feedback(job_id, user):
    return _backend().mark_feedback(job_id, user)


def rename_clip(folder, filename, new_title, user, files=None):
    return _backend().rename_clip(folder, filename, new_title, user, files=files)


def delete_clip(job_id, user, key):
    return _backend().delete_clip(job_id, user, key)


def moments_for(job_id, user):
    return _backend().moments_for(job_id, user)
