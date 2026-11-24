"""Shared orchestration: chat candidates -> context rerank -> unique clips."""
from __future__ import annotations

import json
import math
import os
import uuid
from types import SimpleNamespace
from local_ml_output import ready_model, rank_pool

import progress
import timings
from analyzer import TwitchChatIncomplete, analyze_twitch_vod
from kick_analyzer import analyze_kick_vod
from candidate_media import CandidateMediaCache
from config import missing_tools
from cutter import create_clips, sweep_work_files
from youtube_analyzer import get_heatmap_moments, get_sequential_moments
from lore import LoreService
from reranker import (
    ALGORITHM_VERSION,
    DEFAULT_EMBEDDING_MODEL,
    DEFAULT_MODEL,
    OUTPUT_SCHEMA,
    PROMPT_VERSION,
    OllamaClient,
    OllamaReranker,
    RerankContext,
    build_reranker,
    candidate_prompt_payload,
)
from storage import PeakclipStore
from utils import acquire_run_lock, extract_vod_id, get_output_dir, release_run_lock
from utils import source_credit as source_credit_text


def _write_json(path, payload):
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2)


def unique_candidates(*groups):
    """Stable union: one candidate is physically cut at most once."""
    seen = set()
    result = []
    for group in groups:
        for candidate in group:
            cid = candidate["candidate_id"]
            if cid not in seen:
                seen.add(cid)
                result.append(candidate)
    return result


