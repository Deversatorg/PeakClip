"""Готовый Twitch Clip: ссылка, данные клипа, прогон из одного клипа, API."""
from __future__ import annotations

import json
import math
import os
import sys
import tempfile
from contextlib import ExitStack
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import local_mode; local_mode.enable()  # noqa: E702 — до импорта приложения
import sources
import twitch_clip
import utils
from clip_contract import final_window
from jobs import moment_pool

SLUG = "SparklingCredulousTroutWutFace-03QQQY372xHQ4l9x"
CANONICAL = f"https://clips.twitch.tv/{SLUG}"
SHARE = f"https://www.twitch.tv/bethycs/clip/{SLUG}"
GQL_CLIP = {"slug": SLUG, "title": "Превью на кастинг", "durationSeconds": 25,
            "createdAt": "2026-09-17T17:03:16Z",
            "broadcaster": {"login": "bethycs", "displayName": "BethyCS"},
            "video": {"id": "2876562106"}, "videoOffsetSeconds": 9733}


def response(status=200, payload=None):
    return SimpleNamespace(status_code=status, json=lambda: payload)


def check_urls():
    # Все формы, которые даёт сам Twitch, сводятся к одной.
    for address in (SHARE, SHARE + "?filter=clips&range=7d&sort=time",
                    f"https://m.twitch.tv/bethycs/clip/{SLUG}",
                    f"https://m.twitch.tv/clip/{SLUG}", f"http://twitch.tv/clip/{SLUG}#t",
                    f"https://clips.twitch.tv/{SLUG}/", CANONICAL):
        assert sources.normalize(address, "twitch_clip") == CANONICAL, address
    bad = [
        "https://www.twitch.tv/videos/2876562106",   # запись, а не клип
        "https://www.twitch.tv/bethycs",              # канал
        "https://www.twitch.tv/bethycs/clips",        # список клипов канала
        "https://clips.twitch.tv/embed?clip=" + SLUG,
        f"https://www.twitch.tv/bethycs/clip/{SLUG}/extra",
        f"https://twitch.tv.evil.test/bethycs/clip/{SLUG}",
        f"https://user:pass@clips.twitch.tv/{SLUG}",
        f"https://clips.twitch.tv:8443/{SLUG}",
        f"https://www.twitch.tv/bethycs/clip/..{SLUG}",
        f"file:///clip/{SLUG}",
    ]
    for address in bad:
        try:
            sources.normalize(address, "twitch_clip")
        except sources.SourceError as exc:
            assert "Twitch Clip" in str(exc), exc
        else:
            raise AssertionError(address)
    # Режимы не путаются: клип не проходит как запись, запись — как клип.
    for address, kind in ((SHARE, "twitch"), ("https://www.twitch.tv/videos/1", "twitch_clip")):
        try:
            sources.normalize(address, kind)
        except sources.SourceError:
            pass
        else:
            raise AssertionError(f"{address} accepted as {kind}")

    assert utils.twitch_clip_slug(CANONICAL) == SLUG
    assert utils.twitch_clip_slug(SHARE) == SLUG
    assert utils.twitch_clip_slug("https://www.twitch.tv/videos/123") is None
    assert utils.extract_vod_id(CANONICAL) == SLUG
    assert utils.extract_vod_id("https://www.twitch.tv/videos/123") == "123"
    assert utils.source_platform(CANONICAL) == "twitch"


