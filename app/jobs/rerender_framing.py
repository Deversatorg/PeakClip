"""Перекадрирование клипа: ручная рамка, выбор режима кадрирования и сохранение версий.

Поддерживаемые режимы:
  - auto: автоматический выбор шаблона
  - smart: умный динамический кроп 9:16
  - asd: сопровождение говорящего (Active Speaker Detection)
  - blur: полный кадр с размытым фоном
  - layout: вебка + экран
  - manual: ручная рамка кадрирования (координаты x, y, width, height)

При явном выборе (asd, layout, smart) отказ возвращается как явная ошибка (без тихого отката в blur).
Каждая версия сохраняется независимо, позволяя просматривать историю и переключаться между версиями.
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
import vertical
from config import OUTPUT_DIR
from jobs import rerender
from jobs.rerender import RerenderError, _inside_output, _service, relative_clip_path
from settings import settings


def _versions_manifest(folder, clean_base):
    return os.path.join(folder, f"{clean_base}.framing_versions.json")


def load_framing_versions(folder, clean_base):
    manifest = _versions_manifest(folder, clean_base)
    if os.path.isfile(manifest):
        try:
            with open(manifest, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return []


def save_framing_versions(folder, clean_base, versions):
    manifest = _versions_manifest(folder, clean_base)
    with open(manifest, "w", encoding="utf-8") as f:
        json.dump(versions, f, ensure_ascii=False, indent=2)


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

    # 1. Primary: candidates.json + local_ml_run.json
    try:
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

    rel_sub = relative_clip_path(clip_url)
    if _service():
        from jobs.service import owns_folder
        if not owns_folder(rel_sub.split("/", 1)[0], user):
            raise RerenderError(404, "Файл клипа не найден")

    target_file = os.path.normpath(os.path.join(OUTPUT_DIR, *rel_sub.split("/")))
    if not _inside_output(target_file) or not os.path.isfile(target_file):
        raise RerenderError(404, f"Файл клипа не найден: {os.path.basename(target_file)}")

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


def render_framing(item, user):
    """Выполнить перекадрирование клипа и сохранить новую версию."""
    rerender.require_render_disk()
    clean_master, folder, clean_base, mode = locate_and_validate(item, user)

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

    # Подготовка субтитров и цветокоррекции
    ass_path = os.path.join(folder, f"{clean_base}.ass")
    staged_assets = []
    sub_expr = None
    if os.path.isfile(ass_path):
        tag_name = f"f_{uuid.uuid4().hex[:4]}"
        try:
            sub_expr, staged_assets = cutter.prepare_subtitle_burn(
                ass_path, folder, style_id=None, tag=tag_name
            )
        except Exception as e:
            raise RerenderError(500, f"Не удалось подготовить субтитры для наложения: {e}") from e

    color_values = encoder.normalize_color_grade(
        item["color_grade"].model_dump() if hasattr(item.get("color_grade"), "model_dump")
        else item.get("color_grade")
    )
    color_filter = encoder.color_grade_filter(color_values)
    sub_filter = ",".join(p for p in (color_filter, sub_expr) if p) or None

    # Подготовка версий
    existing_versions = load_framing_versions(folder, clean_base)
    orig_vertical = os.path.join(folder, f"{clean_base}_vertical.mp4")
    orig_clean_v = os.path.join(folder, f"{clean_base}_vertical.clean.mp4")

    if not existing_versions and os.path.isfile(orig_vertical):
        v1_path = os.path.join(folder, f"{clean_base}_vertical.v1.mp4")
        if not os.path.isfile(v1_path):
            shutil.copy2(orig_vertical, v1_path)
        v1_clean_path = os.path.join(folder, f"{clean_base}_vertical.clean.v1.mp4")
        if os.path.isfile(orig_clean_v) and not os.path.isfile(v1_clean_path):
            shutil.copy2(orig_clean_v, v1_clean_path)
        existing_versions.append({
            "version": 1,
            "version_id": "v1",
            "id": "v1",
            "active": False,
            "mode": "auto",
            "template": "original",
            "confidence": 1.0,
            "reason": "исходная версия нарезки",
            "file": os.path.basename(v1_path),
            "created_at": datetime.now(timezone.utc).isoformat(),
        })

    next_num = len(existing_versions) + 1
    version_id = f"v{next_num}"

    v_version_file = os.path.join(folder, f"{clean_base}_vertical.{version_id}.mp4")
    v_clean_version_file = os.path.join(folder, f"{clean_base}_vertical.clean.{version_id}.mp4")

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
            proc = subprocess.run(cmd, capture_output=True, text=True, cwd=folder)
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

        # Сохраняем версию в файл версии и обновляем активный клип
        shutil.copy2(temp_clean, v_clean_version_file)
        shutil.copy2(temp_burned, v_version_file)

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

    # Помечаем предыдущие версии неактивными
    for v in existing_versions:
        v["active"] = False

    # Запись в историю версий
    version_entry = {
        "version": next_num,
        "version_id": version_id,
        "id": version_id,
        "active": True,
        "mode": report.get("mode_used", mode),
        "template": report.get("template_used", mode),
        "confidence": report.get("confidence", 1.0),
        "reason": report.get("decision_reason", ""),
        "manual_crop": item.get("manual_crop") if mode == "manual" else None,
        "file": os.path.basename(v_version_file),
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    existing_versions.append(version_entry)
    save_framing_versions(folder, clean_base, existing_versions)

    # Формирование ссылок для ответа
    folder_name = os.path.basename(folder)
    ts = int(time.time())

    active_vurl = f"/files/{folder_name}/{clean_base}_vertical.mp4?t={ts}"
    version_vurl = f"/files/{folder_name}/{os.path.basename(v_version_file)}?t={ts}"

    # Если включен сервис и S3-хранилище
    import blobs
    if _service() and blobs.enabled() and user is not None:
        from jobs import uploads
        paths = {
            "vertical": orig_vertical,
            "horizontal": clean_master,
            "subtitle": ass_path if os.path.isfile(ass_path) else None,
        }
        title = item.get("title") or clean_base
        files, urls = uploads.store_version(folder_name, paths, title)
        if urls.get("vertical"):
            active_vurl = urls["vertical"]
            version_vurl = urls["vertical"]

    result = {
        "ok": True,
        "version_id": version_id,
        "mode": report.get("mode_used", mode),
        "template": report.get("template_used", mode),
        "confidence": report.get("confidence", 1.0),
        "reason": report.get("decision_reason", ""),
        "vertical_url": active_vurl,
        "version_url": version_vurl,
        "versions": existing_versions,
    }
    # Для совместимости со схемой waitForRender (которая ожидает results[0])
    result["results"] = [dict(result)]
    return result


def switch_version(item, user):
    """Переключить активное вертикальное видео клипа на одну из ранее отрендеренных версий."""
    clip_url = item.get("clip_url") or ""
    version_id = item.get("version_id")
    if not clip_url or str(clip_url).strip() in ("", "undefined", "null") or not version_id:
        raise RerenderError(400, "Требуется clip_url и version_id")

    rel_sub = relative_clip_path(clip_url)
    if _service():
        from jobs.service import owns_folder
        if not owns_folder(rel_sub.split("/", 1)[0], user):
            raise RerenderError(404, "Файл клипа не найден")

    target_file = os.path.normpath(os.path.join(OUTPUT_DIR, *rel_sub.split("/")))
    folder = os.path.dirname(target_file)
    base_name = os.path.splitext(os.path.basename(target_file))[0]
    clean_base = base_name[:-9] if base_name.endswith("_vertical") else base_name

    v_version_file = os.path.join(folder, f"{clean_base}_vertical.{version_id}.mp4")
    if not os.path.isfile(v_version_file):
        raise RerenderError(404, f"Версия {version_id} не найдена на диске")

    orig_vertical = os.path.join(folder, f"{clean_base}_vertical.mp4")
    orig_clean_v = os.path.join(folder, f"{clean_base}_vertical.clean.mp4")

    shutil.copy2(v_version_file, orig_vertical)
    v_clean_version = os.path.join(folder, f"{clean_base}_vertical.clean.{version_id}.mp4")
    if os.path.isfile(v_clean_version):
        shutil.copy2(v_clean_version, orig_clean_v)

    ts = int(time.time())
    folder_name = os.path.basename(folder)
    active_vurl = f"/files/{folder_name}/{clean_base}_vertical.mp4?t={ts}"
    versions = load_framing_versions(folder, clean_base)
    for v in versions:
        v["active"] = (v.get("id") == version_id or v.get("version_id") == version_id)
    save_framing_versions(folder, clean_base, versions)

    return {
        "ok": True,
        "active_version": version_id,
        "vertical_url": active_vurl,
        "versions": versions,
    }


def run_framing(item, user_id):
    """Точка входа для RQ-воркера."""
    user = None
    if _service():
        from db import session_factory
        from models import User
        with session_factory()() as db:
            user = db.get(User, user_id)
    try:
        return render_framing(item, user)
    except RerenderError as exc:
        if exc.status < 500 or exc.error_type == "capacity":
            error_msg = exc.message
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
            return {
                "ok": False,
                "status": "done",
                "http_status": exc.status,
                "error_type": err_type,
                "error": error_msg,
                "refusal": error_msg,
                "results": [res_entry],
            }
        raise
