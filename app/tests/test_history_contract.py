"""История прогонов отдаёт ровно то, что умеет показать профиль.

Раньше эту роль играл тест мока (`frontend/src/mocks/account.js`): экраны
профиля писались на нём, и тест следил, чтобы мок не разошёлся с настоящими
значениями API. Мок удалён на этапе 4 — профиль читает `GET /api/runs`, — и
проверять теперь надо сам ответ сервера.

Списки допустимых значений лежат ЗДЕСЬ, а не берутся из кода истории: иначе
тест сверял бы код с ним же самим. Источник списков — JobRequest в
api/schemas.py и подписи в frontend/src/pages/profile/format.js.

База не нужна: строка ответа собирается из записи задачи чистой функцией.

    py tests/test_history_contract.py
"""
import os
import sys
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.dirname(HERE)
sys.path.insert(0, APP)
sys.path.insert(0, os.path.join(APP, "src"))

import config  # noqa: F401,E402 — UTF-8 в консоли Windows
from jobs import history  # noqa: E402

RUN_STATUS = {"ok", "degraded", "partial", "empty", "error", "cancelled"}
RERANKER = {"off", "heuristic", "ollama", "local_ml", "local_ml_only"}
VERTICAL = {"off", "blur", "crop", "static", "smart", "speakers", "asd", "auto"}
SUBTITLE_STYLE = {"tiktok_classic", "minimal_pop", "neon_drop",
                  "marker_box", "editorial_serif",
                  "podcast_clean", "beast_mode", "impact_caps", "tiktok_box", ""}
RESOLUTION = {"1080p", "720p", "480p"}
PLATFORM = {"twitch", "kick", "youtube"}

# Поля, которые читают ClipHistoryTab и шапка профиля. Лишнее — можно,
# недостающее — пустое место на экране.
RUN_FIELDS = {"runId", "vodId", "platform", "title", "startedAt", "vodDurationSec",
              "sourceCredit", "status", "reranker", "elapsedSec", "expiresAt",
              "clips", "pinned", "pinnedAt", "errorMessage", "errorKind"}
CLIP_FIELDS = {"key", "favorite", "candidateId", "atSec", "durationSec", "title", "vertical",
               "subtitleStyle", "resolution", "burnSubs", "thumb", "url", "clipIds",
               # «Скачать» у клипа без вшитого оформления спрашивает (этап 6 субтитров).
               "words", "bare", "subtitlesBurned",
               # Оценка беты (ClipVote.jsx): null — ещё не оценён.
               "rating"}

failures = []


def check(condition, message):
    if not condition:
        failures.append(message)


def job(status="done", result=None, progress=None, params=None, finished=True, title="",
        pinned_at=None, favorite_clips=None, error="", error_kind=""):
    started = datetime(2026, 9, 8, 19, 12, 4, tzinfo=timezone.utc)
    return SimpleNamespace(
        pinned_at=pinned_at, favorite_clips=favorite_clips or [],
        id="7d7c3f0e-0000-4000-8000-000000000001", vod_id="2859763958",
        platform="twitch", title=title, source_url="https://twitch.tv/videos/2859763958",
        status=status, result=result or {}, progress=progress or {}, error=error,
        error_kind=error_kind,
        params=params if params is not None else {"reranker": "local_ml", "vertical": "blur",
                                                  "subtitle_style": "neon_drop",
                                                  "resolution": "720p", "burn_subs": True},
        started_at=started, queued_at=started,
        finished_at=started + timedelta(minutes=7) if finished else None)


clips = [
    {"candidate_id": "c1", "clip": "clip_1.mp4", "event_time": "1:25:45",
     "duration_s": 32.5, "title": "Момент", "vertical_mode": "smart",
     "description": "twitch: ninja",
     "url": "https://storage/clip_1.mp4?X-Amz-Signature=1", "thumb_url": "https://storage/clip_1.jpg",
     "files": {"horizontal": "a", "thumb": "b"}},
    {"clip": "clip_2.mp4", "event_time": "25:45", "duration_s": 20},
]