def check_metadata(tmp):
    session = mock.Mock()
    session.post.return_value = response(payload={"data": {"clip": GQL_CLIP}})
    with mock.patch.object(twitch_clip, "CACHE_DIR", tmp):
        info = twitch_clip.metadata(SHARE, session=session)
        assert info["slug"] == SLUG and info["url"] == CANONICAL
        assert info["duration"] == 25.0 and info["title"] == "Превью на кастинг"
        assert info["channel"] == "bethycs" and info["vod_id"] == "2876562106"
        sent = session.post.call_args
        assert sent.kwargs["json"]["variables"] == {"slug": SLUG}
        assert sent.kwargs["allow_redirects"] is False
        # Второй раз — из кэша, без похода в Twitch.
        assert twitch_clip.metadata(CANONICAL, session=session) == info
        assert session.post.call_count == 1
        with open(os.path.join(tmp, f"twitch_clip_{SLUG}.json"), encoding="utf-8") as handle:
            assert json.load(handle)["channel"] == "bethycs"

        # Подпись источника — стример, а не тот, кто нарезал клип.
        utils._META_CACHE.clear()
        with mock.patch.object(twitch_clip, "metadata", return_value=info):
            meta = utils._vod_meta(CANONICAL, need_author=True)
        assert meta["author"]["id"] == "bethycs" and meta["duration"] == 25.0
        with mock.patch.object(utils, "_vod_meta", return_value=meta):
            assert utils.source_credit(CANONICAL) == "twitch: bethycs"
        with mock.patch("config.CACHE_DIR", tmp):
            assert utils.get_cached_vod_title(CANONICAL) == "Превью на кастинг"

    failures = [
        (response(payload={"data": {"clip": None}}), "не найден"),
        (response(status=503), "HTTP 503"),
        (response(payload={"errors": [{"message": "x"}]}), "не отдал"),
        (response(payload={"data": {"clip": dict(GQL_CLIP, durationSeconds=0)}}), "длительность"),
    ]
    for answer, text in failures:
        session = mock.Mock()
        session.post.return_value = answer
        try:
            twitch_clip.metadata(CANONICAL, use_cache=False, session=session)
        except twitch_clip.TwitchClipError as exc:
            assert text in str(exc), (text, exc)
        else:
            raise AssertionError(text)


def check_moment():
    import cutter
    info = {"slug": SLUG, "title": "t", "duration": 25.4}
    candidate = twitch_clip.moment(info)
    assert candidate["mode"] == "clip" and candidate["vod_id"] == SLUG
    # Окно — весь клип; потолок длины прогон поднимает до длины клипа.
    locked = final_window(candidate, math.ceil(25.4))
    assert (locked["start"], locked["end"], locked["source"]) == (0.0, 25.4, "twitch_clip")
    try:
        final_window(candidate, 20)
    except ValueError:
        pass
    else:
        raise AssertionError("Clip window was accepted past max_duration")
    m = cutter._normalize_moment(candidate)
    assert cutter._target_window(m, m["event_sec"], m["mode"], 26, None) == (0.0, 25.4)
    start, end = cutter._buffer_window(m["event_sec"], 0.0, 25.4, 26, m["mode"])
    assert start == 0 and end >= 25.4

    # Из записи: окно — найденный отрезок, подпись времени — его начало.
    in_vod = twitch_clip.moment(info, {"start": 9708.0, "end": 9733.9})
    locked = final_window(in_vod, 26)
    assert (locked["start"], locked["end"]) == (9708.0, 9733.9)
    assert in_vod["time"] == "02:41:48" and in_vod["event_seconds"] == 9708.0
    m = cutter._normalize_moment(in_vod)
    assert cutter._target_window(m, m["event_sec"], m["mode"], 26, None) == (9708.0, 9733.9)


