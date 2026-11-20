"""История прогонов, ссылки на файлы и занятое место — всё, что про «моё».

Отдельно от public.py, потому что всё здесь существует только у сервиса:
без базы нет ни истории, ни владельцев, ни хранилища с подписанными ссылками.
Роутер подключается вместе с аккаунтами (см. app.py).
"""
from fastapi import APIRouter, Body, Depends, HTTPException, Request, Response
import uuid
from fastapi.responses import JSONResponse, RedirectResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from api.deps import current_user, db_session, spend, verified_user
from api.schemas import ClipDownloadRequest, ClipFavoriteRequest, ClipRatingRequest, RunPinRequest
from jobs import history, links, service
from obs import failures
from settings import settings

router = APIRouter(prefix="/api", dependencies=[Depends(current_user)])


class PilotFeedbackRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    rating: int | None = Field(default=None, ge=1, le=5, strict=True)
    note: str = Field(default="")

    @field_validator("note")
    @classmethod
    def trim_note(cls, value):
        value = value.strip()
        if len(value) > 2000:
            raise ValueError("note must be at most 2000 characters")
        return value

    @model_validator(mode="after")
    def require_content(self):
        if self.rating is None and not self.note:
            raise ValueError("rating or note is required")
        return self


@router.get("/runs")
def list_runs(user=Depends(current_user)):
    """История прогонов для вкладки профиля. Форма — см. jobs/history.py.

    `total` — сколько нарезок в истории всего: показываются свежие и
    закреплённые, а окно очистки называет число всего, что удалит.

    `active` — идущий прогон (или null): карточка «режется» первой в своём
    дне. В `runs` и `total` он не входит — очистка и счётчики про
    законченное (план 2026-10-07).
    """
    return {"runs": history.runs_for(user), "total": history.count_for(user),
            "active": history.active_run(user)}


# Раньше /runs/{run_id}: маршруты сверяются по порядку, и «active» ушло бы
# туда идентификатором.
@router.get("/runs/active")
def active_run(user=Depends(current_user)):
    """Только идущий прогон — для опроса карточки «режется», раз в пару секунд.

    Лёгкий ответ: без всей истории, журнала и кандидатов. {"run": null} —
    прогон закончился (или его не было), и страница перечитывает историю.
    """
    return {"run": history.active_run(user)}


@router.get("/runs/{run_id}")
def get_run(run_id: str, user=Depends(current_user)):
    run = history.run_for(run_id, user)
    if run is None:
        raise HTTPException(404, "Прогон не найден")
    return run


@router.put("/runs/{run_id}/pilot-feedback")
def put_pilot_feedback(run_id: str, payload: PilotFeedbackRequest,
                       request: Request, user=Depends(verified_user),
                       db=Depends(db_session)):
    """Create or edit the signed-in user's feedback for one finished run."""
    from sqlalchemy import select
    from models import Job, PilotFeedback

    spend(request, user, "pilot-feedback", 20)
    try:
        key = uuid.UUID(run_id)
    except ValueError:
        raise HTTPException(404, "Прогон не найден") from None
    job = db.execute(select(Job).where(
        Job.id == key, Job.user_id == user.id,
        Job.status.in_(("done", "error", "cancelled")),
    ).with_for_update()).scalar_one_or_none()
    if job is None:
        raise HTTPException(404, "Прогон не найден")
    row = db.execute(select(PilotFeedback).where(
        PilotFeedback.job_id == job.id,
        PilotFeedback.user_id == user.id,
    ).with_for_update()).scalar_one_or_none()
    if row is None:
        row = PilotFeedback(job_id=job.id, user_id=user.id,
                            rating=payload.rating, note=payload.note)
        db.add(row)
    else:
        row.rating = payload.rating
        row.note = payload.note
    db.commit()
    db.refresh(row)
    return {"feedback": {"rating": row.rating, "note": row.note,
                          "updatedAt": row.updated_at.isoformat()}}


