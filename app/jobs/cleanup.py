"""Уборка: файлы с истёкшим сроком и файлы удалённых аккаунтов.

Срок хранения — `retention_days` (7 дней по умолчанию). Уборка удаляет сразу
три вещи, и порознь их удалять нельзя:

    объекты в бакете  — иначе растёт счёт за хранение;
    строки clips      — иначе история показывает ссылки на пустоту;
    локальную папку   — иначе на машине воркера кончится диск.

Правило жизненного цикла в самом бакете стоит на сутки дольше и служит
страховкой (см. blobs.ensure_bucket). Основной механизм — этот: только он знает
про базу.

    py cli.py cleanup-expired
"""
import os
import shutil
import uuid
from contextlib import contextmanager
from datetime import timedelta

from sqlalchemy import delete, or_, select, update

import blobs
from config import OUTPUT_DIR
from settings import settings

# RQ may finish an already queued re-render after account deletion. Keep only
# scrubbed job IDs long enough for the hourly sweep to find late local files.
DELETED_JOB_GRACE = timedelta(days=8)
PILOT_FEEDBACK_RETENTION = timedelta(days=90)


def _session():
    from db import session_factory
    return session_factory()()


def remove_run_folder(job_id):
    """Локальная рабочая копия прогона. Путь сверяется с разделителем."""
    root = os.path.abspath(OUTPUT_DIR)
    folder = os.path.abspath(os.path.join(root, str(job_id)))
    if not folder.startswith(root + os.sep) or not os.path.isdir(folder):
        return False
    shutil.rmtree(folder)
    return True


@contextmanager
def _footage_owner_cleanup_guard(owner_id):
    """Fence new work while deleting aged footage for one account."""
    from api.footage_slots import owner_slot
    from jobs import queue
    from models import User

    # Account deletion and API footage writes acquire this Redis lease first.
    with owner_slot(owner_id):
        with _session() as db:
            owner = db.get(User, uuid.UUID(owner_id),
                           with_for_update={"skip_locked": True})
            if owner is None or owner.deleted_at is not None:
                yield False
                return
            # Render admission takes the same User row lock. A running render
            # may have resolved work.mp4 already but open it later in FFmpeg.
            if queue.has_active_render(owner.id):
                yield False
                return
            yield True
            db.commit()


def recover_interrupted_render_updates():
    """Repair clip aliases left by a dead renderer without touching live edits."""
    from jobs import clip_versions

    counts = {"recovered": 0, "active": 0, "errors": 0}
    if not os.path.isdir(OUTPUT_DIR):
        return counts
    suffix = ".render-update.json"
    with os.scandir(OUTPUT_DIR) as runs:
        for run in runs:
            if not run.is_dir(follow_symlinks=False):
                continue
            try:
                with os.scandir(run.path) as files:
                    for file in files:
                        if not file.is_file(follow_symlinks=False) or not file.name.endswith(suffix):
                            continue
                        base = file.name[:-len(suffix)]
                        if not base:
                            continue
                        try:
                            if clip_versions.recover_render_update(run.path, base):
                                counts["recovered"] += 1
                            else:
                                counts["active"] += 1
                        except Exception as exc:  # noqa: BLE001 — continue with other clips
                            counts["errors"] += 1
                            print(f"Уборка: версия клипа {run.name}/{base} не восстановлена "
                                  f"({type(exc).__name__}: {exc})", flush=True)
            except FileNotFoundError:
                # Account/run deletion may remove a folder during this sweep.
                continue
    return counts


