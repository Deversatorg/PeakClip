"""Дорезка: новые клипы к готовому прогону и замена клипов в нём.

План управления клипами, этап 5. Дорезка — строка jobs (kind='extend',
parent_id = прогон) в той же очереди видеокарты, что и прогоны: она тоже
скачивает кусок записи, распознаёт речь и кодирует. Минуты не списываются
(решение пользователя 2026-10-04) — запись уже прочитана и оплачена, — но
живых клипов и операций на прогон не больше max_clips тарифа.

Операция — словарь в params.ops:

    {"id", "op": "add"|"replace", "target": ключ заменяемого клипа | None,
     "candidate_id": момент (ручной выбор или назначенный воркером) | None,
     "state": "pending"|"working"|"done"|"failed", "error", "result_uid"}

Нажатия, пока дорезка идёт, дописывают операции в неё же: воркер берёт
следующую, перечитывая список после каждой, — три «Заменить» подряд это одна
задача, а не три в очереди.

Порядок блокировок везде один — строка прогона, потом строка дорезки, — чтобы
страница и воркер не ждали друг друга по кругу. Выбор момента и слияние клипа
в прогон — под ними. При заливке сначала блокируется владелец, затем прогон.
"""
import hashlib
import json
import os
import re
import shutil
import sys
import threading
import time
import uuid
from datetime import timedelta
from pathlib import Path

from sqlalchemy import delete, func, select, text
from sqlalchemy.exc import IntegrityError

from config import OUTPUT_DIR
from settings import settings
from jobs import clip_files, output_budget
from jobs.clip_manage import (ACTIVE, ClipManageError, active_extension, drop_record,
                              find_clip, locked_job, open_ops, purge)

CANCELLED = "Дорезка отменена"
IDEMPOTENCY_WINDOW = timedelta(hours=24)
ATTEMPT_DIR = re.compile(r"\.extend-([0-9a-f]{32})-([0-9a-f]{32})")


def _session():
    from db import session_factory
    return session_factory()()


def _new_op(op, target=None, candidate_id=None):
    # chosen — момент назвал человек. Отдельно от candidate_id: тот операция
    # получает и сама, когда момент выбран из пула (_choose), и после сбоя и
    # повтора выбор пула выглядел бы выбором человека.
    return {"id": uuid.uuid4().hex[:12], "op": op, "target": target,
            "candidate_id": candidate_id, "chosen": bool(candidate_id),
            "state": "pending", "error": "", "result_uid": None}