@router.get("/account/active-job")
def active_job(user=Depends(current_user)):
    """Find a queued/running job after the browser tab was closed."""
    return {"job": service.active_for(user)}

# Действия в истории (план 2026-10-05): jobs/history_manage.py. Отказы —
# {code, message}, как у удаления клипа: по коду страница выбирает текст.
# Подтверждённая почта не нужна: свои отметки и удаление своих файлов не
# тратят ничего общего.

@router.post("/runs/clear")
def clear_history(user=Depends(current_user)):
    """Очистить всю историю — после окна подтверждения на странице.

    POST, а не DELETE /runs: случайный запрос к списку не должен его стирать,
    а у очистки свой ответ — сколько удалено и сколько пропущено (занятые
    дорезкой или перерисовкой).
    """
    from jobs import history_manage
    return history_manage.clear_all(user)


@router.delete("/runs/{run_id}", status_code=204)
def delete_run(run_id: str, user=Depends(current_user)):
    """Удалить нарезку навсегда — с клипами, версиями и местом в хранилище.
    «Отменить» живёт на странице: запрос уходит через 5 секунд после нажатия."""
    from jobs import history_manage
    from jobs.clip_manage import ClipManageError
    try:
        result = history_manage.delete_run(run_id, user)
    except ClipManageError as exc:
        raise HTTPException(exc.status, exc.payload()) from exc
    if result and result.get("status") == "finishing":
        return JSONResponse(result, status_code=202)
    return Response(status_code=204)


@router.put("/runs/{run_id}/pin")
def pin_run(run_id: str, payload: RunPinRequest, user=Depends(current_user)):
    from jobs import history_manage
    from jobs.clip_manage import ClipManageError
    try:
        return history_manage.set_pinned(run_id, user, payload.pinned)
    except ClipManageError as exc:
        raise HTTPException(exc.status, exc.payload()) from exc


@router.put("/runs/{run_id}/clips/{key}/favorite")
def favorite_clip(run_id: str, key: str, payload: ClipFavoriteRequest,
                  user=Depends(current_user)):
    from jobs import history_manage
    from jobs.clip_manage import ClipManageError
    try:
        return history_manage.set_favorite(run_id, user, key, payload.favorite)
    except ClipManageError as exc:
        raise HTTPException(exc.status, exc.payload()) from exc


@router.put("/runs/{run_id}/clips/{key}/rating")
def rate_clip(run_id: str, key: str, payload: ClipRatingRequest, request: Request,
              user=Depends(current_user)):
    """Оценка клипа для беты: 0–3 (0 — клип сломан), причины и заметка.

    Пишется в продуктовую базу под этим человеком (jobs/clip_feedback), а не в
    лабораторную под общим «local-user», как оценка версий в public.py.
    Подтверждённая почта не нужна — это своя отметка, как звезда. Счётчик
    частоты — защита таблицы от зациклившегося скрипта: человеку и сотни
    переоценок в час хватит с запасом.
    """
    spend(request, user, "clip-rating", settings.clip_ratings_per_hour)
    from jobs import clip_feedback
    from jobs.clip_manage import ClipManageError
    try:
        return {"rating": clip_feedback.rate(run_id, user, key, payload.grade,
                                             payload.reasons, payload.note)}
    except ClipManageError as exc:
        raise HTTPException(exc.status, exc.payload()) from exc


@router.delete("/runs/{run_id}/clips/{key}/rating", status_code=204)
def clear_clip_rating(run_id: str, key: str, request: Request, user=Depends(current_user)):
    """Снять оценку — повторное нажатие на выбранную цифру."""
    spend(request, user, "clip-rating", settings.clip_ratings_per_hour)
    from jobs import clip_feedback
    from jobs.clip_manage import ClipManageError
    try:
        clip_feedback.clear(run_id, user, key)
    except ClipManageError as exc:
        raise HTTPException(exc.status, exc.payload()) from exc
    return Response(status_code=204)