def _claim_expired_run(job_id, user_id, moment):
    """Fence new edits/uploads before deleting a terminal run's files.

    The lease coordinates concurrent sweepers. An expired lease permits an
    idempotent retry after a crash; `deleting` remains the permanent write
    fence throughout the retry interval.
    """
    from jobs import quota, run_edit_claims
    from jobs.clip_manage import active_extension
    from models import Clip, Job, User

    with _session() as db:
        owner = db.get(User, user_id, with_for_update=True)
        if owner is None or owner.deleted_at is not None:
            return None
        job = db.get(Job, job_id, with_for_update=True)
        if (job is None or job.kind not in ("run", "stream") or job.user_id != owner.id
                or job.status not in ("done", "error", "cancelled")
                or job.retention_state == "expired"):
            return None
        if job.retention_state == "deleting":
            if job.retention_claim_until and job.retention_claim_until > moment:
                return None
        else:
            if active_extension(db, job.id) is not None:
                return None
            if run_edit_claims.reconcile_for_run(db, job.id, moment):
                return None
            # Files share one run prefix, but a long run can publish its clips
            # hours apart. Deleting the prefix after the first expiry would
            # erase later clips before their own retention has elapsed.
            has_live_clip = db.execute(select(Clip.id).where(
                Clip.job_id == job.id,
                or_(Clip.expires_at.is_(None), Clip.expires_at >= moment),
            ).limit(1)).first()
            if has_live_clip:
                return None
            has_any_clip = db.execute(select(Clip.id).where(
                Clip.job_id == job.id).limit(1)).first()
            if not has_any_clip:
                retention_days = quota.plan_of(db, owner.plan).retention_days
                if (job.finished_at is None
                        or job.finished_at >= moment - timedelta(days=retention_days)):
                    return None
        token = uuid.uuid4()
        job.retention_state = "deleting"
        job.retention_claim_token = token
        job.retention_claim_until = moment + timedelta(hours=2)
        db.commit()
        return token


