"""Продуктовые маршруты: то, чем пользуется человек с улицы.

Лабораторные маршруты — в соседнем lab.py, и подключаются они отдельно.
"""
import contextlib
import csv
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from typing import Literal

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse

import asd
import cutter
import encoder
import framing
import progress
import speech
import subtitles as subs
import vertical
# Общее состояние читается через модуль, а не по именам: тест подменяет его
# целиком (см. api/state.py), и обработчик обязан увидеть подмену при вызове.
from api import state as shared
from api.helpers import (
    _IMMUTABLE, _LogCapture, _ass_canvas, _attach_urls, _drop_lines,
    _measure_title_box, _put_event, _put_style, _url_matches_platform,
)
from api.schemas import (
    FeedbackRequest, JobRequest, RerenderTitleBatchRequest, RerenderTitleRequest,
    VersionRatingRequest,
)
from api.state import store
from config import BASE_DIR, FFMPEG, OUTPUT_DIR, missing_tools
from ml_inference import LocalCandidateRanker
from pipeline import run_pipeline
from reranker import OllamaClient
from settings import settings
from utils import extract_vod_id, get_output_dir
from youtube_analyzer import fetch_youtube_metadata

router = APIRouter()


def _check_version_access(run_id, candidate_id):
    # Existing app is local/single-user. Do not expose blind-review recipes via
    # the new API; workspace/session authorization is a separate pilot stage.
    session = store().review_session(run_id)
    if session:
        raise HTTPException(409, "Версии слепого сравнения доступны только через его review-процесс")
    if not any(item['candidate_id'] == candidate_id for item in store().run_candidates(run_id)):
        raise HTTPException(404, "Кандидат не найден")


@router.get("/api/runs/{run_id}/candidates/{candidate_id}/versions")
def stored_clip_versions(run_id: str, candidate_id: str):
    _check_version_access(run_id, candidate_id)
    return {"versions": store().clip_versions(run_id, candidate_id)}


@router.post("/api/runs/{run_id}/candidates/{candidate_id}/versions/{version_id}/ratings")
def rate_stored_clip_version(run_id: str, candidate_id: str, version_id: str, payload: VersionRatingRequest):
    _check_version_access(run_id, candidate_id)
    try:
        rating_id = store().rate_clip_version(run_id, candidate_id, version_id,
            reviewer_id="local-user", **payload.model_dump())
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"rating_id": rating_id, "version_id": version_id}


@router.get("/api/runs/{run_id}/candidates/{candidate_id}/versions/{version_id}/ratings")
def stored_clip_ratings(run_id: str, candidate_id: str, version_id: str):
    _check_version_access(run_id, candidate_id)
    return {"ratings": store().clip_rating_history(run_id, candidate_id, version_id)}


def _run_job(req: JobRequest):
    capture = _LogCapture(sys.stdout, shared._job)
    try:
        with contextlib.redirect_stdout(capture):
            # Клип попадает на страницу сразу, как только готов, а не после
            # всей нарезки: прогон из пяти клипов идёт минуты, и всё это время
            # смотреть было не на что, хотя первый клип лежал на диске уже
            # через минуту.
            def publish(record):
                shared._job["clips"] = shared._job["clips"] + [
                          _attach_urls(dict(record), get_output_dir(req.url))]

            result = run_pipeline(
                req.url,
                top=req.top,
                candidate_count=req.candidate_count,
                reranker=req.reranker,
                comparison_mode=req.comparison_mode,
                job_id=shared._job["id"],
                max_duration=req.max_duration,
                ignore_start=req.ignore_start,
                ignore_end=req.ignore_end,
                delay_compensation=req.delay_compensation,
                burn_subs=req.burn_subs,
                use_asr=req.use_asr,
                refine=req.refine,
                vertical_mode=req.vertical,
                subtitle_style=req.subtitle_style,
                signal_mode=req.signal_mode,
                audio_filter=req.audio_filter,
                asr_model=req.asr_model,
                language=req.language or None,
                resolution=req.resolution,
                platform=req.platform,
                mode=req.mode,
                seq_start=req.seq_start,
                dynamic_duration=req.dynamic_duration,
                on_clip=publish,
            )
        # Итоговый список всё равно собирается заново: он — источник истины, а
        # опубликованные по ходу записи могли отстать (обработчик мог не
        # сработать, а порядок должен быть тем же, что в clips.csv).
        shared._job["clips"] = [_attach_urls(clip, result["output_dir"])
                               for clip in result["clips"]]
        shared._job["result"] = result

        vod_folder = os.path.basename(result["output_dir"])
        plot = os.path.join(result["output_dir"], "engagement_plot.png")
        shared._job["plot_url"] = f"/files/{vod_folder}/engagement_plot.png" if os.path.exists(plot) else None
        shared._job["status"] = "done"
    except InterruptedError:
        shared._job["error"] = "Задача отменена пользователем"
        shared._job["status"] = "cancelled"
    except Exception as e:
        progress.fail()
        shared._job["error"] = str(e)
        shared._job["status"] = "error"