@router.get("/clips/{clip_id}/url")
def refresh_clip_url(clip_id: str, user=Depends(current_user)):
    """Свежая подписанная ссылка на файл.

    Ссылка живёт 15 минут, а вкладку держат открытой часами. Плеер, получивший
    отказ от хранилища, приходит сюда за новой и повторяет запрос один раз —
    иначе человек возвращался бы к сломанному видео.

    Скачиванием не считается: сюда же ходят плеер и превью. Кнопка «Скачать»
    берёт ссылку у POST /clips/{id}/download.
    """
    url = links.clip_url(clip_id, user.id)
    if url is None:
        raise HTTPException(404, "Файл не найден")
    return {"url": url}


@router.get("/clips/{clip_id}/download")
def download_clip(clip_id: str, user=Depends(current_user)):
    """Прямая ссылка на принудительное скачивание с заголовком Content-Disposition: attachment."""
    url = links.clip_url(clip_id, user.id, disposition="attachment")
    if url is None:
        raise HTTPException(404, "Файл не найден")
    from jobs import clip_feedback
    clip_feedback.note_download(clip_id, user, via="link")
    return RedirectResponse(url, status_code=307, headers={"Cache-Control": "no-store"})


@router.get("/clips/{clip_id}/open")
def open_clip(clip_id: str, user=Depends(current_user)):
    """Свежая ссылка при каждом открытии клипа или миниатюры из истории."""
    url = links.clip_url(clip_id, user.id)
    if url is None:
        raise HTTPException(404, "Файл не найден")
    return RedirectResponse(url, status_code=307, headers={"Cache-Control": "no-store"})


@router.post("/clips/{clip_id}/download")
def start_clip_download(clip_id: str, payload: ClipDownloadRequest | None = Body(None),
                        user=Depends(current_user)):
    """Свежая ссылка на скачивание — для кнопок «Скачать» в окне клипа и в истории.

    Скачанный клип — неявный сигнал беты «взял» (jobs/clip_feedback). Пишет
    его сервер при выдаче ссылки: саму загрузку он не видит — файл браузер
    берёт прямо из хранилища. Раньше обе кнопки брали ссылку у /url, и
    скачивание не оставляло следа вовсе.

    POST — потому что запрос записывает сигнал. Ответ — адрес, а не
    перенаправление, как у GET выше: страница проверяет ссылку коротким
    запросом, после чего браузер скачивает файл напрямую без blob в JS.
    Необязательное filename задаёт имя в Content-Disposition подписанной ссылки.
    """
    url = links.clip_url(clip_id, user.id, disposition="attachment",
                         download_name=payload.filename if payload else None)
    if url is None:
        raise HTTPException(404, "Файл не найден")
    from jobs import clip_feedback
    clip_feedback.note_download(clip_id, user, via="button")
    return {"url": url}


@router.get("/renders/{render_id}")
def render_status(render_id: str, user=Depends(current_user)):
    """Как идёт перерисовка заголовка, поставленная в очередь.

    Интерфейс опрашивает раз в секунду. Готовая отдаёт итог по каждому клипу
    со свежими подписанными ссылками на новую версию.
    """
    from jobs import queue
    from redis.exceptions import RedisError
    try:
        state = queue.render_status(render_id, user.id)
    except (queue.RenderQueueUnavailable, RedisError) as exc:
        raise HTTPException(503, "render_queue_unavailable",
                            headers={"Retry-After": "30"}) from exc
    if state is None:
        raise HTTPException(404, "Перерисовка не найдена")
    return state


@router.get("/account/storage")
def storage_usage(user=Depends(current_user)):
    return history.usage_for(user)