run = history._run(job(result={"clips": clips, "status": "degraded"},
                       progress={"vod": {"title": "Стрим", "duration": 7200}}), clips)

check(set(run) >= RUN_FIELDS, f"прогону не хватает полей: {sorted(RUN_FIELDS - set(run))}")
check(run["status"] in RUN_STATUS, f"статус прогона: {run['status']}")
check(run["status"] == "degraded", "статус пайплайна потерялся по дороге в историю")
check(run["reranker"] in RERANKER, f"метод отбора: {run['reranker']}")
check(run["platform"] in PLATFORM, f"платформа: {run['platform']}")
check(run["title"] == "Стрим", "название записи не взято из анализа")
check(run["sourceCredit"] == "twitch: ninja", "подпись автора не дошла до истории")
check(run["vodDurationSec"] > 0, "длительность записи не положительна")
check(run["elapsedSec"] == 420, f"время прогона: {run['elapsedSec']}")
check(run["startedAt"].startswith("2026-09-08T19:12:04"), f"дата старта: {run['startedAt']}")

for clip in run["clips"]:
    check(set(clip) >= CLIP_FIELDS, f"клипу не хватает полей: {sorted(CLIP_FIELDS - set(clip))}")
    check(clip["vertical"] in VERTICAL, f"вертикаль: {clip['vertical']}")
    check(clip["subtitleStyle"] in SUBTITLE_STYLE, f"стиль субтитров: {clip['subtitleStyle']}")
    check(clip["resolution"] in RESOLUTION, f"разрешение: {clip['resolution']}")
    check(isinstance(clip["burnSubs"], bool), "burnSubs обязан быть булевым")
    # Клипы образца нарезаны до переноса субтитров: слов нет — и спрашивать
    # перед скачиванием нечего.
    check((clip["words"], clip["bare"]) == (False, False), f"старый клип не голый: {clip['candidateId']}")
    # Отрезок положения рисуется от atSec на длину записи: клип за её
    # пределами дал бы полосу, уезжающую за край.
    check(0 <= clip["atSec"] and clip["atSec"] + clip["durationSec"] <= run["vodDurationSec"],
          f"клип {clip['candidateId']} не помещается в запись")

check(run["clips"][0]["atSec"] == 5145, f"«1:25:45» — это 5145 с, а не {run['clips'][0]['atSec']}")
check(run["clips"][1]["atSec"] == 1545, "время без часов разобрано неверно")
check(run["clips"][1]["candidateId"] == "clip_2.mp4",
      "у клипа без кандидата ключом должно служить имя файла")
check(run["clips"][0]["clipIds"] == {"horizontal": "a", "thumb": "b"},
      "идентификаторы файлов не дошли до истории")

# Отменённый на раннем шаге прогон: длительности записи нет, делить не на что.
early = history._run(job(status="cancelled", progress={}), [])
check(early["status"] == "cancelled", f"отмена показана как {early['status']}")
check(early["vodDurationSec"] > 0, "прогон без длительности дал бы NaN в отрезке")
check(history._run(job(status="error"), [])["status"] == "error", "сбой не показан сбоем")
check(history._run(job(status="error", error="Безопасная причина"), [])["errorMessage"]
      == "Безопасная причина", "причина сбоя потеряна в истории")
old_error = history._run(job(status="error", error=(
    "Media https://usher.ttvnw.net/hls/demo.m3u8?sig=OLD-SECRET failed: HTTP 403")), [])
check("OLD-SECRET" not in old_error["errorMessage"]
      and "HTTP 403" in old_error["errorMessage"],
      "старая ошибка раскрыла подписанную ссылку в истории")
check(history._run(job(status="error", error_kind="NoMoments"), [])["errorKind"]
      == "NoMoments", "код сбоя потерян в истории")
check(history._run(job(status="done", error="внутренняя диагностика"), [])["errorMessage"] == "",
      "успешный прогон не должен показывать старую ошибку")
check(history._run(job(result={"status": "unknown_new"}), [])["status"] == "ok",
      "незнакомый статус пайплайна обязан сводиться к известному")
check(history._run(job(params={}), clips)["reranker"] == "off",
      "прогон без параметров обязан показывать метод по умолчанию")