@router.get("/api/health")
def health():
    # `asr` is reported separately from `ok`: the pipeline still runs without
    # faster-whisper, it just silently produces no subtitles and no auto-titles
    # (the Docker image skips it unless built with WITH_ASR=true). The page
    # needs to know that up front instead of letting the user tick "burn
    # subtitles" and get a clip with nothing on it.
    # `faces` — по той же причине, что и `asr`: без opencv и модели YuNet режим
    # «Умный 9:16» не падает, а тихо сводится к размытым полям. Человек выбирает
    # умное кадрирование, получает блюр и не понимает почему — это должно быть
    # видно в форме, а не только в журнале прогона.
    # `asd` — третий по счёту и той же природы: без модели распознавания
    # говорящего кадрирование не падает, а работает хуже (замер на 15
    # размеченных клипах: 69% против 61% времени речи с говорящим в кадре).
    # Разница видна только на готовом клипе, поэтому о ней надо сказать заранее.
    missing = missing_tools()
    ollama = OllamaClient().health()
    model = LocalCandidateRanker().status()
    return {
        "ok": not missing, "missing_tools": missing, "asr": speech.is_available(),
        # Есть ли в этой сборке лабораторные маршруты. Интерфейс должен узнавать
        # это явно, а не выяснять по 404 на странице обучения: страницы, которой
        # некуда ходить, быть не должно вовсе.
        "lab": settings.lab,
        "faces": framing.faces_available(),
        "faces_status": framing.faces_status(),
        "asd": asd.available(),
        "asd_status": asd.status(),
        # Причина словами: «mfcc: False» при установленном пакете ничего не
        # объясняет, а «No module named 'scipy'» объясняет сразу.
        "asd_problems": asd.problems(),
        "reranker": ollama,
        "local_ml": model,
        "context": {
            "asr_available": speech.is_available(),
            "twitch_clips": "public_graphql",
            "model_modes": model.get("modes", {}),
        },
    }


@router.get("/api/youtube/info")
def youtube_info(url: str):
    """Duration + Most-Replayed heatmap for a YouTube video, fetched (and
    cached, see fetch_youtube_metadata) ahead of a run so the 'Sequential'
    mode timeline can be drawn before the user commits to a job."""
    if not _url_matches_platform(url, "youtube"):
        raise HTTPException(400, "Ссылка не похожа на YouTube (нужен адрес вида "
                                  "youtube.com/watch?v=... или youtu.be/...)")
    try:
        data = fetch_youtube_metadata(url)
    except Exception as e:
        raise HTTPException(502, f"Не удалось получить данные видео: {e}")
    return {
        "id": data.get("id"),
        "title": data.get("title"),
        "duration": data.get("duration"),
        "heatmap": data.get("heatmap"),
    }


@router.post("/api/jobs/cancel")
def cancel_job():
    if shared._job.get("status") == "running":
        progress.request_cancel()
        shared._job["status"] = "cancelled"
        shared._job["error"] = "Задача отменена пользователем"
        return {"ok": True, "status": "cancelled"}
    return {"ok": False, "status": shared._job.get("status")}