def idempotency_for(job_id, specs, key):
    """Hash a client key and the canonical operation request."""
    if not isinstance(key, str) or not key or len(key) > 128:
        raise ClipManageError(400, "invalid_idempotency_key", "Некорректный ключ запроса")
    key_hash = hashlib.sha256(key.encode("utf-8")).hexdigest()
    request_bytes = json.dumps(
        {"job_id": str(job_id), "ops": specs}, sort_keys=True,
        separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return key_hash, hashlib.sha256(request_bytes).hexdigest()


def _existing_request(db, user_id, idempotency, moment):
    from models import ExtensionRequest

    if idempotency is None:
        return None
    key_hash, request_hash = idempotency
    row = db.execute(select(ExtensionRequest).where(
        ExtensionRequest.user_id == uuid.UUID(str(user_id)),
        ExtensionRequest.key_hash == key_hash).with_for_update()).scalar_one_or_none()
    if row is None:
        return None
    if row.key_expires_at <= moment:
        db.delete(row)
        db.flush()
        return None
    if row.request_hash != request_hash:
        raise ClipManageError(409, "idempotency_conflict",
                              "Ключ запроса уже использован с другими параметрами")
    if row.status_code != 202:
        # A confirmed queue refusal means no operation was accepted. Release
        # this key so an explicit retry can enqueue a fresh extension; the
        # surrounding admission lock serializes competing retries.
        db.delete(row)
        db.flush()
        return None
    return {**dict(row.response), "_idempotent_replay": True}


def cleanup_requests(moment):
    """Prune expired idempotency receipts from the scheduled cleaner."""
    from models import ExtensionRequest

    with _session() as db:
        removed = db.execute(delete(ExtensionRequest).where(
            ExtensionRequest.key_expires_at <= moment)).rowcount or 0
        db.commit()
    return removed


def lookup_request(user_id, idempotency, job_id=None):
    """Read-only replay lookup before admission checks and rate charging."""
    if idempotency is None:
        return None
    from auth.sessions import now
    from models import ExtensionRequest

    with _session() as db:
        row = db.execute(select(ExtensionRequest).where(
            ExtensionRequest.user_id == uuid.UUID(str(user_id)),
            ExtensionRequest.key_hash == idempotency[0])).scalar_one_or_none()
        if row is None or row.key_expires_at <= now():
            return None
        if row.request_hash != idempotency[1]:
            raise ClipManageError(409, "idempotency_conflict",
                                  "Ключ запроса уже использован с другими параметрами")
        if row.status_code != 202:
            return None
        if job_id is not None:
            from jobs import clip_visibility
            from models import Job
            try:
                parent_id = uuid.UUID(str(job_id))
            except (ValueError, TypeError, AttributeError):
                parent_id = None
            parent = db.get(Job, parent_id) if parent_id else None
            if (not clip_visibility.available(parent) or parent.kind != "run"
                    or str(parent.user_id) != str(user_id)):
                raise ClipManageError(404, "not_found", "Задача не найдена")
        return {**dict(row.response), "_idempotent_replay": True}


def _save_request(db, user_id, extension_id, idempotency, response):
    if idempotency is None:
        return
    from auth.sessions import now
    from models import ExtensionRequest

    key_hash, request_hash = idempotency
    created = now()
    db.add(ExtensionRequest(
        user_id=uuid.UUID(str(user_id)), extension_id=uuid.UUID(str(extension_id)),
        key_hash=key_hash, request_hash=request_hash, status_code=202,
        response=response, created_at=created,
        key_expires_at=created + IDEMPOTENCY_WINDOW))


# --- приём операций (API) --------------------------------------------------------

def request_ops(job_id, user, specs, unlimited=False, idempotency=None):
    """Принять операции дорезки. `specs` — [{"op", "target", "candidate_id"}].

    Возвращает {"extension_id", "ops": [принятые операции]}. Поднимает
    ClipManageError или quota.QuotaError (лимиты тарифа).
    """
    from jobs import moment_pool, quota, queue
    from jobs.sweeper import sweep_stale
    from models import Job
    from auth.sessions import now

    # Призрак умершего воркера держал бы место единственной активной задачи.
    with _session() as db:
        sweep_stale(db)

    with _session() as db:
        # Share the same admission lock as service.create, so a new extension
        # cannot overfill the GPU queue between the count and its DB commit.
        db.execute(text("SELECT pg_advisory_xact_lock(806049271)"))
        parent = locked_job(db, job_id, user)
        from jobs import clip_visibility
        if parent is None or parent.kind != "run" or not clip_visibility.available(parent):
            raise ClipManageError(404, "not_found", "Задача не найдена")
        if parent.status not in ACTIVE and parent.status != "done":
            raise ClipManageError(404, "not_found", "Задача не найдена")
        replay = _existing_request(db, user.id, idempotency, now())
        if replay is not None:
            db.commit()
            return replay
        if parent.retention_state != "live":
            raise ClipManageError(409, "run_expired", "Срок хранения файлов прогона истёк")
        if parent.status in ACTIVE:
            raise ClipManageError(409, "run_active",
                                  "Дождитесь конца нарезки: пока она идёт, набор клипов меняется")
        result = dict(parent.result or {})
        params = dict(parent.params or {})
        if result.get("comparison"):
            raise ClipManageError(409, "comparison",
                                  "В слепом сравнении набор клипов не меняется")
        if (result.get("ranking_groups") or {}).get("mode") == "chat_ml_union":
            raise ClipManageError(409, "union",
                                  "В режиме двух топов клипы можно только удалять")
        if moment_pool.is_single_clip(result, params):
            # Расширять пул нечем: скан чата по ссылке на клип не идёт.
            raise ClipManageError(409, "single_clip",
                                  "Это нарезка готового клипа: других моментов у неё нет")
        sequential = moment_pool.is_sequential(result, params)

        extension = active_extension(db, parent.id, lock=True)
        pending = open_ops(extension)
        clips = result.get("clips") or []
        busy_targets = {op.get("target") for op in pending if op.get("op") == "replace"}
        busy_moments = {op.get("candidate_id") for op in pending if op.get("candidate_id")}
        free = {str(c.get("candidate_id")) for c in moment_pool.remaining(result, busy_moments, params)}

        new = []
        for spec in specs:
            target = None
            if spec.get("op") == "replace":
                if sequential:
                    raise ClipManageError(409, "sequential_replace",
                                          "В режиме «подряд» части не заменяются — "
                                          "дорежьте следующие")
                record = find_clip(clips, spec.get("target"))
                if record is None:
                    raise ClipManageError(404, "clip_not_found",
                                          "Клип не найден — возможно, он уже удалён")
                target = clip_files.clip_key(record)
                if target in busy_targets:
                    raise ClipManageError(409, "clip_busy", "Этот клип уже заменяется")
                busy_targets.add(target)
            candidate = spec.get("candidate_id")
            if candidate:
                if str(candidate) not in free or candidate in busy_moments:
                    raise ClipManageError(409, "moment_unavailable",
                                          "Этот момент уже занят или его нет в прогоне")
                busy_moments.add(candidate)
            new.append(_new_op(spec.get("op"), target, candidate))

        quota.check_clip_ops(
            user,
            live=len(clips) + sum(op.get("op") == "add" for op in pending),
            adding=sum(op["op"] == "add" for op in new),
            ops_used=int(result.get("ops_used") or 0) + len(pending),
            new_ops=len(new), unlimited=unlimited)

        if extension is not None:
            ext_params = dict(extension.params or {})
            ext_params["ops"] = list(ext_params.get("ops") or []) + new
            extension.params = ext_params
            response = {"extension_id": str(extension.id), "ops": new}
            _save_request(db, user.id, extension.id, idempotency, response)
            db.commit()
            return response

        queued_count = db.scalar(select(func.count()).select_from(Job).where(
            Job.status == "queued")) or 0
        if queued_count >= settings.queue_max_waiting:
            raise ClipManageError(503, "queue_full", "Очередь заполнена. Попробуйте позже.")

        extension = Job(user_id=parent.user_id, kind="extend", parent_id=parent.id,
                        status="queued", platform=parent.platform, source_url=parent.source_url,
                        vod_id=parent.vod_id, title=parent.title,
                        params={"ops": new, "unmetered": bool(unlimited)})
        db.add(extension)
        try:
            db.flush()
            response = {"extension_id": str(extension.id), "ops": new}
            _save_request(db, user.id, extension.id, idempotency, response)
            db.commit()
        except IntegrityError:
            db.rollback()
            # Уникальный индекс: одна активная задача на человека — прогон
            # другой записи или дорезка другого прогона.
            raise ClipManageError(409, "busy", "Дождитесь конца текущей нарезки — "
                                               "потом дорежем") from None
        extension_id = str(extension.id)

    try:
        enqueued = queue.enqueue(extension_id, func=queue.EXTEND_FUNC)
    except Exception as exc:  # Redis may accept a job but lose the reply.
        print(f"extend_enqueue_failed error_kind={type(exc).__name__}", flush=True)
        enqueued = False
    if not enqueued:
        with _session() as db:
            row = _locked_extension(db, extension_id)
            if row is not None and row.status == "queued":
                from auth.sessions import now
                row.status = "error"
                row.error = "Очередь недоступна: дорезка не поставлена"
                row.error_kind = "QueueUnavailable"
                row.finished_at = now()
                ops = [dict(op, state="failed", error=row.error)
                       for op in (row.params or {}).get("ops") or []]
                row.params = {**(row.params or {}), "ops": ops}
                db.commit()
            elif row is not None and row.status == "running":
                return {"extension_id": extension_id, "ops": new}
            if row is not None and idempotency is not None:
                from models import ExtensionRequest
                receipt = db.execute(select(ExtensionRequest).where(
                    ExtensionRequest.user_id == user.id,
                    ExtensionRequest.key_hash == idempotency[0])
                    .with_for_update()).scalar_one_or_none()
                if receipt is not None:
                    receipt.status_code = 503
                    receipt.response = {"detail": {"code": "queue",
                        "message": "Очередь недоступна: дорезка не поставлена"}}
                    db.commit()
        raise ClipManageError(503, "queue", "Очередь недоступна: дорезка не поставлена")
    return response


# --- воркер ----------------------------------------------------------------------

def _locked_extension(db, extension_id):
    from models import Job
    return db.execute(select(Job).where(Job.id == uuid.UUID(str(extension_id)), Job.kind == "extend")
                      .with_for_update()).scalar_one_or_none()


def _set_op(extension, op_id, **fields):
    ops = [dict(op, **fields) if op.get("id") == op_id else dict(op)
           for op in (extension.params or {}).get("ops") or []]
    extension.params = {**(extension.params or {}), "ops": ops}


def _owns_run(extension, run_token):
    return (bool(run_token) and extension is not None and extension.status == "running"
            and (extension.params or {}).get("run_token") == run_token)


def _owns_op(extension, op):
    return _owns_run(extension, op["run_token"]) and any(
        row.get("id") == op["id"] and row.get("attempt") == op["attempt"]
        and row.get("state") == "working"
        for row in (extension.params or {}).get("ops") or ()
    )


def _require_op(extension, op):
    if not _owns_op(extension, op):
        raise ClipManageError(409, "extend_inactive", "Дорезка уже завершена")


def _claim(extension_id, run_token):
    """Следующая операция → «режется». Нет её — дорезка закрывается тут же,
    в той же транзакции: нажатие, пришедшее после этого, увидит законченную
    дорезку и заведёт новую, а не допишет операцию в закрытую."""
    from auth.sessions import now
    with _session() as db:
        extension = _locked_extension(db, extension_id)
        if not _owns_run(extension, run_token):
            return None
        ops = (extension.params or {}).get("ops") or []
        op = next((dict(o) for o in ops if o.get("state") == "pending"), None)
        if op is not None:
            op.update(attempt=uuid.uuid4().hex, run_token=run_token)
            _set_op(extension, op["id"], state="working", attempt=op["attempt"])
            db.commit()
            return op
        done = sum(o.get("state") == "done" for o in ops)
        extension.status = "done" if done or not ops else "error"
        if extension.status == "error":
            extension.error = "Ни один клип не дорезан"
            extension.error_kind = "ExtendFailed"
        extension.finished_at = now()
        db.commit()
        return None


def _settle_op(extension_id, op, **fields):
    with _session() as db:
        extension = _locked_extension(db, extension_id)
        if _owns_op(extension, op):
            _set_op(extension, op["id"], **fields)
            db.commit()


def _abort(extension_id, run_token, status, message, failure=None):
    """Дорезка оборвалась (отмена, авария): несделанное — «не удалось»."""
    from auth.sessions import now
    with _session() as db:
        extension = _locked_extension(db, extension_id)
        if not _owns_run(extension, run_token):
            return
        ops = [dict(op, state="failed", error=message)
               if op.get("state") in ("pending", "working") else dict(op)
               for op in (extension.params or {}).get("ops") or []]
        extension.params = {**(extension.params or {}), "ops": ops}
        extension.status = status
        extension.error = message
        if failure:
            extension.error_kind = (failure.get("kind") or "")[:64]
            extension.error_detail = failure.get("detail", "")
        extension.finished_at = now()
        db.commit()


def _language(clips):
    """Язык речи прогона: его определил и закрепил прогон (cutter), дорезке
    голосовать заново незачем."""
    return next((c.get("language") for c in clips if c.get("language")), None)


def _choose(extension_id, parent_id, op):
    """Момент для операции, отмеченный в ней как занятый. Пул кончился —
    расширяется (moment_pool.widen) вне блокировок: пересчёт по чату идёт
    секунды, и держать всё это время запись прогона незачем."""
    from jobs import moment_pool
    from models import Job

    def busy_of(extension):
        # Занятые другими операциями — и те, на которых нарезка в этой
        # дорезке уже упала: «битый» кусок записи не должен доставаться
        # каждой следующей операции. Вручную его можно выбрать снова.
        ops = (extension.params or {}).get("ops") or []
        return [o.get("candidate_id") for o in ops
                if o.get("id") != op["id"] and o.get("candidate_id")
                and o.get("state") in ("pending", "working", "failed")]

    def check_target(result):
        if op.get("op") == "replace" and find_clip(result.get("clips") or [], op.get("target")) is None:
            raise ClipManageError(404, "clip_not_found", "Заменяемый клип уже удалён")

    with _session() as db:
        parent = locked_job(db, parent_id, None)
        extension = _locked_extension(db, extension_id)
        if parent is None:
            raise ClipManageError(404, "not_found", "Прогон удалён")
        _require_op(extension, op)
        if parent.retention_state != "live":
            raise ClipManageError(409, "run_expired", "Срок хранения файлов прогона истёк")
        result, params = dict(parent.result or {}), dict(parent.params or {})
        check_target(result)
        try:
            moment, _ = moment_pool.pick(result, busy_of(extension), params,
                                         candidate_id=op.get("candidate_id"))
            _set_op(extension, op["id"], candidate_id=moment["candidate_id"])
            db.commit()
            return dict(moment), dict(result), params
        except moment_pool.PoolError as exc:
            if exc.code != "pool_exhausted":
                raise ClipManageError(409, exc.code, exc.message) from exc
        snapshot = (dict(result), params, parent.source_url, parent.platform, parent.vod_id,
                    ((parent.progress or {}).get("vod") or {}).get("duration"))

    print("Свободных моментов не осталось — ищу ещё в записи...", flush=True)
    found = moment_pool.widen(*snapshot[:5], duration=snapshot[5])

    with _session() as db:
        parent = locked_job(db, parent_id, None)
        extension = _locked_extension(db, extension_id)
        if parent is None:
            raise ClipManageError(404, "not_found", "Прогон удалён")
        _require_op(extension, op)
        if parent.retention_state != "live":
            raise ClipManageError(409, "run_expired", "Срок хранения файлов прогона истёк")
        result, params = dict(parent.result or {}), dict(parent.params or {})
        check_target(result)
        added = moment_pool.fresh(found, result.get("candidates") or [])
        if added:
            result["candidates"] = list(result.get("candidates") or []) + added
            parent.result = result
            print(f"В запись добавлено моментов: {len(added)}", flush=True)
        try:
            moment, _ = moment_pool.pick(result, busy_of(extension), params)
        except moment_pool.PoolError as exc:
            db.commit()   # найденное сохраняется, даже если всё занято
            raise ClipManageError(409, exc.code, exc.message) from exc
        _set_op(extension, op["id"], candidate_id=moment["candidate_id"])
        db.commit()
        return dict(moment), dict(result), params


def _cut(folder, url, moment, result, params, attempt):
    """Нарезать один клип в рабочую папку попытки."""
    import cutter

    clips = result.get("clips") or []
    description = ""
    if params.get("source_credit"):
        try:
            from utils import source_credit
            description = source_credit(url)
        except Exception:  # noqa: BLE001 — подпись автора не стоит клипа
            description = ""
    records = cutter.create_clips(
        url, [{**moment, "file_token": "x" + attempt[:19]}],
        max_duration=int(params.get("max_duration") or 45), output_dir=str(folder), re_encode=True,
        use_asr=params.get("use_asr", True), asr_model=params.get("asr_model") or "large-v3-turbo",
        language=_language(clips), subtitles=True, burn_subs=bool(params.get("burn_subs")),
        auto_title=True, vertical_mode=params.get("vertical") or "off",
        subtitle_style=params.get("subtitle_style"),
        audio_filter=params.get("audio_filter") or "clean",
        resolution=params.get("resolution") or "1080p",
        dynamic_duration=bool(params.get("dynamic_duration")), description=description,
        used_titles=[c.get("title") for c in clips if c.get("title")], write_index=False,
        # Дорезанный клип — с той же озвучкой, что и остальные клипы прогона.
        audio_language=(params.get("audio_language") or None)
        if params.get("platform") == "youtube" else None) or []
    try:
        cutter.sweep_work_files(folder)
    except Exception:  # noqa: BLE001
        pass
    if not records:
        raise ClipManageError(500, "cut_failed",
                              "Клип не нарезался: кусок записи не скачался или не обработался")
    return records[0]


def _expiry(parent_id):
    """Срок хранения клипов прогона: дорезанный живёт столько же."""
    from models import Clip
    with _session() as db:
        return db.execute(select(func.min(Clip.expires_at))
                          .where(Clip.job_id == uuid.UUID(str(parent_id)))).scalar()


def _merge(db, extension_id, parent_id, op, moment, entry, workspace):
    """Клип — в набор прогона: замена — на место заменяемого, добавление —
    в конец. Заменённый клип удаляется тем же путём, что и кнопкой «Удалить»."""
    from api.helpers import _attach_urls
    import progress

    parent = locked_job(db, parent_id, None)
    extension = _locked_extension(db, extension_id)
    if parent is None:
        raise ClipManageError(404, "not_found", "Прогон удалён")
    if parent.retention_state != "live":
        raise ClipManageError(409, "run_expired", "Срок хранения файлов прогона истёк")
    _require_op(extension, op)
    progress.check_cancelled()

    # The recovery pass can identify exactly which local aliases came from
    # this attempt even if the process dies before the database commit.
    for path in clip_files.clip_files(workspace, entry):
        os.link(path, workspace.parent / os.path.basename(path))
    _attach_urls(entry, workspace.parent)

    payload = dict(parent.result or {})
    payload["clips"] = [dict(c) for c in payload.get("clips") or []]
    old = find_clip(payload["clips"], op.get("target")) if op.get("op") == "replace" else None
    deletion_id = None
    if old is not None:
        at = payload["clips"].index(old)
        deletion_id = drop_record(db, parent, payload, old)
        payload["clips"].insert(at, entry)
    else:
        # Заменяемый клип успели удалить, пока резалась замена: человек
        # всё равно получает новый клип — в конце набора.
        payload["clips"].append(entry)
    payload["ops_used"] = int(payload.get("ops_used") or 0) + 1
    parent.result = payload
    _set_op(extension, op["id"], state="done", result_uid=entry["uid"],
            candidate_id=moment["candidate_id"], error="")
    return deletion_id


def _recover_workspace(workspace, extension_id, attempt, *, worker_exiting=False):
    """Use the committed operation state to clean up after a stop or restart."""
    from jobs import clip_versions

    with _session() as db:
        parent = locked_job(db, workspace.parent.name, None)
        extension = _locked_extension(db, extension_id)
        op = next((item for item in ((extension.params or {}).get("ops") or ())
                   if item.get("attempt") == attempt), None) if extension else None
        if (not worker_exiting and extension is not None and extension.status == "running"
                and op and op.get("state") == "working"):
            return False
        if not workspace.is_dir():
            return False
        record = (find_clip((parent.result or {}).get("clips") or [], op.get("result_uid"))
                  if parent and op and op.get("state") == "done" else None)
        if record is None:
            for path in workspace.iterdir():
                alias = workspace.parent / path.name
                try:
                    if path.is_file() and alias.samefile(path):
                        alias.unlink()
                except FileNotFoundError:
                    pass
        elif (not clip_versions.read_row(workspace.parent, clip_files.base_of(record))
              and not clip_versions.append_row(workspace.parent, record)):
            return False
        shutil.rmtree(workspace)
        return True


def recover_workspaces():
    root = Path(OUTPUT_DIR)
    count = 0
    for workspace in root.glob("*/.extend-*"):
        match = ATTEMPT_DIR.fullmatch(workspace.name)
        if match is None or workspace.parent.is_symlink() or workspace.is_symlink():
            continue
        try:
            count += _recover_workspace(workspace, *match.groups())
        except OSError as exc:
            print(f"Уборка: папка дорезки {workspace.name} не убрана ({type(exc).__name__})",
                  flush=True)
    return count


def _run_op(extension_id, parent_id, op):
    import blobs
    from jobs import uploads

    moment, result, params = _choose(extension_id, parent_id, op)
    url = None
    with _session() as db:
        from models import Job
        parent = db.get(Job, uuid.UUID(str(parent_id)))
        url = parent.source_url if parent is not None else None
    if url is None:
        raise ClipManageError(404, "not_found", "Прогон удалён")
    print(f"\n=== {'Замена клипа' if op.get('op') == 'replace' else 'Новый клип'}: "
          f"момент {moment.get('time')} ===", flush=True)
    attempt = op["attempt"]
    workspace = Path(OUTPUT_DIR) / str(parent_id) / f".extend-{uuid.UUID(extension_id).hex}-{attempt}"
    workspace.mkdir(parents=True)
    deletion_id = None
    try:
        record = _cut(workspace, url, moment, result, params, attempt)
        chosen = op.get("chosen", bool(op.get("candidate_id")))
        entry = {**record, "uid": attempt, "added_by": "extend",
                 "picked_by": "user" if chosen else "pool"}
        if moment.get("widened"):
            entry["weak"] = True

        if blobs.enabled():
            def publish(db, files):
                nonlocal deletion_id
                if not files.get("horizontal"):
                    raise ClipManageError(500, "cut_failed", "Нет файла нарезанного клипа")
                entry["files"] = files
                deletion_id = _merge(db, extension_id, parent_id, op, moment, entry, workspace)

            if not uploads.store_clip(parent_id, record, workspace, expires_at=_expiry(parent_id),
                                      before_commit=publish):
                raise ClipManageError(404, "not_found", "Прогон удалён")
        else:
            with _session() as db:
                deletion_id = _merge(db, extension_id, parent_id, op, moment, entry, workspace)
                db.commit()
    finally:
        try:
            _recover_workspace(workspace, extension_id, attempt, worker_exiting=True)
        except Exception as exc:  # noqa: BLE001 — durable workspace remains for the cleaner
            print(f"Папку дорезки уберёт уборщик ({type(exc).__name__})", flush=True)
    if deletion_id is not None:
        purge(deletion_id)


def run_extend(extension_id: str):
    """Точка входа задачи RQ: операции дорезки — по одной, пока есть."""
    from jobs import quota, runner   # runner первым: он кладёт src в путь
    import progress
    from obs import failures, journal

    extension_id = str(extension_id)
    run_token = uuid.uuid4().hex
    with _session() as db:
        extension = _locked_extension(db, extension_id)
        if extension is None or extension.status != "queued":
            return
        parent_id, user_id = extension.parent_id, extension.user_id
        extension.status = "running"
        extension.params = {**(extension.params or {}), "run_token": run_token}
        extension.started_at = runner.progress_now()
        extension.heartbeat_at = extension.started_at
        extension.worker = os.environ.get("HOSTNAME", "")[:64]
        db.commit()

    journal.bind(job_id=extension_id, user_id=str(user_id))
    journal.event("extend_started", parent=str(parent_id))
    real_stdout = sys.stdout
    stream = runner._LogStream(extension_id, real_stdout)
    progress.reset()
    progress.bind(publisher=runner._Publisher(extension_id),
                  cancel_checker=runner._CancelWatcher(extension_id))
    beating = threading.Event()
    threading.Thread(target=runner._supervisor, args=(extension_id, beating), daemon=True).start()
    started = time.monotonic()
    done = 0
    sys.stdout = stream
    try:
        while True:
            progress.check_cancelled()
            op = _claim(extension_id, run_token)
            if op is None:
                break
            try:
                _run_op(extension_id, parent_id, op)
                done += 1
            except InterruptedError:
                raise
            except ClipManageError as exc:
                print(f"Операция не выполнена: {exc.message}", flush=True)
                _settle_op(extension_id, op, state="failed", error=exc.message)
            except output_budget.OutputBudgetExceeded as exc:
                _settle_op(extension_id, op, state="failed", error=str(exc))
            except Exception as exc:  # noqa: BLE001 — одна операция не роняет остальные
                sys.stdout = real_stdout
                journal.exception("extend_op_failed", exc)
                sys.stdout = stream
                _settle_op(extension_id, op, state="failed",
                           error="Клип не нарезался. Попробуйте ещё раз.")
    except InterruptedError:
        _abort(extension_id, run_token, "cancelled", CANCELLED)
    except Exception as exc:  # noqa: BLE001 — граница задачи
        sys.stdout = real_stdout
        journal.exception("extend_failed", exc)
        _abort(extension_id, run_token, "error", "Дорезка прервалась из-за ошибки сервиса",
               failures.describe(exc))
    finally:
        beating.set()
        sys.stdout = real_stdout
        stream.close()
        progress.bind(None, None)

    seconds = time.monotonic() - started
    try:
        quota.record_unmetered(extension_id, user_id, clips=done, seconds=seconds)
    except Exception as exc:  # noqa: BLE001 — учёт не стоит результата
        print(f"Квота: расход дорезки не записан ({exc})", flush=True)
    journal.event("extend_finished", clips=done, seconds=round(seconds, 1))
    journal.clear()