def check_source():
    """Поиск клипа в записи по кадрам и запасной путь на сам клип."""
    import subprocess
    import numpy as np

    rng = np.random.default_rng(7)
    rows, width, fps = twitch_clip.MATCH_ROWS, twitch_clip.MATCH_W, twitch_clip.MATCH_FPS
    info = {"slug": SLUG, "url": CANONICAL, "duration": 25.0,
            "vod_id": "2876562106", "vod_offset": 9733}
    window_start = math.floor(9733 - 25.9 - twitch_clip.SEARCH_BEFORE)
    true_start = 9708.0
    vod = rng.uniform(0, 255, (int((9733 + twitch_clip.SEARCH_AFTER - window_start) * fps),
                               rows, width)).astype(np.float32)
    shift = int(round((true_start - window_start) * fps))
    clip = vod[shift:shift + int(25.9 * fps)].copy()
    clip += rng.normal(0, 2, clip.shape).astype(np.float32)   # другое сжатие
    downloads = []

    def fake_download(url, path, section=None):
        downloads.append((url, section))

    def frames(path):
        return clip if path.endswith("clip.mp4") else vod

    with mock.patch.object(twitch_clip, "_download_low", side_effect=fake_download), \
         mock.patch.object(twitch_clip, "_duration", return_value=25.9), \
         mock.patch.object(twitch_clip, "_grey_frames", side_effect=frames):
        where = twitch_clip.source(info)
        assert where["from_vod"] and where["url"] == "https://www.twitch.tv/videos/2876562106"
        assert abs(where["start"] - true_start) < 0.11, where
        # Длина — из файла клипа (25.9), а не округлённая Twitch (25).
        assert abs(where["end"] - where["start"] - 25.9) < 1e-6, where
        assert downloads[0] == (CANONICAL, None)
        assert downloads[1][1] == (window_start, 9733 + twitch_clip.SEARCH_AFTER)

        # Картинка почти не меняется — «лучшему» сдвигу верить нельзя.
        flat = np.full_like(vod, 100.0)
        with mock.patch.object(twitch_clip, "_grey_frames",
                               side_effect=lambda p: flat[:len(clip)] if p.endswith("clip.mp4")
                               else flat):
            where = twitch_clip.source(info)
        assert not where["from_vod"] and where["url"] == CANONICAL
        assert (where["start"], where["end"]) == (0.0, 25.9) and "не нашлись" in where["reason"]

        where = twitch_clip.source(dict(info, vod_id=None))
        assert not where["from_vod"] and "нет записи" in where["reason"]

    def vod_gone(url, path, section=None):
        if section:
            raise subprocess.CalledProcessError(1, ["yt-dlp"])

    with mock.patch.object(twitch_clip, "_download_low", side_effect=vod_gone), \
         mock.patch.object(twitch_clip, "_duration", return_value=25.9):
        where = twitch_clip.source(info)
    assert not where["from_vod"] and where["end"] == 25.9 and "недоступна" in where["reason"]

    with mock.patch.object(twitch_clip, "_download_low",
                           side_effect=subprocess.CalledProcessError(1, ["yt-dlp"])):
        where = twitch_clip.source(info)
    assert not where["from_vod"] and (where["start"], where["end"]) == (0.0, 25.0)


def check_captions():
    """Субтитры Twitch: где полоса, когда клип считается подписанным, обрезка."""
    import numpy as np

    w, h = twitch_clip.CAPTION_W, twitch_clip.CAPTION_H

    def frame(caption):
        f = np.full((h, w, 3), 120, np.uint8)
        if caption:
            r0, r1 = int(h * 0.915), int(h * 0.948)
            for x in range(int(w * 0.35), int(w * 0.65), 6):
                f[r0 - 1:r1 + 1, x:x + 4] = 0          # обводка
                f[r0:r1, x + 1:x + 3] = 255            # буква
        return f

    captioned = np.array([frame(i % 3 == 0) for i in range(60)])
    top = twitch_clip.caption_band(captioned)
    assert top is not None and 0.89 < top < 0.92, top
    keep = top - twitch_clip.CAPTION_MARGIN
    assert 0.86 < keep < 0.9, keep

    assert twitch_clip.caption_band(np.array([frame(False)] * 60)) is None
    # Два кадра с белым бликом внизу — ещё не субтитры.
    blips = np.array([frame(i in (5, 40)) for i in range(60)])
    assert twitch_clip.caption_band(blips) is None

    # Обрезка: низ срезан, ширина урезана по центру в той же доле, размер прежний.
    assert twitch_clip.crop_filter(0.88, 1920, 1080) == \
        "crop=1688:950:116:0,scale=1920:1080:flags=lanczos,setsar=1"

    # Полоса выше четверти кадра не срезается: подпись остаётся, это видно в записке.
    with mock.patch.object(twitch_clip, "_run"), \
         mock.patch.object(twitch_clip, "_rgb_frames", return_value=captioned), \
         mock.patch.object(twitch_clip, "caption_band", return_value=0.70):
        prepared = twitch_clip.prepare_clip_file({"url": CANONICAL}, tempfile.gettempdir())
    assert not prepared["cropped"] and "не убраны" in prepared["note"]

    calls = []
    with mock.patch.object(twitch_clip, "_run", side_effect=lambda cmd, **k: calls.append(cmd)), \
         mock.patch.object(twitch_clip, "_rgb_frames", return_value=captioned), \
         mock.patch.object(twitch_clip, "_dimensions", return_value=(1920, 1080)), \
         mock.patch("os.remove"):
        prepared = twitch_clip.prepare_clip_file({"url": CANONICAL}, "/work", "720p")
    assert prepared["cropped"] and prepared["path"].endswith("buffer_twitch_clip_clean.mp4")
    assert "best[height<=720]/best" in calls[0]
    assert any(str(arg).startswith("crop=") for arg in calls[1]), calls[1]