@router.post("/api/jobs")
def create_job(req: JobRequest):
    if req.reranker in ('local_ml', 'local_ml_only'):
        if req.platform != 'twitch' or req.mode != 'highlights' or req.comparison_mode:
            raise HTTPException(400, 'Локальная ML: только Twitch highlights, не слепое A/B')
        from local_ml_output import ready_model
        try:
            ready_model()
        except ValueError as exc:
            raise HTTPException(503, str(exc)) from exc
        min_pool, max_pool = 2 * req.top, 10 * req.top
        if not (min_pool <= req.candidate_count <= max_pool):
            raise HTTPException(
                400, f"Пул кандидатов для локальной ML должен быть от {min_pool} до "
                     f"{max_pool} (2–10× числа клипов)")
        req = req.model_copy(update={'signal_mode': 'early'})
    missing = missing_tools()
    if missing:
        raise HTTPException(503, f"Не хватает инструментов: {', '.join(missing)}. "
                                 f"Пересоберите образ: docker compose up --build")

    if not _url_matches_platform(req.url, req.platform):
        msg = ("Ссылка не похожа на YouTube (нужен адрес вида youtube.com/watch?v=... "
               "или youtu.be/...)" if req.platform == "youtube" else
               "Ссылка не похожа на Twitch VOD (нужен адрес вида twitch.tv/videos/12345)")
        raise HTTPException(400, msg)
    if req.platform == "twitch" and req.candidate_count < req.top:
        raise HTTPException(400, "candidate_count must be at least top")

    if not shared._lock.acquire(blocking=False):
        raise HTTPException(409, "Уже выполняется другой запуск. Дождись его завершения.")

    try:
        vod_id = extract_vod_id(req.url)
        job_id = f"{vod_id}-{uuid.uuid4().hex[:8]}"
        shared._job.update(id=job_id, status="running", log="", clips=[], error=None,
                          plot_url=None, result=None, feedback_submitted=False)
        progress.reset()

        def _worker():
            try:
                _run_job(req)
            finally:
                shared._lock.release()

        threading.Thread(target=_worker, daemon=True).start()
        return {"job_id": job_id}
    except Exception:
        shared._lock.release()
        raise


@router.get("/api/model/status")
def model_status(track: Literal["active", "staged_v3"] = "active"):
    return LocalCandidateRanker(model_track=track).status()


@router.get("/api/jobs/{job_id}")
def job_status(job_id: str):
    if shared._job["id"] != job_id:
        raise HTTPException(404, "Задача не найдена")
    result = shared._job.get("result") or {}
    reveal = bool(shared._job.get("feedback_submitted"))
    comparison = result.get("comparison")
    if comparison:
        comparison = {key: value for key, value in comparison.items() if key != "mapping"}
        if reveal:
            comparison = store().comparison(comparison["comparison_id"], reveal=True)

    registry = {}
    for candidate in result.get("candidates", []):
        registry[candidate["candidate_id"]] = candidate
    for candidate in result.get("reranked_all", result.get("reranked", [])):
        registry[candidate["candidate_id"]] = candidate

    public_candidates = {}
    for cid, candidate in registry.items():
        public = {key: candidate.get(key) for key in (
            "candidate_id", "time", "event_seconds", "clip_start", "clip_end",
            "rank_score", "rank_percentile", "coverage", "reaction_share",
        )}
        if reveal:
            public["rerank"] = candidate.get("rerank", {})
            public["lore"] = candidate.get("lore", [])
            public["acoustic"] = candidate.get("acoustic", {})
        public_candidates[cid] = public

    return {
        "status": shared._job["status"],
        "run_id": result.get("run_id"),
        "progress": progress.snapshot(),
        "log": shared._job["log"],
        "clips": shared._job["clips"],
        "plot_url": shared._job["plot_url"],
        "error": shared._job["error"],
        "run_status": result.get("status"),
        "degradation_reason": result.get("degradation_reason", ""),
        "comparison": comparison,
        "ranking_groups": result.get("ranking_groups"),
        "candidates": public_candidates,
        "feedback_submitted": reveal,
    }