partial_credit = history._run(job(), [{"description": ""},
                                      {"description": "youtube: MrBeast"}])
check(partial_credit["sourceCredit"] == "youtube: MrBeast",
      "подпись автора из частичного результата потеряна")
check(history._run(job(), [{"description": ""}])["sourceCredit"] == "",
      "выключенная подпись автора не должна выдумываться")

# Отметки человека (план 2026-10-05). Ключ клипа — uid, у старых прогонов —
# имя файла: по нему же клип удаляют, и отметка обязана совпасть с ним.
check(run["pinned"] is False and run["pinnedAt"] is None, "незакреплённая нарезка показана закреплённой")
check(run["clips"][0]["key"] == "clip_1.mp4", f"ключ клипа без uid: {run['clips'][0]['key']}")
check(not any(clip["favorite"] for clip in run["clips"]), "избранное без отметки")
pinned_at = datetime(2026, 10, 5, 9, 30, tzinfo=timezone.utc)
marked_clips = [dict(clips[0], uid="u-1"), clips[1]]
marked = history._run(job(pinned_at=pinned_at, favorite_clips=["u-1", "gone-key"]), marked_clips)
check(marked["pinned"] is True, "закреплённая нарезка не показана закреплённой")
check(marked["pinnedAt"].startswith("2026-10-05T09:30"), f"время закрепления: {marked['pinnedAt']}")
check(marked["clips"][0]["key"] == "u-1", "ключом клипа с uid обязан быть uid")
check([clip["favorite"] for clip in marked["clips"]] == [True, False],
      "звезда стоит не у того клипа")

# Оценка беты ложится на клип по тому же ключу, что звезда и удаление.
check(all(clip["rating"] is None for clip in run["clips"]), "оценка без оценки")
broken = {"grade": 0, "reasons": ["no_audio"], "note": "",
          "updatedAt": "2026-10-16T10:00:00+00:00"}
rated = history._run(job(), marked_clips, ratings={"u-1": broken, "gone-key": broken})
check([clip["rating"] for clip in rated["clips"]] == [broken, None],
      "оценка стоит не у того клипа (или ноль потерялся как «нет оценки»)")

# Прогон, где вместо названия была ссылка, а в клипах — "Часть 1. Название стрима"
seq_clips = [{"clip": "c1.mp4", "title": "Часть 1. Lex Fridman Podcast #500", "event_time": "10:00", "duration_s": 30}]
run_from_clip = history._run(job(title="https://youtube.com/watch?v=123", progress={}), seq_clips)
check(run_from_clip["title"] == "Lex Fridman Podcast #500",
      f"название не извлечено из клипа: {run_from_clip['title']}")
check(run_from_clip["sourceUrl"] == "https://twitch.tv/videos/2859763958", "sourceUrl потерян")

# Kick uses the same persisted run/clip contract as Twitch highlights.
kick_job = job(progress={"vod": {"title": "Kick recording", "duration": 3600}})
kick_job.platform = "kick"
kick_job.vod_id = "a15a5db2-1319-4c7a-a185-6b1a3968ef9a"
kick_job.source_url = f"https://kick.com/test_channel/videos/{kick_job.vod_id}"
kick_clip = [{"candidate_id": "kick-peak-1", "clip": "kick.mp4",
              "event_time": "0:10:15", "duration_s": 25, "url": "https://storage/kick.mp4"}]
kick_run = history._run(kick_job, kick_clip)
check(kick_run["platform"] in PLATFORM and kick_run["platform"] == "kick",
      "Kick показан другой платформой")
check(kick_run["title"] == "Kick recording" and kick_run["sourceUrl"] == kick_job.source_url,
      "название или ссылка Kick потеряны в истории")
check(kick_run["clips"][0]["atSec"] == 615 and kick_run["clips"][0]["url"] == "https://storage/kick.mp4",
      "клип Kick потерял положение или ссылку в истории")

if failures:
    print("ПРОВАЛЫ:")
    for line in failures:
        print(" -", line)
    sys.exit(1)

print("история: ответ сервера совпадает с тем, что показывает профиль")