def cleanup_expired():
    """Убрать прогоны, у которых истёк срок. Возвращает сводку."""
    from auth.sessions import now
    from jobs.sweeper import sweep_stale
    from models import (AuditLog, Clip, EmailToken, Invitation, Job,
                        PilotFeedback, Session, UsageEvent, User)
    from jobs import quota

    removed_objects = 0
    removed_folders = 0
    removed_feedback = 0
    history_pruned = 0
    with _session() as db:
        stale_jobs = sweep_stale(db)
    from jobs.history_manage import purge_stopped_streams
    stopped_streams = purge_stopped_streams()
    moment = now()
    # Older enqueue failures were marked terminal without finished_at. The
    # refusal happens immediately after admission, so queued_at is the safe
    # retention clock for those rows; otherwise they survive every sweep.
    with _session() as db:
        db.execute(update(Job).where(
            Job.status == "error", Job.error_kind == "QueueUnavailable",
            Job.finished_at.is_(None),
        ).values(finished_at=Job.queued_at))
        db.commit()
    from jobs import render_requests
    try:
        render_cleanup = render_requests.cleanup(
            moment, settings.history_retention_days or 90)
    except Exception as exc:  # noqa: BLE001 — Redis outage is not proof of worker death
        print(f"Уборка: состояния перерисовок не проверены ({type(exc).__name__}: {exc})",
              flush=True)
        render_cleanup = {"failed": 0, "recovered": 0, "pruned": 0, "keys": 0}
    from jobs import extend
    extension_idempotency_keys = extend.cleanup_requests(moment)
    extend_workspaces = extend.recover_workspaces()
    render_updates = recover_interrupted_render_updates()
    from jobs.version_prune import sweep_pending as sweep_old_versions
    old_versions = sweep_old_versions()
    with _session() as db:
        candidates = db.execute(
            select(Clip.job_id, Job.user_id)
            .join(Job, Job.id == Clip.job_id)
            .where(Clip.expires_at < moment, Job.kind.in_(("run", "stream")),
                   Job.status.in_(("done", "error", "cancelled")),
                   Job.retention_state == "live")
            .group_by(Clip.job_id, Job.user_id)
        ).all()
        candidates.extend(db.execute(select(Job.id, Job.user_id).where(
            Job.kind.in_(("run", "stream")), Job.retention_state == "deleting")).all())
        # Failed, cancelled and empty runs can leave output/<job_id> without
        # ever creating a Clip row. They need the same retention path.
        no_clip_jobs = db.execute(
            select(Job.id, Job.user_id, Job.finished_at, Job.result, User.plan)
            .join(User, User.id == Job.user_id)
            .where(Job.status.in_(("done", "error", "cancelled")),
                   Job.finished_at.is_not(None), Job.retention_state == "live",
                   Job.kind.in_(("run", "stream")),
                   ~select(Clip.id).where(Clip.job_id == Job.id).exists())
        ).all()
        plan_days = {}
        for job_id, user_id, finished_at, result, plan_id in no_clip_jobs:
            if (result or {}).get("expired"):
                continue
            if plan_id not in plan_days:
                plan_days[plan_id] = quota.plan_of(db, plan_id).retention_days
            if finished_at < moment - timedelta(days=plan_days[plan_id]):
                candidates.append((job_id, user_id))

    completed_jobs = 0
    for job_id, user_id in dict.fromkeys(candidates):
        # The candidate query is only a hint. Admission of an extension or a
        # render, and every storage PUT, use this same owner -> parent row lock.
        # Commit the write fence before touching S3 or the local folder.
        token = _claim_expired_run(job_id, user_id, moment)
        if token is None:
            continue
        # Файлы прогона уходят целиком, одним префиксом: срок у всех файлов
        # прогона один, а удалять по одному — значит однажды забыть превью.
        if blobs.enabled():
            try:
                removed_objects += blobs.delete_prefix(
                    f"users/{user_id}/runs/{job_id}/")
            except Exception as exc:  # noqa: BLE001 — уборка следующего не должна вставать
                print(f"Уборка: объекты прогона {job_id} не удалены ({exc})", flush=True)
                continue
        try:
            if remove_run_folder(job_id):
                removed_folders += 1
        except OSError as exc:
            print(f"Уборка: папка прогона {job_id} не удалена ({exc})", flush=True)
            continue
        with _session() as db:
            db.get(User, user_id, with_for_update=True)
            job = db.get(Job, job_id, with_for_update=True)
            if (job is not None and job.retention_state == "deleting"
                    and job.retention_claim_token == token):
                db.execute(delete(Clip).where(Clip.job_id == job_id))
                # Прогон остаётся в истории — пропадают только файлы. Человек
                # должен видеть, что прогон был и что его клипы отслужили срок,
                # а не удивляться исчезнувшей строке.
                payload = dict(job.result or {})
                payload["clips"] = []
                payload["expired"] = True
                payload.pop("plot_id", None)
                job.result = payload
                job.retention_state = "expired"
                job.retention_claim_token = None
                job.retention_claim_until = None
                db.commit()
                completed_jobs += 1

    if settings.history_retention_days:
        # A job ID must survive failed object/folder cleanup so the next pass
        # can retry. `expired` is written only after both removals succeed.
        cutoff = moment - timedelta(days=settings.history_retention_days)
        with _session() as db:
            old_jobs = db.scalars(select(Job).where(
                Job.status.in_(("done", "error", "cancelled")),
                Job.finished_at < cutoff,
            )).all()
            for job in old_jobs:
                if job.retention_state != "expired":
                    continue
                # A changed plan can make file retention longer than history.
                # Keep the job until its clips have really been removed.
                if db.execute(select(Clip.id).where(
                    Clip.job_id == job.id).limit(1)).first():
                    continue
                db.delete(job)
                history_pruned += 1
            db.commit()

    with _session() as db:
        removed_feedback = db.execute(delete(PilotFeedback).where(
            PilotFeedback.updated_at < now() - PILOT_FEEDBACK_RETENTION
        )).rowcount or 0
        removed_audit = 0
        if settings.audit_retention_days:
            audit_cutoff = moment - timedelta(days=settings.audit_retention_days)
            removed_audit = db.execute(delete(AuditLog).where(
                AuditLog.created_at < audit_cutoff)).rowcount or 0
        removed_usage = 0
        if settings.usage_retention_days:
            usage_cutoff = moment - timedelta(days=settings.usage_retention_days)
            removed_usage = db.execute(delete(UsageEvent).where(
                UsageEvent.created_at < usage_cutoff,
                UsageEvent.kind != "reserved")).rowcount or 0
        # Expired credentials cannot authenticate again. Keeping their hashes
        # and the session's IP/user agent indefinitely serves no pilot need.
        removed_sessions = db.execute(delete(Session).where(
            Session.expires_at < moment)).rowcount or 0
        removed_email_tokens = db.execute(delete(EmailToken).where(
            EmailToken.expires_at < moment)).rowcount or 0
        # Invitations contain a prospective user's email even if they never
        # sign up. Give operators a short support window after invalidation.
        invite_cutoff = moment - timedelta(days=settings.invite_record_grace_days)
        removed_invitations = db.execute(delete(Invitation).where(or_(
            Invitation.expires_at < invite_cutoff,
            Invitation.used_at < invite_cutoff,
            Invitation.revoked_at < invite_cutoff,
        ))).rowcount or 0
        expired_idempotency = db.execute(update(Job).where(
            Job.idempotency_expires_at < moment,
            Job.idempotency_key_hash.is_not(None),
        ).values(idempotency_key_hash=None, idempotency_request_hash=None,
                 idempotency_expires_at=None)).rowcount or 0
        db.commit()

    from jobs.deletion_tasks import retry_pending
    pending_deletions = retry_pending()
    from jobs.upload_intents import retry_pending as retry_upload_intents
    pending_uploads = retry_upload_intents()
    deleted_accounts, tombstones_pruned = cleanup_deleted_accounts()
    import footage
    footage_files = footage.cleanup_expired(
        owner_guard=_footage_owner_cleanup_guard if settings.database_url else None)
    return {"jobs": completed_jobs, "stale_jobs": stale_jobs,
            "stopped_streams": stopped_streams,
            "history_pruned": history_pruned,
            "objects": removed_objects,
            "folders": removed_folders, "deleted_accounts": deleted_accounts,
            "pilot_feedback": removed_feedback,
            "audit_log": removed_audit,
            "usage_events": removed_usage,
            "tombstones_pruned": tombstones_pruned,
            "sessions": removed_sessions, "email_tokens": removed_email_tokens,
            "invitations": removed_invitations,
            "idempotency_keys": expired_idempotency,
            "extension_idempotency_keys": extension_idempotency_keys,
            "extend_workspaces": extend_workspaces,
            "render_requests": render_cleanup,
            "render_updates": render_updates,
            "old_versions": old_versions,
            "footage": footage_files,
            "deletions_attempted": pending_deletions["attempted"],
            "deletions_completed": pending_deletions["completed"],
            "upload_intents": pending_uploads}