@router.post("/api/jobs/{job_id}/feedback")
def save_feedback(job_id: str, payload: FeedbackRequest):
    if shared._job["id"] != job_id or not shared._job.get("result"):
        raise HTTPException(404, "Задача не найдена")
    comparison = shared._job["result"].get("comparison")
    if not comparison:
        raise HTTPException(409, "Для этого запуска A/B-сравнение не создавалось")
    valid_ids = set(comparison["set_a"]) | set(comparison["set_b"])
    submitted_ids = {rating.candidate_id for rating in payload.ratings}
    if not submitted_ids.issubset(valid_ids):
        raise HTTPException(400, "Оценка содержит неизвестного кандидата")
    if len(submitted_ids) != len(payload.ratings):
        raise HTTPException(400, "Каждый кандидат должен встречаться в оценке один раз")
    if submitted_ids != valid_ids:
        raise HTTPException(
            400,
            "Нужно оценить каждый показанный клип; если не уверены, выберите skip",
        )
    try:
        revealed = store().save_feedback(
            comparison["comparison_id"], payload.overall_choice,
            [rating.model_dump() if hasattr(rating, "model_dump") else rating.dict()
             for rating in payload.ratings],
        )
    except (ValueError, KeyError) as exc:
        raise HTTPException(400, str(exc)) from exc
    shared._job["feedback_submitted"] = True
    return {"ok": True, "comparison": revealed}


@router.get("/api/title-style")
def title_style_defaults():
    """Стартовые значения ручек оформления и их границы.

    Интерфейс берёт их отсюда, а не держит свою копию: иначе ползунок обещал бы
    диапазон, которого сервер не примет, а превью стартовало бы не с того
    оформления, которое уйдёт в кадр.
    """
    return {
        "profiles": {key: subs.title_defaults(key) for key in subs.STYLE_IDS},
        "bounds": {name: {"min": low, "max": high}
                   for name, (low, high) in subs.TITLE_STYLE_BOUNDS.items()},
        "positions": list(subs.TITLE_POSITIONS),
        # Кегль в единицах холста: интерфейсу он нужен, чтобы пересчитать превью
        # в доли кадра — так же, как это делает libass при прожиге.
        "base_size": {key: round(subs.STYLES[key]["Fontsize"] * subs.TITLE_SIZE_RATIO)
                      for key in subs.STYLE_IDS},
        "canvas": {"width": subs.CANVAS_W, "height": subs.CANVAS_H},
        "margin_v": subs.TITLE_MARGIN_V,
        "margin_h": subs.TITLE_MARGIN_H,
        # Кегль в ASS — высота win-бокса шрифта, а не размер em. Без этого
        # коэффициента превью рисует заголовок в полтора раза крупнее кадра.
        "em_scale": round(subs.font_em_scale(
            subs.resolve_font(subs.STYLES[subs.DEFAULT_STYLE_ID])[0]), 4),
        "plate_pad": {"x": subs.PLATE_PAD_X, "y": subs.PLATE_PAD_Y},
        "color_grade": {
            "defaults": dict(encoder.COLOR_GRADE_DEFAULTS),
            "bounds": {name: {"min": low, "max": high}
                       for name, (low, high) in encoder.COLOR_GRADE_BOUNDS.items()},
        },
    }


@router.get("/fonts/subtitle.ttf", include_in_schema=False)
def subtitle_font():
    """Тот самый файл шрифта, которым заголовок вжигается в видео.

    Интерфейс рисует живое превью заголовка, и показывать его другим
    начертанием — значит обещать не то, что получится. Файл отдаётся отсюда, а
    не копируется в frontend/public: копия рано или поздно разойдётся с
    оригиналом, а так их физически один.
    """
    path, _family = subs.resolve_font(subs.STYLES[subs.DEFAULT_STYLE_ID])
    if not path or not os.path.isfile(path):
        raise HTTPException(404, "Шрифт субтитров не найден")
    return FileResponse(path, media_type="font/ttf", headers=_IMMUTABLE)