def check_local_buffer():
    """Буфер из подготовленного файла: площадка не трогается."""
    import cutter
    with mock.patch.object(cutter, "_download_once") as download, \
         mock.patch.object(cutter.subprocess, "run") as run:
        cutter._run_download(CANONICAL, "buffer.mp4", 0, 40, "1080p",
                             local_source="/work/clean.mp4")
    download.assert_not_called()
    cmd = run.call_args.args[0]
    assert cmd[cmd.index("-i") + 1] == "/work/clean.mp4" and "copy" in cmd
    assert "-ss" not in cmd     # с нуля — копированием, без сдвига


def check_pipeline_fallback(tmp):
    """Записи нет: режется файл клипа, подготовленный без субтитров Twitch."""
    import pipeline
    from storage import PeakclipStore

    info = {"slug": SLUG, "url": CANONICAL, "title": "t", "duration": 25.0,
            "channel": "bethycs"}
    where = {"url": CANONICAL, "start": 0.0, "end": 25.9, "from_vod": False,
             "reason": "запись стрима недоступна"}
    prepared = {"path": os.path.join(tmp, "buffer_twitch_clip_clean.mp4"), "cropped": True,
                "keep": 0.88, "note": "субтитры Twitch срезаны"}
    store = PeakclipStore(os.path.join(tmp, "fallback.sqlite3"))
    seen = {}
    with ExitStack() as stack:
        for name, value in (("missing_tools", []), ("get_output_dir", tmp),
                            ("PeakclipStore", store), ("acquire_run_lock", "lock")):
            stack.enter_context(mock.patch.object(pipeline, name, return_value=value))
        stack.enter_context(mock.patch.object(pipeline, "release_run_lock"))
        stack.enter_context(mock.patch.object(twitch_clip, "metadata", return_value=info))
        stack.enter_context(mock.patch.object(twitch_clip, "source", return_value=where))
        prep = stack.enter_context(mock.patch.object(
            twitch_clip, "prepare_clip_file", return_value=prepared))

        def fake_create(url, selected, max_duration, **kwargs):
            seen.update(url=url, local=kwargs["local_source"], moment=selected[0])
            return [{"candidate_id": selected[0]["candidate_id"], "clip": "c.mp4",
                     "event_time": 0.0, "duration_s": 25.9}]

        stack.enter_context(mock.patch.object(pipeline, "create_clips", side_effect=fake_create))
        pipeline.run_pipeline(SHARE, platform="twitch", mode="clip", resolution="720p")
    assert prep.call_args.args[2] == "720p"
    assert seen["url"] == CANONICAL and seen["local"] == prepared["path"]
    note = seen["moment"]["clip_source"]
    assert note["captions_cropped"] and note["kept_height"] == 0.88 and not note["from_vod"]

    # Подготовка упала — клип режется как есть, прогон не падает.
    with ExitStack() as stack:
        for name, value in (("missing_tools", []), ("get_output_dir", tmp),
                            ("PeakclipStore", store), ("acquire_run_lock", "lock")):
            stack.enter_context(mock.patch.object(pipeline, name, return_value=value))
        stack.enter_context(mock.patch.object(pipeline, "release_run_lock"))
        stack.enter_context(mock.patch.object(twitch_clip, "metadata", return_value=info))
        stack.enter_context(mock.patch.object(twitch_clip, "source", return_value=where))
        stack.enter_context(mock.patch.object(twitch_clip, "prepare_clip_file",
                                              side_effect=OSError("disk")))
        stack.enter_context(mock.patch.object(pipeline, "create_clips", side_effect=fake_create))
        pipeline.run_pipeline(SHARE, platform="twitch", mode="clip")
    assert seen["local"] is None and "не проверены" in seen["moment"]["clip_source"]["note"]


