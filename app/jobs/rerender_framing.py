"""Перекадрирование клипа: ручная рамка, выбор режима кадрирования и сохранение версий.

Поддерживаемые режимы:
  - auto: автоматический выбор шаблона
  - smart: умный динамический кроп 9:16
  - asd: сопровождение говорящего (Active Speaker Detection)
  - blur: полный кадр с размытым фоном
  - layout: вебка + экран
  - manual: ручная рамка кадрирования (координаты x, y, width, height)

При явном выборе (asd, layout, smart) отказ возвращается как явная ошибка (без тихого отката в blur).
Результат — новая версия в общей истории клипа (jobs/clip_versions.py): прежняя
вертикаль не затирается, на неё можно переключиться.
"""
import json
import os
import shutil
import subprocess
import time
import uuid
import sys
from datetime import datetime, timezone

_JOBS_DIR = os.path.dirname(os.path.abspath(__file__))
_APP_DIR = os.path.dirname(_JOBS_DIR)
for _p in (_APP_DIR, os.path.join(_APP_DIR, "src")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import asd
import cutter
import encoder
import subtitles as subs
import vertical
from config import OUTPUT_DIR
from jobs import clip_versions, rerender
from jobs.output_budget import OutputBudgetExceeded
from jobs.rerender import RerenderError, _service
from obs import failures
from settings import settings


def extract_clip_speech_intervals(folder, clean_base, duration):
    """Извлечь речевые интервалы клипа в локальной шкале времени [0.0, duration].

    1. Сначала использовать сохранённые интервалы анализа первого рендера
       (из candidates.json + local_ml_run.json) с переводом из окна VOD/analysis_window
       в окно рендера клипа [0.0, duration].
    2. Fallback: парсинг Dialogue из .ass с фильтрацией стилей заголовков/плашек
       и оформительских событий.
    3. Запас ±0.5 с добавляется ровно один раз, после чего пересекающиеся интервалы объединяются.

    Возвращает:
      - list[(float, float)]: интервалы речи, если они найдены;
      - []: подтверждённое отсутствие речи (метаданные или ASS прочитаны, но реплик нет);
      - None: данные о речи отсутствуют или не прочитались (анализ должен использовать запасной сигнал по аудио-RMS).
    """
    has_metadata = False
    has_ass = False
    intervals = []

    # 0. Слова клипа (words.json, план 2026-10-07) — уже в шкале клипа и
    # точнее всего остального: тайминги по словам, а не по фразам.
    doc = subs.load_words(os.path.join(folder, f"{clean_base}.words.json"))
    if doc is not None:
        has_metadata = True
        for w in doc.get("words") or []:
            loc_s = max(0.0, min(float(duration), float(w["start"])))
            loc_e = max(0.0, min(float(duration), float(w["end"])))
            if loc_e > loc_s:
                intervals.append((loc_s, loc_e))

    # 1. candidates.json + local_ml_run.json — у клипов без words.json.
    try:
        if has_metadata:
            raise StopIteration
        cand_path = os.path.join(folder, "candidates.json")
        ml_path = os.path.join(folder, "local_ml_run.json")
        if os.path.isfile(cand_path) and os.path.isfile(ml_path):
            with open(ml_path, "r", encoding="utf-8") as f:
                ml_data = json.load(f)
            target_clip = None
            for c in ml_data.get("clips", []):
                clip_fname = c.get("clip") or ""
                v_fname = c.get("vertical_file") or ""
                if clean_base in clip_fname or clean_base in v_fname:
                    target_clip = c
                    break
            if target_clip:
                cand_id = target_clip.get("candidate_id")
                render_w = target_clip.get("clip_version", {}).get("render_window") or {}
                clip_vod_start = render_w.get("start")
                if cand_id and clip_vod_start is not None:
                    with open(cand_path, "r", encoding="utf-8") as f:
                        cand_list = json.load(f)
                    cand_obj = next((x for x in cand_list if x.get("candidate_id") == cand_id), None)
                    if cand_obj and "transcript" in cand_obj and cand_obj["transcript"] is not None:
                        has_metadata = True
                        aw = cand_obj.get("analysis_window") or {}
                        aw_start = aw.get("start", 0.0)
                        transcript = cand_obj["transcript"] or []
                        for seg in transcript:
                            s = seg.get("start")
                            e = seg.get("end")
                            if s is None or e is None:
                                continue
                            seg_vod_start = aw_start + float(s)
                            seg_vod_end = aw_start + float(e)
                            loc_s = seg_vod_start - float(clip_vod_start)
                            loc_e = seg_vod_end - float(clip_vod_start)
                            loc_s = max(0.0, min(float(duration), loc_s))
                            loc_e = max(0.0, min(float(duration), loc_e))
                            if loc_e > loc_s:
                                intervals.append((loc_s, loc_e))
    except StopIteration:
        # Слова клипа уже дали ответ (шаг 0) — метаданные анализа не нужны.
        pass
    except Exception:
        has_metadata = False

    # 2. Fallback: ASS file if metadata didn't yield confirmed information
    if not has_metadata:
        ass_path = os.path.join(folder, f"{clean_base}.ass")
        if os.path.isfile(ass_path):
            try:
                def _parse_ts(ts):
                    parts = ts.strip().split(":")
                    return float(parts[0]) * 3600 + float(parts[1]) * 60 + float(parts[2])
                with open(ass_path, "r", encoding="utf-8-sig") as f:
                    lines = f.readlines()
                if any(l.startswith("[Events]") for l in lines):
                    has_ass = True
                    for line in lines:
                        if line.startswith("Dialogue:"):
                            parts = line.split(",", 9)
                            if len(parts) >= 10:
                                style = parts[3].strip()
                                if any(x in style for x in ("Title", "Plate", "Header", "Sign")):
                                    continue
                                text = parts[9].strip()
                                if not text or text.startswith("{\\p"):
                                    continue
                                start_s = max(0.0, min(float(duration), _parse_ts(parts[1])))
                                end_s = max(0.0, min(float(duration), _parse_ts(parts[2])))
                                if end_s > start_s:
                                    intervals.append((start_s, end_s))
            except Exception:
                pass

    if intervals:
        intervals.sort(key=lambda x: x[0])
        merged = []
        pad = 0.5
        for s, e in intervals:
            padded_s = max(0.0, s - pad)
            padded_e = min(float(duration), e + pad)
            if not merged:
                merged.append([padded_s, padded_e])
            else:
                prev = merged[-1]
                if padded_s <= prev[1]:
                    prev[1] = max(prev[1], padded_e)
                else:
                    merged.append([padded_s, padded_e])
        return [(m[0], m[1]) for m in merged]

    # Если интервалов речи нет, но метаданные Whisper подтвердили прогон ASR
    # с пустым транскриптом (transcript == []), это подтверждённое молчание.
    if has_metadata:
        return []

    # Если метаданных нет, а ASS отсутствует либо содержит только оформительские
    # события (TitleOverlay, TitlePlate, пустые строки), данные о речи неизвестны.
    # Возвращаем None, чтобы ensure_speaker переключился на огибающую аудио-RMS.
    return None


def locate_and_validate(item, user):
    """Проверить запрос на перекадрирование и найти чистый исходник 16:9.

    Вызывается синхронно API перед постановкой в очередь.
    """
    clip_url = item.get("clip_url") or ""
    if not clip_url or str(clip_url).strip() in ("", "undefined", "null"):
        raise RerenderError(400, "Не указан адрес клипа (clip_url)")

    target_file = rerender._find_clip(clip_url, user)

    folder = os.path.dirname(target_file)
    base_name = os.path.splitext(os.path.basename(target_file))[0]
    if base_name.endswith("_vertical"):
        clean_base = base_name[:-9]
    elif base_name.endswith(".clean"):
        clean_base = base_name[:-6]
    else:
        clean_base = base_name

    clean_master = os.path.join(folder, f"{clean_base}.clean.mp4")
    if not os.path.isfile(clean_master):
        raise RerenderError(
            400,
            "Чистый исходный клип не найден; перекадрирование недоступно "
            "(повторный кроп уже кадрированного вертикального видео запрещён)"
        )

    mode = item.get("mode") or item.get("framing_mode") or "auto"
    allowed_modes = ("auto", "smart", "asd", "blur", "layout", "manual", "crop", "static", "speakers")
    if mode not in allowed_modes:
        raise RerenderError(400, f"Неизвестный режим кадрирования: {mode}")

    manual_crop = item.get("manual_crop")
    if mode == "manual":
        if not manual_crop:
            raise RerenderError(400, "Для ручной рамки необходимо передать manual_crop с координатами x, y, width, height")
        if isinstance(manual_crop, dict):
            mx = float(manual_crop.get("x", 0.0))
            my = float(manual_crop.get("y", 0.0))
            mw = float(manual_crop.get("width", manual_crop.get("w", 0.0)))
            mh = float(manual_crop.get("height", manual_crop.get("h", 0.0)))
        elif isinstance(manual_crop, (list, tuple)) and len(manual_crop) >= 4:
            mx, my, mw, mh = [float(v) for v in manual_crop[:4]]
        else:
            raise RerenderError(400, "manual_crop должен содержать x, y, width, height")

        if mx < -0.001 or my < -0.001 or mw < 0.05 or mh < 0.05 or (mx + mw) > 1.005 or (my + mh) > 1.005:
            raise RerenderError(
                400,
                f"Некорректная рамка: x={mx:.2f}, y={my:.2f}, w={mw:.2f}, h={mh:.2f}. "
                "Координаты должны быть в диапазоне [0, 1], минимальный размер 0.05"
            )

    if mode == "asd":
        missing = asd.problems()
        if missing:
            raise RerenderError(
                400,
                "Распознавание говорящего (ASD) недоступно: "
                + "; ".join(f"{part}: {why}" for part, why in missing.items()),
                error_type="refusal"
            )

    return clean_master, folder, clean_base, mode


def _render_framing(item, user):
    """Выполнить перекадрирование клипа и сохранить новую версию."""
    rerender.require_render_disk()
    clean_master, folder, clean_base, mode = locate_and_validate(item, user)
    # Hold the clip lock while reading the source, preparing subtitles and
    # publishing the new version. The rollback target must come from this
    # locked snapshot, not a prior manifest read.
    history_before_render = clip_versions.begin_render_update(folder, clean_base)
    was_active = history_before_render.get("active")
    previous_details = dict(clip_versions.entry_of(
        history_before_render, was_active
    ).get("details") or {})

    geom = vertical.probe_geometry(clean_master)
    crop = vertical.crop_geometry(geom)

    analysis = None
    speech_intervals = None

    if mode in ("manual", "blur", "crop"):
        # Для ручной рамки, размытого фона и простого кропа анализ лиц вообще не нужен
        analysis = None
    elif mode == "auto":
        speech_intervals = extract_clip_speech_intervals(folder, clean_base, geom.duration)
    elif mode in vertical.ANALYSED_MODES:
        speech_intervals = extract_clip_speech_intervals(folder, clean_base, geom.duration)
        try:
            analysis = vertical.basic_scene_analysis(
                clean_master, 0.0, geom.duration, crop, geom,
                focus_time=geom.duration / 2.0 if geom.duration else None
            )
            if not analysis.ok:
                raise RerenderError(500, "Не удалось прочитать кадры видео для анализа",
                                    error_type="error")
            if mode in ("asd", "speakers"):
                analysis.ensure_speaker(include_asd=(mode == "asd"), speech_intervals=speech_intervals)
            why = vertical.refusal(mode, analysis, crop)
            if why:
                raise RerenderError(400, f"Режим '{mode}' недоступен для этого клипа: {why}", error_type="refusal")
        except RerenderError:
            raise
        except Exception as e:
            raise RerenderError(500, "Не удалось выполнить анализ видео для перерендера",
                                error_type="error") from e

    # История заводится до того, как тронута вертикаль: при первом обращении
    # она снимает текущие файлы исходником (см. clip_versions).
    clip_versions.ensure(folder, clean_base)
    prev = clip_versions.active_details(folder, clean_base)

    # Подготовка субтитров и цветокоррекции. .ass вжигается, только если он и
    # есть то, что вшито в активную версию. У клипа со словами оформление
    # вшивает прожиг, и версия это помнит; .ass, который нарезка кладёт рядом
    # для ссылки «Субтитры», в кадре нет. Вжечь его — получить субтитры, о
    # которых окно клипа не знает: оно нарисует свои поверх, и их станет
    # двое. У старых клипов (слов нет) субтитры вшиты при нарезке, и .ass —
    # их запись.
    ass_path = os.path.join(folder, f"{clean_base}.ass")
    words_doc = subs.load_words(os.path.join(folder, f"{clean_base}.words.json"))
    burn_ass = os.path.isfile(ass_path) and (
        words_doc is None or clip_versions.burned_decor(prev) is not None)
    staged_assets = []
    sub_expr = None
    if burn_ass:
        tag_name = f"f_{uuid.uuid4().hex[:4]}"
        try:
            # Шрифты всех профилей: в .ass бывают стиль субтитров и
            # независимый профиль заголовка (план 2026-10-07), а раньше сюда
            # клался только шрифт профиля по умолчанию — и вертикаль с другим
            # стилем после перекадрирования выходила не тем начертанием.
            sub_expr, staged_assets = cutter.prepare_subtitle_burn(
                ass_path, folder, style_id=None, tag=tag_name,
                extra_styles=tuple(subs.STYLES)
            )
        except Exception as e:
            raise RerenderError(500, f"Не удалось подготовить субтитры для наложения: {e}") from e

    color_values = encoder.normalize_color_grade(
        item["color_grade"].model_dump() if hasattr(item.get("color_grade"), "model_dump")
        else item.get("color_grade")
    )
    color_filter = encoder.color_grade_filter(color_values)
    sub_filter = ",".join(p for p in (color_filter, sub_expr) if p) or None

    orig_vertical = os.path.join(folder, f"{clean_base}_vertical.mp4")
    orig_clean_v = os.path.join(folder, f"{clean_base}_vertical.clean.mp4")

    # Временные файлы для безопасного кодирования
    temp_clean = os.path.join(folder, f".temp_clean_{uuid.uuid4().hex[:8]}.mp4")
    temp_burned = os.path.join(folder, f".temp_burned_{uuid.uuid4().hex[:8]}.mp4")

    try:
        # Шаг 1: Кадрирование чистого исходника 16:9 в чистый 9:16 (строго один раз!)
        # allow_fallback=False для ручного перерендера гарантирует отсутствие тихого отката в blur
        report_clean = vertical.render_vertical_from_source(
            clean_master, temp_clean, 0.0, geom.duration,
            mode=mode, manual_crop=item.get("manual_crop"),
            cwd=folder, geometry=geom,
            allow_fallback=(mode == "auto"),
            analysis=analysis,
            speech_intervals=speech_intervals
        )

        out_file_ok = report_clean.get("out_path") and os.path.isfile(temp_clean) and os.path.getsize(temp_clean) > 0
        if not out_file_ok:
            fallback_reasons = report_clean.get("fallback_from", [])
            # Проверяем, отказал ли режим по правилам кадрирования (refusal)
            # или произошёл технический сбой рендера (FFmpeg, верификация, диск)
            is_refusal = False
            refusal_reason = None
            if analysis is not None:
                why_refuse = vertical.refusal(mode, analysis, crop)
                if why_refuse:
                    is_refusal = True
                    refusal_reason = why_refuse

            why = "; ".join(fallback_reasons) or "не удалось сформировать видеофайл"
            if is_refusal:
                raise RerenderError(400, f"Кадрирование '{mode}' недоступно: {refusal_reason or why}", error_type="refusal")
            else:
                raise RerenderError(500, f"Ошибка рендера чистого вертикального видео: {why}", error_type="error")

        if mode != "auto" and report_clean.get("mode_used") != mode:
            why = "; ".join(report_clean.get("fallback_from", [])) or "режим не применим к этому видео"
            raise RerenderError(400, f"Кадрирование '{mode}' недоступно: {why}", error_type="refusal")

        # Шаг 2: Наложение субтитров, заголовка и цветокоррекции на полученный чистый 9:16
        # Сохраняем исходный звук (-c:a copy), FPS (-r) и проверяем синхронизацию
        if sub_filter:
            cmd = [
                vertical.FFMPEG, "-y", "-v", "error",
                "-i", temp_clean,
                "-vf", sub_filter,
                "-r", f"{geom.fps:g}",
                *encoder.title_burn_args(),
                "-c:a", "copy",
                "-movflags", "+faststart",
                temp_burned
            ]
            proc = rerender._run_render_ffmpeg(
                cmd, capture_output=True, text=True, cwd=folder)
            if proc.returncode != 0 or not os.path.isfile(temp_burned) or os.path.getsize(temp_burned) == 0:
                err_tail = (proc.stderr or "").strip().splitlines()[-2:]
                raise RerenderError(500, f"Ошибка наложения субтитров и заголовка: {' '.join(err_tail) or 'ffmpeg failed'}")

            # Проверка синхронизации, звуковой дорожки и длительности
            clip_geom = geom._replace(duration=geom.duration)
            problems = vertical.verify_vertical(temp_burned, clean_master, clip_geom, crop)
            if problems:
                raise RerenderError(500, f"Ошибка проверки вертикального видео: {'; '.join(problems)}")

            report = report_clean
            report["subs_burned"] = True
        else:
            shutil.copy2(temp_clean, temp_burned)
            report = report_clean

        # Под главные имена — только через os.replace: старые данные остаются
        # у файлов прежней версии (см. clip_versions).
        os.replace(temp_clean, orig_clean_v)
        os.replace(temp_burned, orig_vertical)

    finally:
        for tmp in (temp_clean, temp_burned):
            if os.path.isfile(tmp):
                try:
                    os.remove(tmp)
                except OSError:
                    pass
        cutter._cleanup_burn_assets(staged_assets)

    # Тот же .ass лёг и на новую вертикаль — значит, вшито то же, что было.
    inherited = {}
    if report.get("subs_burned"):
        inherited = {key: previous_details[key] for key in clip_versions.DECOR_FIELDS
                     if previous_details.get(key) is not None}
    entry, history = clip_versions.add(folder, clean_base, "framing",
                                       changed=("vertical", "vertical_clean"), details={
        **inherited,
        "framing": {
            "mode": report.get("mode_used", mode),
            "template": report.get("template_used", mode),
            "confidence": report.get("confidence", 1.0),
            "reason": report.get("decision_reason", ""),
            "manual_crop": item.get("manual_crop") if mode == "manual" else None,
        },
    }, prune=False)
    version_id = entry["id"]
    versions, active = clip_versions.public(history)

    # Формирование ссылок для ответа
    folder_name = os.path.basename(folder)
    ts = int(time.time())

    active_vurl = f"/files/{folder_name}/{clean_base}_vertical.mp4?t={ts}"
    files = None

    # Если включен сервис и S3-хранилище
    import blobs
    if _service() and blobs.enabled() and user is not None:
        from jobs import uploads
        # Горизонталь кадр не меняет — в версию хранилища идут вертикаль и
        # субтитры, а запись прогона начинает указывать на них.
        paths = {
            "vertical": orig_vertical,
            "subtitle": ass_path if os.path.isfile(ass_path) else None,
        }
        title = (entry.get("row") or {}).get("title") or item.get("title") or clean_base
        try:
            files, urls = clip_versions.upload_with_rollback(
                lambda: uploads.store_version(
                    folder_name, paths, title,
                    publish_filename=os.path.basename(orig_vertical),
                    publish_user_id=user.id,
                    before_commit=lambda ids: clip_versions.set_blob(
                        folder, clean_base, version_id, ids)),
                folder, clean_base, version_id, was_active)
        except OutputBudgetExceeded as exc:
            raise RerenderError(402, str(exc), error_type="storage") from exc
        # In S3 mode a missing signed URL means retention has reached its
        # deadline; never fall back to the worker's local /files path.
        active_vurl = urls.get("vertical")

    clip_versions.finish_add(folder, clean_base)
    clip_versions.finish_render_update(folder, clean_base)
    versions, active = clip_versions.public(clip_versions.load(folder, clean_base))
    result = {
        "ok": True,
        "version_id": version_id,
        "active_version": active,
        "mode": report.get("mode_used", mode),
        "template": report.get("template_used", mode),
        "confidence": report.get("confidence", 1.0),
        "reason": report.get("decision_reason", ""),
        "vertical_url": active_vurl,
        "version_url": active_vurl,
        "versions": versions,
        "files": files,
    }
    # Для совместимости со схемой waitForRender (которая ожидает results[0])
    result["results"] = [dict(result)]
    return result


def render_framing(item, user):
    """Render and always release the clip recovery lock on return or error."""
    try:
        return _render_framing(item, user)
    except Exception:
        clip_versions.abort_current_render_update()
        raise
    finally:
        clip_versions.release_current_render_update()


def switch_version(item, user):
    """Переключить клип на одну из версий истории (прожиг или кадрирование)."""
    return clip_versions.switch(item, user)


def load_framing_versions(folder, clean_base):
    """Список версий клипа (для обратной совместимости)."""
    data = clip_versions.load(folder, clean_base)
    versions, _ = clip_versions.public(data)
    return versions


def run_framing(item, user_id, render_id=None):
    """Точка входа для RQ-воркера."""
    from jobs import render_requests, run_edit_claims

    if render_id is None:
        from rq import get_current_job
        if get_current_job() is not None:
            raise RuntimeError("render_admission_not_committed")
    if render_id is not None and not render_requests.begin(render_id):
        return {}
    try:
        if render_id is not None:
            run_edit_claims.await_claims(render_id, item, user_id)
        user = rerender.render_owner(user_id)
        result = render_framing(item, user)
        if render_id is not None:
            render_requests.finish(render_id, result)
        return result
    except RerenderError as exc:
        if exc.status < 500 or exc.error_type == "capacity":
            error_msg = failures.describe(exc)["human"]
            err_type = getattr(exc, "error_type", None) or "refusal"
            res_entry = {
                "ok": False,
                "status": exc.status,
                "error_type": err_type,
                "error": error_msg,
                "refusal": error_msg,
                "mode": item.get("mode") or item.get("framing_mode") or "auto",
                "clip_url": item.get("clip_url"),
            }
            result = {
                "ok": False,
                "status": "done",
                "http_status": exc.status,
                "error_type": err_type,
                "error": error_msg,
                "refusal": error_msg,
                "results": [res_entry],
            }
            if render_id is not None:
                render_requests.finish(render_id, result)
            return result
        if render_id is not None:
            render_requests.fail(render_id)
        raise
    except Exception:
        if render_id is not None:
            render_requests.fail(render_id)
        raise
    finally:
        if render_id is not None:
            run_edit_claims.release(render_id)