@router.post("/api/clips/rerender-title")
def rerender_clip_title(payload: RerenderTitleRequest):
    """Re-burn clip title into MP4 using FFmpeg and update subtitle ASS file."""
    new_title = payload.new_title.strip()
    if not new_title:
        raise HTTPException(400, "Название не может быть пустым")

    from urllib.parse import unquote
    raw_path = unquote(payload.clip_url.split("?")[0])
    if raw_path.startswith("/files/"):
        rel_sub = raw_path[len("/files/"):]
    elif "files/" in raw_path:
        rel_sub = raw_path.split("files/", 1)[1]
    else:
        rel_sub = raw_path.lstrip("/")

    target_file = os.path.normpath(os.path.join(OUTPUT_DIR, *rel_sub.split("/")))
    output_dir_abs = os.path.abspath(OUTPUT_DIR)
    if not os.path.abspath(target_file).startswith(output_dir_abs) or not os.path.isfile(target_file):
        raise HTTPException(404, f"Файл клипа не найден: {os.path.basename(target_file)}")

    folder = os.path.dirname(target_file)
    base_name = os.path.splitext(os.path.basename(target_file))[0]
    clean_base = base_name[:-9] if base_name.endswith("_vertical") else base_name

    # Find matching .ass file
    ass_path = os.path.join(folder, f"{clean_base}.ass")
    if not os.path.exists(ass_path) and payload.subtitle_url:
        sub_raw = unquote(payload.subtitle_url.split("?")[0])
        sub_rel = sub_raw[len("/files/"):] if sub_raw.startswith("/files/") else sub_raw.lstrip("/")
        cand_ass = os.path.normpath(os.path.join(OUTPUT_DIR, *sub_rel.split("/")))
        if os.path.exists(cand_ass):
            ass_path = cand_ass

    # --- заголовок в .ass ------------------------------------------------
    # Стиль и событие собирает subtitles.py и только он. Раньше эндпоинт имел
    # свою копию этого кода, и копии разошлись: здесь не было множителя холста,
    # а поля стояли числом, поэтому на не-1080x1920 кадре размер отличался.
    style_key = payload.subtitle_style or subs.DEFAULT_STYLE_ID
    # Пусто — значит «как в профиле». Дальше по коду это единственный источник
    # оформления: и для строки стиля, и для длительности события, и для
    # заголовка, который верстается под геометрию кадра.
    override = payload.title_style.model_dump() if payload.title_style else None
    color_values = encoder.normalize_color_grade(
        payload.color_grade.model_dump() if payload.color_grade else None)
    color_filter = encoder.color_grade_filter(color_values)
    _font_path, family = subs.resolve_font(
        subs.STYLES.get(style_key, subs.STYLES[subs.DEFAULT_STYLE_ID]))

    # Для постоянного заголовка конец события равен реальной длине клипа.
    # Большой запас нужен только если ffprobe недоступен: событие длиннее видео
    # безопасно, а исчезнувший раньше времени заголовок — нет.
    try:
        target_geom = vertical.probe_geometry(target_file)
        clip_duration = target_geom.duration if target_geom.duration > 0 else 10 * 60 * 60
    except Exception as e:
        print(f"Could not probe title duration for {os.path.basename(target_file)} ({e})")
        clip_duration = 10 * 60 * 60

    ass_canvas = (subs.CANVAS_W, subs.CANVAS_H)
    if os.path.exists(ass_path):
        try:
            with open(ass_path, "r", encoding="utf-8-sig") as f:
                content = f.read()

            # Масштаб берётся из самого файла: сетка, под которую его сверстали,
            # записана в PlayRes. Догадываться о ней нельзя — на клипе с другой
            # геометрией заголовок вышел бы не того размера.
            ass_canvas = _ass_canvas(content)
            k = ass_canvas[0] / subs.CANVAS_W

            # Подложка рисуется фигурой под измеренным текстом, поэтому сначала
            # меряем заголовок на сетке этого же файла.
            values = subs.normalize_title_style(override, style_key)
            plate_box = (_measure_title_box(folder, style_key, override, new_title, ass_canvas)
                         if values["plate"] else None)

            # Стиль переписывается целиком, а не дописывается при отсутствии:
            # иначе клип, нарезанный прошлой версией, навсегда остался бы со
            # старым оформлением, и правка стиля в коде до него не доехала бы.
            content = _put_style(content, "TitleOverlay",
                                 subs.title_style_line(style_key, family, k, override=override,
                                                       plate_drawn=plate_box is not None))
            content = _put_event(content, "TitleOverlay",
                                 subs.title_event_line(new_title, override=override,
                                                       clip_duration=clip_duration))
            if plate_box:
                content = _put_style(content, "TitlePlate",
                                     subs.plate_style_line(values, family))
                content = _put_event(content, "TitlePlate",
                                     subs.plate_event_line(plate_box, override, k,
                                                           style_key=style_key,
                                                           clip_duration=clip_duration))
            else:
                content = _drop_lines(content, "TitlePlate")

            with open(ass_path, "w", encoding="utf-8-sig") as f:
                f.write(content)
        except Exception as e:
            print(f"Error updating ASS subtitles: {e}")
    else:
        try:
            subs.write_ass(segments=[], clip_start=0, clip_end=clip_duration,
                           ass_path=ass_path,
                           style_id=style_key, title_text=new_title, title_style=override)
        except Exception as e:
            print(f"Error writing new ASS: {e}")

    # Files to re-burn
    targets = [target_file]
    if payload.vertical_url:
        v_raw = unquote(payload.vertical_url.split("?")[0])
        v_rel = v_raw[len("/files/"):] if v_raw.startswith("/files/") else v_raw.lstrip("/")
        v_file = os.path.normpath(os.path.join(OUTPUT_DIR, *v_rel.split("/")))
        if os.path.abspath(v_file).startswith(output_dir_abs) and os.path.isfile(v_file):
            targets.append(v_file)

    def _burn_single_target(idx_tf):
        idx, tf = idx_tf
        clean_master = os.path.splitext(tf)[0] + ".clean.mp4"
        if not os.path.isfile(clean_master):
            alt_clean = tf.replace(".mp4", ".clean.mp4")
            if os.path.isfile(alt_clean):
                clean_master = alt_clean
        is_clean = os.path.isfile(clean_master)

        # Совпадает ли кадр с сеткой, под которую сверстан .ass.
        try:
            geom = vertical.probe_geometry(tf)
            frame = (geom.src_w, geom.src_h)
            target_duration = geom.duration if geom.duration > 0 else clip_duration
        except Exception as e:
            print(f"Could not probe {os.path.basename(tf)} ({e}); assuming the .ass canvas")
            frame = ass_canvas
            target_duration = clip_duration
        same_grid = abs(frame[0] / frame[1] - ass_canvas[0] / ass_canvas[1]) < 0.01

        target_scratch = []
        if is_clean and same_grid:
            # Чистый мастер без прожига: субтитры и заголовок ложатся одним
            # проходом из нетронутого исходника.
            src_video = clean_master
            burn_ass = ass_path
        else:
            # Либо мастера нет, либо кадр другой формы. В обоих случаях речь уже
            # вожжена в сам файл на этапе нарезки, поэтому добавляется ТОЛЬКО
            # заголовок — иначе субтитры задвоятся. Копия до заголовка держится
            # рядом, чтобы повторная правка не накладывала текст поверх текста.
            orig_backup = tf + ".orig.mp4"
            if not os.path.exists(orig_backup):
                try:
                    shutil.copy2(tf, orig_backup)
                except Exception as e:
                    print(f"Could not create backup of {tf}: {e}")
                    orig_backup = tf
            src_video = orig_backup if os.path.exists(orig_backup) else tf

            burn_ass = os.path.join(folder, f"_title_{idx}_{uuid.uuid4().hex[:4]}_{os.path.basename(tf)}.ass")
            try:
                # Подложка меряется по этому же кадру: на другой геометрии
                # заголовок ломается по-другому, и коробка была бы не та.
                values = subs.normalize_title_style(override, style_key)
                box = (_measure_title_box(folder, style_key, override, new_title, frame)
                       if values["plate"] else None)
                subs.write_ass(segments=[], clip_start=0, clip_end=target_duration,
                               ass_path=burn_ass, style_id=style_key,
                               canvas=frame, title_text=new_title, title_style=override,
                               plate_box=box)
                target_scratch.append(burn_ass)
            except Exception as e:
                print(f"Error writing title-only ASS: {e}")
                burn_ass = ass_path

        # Шрифт кладётся рядом с .ass и подключается через fontsdir — без этого
        # libass берёт что найдёт (на Windows не находит ничего), и заголовок
        # выходит не тем начертанием, которым нарезан клип.
        tag_name = f"title_{idx}_{uuid.uuid4().hex[:4]}"
        try:
            filter_expr, staged = cutter.prepare_subtitle_burn(
                burn_ass, folder, style_key, tag=tag_name)
        except OSError as e:
            print(f"Could not stage subtitles for burning ({e}); using the raw path")
            escaped = burn_ass.replace("\\", "/").replace(":", "\\:")
            filter_expr = f"subtitles='{escaped}'"
            staged = []

        # Цвет изображения идёт первым, libass — вторым: ручки не должны
        # перекрашивать текст. Оба считаются одним FFmpeg-проходом, поэтому
        # цветокор не удваивает время интерактивного рендера.
        filter_chain = ",".join(part for part in (color_filter, filter_expr) if part)

        temp_out = os.path.join(folder, f"_tmp_burn_{uuid.uuid4().hex[:6]}_{os.path.basename(tf)}")
        cmd = [
            FFMPEG, "-y",
            "-i", src_video,
            "-vf", filter_chain,
            *encoder.title_burn_args(),
            "-c:a", "copy",
            "-movflags", "+faststart",
            temp_out
        ]
        try:
            # cwd=folder: filter_expr ссылается на файлы короткими именами рядом
            # с ними, иначе двоеточие диска в пути ломает разбор фильтра.
            subprocess.run(cmd, cwd=folder, stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, check=True)
            os.replace(temp_out, tf)
            print(f"Re-burned title into {os.path.basename(tf)} "
                  f"(from {'clean master' if src_video == clean_master else 'orig backup'}, "
                  f"frame {frame[0]}x{frame[1]})")
        except Exception as e:
            if os.path.exists(temp_out):
                try:
                    os.remove(temp_out)
                except OSError:
                    pass
            print(f"FFmpeg burn failed for {tf}: {e}")
            raise HTTPException(500, f"Ошибка перерендера видео: {e}")
        finally:
            for path in staged + target_scratch:
                try:
                    os.remove(path)
                except OSError:
                    pass
                parent = os.path.dirname(path)
                if os.path.basename(parent) == "_fonts" and os.path.exists(parent):
                    try:
                        os.rmdir(parent)
                    except OSError:
                        pass

    indexed_targets = list(enumerate(targets))
    for item in indexed_targets:
        _burn_single_target(item)

    # Update clips.csv if exists
    csv_path = os.path.join(folder, "clips.csv")
    if os.path.isfile(csv_path):
        try:
            with open(csv_path, "r", encoding="utf-8-sig", newline="") as f:
                reader = csv.DictReader(f)
                rows = list(reader)
                fields = reader.fieldnames
            if fields and "title" in fields:
                fields = list(fields)
                for extra in ("title_style", "color_grade"):
                    if extra not in fields:
                        fields.append(extra)
                target_base = os.path.basename(target_file)
                for r in rows:
                    if r.get("clip") == target_base or (r.get("vertical_file") and r.get("vertical_file") == target_base):
                        r["title"] = new_title
                        r["title_style"] = json.dumps(
                            subs.normalize_title_style(override, style_key), ensure_ascii=False)
                        r["color_grade"] = json.dumps(color_values, ensure_ascii=False)
                with open(csv_path, "w", encoding="utf-8-sig", newline="") as f:
                    writer = csv.DictWriter(f, fieldnames=fields)
                    writer.writeheader()
                    writer.writerows(rows)
        except Exception as e:
            print(f"Warning: could not update clips.csv: {e}")

    # Update in-memory job clips if present
    target_base = os.path.basename(target_file)
    for c in shared._job.get("clips", []):
        if c.get("clip") == target_base or c.get("vertical_file") == target_base:
            c["title"] = new_title
            c["title_style"] = subs.normalize_title_style(override, style_key)
            c["color_grade"] = dict(color_values)

    ts = int(time.time())
    updated_url = f"{payload.clip_url.split('?')[0]}?t={ts}"
    updated_vurl = f"{payload.vertical_url.split('?')[0]}?t={ts}" if payload.vertical_url else None
    return {
        "ok": True,
        "title": new_title,
        "title_style": subs.normalize_title_style(override, style_key),
        "color_grade": color_values,
        "url": updated_url,
        "vertical_url": updated_vurl
    }


@router.post("/api/clips/rerender-title-batch")
def rerender_clip_title_batch(payload: RerenderTitleBatchRequest):
    """Пакетное вшивание заголовков в список клипов."""
    results = []
    for item in payload.items:
        try:
            res = rerender_clip_title(item)
            results.append(res)
        except HTTPException as exc:
            results.append({
                "ok": False,
                "error": str(exc.detail),
                "clip_url": item.clip_url,
                "title": item.new_title
            })
        except Exception as exc:
            results.append({
                "ok": False,
                "error": str(exc),
                "clip_url": item.clip_url,
                "title": item.new_title
            })
    return {"ok": True, "results": results}