def cleanup_deleted_accounts():
    """Повторять уборку удалённых аккаунтов после сбоя бакета или диска."""
    from auth.sessions import now
    from models import DeletionTask, Job, UploadIntent, User

    with _session() as db:
        user_ids = list(db.scalars(select(User.id).where(User.deleted_at.is_not(None))))
    completed = 0
    pruned = 0
    cutoff = now() - timedelta(days=settings.deleted_account_retention_days)
    for user_id in user_ids:
        try:
            remove_user_files(user_id)
            completed += 1
        except Exception as exc:  # noqa: BLE001 — один аккаунт не блокирует остальных
            print(f"Уборка: данные удалённого аккаунта {user_id} не убраны ({exc})",
                  flush=True)
            continue
        if not settings.deleted_account_retention_days:
            continue
        with _session() as db:
            user = db.execute(select(User).where(
                User.id == user_id, User.deleted_at < cutoff
            ).with_for_update()).scalar_one_or_none()
            if user is None:
                continue
            # The scrubbed job IDs are retained for eight days to catch a
            # late re-render. Durable file deletion and upload intents may
            # outlive those jobs, so keep the retry marker until all are gone.
            if db.execute(select(Job.id).where(Job.user_id == user_id).limit(1)).first():
                continue
            if db.execute(select(DeletionTask.id).where(
                    DeletionTask.user_id == user_id).limit(1)).first():
                continue
            if db.execute(select(UploadIntent.id).where(
                    UploadIntent.user_id == user_id).limit(1)).first():
                continue
            db.delete(user)
            db.commit()
            pruned += 1
    return completed, pruned


