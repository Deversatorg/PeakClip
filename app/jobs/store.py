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


def create(req, user, unmetered=False, *, idempotency=None, admit=None):
    return _backend().create(req, user, unmetered=unmetered,
                             idempotency=idempotency, admit=admit)


def idempotent_job(user, key_hash, request_hash):
    if not service_mode():
        return None
    from jobs import service
    return service.idempotent_job(user, key_hash, request_hash)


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


def active_for(user):
    """Идущий прогон человека — или None (план 2026-10-07, этап 1).

    По нему страница, открытая заново, находит прогон, который не прерывался:
    перезагрузка вкладки уносит только её память, а не работу воркера.
    """
    return _backend().active_for(user)


# Что из параметров запуска нужно странице, чтобы восстановить экран прогона
# без формы: площадка и режим (подписи графика, «подряд»), сколько клипов ждать
# (заготовки), вшиты ли субтитры и какой формат (проверка результата), ссылка
# (поле формы). Остальное — внутренняя кухня пайплайна и наружу не нужно.
PUBLIC_PARAMS = ("url", "platform", "mode", "top", "burn_subs", "vertical",
                 "density", "max_duration", "subtitle_style", "resolution")
_STREAM_PARAMS = ("density", "max_duration", "subtitle_style", "resolution")

# Saved form choices for an explicit retry of a finished run. Keep server-only
# flags such as `unmetered` and internal pipeline parameters out of the reply.
RETRY_PARAMS = (
    "url", "platform", "mode", "top", "candidate_count", "reranker",
    "max_duration", "ignore_start", "ignore_end", "delay_compensation",
    "refine", "vertical", "resolution", "seq_start", "dynamic_duration",
    "source_credit", "audio_language",
)


def public_params(params):
    params = params or {}
    return {key: params[key] for key in PUBLIC_PARAMS
            if key in params and (params.get("mode") == "stream" or key not in _STREAM_PARAMS)}


def retry_params(params):
    params = params or {}
    return {key: params[key] for key in RETRY_PARAMS if key in params}