@router.get("/account/export")
def export_account(user=Depends(current_user)):
    """Забрать свои данные одним файлом (8.6 плана).

    Отдаётся профиль, прогоны с клипами, расход, отзывы о прогоне,
    оценки клипов и действия с ними, настройки, устройства входа и журнал
    действий. Файлы сюда не кладутся — они тяжёлые и лежат по
    подписанным ссылкам, которые живут пятнадцать минут; в выгрузке вместо
    них список с названиями, размерами и сроком хранения.

    Почему это вообще есть: человек имеет право посмотреть, что на него
    заведено, и «напишите нам, мы соберём руками» — это не право, а
    одолжение. Плюс просьба выгрузить данные обычно приходит вместе с
    просьбой их удалить, а удаление уже работает.
    """
    from sqlalchemy import select

    from db import session_factory
    from models import (AuditLog, Clip, ClipEvent, ClipRating, Invitation, Job,
                        PilotFeedback, Preset, RenderRequest, Session, UsageEvent)

    with session_factory()() as db:
        jobs = db.execute(
            select(Job).where(Job.user_id == user.id).order_by(Job.queued_at.desc())
        ).scalars().all()
        feedback_by_job = {row.job_id: row for row in db.execute(
            select(PilotFeedback).where(PilotFeedback.user_id == user.id)
        ).scalars().all()}
        clips = db.execute(
            select(Clip).where(Clip.user_id == user.id)
        ).scalars().all()
        usage = db.execute(
            select(UsageEvent).where(UsageEvent.user_id == user.id)
            .order_by(UsageEvent.created_at.desc())
        ).scalars().all()
        ratings = db.execute(
            select(ClipRating).where(ClipRating.user_id == user.id)
            .order_by(ClipRating.created_at)
        ).scalars().all()
        clip_events = db.execute(
            select(ClipEvent).where(ClipEvent.user_id == user.id).order_by(ClipEvent.id)
        ).scalars().all()
        presets = db.execute(select(Preset).where(Preset.user_id == user.id)).scalars().all()
        sessions = db.execute(select(Session).where(Session.user_id == user.id)).scalars().all()
        audit = db.execute(select(AuditLog).where(AuditLog.user_id == user.id)
                           .order_by(AuditLog.created_at.desc())).scalars().all()
        invitations = db.execute(select(Invitation).where(Invitation.email == user.email)
                                 .order_by(Invitation.created_at.desc())).scalars().all()
        renders = db.execute(select(RenderRequest).where(
            RenderRequest.user_id == user.id).order_by(RenderRequest.created_at.desc())
        ).scalars().all()

        by_job = {}
        for clip in clips:
            by_job.setdefault(str(clip.job_id), []).append({
                "kind": clip.kind,
                "title": clip.title,
                "bytes": clip.bytes,
                "duration_sec": clip.duration_sec,
                "created_at": _stamp(clip.created_at),
                "expires_at": _stamp(clip.expires_at),
            })

        return {
            "account": {
                "email": user.email,
                "name": user.display_name,
                "plan": user.plan,
                "created_at": _stamp(user.created_at),
                "email_verified_at": _stamp(user.email_verified_at),
                "accepted_terms_at": _stamp(user.accepted_terms_at),
                "accepted_terms_version": user.accepted_terms_version,
            },
            # Все задачи, включая дорезки клипов: выгрузка — это всё, что на
            # человека заведено, а не только то, что показывает история.
            "runs": [{
                "id": str(job.id),
                "kind": job.kind,
                "parent_id": str(job.parent_id) if job.parent_id else None,
                "status": job.status,
                "platform": job.platform,
                "title": job.title,
                "source_url": job.source_url,
                "params": _export_job_params(job.params),
                "queued_at": _stamp(job.queued_at),
                "finished_at": _stamp(job.finished_at),
                # Ни стека падения, ни внутренних сведений о прогоне: это наша
                # кухня, а не данные человека (8.4).
                "error": failures.strip_paths(job.error) if job.error else job.error,
                "feedback": _export_feedback(feedback_by_job.get(job.id)),
                "clips": by_job.get(str(job.id), []),
            } for job in jobs],
            "renders": [{
                "id": str(render.id),
                "kind": render.kind,
                "status": render.status,
                "params": _export_render_data(render.args.get("payload")),
                "result": _export_render_data(render.result),
                "created_at": _stamp(render.created_at),
                "finished_at": _stamp(render.finished_at),
            } for render in renders],
            "usage": [{
                "period": event.period,
                "kind": event.kind,
                "source_minutes": event.source_minutes,
                "clips": event.clips,
                "created_at": _stamp(event.created_at),
            } for event in usage],
            # Оценки клипов и что человек с клипами делал (бета, 2026-10-16) —
            # это тоже заведено на него, и переживает удаление нарезки
            # (models/clip_feedback.py), поэтому прогона может уже не быть.
            "clip_ratings": [{
                "run_id": str(row.job_id),
                "clip": row.clip_key,
                "grade": row.grade,
                "reasons": list(row.reasons or []),
                "note": row.note,
                "created_at": _stamp(row.created_at),
                "updated_at": _stamp(row.updated_at),
            } for row in ratings],
            "clip_events": [{
                "run_id": str(event.job_id),
                "clip": event.clip_key,
                "kind": event.kind,
                "created_at": _stamp(event.created_at),
            } for event in clip_events],
            "presets": [{
                "id": str(preset.id),
                "name": preset.name,
                "params": preset.params,
                "is_default": preset.is_default,
                "used_count": preset.used_count,
                "created_at": _stamp(preset.created_at),
                "updated_at": _stamp(preset.updated_at),
            } for preset in presets],
            "sessions": [{
                "user_agent": session.user_agent,
                "ip": str(session.ip) if session.ip is not None else None,
                "created_at": _stamp(session.created_at),
                "last_seen_at": _stamp(session.last_seen_at),
                "expires_at": _stamp(session.expires_at),
                "revoked_at": _stamp(session.revoked_at),
            } for session in sessions],
            "audit": [{
                "action": entry.action,
                "meta": entry.meta,
                "ip": str(entry.ip) if entry.ip is not None else None,
                "created_at": _stamp(entry.created_at),
            } for entry in audit],
            "invitations": [{
                "created_at": _stamp(invite.created_at),
                "expires_at": _stamp(invite.expires_at),
                "used_at": _stamp(invite.used_at),
                "revoked_at": _stamp(invite.revoked_at),
            } for invite in invitations],
        }