def remove_user_files(user_id):
    """Убрать данные аккаунта; повторить сбои и поздние файлы через sweeper."""
    from auth.sessions import now
    from models import (Clip, DeletionTask, EmailToken, Job, PilotFeedback, Preset,
                        Session, UsageEvent, User)
    from jobs import bus
    import footage

    key = uuid.UUID(str(user_id))
    removed = 0
    errors = []
    redis_cleanup_jobs = []
    with _session() as db:
        job_ids = list(db.scalars(select(Job.id).where(Job.user_id == key)))

    if blobs.enabled():
        try:
            removed = blobs.delete_prefix(blobs.user_prefix(key))
        except Exception as exc:  # noqa: BLE001 — локальный диск чистим и при сбое бакета
            errors.append(f"объекты: {exc}")

    for job_id in job_ids:
        try:
            remove_run_folder(job_id)
        except OSError as exc:
            errors.append(f"папка {job_id}: {exc}")
        if not bus.clear(str(job_id)):
            redis_cleanup_jobs.append(job_id)
            print(f"Уборка: журнал задачи {job_id} не очищен; будет повтор", flush=True)

    # Свой footage лежит в общем cache. Сбой бакета не должен оставить и его.
    try:
        footage.remove_owner(key)
    except Exception as exc:  # noqa: BLE001 — повторит часовая уборка
        errors.append(f"footage: {exc}")

    with _session() as db:
        # Redis can be unavailable during account deletion. Keep a durable
        # reference to each failed purge so the tombstone cannot be pruned
        # until the job's cached log and progress have actually been removed.
        for job_id in redis_cleanup_jobs:
            pending = db.execute(select(DeletionTask.id).where(
                DeletionTask.kind == "redis",
                DeletionTask.user_id == key,
                DeletionTask.job_id == job_id,
            ).limit(1)).first()
            if pending is None:
                db.add(DeletionTask(kind="redis", user_id=key, job_id=job_id,
                                    payload={}))
        db.execute(delete(Clip).where(Clip.user_id == key))
        db.execute(delete(UsageEvent).where(UsageEvent.user_id == key))
        db.execute(delete(PilotFeedback).where(PilotFeedback.user_id == key))
        db.execute(delete(Preset).where(Preset.user_id == key))
        db.execute(delete(EmailToken).where(EmailToken.user_id == key))
        db.execute(delete(Session).where(Session.user_id == key))
        # Уже поставленный re-render может закончиться после удаления и
        # записать локальную папку снова. ID нужны уборщику ещё восемь дней;
        # содержимое задачи и метаданные очищаем сразу, даже при сбое бакета.
        owner = db.get(User, key)
        for job in db.scalars(select(Job).where(Job.user_id == key)):
            job.platform = ""
            job.source_url = ""
            job.vod_id = ""
            job.title = ""
            job.params = {}
            job.progress = None
            job.result = None
            job.feedback_submitted = False
            job.timings = None
            job.facts = None
            job.error = ""
            job.error_kind = ""
            job.error_detail = ""
            job.worker = ""
            job.started_at = None
            job.finished_at = None
            job.heartbeat_at = None
        if not errors and (owner is None or owner.deleted_at is None
                           or owner.deleted_at < now() - DELETED_JOB_GRACE):
            db.execute(delete(Job).where(Job.user_id == key))
        db.commit()
    if errors:
        raise RuntimeError("; ".join(errors))
    return removed