def check_pipeline(tmp):
    import pipeline
    from storage import PeakclipStore

    info = {"slug": SLUG, "url": CANONICAL, "title": "Превью на кастинг",
            "duration": 52.3, "channel": "bethycs"}
    vod_url = "https://www.twitch.tv/videos/2876562106"
    where = {"url": vod_url, "start": 9708.0, "end": 9760.9, "from_vod": True, "reason": "ok"}
    store = PeakclipStore(os.path.join(tmp, "test.sqlite3"))
    vod = []
    with ExitStack() as stack:
        stack.enter_context(mock.patch.object(twitch_clip, "source", return_value=where))
        stack.enter_context(mock.patch.object(pipeline, "missing_tools", return_value=[]))
        stack.enter_context(mock.patch.object(pipeline, "get_output_dir", return_value=tmp))
        stack.enter_context(mock.patch.object(pipeline, "PeakclipStore", return_value=store))
        stack.enter_context(mock.patch.object(pipeline, "acquire_run_lock", return_value="lock"))
        stack.enter_context(mock.patch.object(pipeline, "release_run_lock"))
        stack.enter_context(mock.patch.object(twitch_clip, "metadata", return_value=info))
        stack.enter_context(mock.patch.object(
            pipeline.progress, "set_vod", side_effect=lambda *a: vod.append(a)))
        scan = stack.enter_context(mock.patch.object(pipeline, "analyze_twitch_vod"))

        def fake_create(url, selected, max_duration, **kwargs):
            # Режется запись, ровно найденный отрезок.
            assert url == vod_url
            assert len(selected) == 1 and max_duration >= 53
            locked = final_window(selected[0], max_duration)
            assert (locked["start"], locked["end"]) == (9708.0, 9760.9)
            # Настоящая версия клипа: хранилище сверяет, что прогон и версия
            # ссылаются на одну запись (здесь — на запись, а не на slug клипа).
            from clip_contract import clip_version
            span = {"start": locked["start"], "end": locked["end"]}
            record = {"candidate_id": selected[0]["candidate_id"], "clip": "clip_1.mp4",
                      "event_time": 9708.0, "duration_s": 52.9,
                      "clip_version": clip_version(selected[0], url, span, span,
                                                   boundary_source="final_window",
                                                   settings={})}
            kwargs["on_clip"](record)
            return [record]

        cut = stack.enter_context(mock.patch.object(pipeline, "create_clips",
                                                    side_effect=fake_create))
        result = pipeline.run_pipeline(
            SHARE, platform="twitch", mode="clip", top=5, max_duration=45,
            reranker="heuristic", ignore_start=300)
    scan.assert_not_called()
    cut.assert_called_once()
    assert vod == [("Превью на кастинг", 53)], vod   # квота — по длине клипа
    assert len(result["clips"]) == 1 and result["moments"][0]["mode"] == "clip"
    assert result["run_id"].startswith("2876562106-")    # прогон — про запись
    assert result["moments"][0]["vod_id"] == "2876562106"
    with store.connect() as db:
        saved = db.execute("SELECT COUNT(*) FROM clip_versions").fetchone()[0]
    assert saved == 1, "clip version was not stored"
    assert moment_pool.is_single_clip(result, {"mode": "clip"})

    for kwargs in ({"platform": "youtube"}, {"platform": "kick"}):
        try:
            pipeline.run_pipeline(SHARE, mode="clip", **kwargs)
        except ValueError:
            pass
        else:
            raise AssertionError(kwargs)