def run_pipeline(url, top=5, ignore_start=300, reaction_weight=4, delay_compensation=15,
                 max_duration=45, re_encode=True, use_asr=True, asr_model="large-v3-turbo",
                 language=None, subtitles=True, burn_subs=False, auto_title=True,
                 stride=None, use_cache=True, workers=5, ignore_end=0,
                 refine=True, fine_stride=5, vertical_mode="off",
                 subtitle_style=None, reranker="off", candidate_count=20,
                 comparison_mode=False, refinement_count=15, job_id=None,
                 ollama_url=None, ollama_model=DEFAULT_MODEL,
                 embedding_model=DEFAULT_EMBEDDING_MODEL,
                 signal_mode="auto", audio_filter="clean", resolution="1080p",
                 platform="twitch", mode="highlights", seq_start=0,
                 dynamic_duration=False, on_clip=None, output_dir=None,
                 source_credit=False, audio_language=None, model_track="active"):
    """Run one local VOD job with optional heuristic/Ollama reranking.

    model_track — чьим порядком переставляет пул умный отбор (local_ml*):
    active или staged_v3, см. JobRequest.model_track. Для остальных методов
    модели нет, и поле ни на что не влияет.
    """
    if platform == "kick":
        # CLI and local workers share this entry point. Recheck the source at
        # execution time, even if the API already normalized it at enqueue.
        import sources
        url = sources.normalize(url, "kick")
        if mode != "highlights":
            raise ValueError("Kick поддерживает только поиск моментов по чату")
    if mode == "clip":
        # Готовый Twitch Clip: один ролик, границы задал автор клипа. Искать
        # и переранжировать нечего, поэтому методы отбора здесь не участвуют.
        if platform != "twitch":
            raise ValueError("Готовый клип поддерживается только для Twitch")
        import sources
        url = sources.normalize(url, "twitch_clip")
        top, reranker, comparison_mode = 1, "off", False
        # Пропуск начала и конца — про длинную запись; у клипа он съел бы всё.
        ignore_start = ignore_end = 0
    # 'local_ml' unions the chat baseline with the model's own order (up to
    # 2*top unique clips); 'local_ml_only' takes the model's order straight,
    # same shape as ollama/heuristic. Both need the trained candidate ranker.
    use_local_model = reranker in ('local_ml', 'local_ml_only')
    # Дорожки озвучки есть только у YouTube; моменты ищутся по оригиналу,
    # выбранная дорожка нужна лишь при скачивании самих клипов.
    audio_language = (audio_language or None) if platform == "youtube" else None
    union_mode = reranker == 'local_ml'
    model, model_status, model_seen_vod = None, None, None
    if use_local_model:
        if mode != 'highlights' or comparison_mode:
            raise ValueError('Локальная ML доступна только для режима highlights, '
                             'без слепого comparison_mode')
        min_pool, max_pool = 2 * top, 10 * top
        if not (min_pool <= candidate_count <= max_pool):
            raise ValueError(
                f"candidate_count must be between {min_pool} and {max_pool} (2-10x top) "
                f"for the local ML reranker")
        signal_mode = 'early'
        model, model_status = ready_model(platform, model_track)
    else:
        model_track = None
    missing = missing_tools()
    if missing:
        raise RuntimeError(
            f"Missing required tool(s): {', '.join(missing)}.\n"
            f"On Windows they belong in app/bin/ (ffmpeg.exe, ffprobe.exe, yt-dlp.exe).\n"
            f"In Docker they come from the image — rebuild with "
            f"'docker compose up --build'."
        )
    if top < 1 or ((platform in {"twitch", "kick"} or use_local_model) and candidate_count < top):
        raise ValueError("candidate_count must be greater than or equal to output_count")
    if signal_mode not in {"auto", "early", "mature"}:
        raise ValueError("signal_mode must be auto, early, or mature")

    timings.reset()   # общий секундомер прогона, см. отчёт в конце

    print("=" * 60)
    print("Resolving stream title...")
    # Папку задаёт вызывающий (воркер — по идентификатору задачи, см.
    # jobs/runner.py). Без неё — прежнее поведение: имя из названия стрима,
    # как это делает CLI, где прогон на машине один.
    output_dir = output_dir or get_output_dir(url)
    print(f"Output folder: {output_dir}")
    print("=" * 60)

    # Откуда качать отрезки клипов. Это ссылка прогона, кроме готового клипа:
    # его режут из записи стрима, когда она доступна. Источник решается до
    # записи прогона в базу — прогон, кандидат и версия клипа должны ссылаться
    # на одну и ту же запись (clip_store.save_clip_version это сверяет).
    cut_url = url
    local_source = None
    clip_candidates = None
    if mode == "clip":
        from twitch_clip import metadata, moment, prepare_clip_file, source, twitch_stream
        print("STEP 1/3: Reading the Twitch Clip...")
        with timings.track("scan"):
            info = metadata(url)
            # Длительность — сигнал воркеру списать минуты (jobs/runner.py,
            # _QuotaGate): за клип платят его длиной, а не длиной записи.
            progress.set_vod(info["title"], int(math.ceil(info["duration"])))
            print(f"Twitch Clip «{info['title']}» ({info['channel']}), "
                  f"{info['duration']:.0f} с")
            # Тот же отрезок, но из записи — без субтитров и правок редактора
            # Twitch; запись недоступна — сам клип.
            os.makedirs(output_dir, exist_ok=True)
            where = source(info, workdir=output_dir)
        print(("Режу из записи стрима: " if where["from_vod"]
               else "Режу сам клип: ") + where["reason"])
        cut_url = where["url"]
        prepared = None
        if not where["from_vod"]:
            # В файле клипа могут быть впаяны субтитры Twitch: нарезка берёт
            # буфер из подготовленного файла, где их полоса срезана.
            try:
                with timings.track("scan"):
                    prepared = prepare_clip_file(info, output_dir, resolution)
                local_source = prepared["path"]
            except Exception as exc:  # noqa: BLE001 — без подготовки клип всё равно режется
                prepared = {"cropped": False, "keep": 1.0,
                            "note": f"субтитры Twitch не проверены ({type(exc).__name__})"}
            print(f"Файл клипа: {prepared['note']}")
        clip_candidates = [moment(info, where)]
        clip_candidates[0]["vod_id"] = extract_vod_id(cut_url)
        # Откуда взят кадр — в данных момента: по ним видно, срезан ли низ.
        clip_candidates[0]["clip_source"] = {
            "from_vod": where["from_vod"], "reason": where["reason"],
            "captions_cropped": bool(prepared and prepared["cropped"]),
            "kept_height": prepared["keep"] if prepared else 1.0,
            "note": prepared["note"] if prepared else "",
            # Запись стрима, из которой сделан клип, — для признаков момента
            # (jobs/beta_export): сам клип их не несёт, их считают по записи.
            # `window` — где клип нашёлся в записи; без сверки кадров — None,
            # и тогда остаётся только подсказка Twitch `vod_offset`.
            "stream": twitch_stream(info, where)}
        # Окно зафиксировано и не может быть длиннее потолка клипа
        # (clip_contract.final_window): клип режется целиком.
        max_duration = max(max_duration, math.ceil(where["end"] - where["start"]))

    vod_id = extract_vod_id(cut_url)
    run_id = f"{vod_id}-{uuid.uuid4().hex[:12]}"
    job_id = job_id or run_id
    store = PeakclipStore()
    client = OllamaClient(ollama_url, ollama_model, embedding_model)
    params = {
        "output_count": top, "candidate_count": candidate_count,
        "refinement_count": refinement_count, "reranker": reranker,
        "comparison_mode": comparison_mode, "ignore_start": ignore_start,
        "ignore_end": ignore_end, "delay_compensation": delay_compensation,
        "reaction_weight": reaction_weight,
        "signal_mode": signal_mode, "platform": platform, "mode": mode,
        "seq_start": seq_start, "dynamic_duration": dynamic_duration,
        "resolution": resolution, "audio_filter": audio_filter,
        "max_duration": max_duration, "vertical_mode": vertical_mode,
        "burn_subs": burn_subs, "subtitle_style": subtitle_style,
        "asr_model": asr_model, "language": language,
        "ml_model": model_status, "model_track": model_track,
        "source_credit": bool(source_credit),
        "audio_language": audio_language,
    }
    lock_path = acquire_run_lock(output_dir)
    try:
        store.start_run(run_id, job_id, vod_id, params, ALGORITHM_VERSION,
                        ollama_model if reranker == "ollama" else None,
                        embedding_model if reranker == "ollama" else None,
                        PROMPT_VERSION if reranker == "ollama" else None)
        if mode != "clip":
            print("STEP 1/3: Analyzing chat engagement...")
        print("=" * 60)
        with timings.track("scan"):
            if mode == "clip":
                candidates = clip_candidates
            elif platform == "twitch":
                candidates = analyze_twitch_vod(
                    url,
                    top_k=candidate_count,
                    ignore_start=ignore_start,
                    reaction_weight=reaction_weight,
                    delay_compensation=delay_compensation,
                    output_dir=output_dir,
                    stride=stride,
                    use_cache=use_cache,
                    workers=workers,
                    ignore_end=ignore_end,
                    refine=refine,
                    fine_stride=fine_stride,
                    refinement_count=refinement_count,
                    # Пул кандидатов уходит в переранжирование, а в «Найденные
                    # пики» — столько, сколько человек заказал клипов. Если
                    # отбор потом переделает модель, промежуточный топ по чату
                    # не показываем вовсе: он сменился бы другим набором посреди
                    # прогона. Итоговый список публикуется ниже, перед нарезкой.
                    preview_count=top if reranker == "off" else 0,
                ) or []
            elif platform == "kick":
                if mode != "highlights":
                    raise ValueError("Kick поддерживает только поиск моментов по чату")
                candidates = analyze_kick_vod(
                    url, top_k=candidate_count, ignore_start=ignore_start,
                    ignore_end=ignore_end, reaction_weight=reaction_weight,
                    delay_compensation=delay_compensation, output_dir=output_dir,
                    use_cache=use_cache, refine=refine,
                    preview_count=top if reranker == "off" else 0) or []
            elif platform == "youtube":
                if mode == "sequential":
                    from utils import get_vod_info
                    title, duration = get_vod_info(url)
                    try:
                        duration = float(duration)
                    except (TypeError, ValueError, OverflowError):
                        duration = 0
                    if not math.isfinite(duration) or duration <= 0:
                        raise RuntimeError("Не удалось определить длительность записи YouTube")
                    progress.set_vod(title, duration)
                    progress.check_cancelled()
                    candidates = get_sequential_moments(
                        seq_start, max_duration, top, total_duration=duration)
                else:
                    # Пул шире числа клипов нужен только модели: без неё режим
                    # отдаёт ровно top моментов, как и до появления пула.
                    candidates = get_heatmap_moments(
                        url, top_k=top, window_seconds=15, output_dir=output_dir,
                        max_duration=max_duration, ignore_start=ignore_start,
                        ignore_end=ignore_end, use_cache=use_cache,
                        pool_size=candidate_count if use_local_model else None)
                candidates = [dict(item, candidate_id=f"{vod_id}-youtube-{index}",
                                   vod_id=vod_id) for index, item in enumerate(candidates or [])]
            else:
                raise ValueError("platform must be twitch, kick or youtube")


        source_scan = None
        if platform == "twitch" and mode == "highlights":
            source_scan = progress.snapshot().get("source_scan")
        chat_incomplete = source_scan and source_scan["confirmed"] < source_scan["total"]
        if chat_incomplete:
            print(f"Twitch chat scan incomplete: "
                  f"{source_scan['confirmed']}/{source_scan['total']} confirmed samples.")

        if not candidates:
            if chat_incomplete:
                raise TwitchChatIncomplete(
                    "Twitch отдал только часть чата, и найти моменты не удалось. Остальной чат "
                    "недоступен или Twitch временно ограничил запросы. Минуты не списаны.")
            print("\nNo clippable moments found. Nothing to cut. Aborting.")
            store.finish_run(run_id, "empty")
            return {"output_dir": output_dir, "moments": [], "candidates": [],
                    "clips": [], "status": "empty", "run_id": run_id}

        if use_local_model and platform == 'youtube':
            # Умный отбор на YouTube стоит на карте перемоток. Её нет примерно у
            # каждого второго видео (короткие, свежие, малопросмотренные), и
            # тогда кандидаты берутся из глав или ровной сетки — ранжировать их
            # replay-моделью означало бы решать по пустым признакам.
            sources = {item.get('replay_source') for item in candidates}
            if sources != {'heatmap'}:
                store.finish_run(run_id, 'failed')
                raise ValueError(
                    'У этого видео нет карты перемоток YouTube, поэтому умный отбор '
                    'недоступен: моменты взяты из глав или ровной сетки'
                )

        local_ranked = None
        if use_local_model:
            # Какая модель отбирает — в журнал, иначе прогоны действующей и
            # graded v3 не различить. «Училась на этой записи» — её выбор здесь
            # выглядит лучше, чем будет на новой, и сравнивать по такой записи
            # модели нечестно.
            model_seen_vod = bool(model.has_seen(vod_id))
            print(f"Smart selection model: {model_track} "
                  f"({model_status.get('experiment_id') or 'unknown'})"
                  + (" - trained on this VOD, its picks here look better "
                     "than on a new one" if model_seen_vod else ""))
            with timings.track('ml_features_and_ranking'):
                candidates, local_ranked = rank_pool(
                    url, vod_id, candidates, model, model_status, output_count=top)
        ollama_health = client.health() if reranker == "ollama" else None
        if reranker == "ollama" and ollama_health["reachable"] and ollama_health["model_available"]:
            print("\nSTEP 2/3: Building local semantic context...")
            lore_service = LoreService(store=store, ollama=client)
            refresh = lore_service.refresh(force=False)
            if refresh["sources"]:
                print(f"Lore cache: {refresh['post_count']} posts, {refresh['fact_count']} facts")
            transcriber = None if use_asr else (lambda _path: [])
            media = CandidateMediaCache(url, vod_id, asr_model, language,
                                        transcriber=transcriber)
            candidates = media.enrich_all(candidates)
            for candidate in candidates:
                candidate["lore"] = lore_service.retrieve(candidate.get("transcript_text", ""), 5)
                store.save_lore_hits(run_id, candidate["candidate_id"], candidate["lore"])
        elif reranker == "ollama":
            print("\nOllama or the configured model is unavailable; semantic media work is skipped.")
        baseline = candidates[:top]

        context = RerankContext(
            vod_id=vod_id, run_id=run_id, output_dir=output_dir,
            model=ollama_model, embedding_model=embedding_model,
            metadata=params,
        )
        bundle = {
            "schema_version": 1,
            "algorithm_version": ALGORITHM_VERSION,
            "prompt_version": PROMPT_VERSION,
            "provider": reranker,
            "system_prompt": OllamaReranker.system_prompt,
            "output_schema": OUTPUT_SCHEMA,
            "context": {"vod_id": vod_id, "run_id": run_id},
            "candidates": [candidate_prompt_payload(candidate) for candidate in candidates],
        }
        _write_json(os.path.join(output_dir, "rerank_bundle.json"), bundle)
        _write_json(os.path.join(output_dir, "candidates.json"), candidates)

        provider = (SimpleNamespace(degraded=False, degradation_reason='') if use_local_model
                    else build_reranker(reranker, client=client if reranker == "ollama" else None))
        reranked = local_ranked if use_local_model else provider.rerank(candidates, context)
        reranked_top = reranked[:top]
        status = "degraded" if provider.degraded else "ok"
        if provider.degraded:
            print(f"Reranker degraded ({provider.degradation_reason}); using baseline order.")

        comparison = None
        if union_mode:
            selected = unique_candidates(baseline, reranked_top)
        elif comparison_mode and reranker != "off":
            comparison = store.create_comparison(
                run_id,
                [candidate["candidate_id"] for candidate in baseline],
                [candidate["candidate_id"] for candidate in reranked_top],
            )
            selected = unique_candidates(baseline, reranked_top)
        elif reranker == "off":
            selected = baseline
        else:
            selected = reranked_top

        comparison_artifact = {
            "run_id": run_id,
            "comparison_id": comparison["comparison_id"] if comparison else None,
            "baseline": [candidate["candidate_id"] for candidate in baseline],
            "reranked": [candidate["candidate_id"] for candidate in reranked_top],
            "set_a": comparison["set_a"] if comparison else [],
            "set_b": comparison["set_b"] if comparison else [],
            "hidden_mapping": comparison["mapping"] if comparison else {},
            "unique_preview_count": len(selected),
        }
        _write_json(os.path.join(output_dir, "comparison.json"), comparison_artifact)
        store.save_candidates(
            run_id, unique_candidates(reranked, candidates),
            comparison_artifact["baseline"], comparison_artifact["reranked"],
        )

        progress.set_moments(selected)
        print("\n" + "=" * 60)
        print(f"STEP 3/3: Cutting {len(selected)} unique preview(s) at: "
              f"{', '.join(moment['time'] for moment in selected)}")
        print("=" * 60)
        chat_ranks = {item['candidate_id']: rank for rank, item in enumerate(candidates, 1)}
        ml_ranks = {item['candidate_id']: rank for rank, item in enumerate(reranked, 1)}

        ranking_mode = 'chat_ml_union' if union_mode else 'local_ml_only'

        def persist_clip(record):
            if use_local_model:
                cid = record['candidate_id']
                record['chat_rank'] = chat_ranks.get(cid)
                record['ml_rank'] = ml_ranks.get(cid)
                record['ranking_mode'] = ranking_mode
                record['model_track'] = model_track
                record['model_seen_vod'] = model_seen_vod
            store.save_clip_version(run_id, record)
            if on_clip:
                on_clip(record)

        # Подпись автора — одна на прогон: все клипы из одной записи. Автора не
        # удалось узнать — описания нет, а не «twitch: » без имени.
        description = ""
        if source_credit:
            description = source_credit_text(url)
            print(f"Source credit: {description or '(автор записи не определён)'}")

        clips = create_clips(
            cut_url, selected, max_duration, output_dir=output_dir,
            re_encode=re_encode, use_asr=use_asr, asr_model=asr_model,
            language=language, subtitles=subtitles, burn_subs=burn_subs,
            auto_title=auto_title, vertical_mode=vertical_mode,
            subtitle_style=subtitle_style, neutral_filenames=comparison is not None,
            audio_filter=audio_filter, resolution=resolution, dynamic_duration=dynamic_duration,
            on_clip=persist_clip, description=description,
            audio_language=audio_language, local_source=local_source,
        ) or []
        if platform == "kick" and not clips:
            from kick_vod import KickSourceError
            raise KickSourceError("Не удалось нарезать запись Kick: видео недоступно")
        # A callback failure must not silently leave successful output unrecorded.
        for clip in clips:
            if use_local_model:
                clip['chat_rank'] = chat_ranks.get(clip['candidate_id'])
                clip['ml_rank'] = ml_ranks.get(clip['candidate_id'])
                clip['ranking_mode'] = ranking_mode
                clip['model_track'] = model_track
                clip['model_seen_vod'] = model_seen_vod
            store.save_clip_version(run_id, clip)

        if use_local_model:
            _write_json(os.path.join(output_dir, 'local_ml_run.json'), {
                'run_id': run_id, 'params': params, 'model': model_status,
                'mode': ranking_mode,
                'chat_order': [c['candidate_id'] for c in candidates],
                'ml_order': [c['candidate_id'] for c in reranked], 'clips': clips})
        # The result is partial when some selected clips failed to render or
        # Twitch only confirmed part of the search window.
        if clips and (len(clips) < len(selected) or chat_incomplete):
            status = 'partial'

        # Моменты были, а клипов нет — это провал нарезки, а не «готово»:
        # иначе прогон за 40 секунд рапортует об успехе с пустой папкой.
        if selected and not clips:
            raise RuntimeError(
                f"Ни один из {len(selected)} клипов не удалось нарезать: "
                "видео не скачалось или не обработалось. Подробности — в журнале прогона."
            )

        print("\n" + "=" * 60)
        print(f"DONE! {len(clips)} unique clips are ready in:\n  {output_dir}")
        print("=" * 60)
        progress.finish()
        store.finish_run(run_id, status)
        return {
            "output_dir": output_dir,
            "moments": selected,
            "candidates": candidates,
            "baseline": baseline,
            "reranked": reranked_top,
            "reranked_all": reranked,
            "clips": clips,
            "comparison": comparison,
            "ranking_groups": ({
                "mode": ranking_mode,
                "pool_size": len(candidates),
                "top": top,
                "chat": [candidate["candidate_id"] for candidate in baseline] if union_mode else [],
                "ml": [candidate["candidate_id"] for candidate in reranked_top],
                "unique_render_count": len(selected),
                # Чья это выдача: по ним оценки беты потом делятся на «отбирала
                # действующая» и «отбирала graded v3» (снимок момента берёт
                # ranking_groups целиком, jobs/clip_feedback.snapshot).
                "model_track": model_track,
                "model_experiment_id": model_status.get("experiment_id", ""),
                "model_seen_vod": model_seen_vod,
            } if use_local_model else None),
            "status": status,
            "degradation_reason": "twitch_chat_incomplete" if chat_incomplete else provider.degradation_reason,
            "run_id": run_id,
        }
    except InterruptedError:
        # Отмена — не авария: InterruptedError наследует Exception, и раньше
        # отменённый прогон записывался в хранилище прогонов как error.
        try:
            store.finish_run(run_id, "cancelled")
        except Exception as exc:
            # Accounting must not turn a user cancellation into a job error.
            print(f"Cancellation status unavailable: {type(exc).__name__}")
        raise
    except Exception:
        store.finish_run(run_id, "error")
        raise
    finally:
        # Уборка и отчёт — до снятия блокировки и на ЛЮБОМ исходе, включая
        # падение и отмену: именно там мусор и остаётся, а отчёт там нужнее
        # всего — видно, на какой стадии всё встало.
        removed, freed = sweep_work_files(output_dir)
        if removed:
            print(f"Убрано промежуточных файлов: {removed} ({freed / 1e6:.0f} МБ)")
        timings.report()
        release_run_lock(lock_path)