_RENDER_MEDIA_FIELDS = frozenset({
    "url", "clip_url", "vertical_url", "subtitle_url", "version_url",
    "files", "storage_key", "path",
})


def _export_job_params(value):
    """Keep launch choices while cleaning historical extension diagnostics."""
    if isinstance(value, list):
        return [_export_job_params(item) for item in value]
    if isinstance(value, dict):
        return {
            key: (failures.strip_paths(item)
                  if key in ("error", "refusal") and isinstance(item, str)
                  else _export_job_params(item))
            for key, item in value.items()
        }
    return value


def _export_render_data(value):
    """Export edit decisions without expiring media links or internal paths."""
    if isinstance(value, list):
        return [_export_render_data(item) for item in value]
    if isinstance(value, dict):
        return {
            key: (failures.describe(RuntimeError(item))["human"]
                  if key in ("error", "refusal") and isinstance(item, str)
                  else _export_render_data(item))
            for key, item in value.items() if key not in _RENDER_MEDIA_FIELDS
        }
    return value


def _export_feedback(row):
    if row is None:
        return None
    return {"rating": row.rating, "note": row.note,
            "updated_at": _stamp(row.updated_at)}


def _stamp(value):
    return value.isoformat() if value is not None else None


@router.get("/account/quota")
def quota_summary(request: Request, user=Depends(current_user)):
    """Тариф и остаток минут за месяц — для профиля и формы запуска.

    Узнавать о лимите в момент отказа поздно (5.5 плана): остаток должен быть
    виден до нажатия «Запустить». `unlimited` в ответе — сняты ли лимиты
    режимом разработчика; по нему форма перестаёт что-либо запрещать.
    """
    from jobs import quota
    return quota.summary(user, unlimited=quota.unlimited(user, request))