def check_api():
    from fastapi import HTTPException
    from api.routers import public
    from api.schemas import JobRequest

    info = {"title": "Превью на кастинг", "duration": 25.0, "channel": "bethycs"}
    # The production route now receives Request and the verified user from
    # FastAPI; this direct function test supplies them and isolates rate limits.
    with mock.patch.object(public, "spend"), \
         mock.patch.object(twitch_clip, "metadata", return_value=info):
        assert public.twitch_clip_info(SHARE, None, None) == info
    for address in ("https://www.twitch.tv/videos/123", "https://www.twitch.tv/bethycs"):
        try:
            with mock.patch.object(public, "spend"):
                public.twitch_clip_info(address, None, None)
        except HTTPException as exc:
            assert exc.status_code == 400
        else:
            raise AssertionError(address)
    with mock.patch.object(twitch_clip, "metadata",
                           side_effect=twitch_clip.TwitchClipError("Клип не найден")), \
         mock.patch.object(public, "spend"):
        try:
            public.twitch_clip_info(SHARE, None, None)
        except HTTPException as exc:
            assert exc.status_code == 502 and "Клип не найден" not in exc.detail
        else:
            raise AssertionError("Missing clip was accepted")

    with mock.patch.object(public, "missing_tools", return_value=[]), \
         mock.patch.object(public, "spend"), \
         mock.patch.object(public, "accounts_enabled", return_value=False), \
         mock.patch.object(public.store, "create", return_value="clip-job") as create:
        result = public.create_job(
            JobRequest(url=SHARE + "?filter=clips", platform="twitch", mode="clip",
                       top=7, reranker="local_ml", ignore_start=600, ignore_end=60),
            SimpleNamespace(headers={}), user=None)
        assert result == {"job_id": "clip-job"}
        queued = create.call_args.args[0]
        assert queued.url == CANONICAL and queued.mode == "clip"
        assert (queued.top, queued.reranker, queued.ignore_start, queued.ignore_end) \
            == (1, "off", 0, 0)

        refused = [
            (JobRequest(url=SHARE, platform="youtube", mode="clip"), "только для Twitch"),
            (JobRequest(url=SHARE, platform="kick", mode="clip"), "Kick"),
            (JobRequest(url=SHARE, platform="twitch"), "Twitch VOD"),
            (JobRequest(url="https://www.twitch.tv/videos/1", platform="twitch", mode="clip"),
             "Twitch Clip"),
        ]
        for request, text in refused:
            try:
                public.create_job(request, SimpleNamespace(headers={}), user=None)
            except HTTPException as exc:
                assert exc.status_code == 400 and text in exc.detail, (text, exc.detail)
            else:
                raise AssertionError(text)


def check_runner_recheck():
    from jobs import runner
    seen = {}

    def fake_pipeline(url, **kwargs):
        seen.update(url=url, mode=kwargs["mode"])
        return {"clips": [], "moments": []}

    with mock.patch("pipeline.run_pipeline", side_effect=fake_pipeline), \
         mock.patch("api.helpers._attach_urls", side_effect=lambda *a, **k: None):
        try:
            runner._run_pipeline(SHARE, {"platform": "twitch", "mode": "clip"},
                                 "job-1", tempfile.gettempdir())
        except Exception as exc:  # noqa: BLE001 — дальше вызова пайплайна нам не нужно
            if not seen:
                raise AssertionError(f"Worker rejected the clip URL: {exc}") from exc
    assert seen == {"url": CANONICAL, "mode": "clip"}, seen


def check_single_clip_pool():
    result = {"candidates": [twitch_clip.moment({"slug": SLUG, "duration": 25.0})],
              "clips": [{"candidate_id": f"{SLUG}-clip"}]}
    assert moment_pool.is_single_clip(result, {})
    assert not moment_pool.is_single_clip({"candidates": [{"mode": "highlights"}]}, {})
    scan = mock.Mock()
    # Расширять пул нечем: скан чата по ссылке на клип не запускается вовсе.
    assert moment_pool.widen(result, {"mode": "clip"}, CANONICAL, "twitch", SLUG,
                             twitch_scan=scan) == []
    scan.assert_not_called()


if __name__ == "__main__":
    check_urls()
    with tempfile.TemporaryDirectory(dir=os.path.dirname(__file__)) as directory:
        check_metadata(directory)
    check_moment()
    check_source()
    check_captions()
    check_local_buffer()
    with tempfile.TemporaryDirectory(dir=os.path.dirname(__file__)) as directory:
        check_pipeline(directory)
    with tempfile.TemporaryDirectory(dir=os.path.dirname(__file__)) as directory:
        check_pipeline_fallback(directory)
    check_api()
    check_runner_recheck()
    check_single_clip_pool()
    print("Twitch Clip URL, metadata, single-clip run and API: OK")
