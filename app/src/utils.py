"""Helpers for naming and locating the per-VOD output folder."""
import json
import os
import re
import subprocess
import time
from datetime import datetime

import progress
from config import OUTPUT_DIR, BASE_DIR, yt_dlp_cmd


def extract_vod_id(url):
    """Pull the unique VOD/video id out of a supported source URL."""
    match_kick = re.search(r'/videos/([0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12})(?:[/?#]|$)', url)
    if match_kick:
        return match_kick.group(1).lower()
    # Twitch Clip: clips.twitch.tv/<slug> (каноническая форма sources.py).
    slug = twitch_clip_slug(url)
    if slug:
        return slug
    # Twitch VOD: videos/123456789
    match_tw = re.search(r'videos/(\d+)', url)
    if match_tw:
        return match_tw.group(1)

    # YouTube: watch?v=..., youtu.be/..., shorts/..., embed/..., live/...
    patterns = [
        r'(?:v=|/v/|youtu\.be/|/embed/|/shorts/|/live/)([a-zA-Z0-9_-]{11})',
        r'[?&]v=([a-zA-Z0-9_-]+)',
    ]
    for pattern in patterns:
        match_yt = re.search(pattern, url)
        if match_yt:
            return match_yt.group(1)

    # Generic fallback: sanitized slug
    clean = re.sub(r'[^a-zA-Z0-9_-]', '', url.split('://')[-1])
    return clean[:24] if clean else "unknown"


def sanitize_filename(name):
    """Turn an arbitrary stream title into a safe Windows folder name."""
    name = re.sub(r'[<>:"/\\|?*\n\r\t]', '', name)   # illegal chars
    name = re.sub(r'\s+', ' ', name).strip()          # collapse whitespace
    name = name.strip('. ')                           # no trailing dots/spaces
    return name[:80]                                  # keep it short-ish


def get_vod_title(url):
    """VOD title (may be empty if Twitch/yt-dlp doesn't expose one)."""
    return get_vod_info(url)[0]


def get_cached_vod_title(url):
    """Быстрый поиск названия видео без вызова yt-dlp и сети (только память и локальный кэш)."""
    if not url:
        return ""
    vod_id = extract_vod_id(url)
    if not vod_id:
        return ""
    if source_platform(url) == "kick":
        # Service cache can live outside BASE_DIR (shared worktrees).
        from config import CACHE_DIR
        path = os.path.join(CACHE_DIR, f"kick_meta_{vod_id}.json")
        try:
            with open(path, encoding="utf-8") as handle:
                return (json.load(handle) or {}).get("title") or ""
        except (OSError, ValueError, TypeError):
            return ""
    if twitch_clip_slug(url):
        from config import CACHE_DIR
        path = os.path.join(CACHE_DIR, f"twitch_clip_{vod_id}.json")
        try:
            with open(path, encoding="utf-8") as handle:
                return (json.load(handle) or {}).get("title") or ""
        except (OSError, ValueError, TypeError):
            return ""
    cached_info = _META_CACHE.get(vod_id)
    if cached_info and cached_info.get("title") and cached_info["title"] != "Unknown Title":
        return cached_info["title"]
    cache_dir = os.path.join(BASE_DIR, "cache")
    for fname in (f"meta_{vod_id}.json", f"yt_{vod_id}.json"):
        path = os.path.join(cache_dir, fname)
        if os.path.exists(path):
            try:
                with open(path, encoding="utf-8") as f:
                    data = json.load(f) or {}
                    title = data.get("title")
                    if title and title != "Unknown Title":
                        return title
            except (OSError, ValueError):
                pass
    return ""


_META_CACHE = {}


def get_vod_info(url):
    """(title, duration) for a VOD in ONE yt-dlp call, cached on disk.

    Each yt-dlp invocation costs ~4s, and title + duration used to be two
    separate calls made on every run — even when the chat scan itself came
    straight from cache.
    """
    info = _vod_meta(url)
    return info["title"], info["duration"]


def _vod_meta(url, need_author=False):
    """Все поля записи, которые берутся из yt-dlp, одним вызовом.

    Автора запрашиваем тем же вызовом, что название и длительность: второй
    вызов стоил бы ещё ~4 секунды на каждый прогон. В кэше, записанном до
    появления автора, его нет — такой кэш перечитывается, только когда автор
    действительно нужен, и название с длительностью из него не теряются, даже
    если yt-dlp в этот раз не ответит.
    """
    if source_platform(url) == "kick":
        from kick_vod import metadata
        info = metadata(url)
        return {"title": info["title"], "duration": info["duration"],
                "author": {"id": info["channel"], "channel": info["channel"],
                           "name": info["channel"]}}
    if twitch_clip_slug(url):
        # У клипа yt-dlp называет автором того, кто его нарезал, — подпись
        # «twitch: <автор>» ушла бы не стримеру. Данные клипа — из Twitch.
        from twitch_clip import metadata
        info = metadata(url)
        return {"title": info["title"], "duration": info["duration"],
                "author": {"id": info["channel"], "channel": info["channel"],
                           "name": info["channel_name"] or info["channel"]}}
    vod_id = extract_vod_id(url)
    cached_info = _META_CACHE.get(vod_id)
    if cached_info and (cached_info.get("author") or not need_author):
        return cached_info

    cache_dir = os.path.join(BASE_DIR, "cache")
    cache_path = os.path.join(cache_dir, f"meta_{vod_id}.json")

    cached = {}
    if os.path.exists(cache_path):
        try:
            with open(cache_path, encoding="utf-8") as f:
                cached = json.load(f) or {}
        except (OSError, ValueError):
            cached = {}
    if not cached.get("title") or cached.get("title") == "Unknown Title":
        yt_path = os.path.join(cache_dir, f"yt_{vod_id}.json")
        if os.path.exists(yt_path):
            try:
                with open(yt_path, encoding="utf-8") as f:
                    yt_cached = json.load(f) or {}
                    if yt_cached.get("title") and yt_cached.get("title") != "Unknown Title":
                        cached = {
                            "title": yt_cached.get("title"),
                            "duration": yt_cached.get("duration") or cached.get("duration"),
                            **cached,
                        }
            except (OSError, ValueError):
                pass
    if cached.get("duration") and ("author" in cached or not need_author):
        info = {"title": cached.get("title") or "", "duration": cached.get("duration"),
                "author": cached.get("author") or {}}
        _META_CACHE[vod_id] = info
        return info

    title, duration, author, answered = "", None, {}, False
    # Поля через табуляцию, справа налево: в названии записи табуляции не
    # бывает, но разбор с конца не ломается, даже если она там окажется.
    fields = "%(title)s\t%(duration)s\t%(uploader_id)s\t%(channel)s\t%(uploader)s"
    try:
        proc = progress.run_cancellable(
            yt_dlp_cmd("--no-playlist", "--print", fields, "--skip-download",
             "--no-warnings", url),
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120,
        )
        for line in (proc.stdout or "").splitlines():
            parts = line.rsplit("\t", 4)
            if len(parts) != 5:
                continue
            raw_title, raw_duration, uploader_id, channel, uploader = (p.strip() for p in parts)
            title = raw_title
            if raw_duration.replace(".", "", 1).isdigit():
                duration = float(raw_duration)
            # yt-dlp печатает NA на месте поля, которого у источника нет.
            clean = lambda value: "" if value in ("NA", "None") else value  # noqa: E731
            author = {"id": clean(uploader_id), "channel": clean(channel),
                      "name": clean(uploader)}
            answered = True
            break
    except InterruptedError:
        raise
    except Exception:
        pass

    # yt-dlp не ответил — прежние название и длительность из кэша дороже пустых.
    if not duration and cached.get("duration"):
        title, duration = cached.get("title") or "", cached.get("duration")
    info = {"title": title, "duration": duration, "author": author}
    if duration:
        # Автор пишется в кэш, только если yt-dlp действительно ответил. Иначе
        # один сбой сети оставил бы в кэше пустого автора, и следующие запуски
        # принимали бы его за окончательный ответ — подпись пропала бы насовсем.
        stored = dict(info) if answered else {"title": title, "duration": duration}
        try:
            os.makedirs(cache_dir, exist_ok=True)
            with open(cache_path, "w", encoding="utf-8") as f:
                json.dump(stored, f, ensure_ascii=False)
        except OSError:
            pass

    _META_CACHE[vod_id] = info
    return info


def twitch_clip_slug(url):
    """Slug готового Twitch Clip или None, если ссылка не на клип."""
    match = re.match(r'https?://clips\.twitch\.tv/([A-Za-z0-9][A-Za-z0-9_-]{0,99})/?(?:[?#]|$)',
                     url or "")
    if match and match.group(1).lower() != "embed":
        return match.group(1)
    match = re.match(r'https?://(?:www\.|m\.)?twitch\.tv/(?:[^/?#]+/)?clip/'
                     r'([A-Za-z0-9][A-Za-z0-9_-]{0,99})/?(?:[?#]|$)', url or "")
    return match.group(1) if match else None


def source_platform(url):
    host = url.split("://")[-1].split("/")[0].lower()
    if "twitch.tv" in host:
        return "twitch"
    if host in {"kick.com", "www.kick.com"}:
        return "kick"
    if "youtube.com" in host or "youtu.be" in host:
        return "youtube"
    return ""


def source_credit(url):
    """Строка вида «twitch: ninja» или «youtube: MrBeast» для описания клипа.

    У Twitch берётся логин канала (он же адрес twitch.tv/ninja): его узнают и
    по нему находят. У YouTube логина в этом смысле нет, а @-хендл выглядит как
    служебная строка, поэтому берётся имя канала, каким его видят зрители.
    Автора не удалось узнать — пустая строка: подпись без имени хуже, чем никакой.
    """
    platform = source_platform(url)
    author = _vod_meta(url, need_author=True).get("author") or {}
    if platform in {"twitch", "kick"}:
        name = author.get("id") or author.get("name") or author.get("channel")
    else:
        name = author.get("channel") or author.get("name") or author.get("id")
    name = (name or "").strip()
    if not platform or not name:
        return ""
    return f"{platform}: {name}"


def get_vod_duration(url):
    """Total VOD length in seconds, or None if it can't be read."""
    return get_vod_info(url)[1]


def get_output_dir(url):
    """Return (creating if needed) output/<safe-title>_<vod-id> for this VOD."""
    vod_id = extract_vod_id(url)
    title = sanitize_filename(get_vod_title(url))
    folder = f"{title}_{vod_id}" if title else vod_id
    path = os.path.join(OUTPUT_DIR, folder)
    os.makedirs(path, exist_ok=True)
    return path


_LOCK_FILENAME = ".peakclip.lock"

# Замок старше этого срока считается брошенным, кто бы ни занимал его PID.
# Самый долгий реальный прогон — минуты: скачивание отрезков плюс перекодировка.
# Сутки нужны только чтобы не срезать какой-нибудь экзотический случай, а не
# потому что прогон может столько идти.
_LOCK_MAX_AGE_HOURS = 24


def _pid_is_running(pid):
    """Best-effort liveness check, on both Windows and Linux (Docker)."""
    if os.name != "nt":
        try:
            os.kill(pid, 0)      # signal 0 only tests for existence
            return True
        except ProcessLookupError:
            return False
        except PermissionError:
            return True          # exists, just owned by someone else
        except Exception:
            return False
    try:
        result = subprocess.run(
            ["tasklist", "/FI", f"PID eq {pid}", "/NH"],
            capture_output=True, text=True, timeout=5,
        )
        return str(pid) in result.stdout
    except Exception:
        return False  # can't tell -> don't block the user forever over it


def process_identity(pid):
    """Отпечаток конкретного запуска процесса, или None, если он не выполняется.

    Одного PID для опознания мало, и это не теория. В контейнере нумерация
    начинается с единицы, и после перезапуска номера раздаются заново: замок,
    написанный процессом с PID 25 неделю назад, читался как живой ровно в тот
    момент, когда PID 25 занимал любой другой процесс. На реальном прогоне так
    и вышло — номер достался вспомогательному процессу multiprocessing, и папка
    VOD оказалась заблокирована навсегда.

    Лечится парой «PID + время старта»: это стандартный способ опознать именно
    тот запуск, а не того, кому потом достался его номер.
    """
    if pid is None:
        return None
    if os.name != "nt":
        try:
            with open(f"/proc/{pid}/stat", "rb") as f:
                stat = f.read().decode("utf-8", "replace")
        except OSError:
            return None
        # Второе поле — имя команды в скобках, и в нём бывают и пробелы, и сами
        # скобки. Поэтому режем по ПОСЛЕДНЕЙ скобке, а не по первому пробелу.
        tail = stat.rpartition(")")[2].split()
        if len(tail) < 20:
            return None
        return f"linux:{tail[19]}"          # starttime, тики от загрузки машины
    try:
        result = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             f"(Get-Process -Id {pid} -ErrorAction SilentlyContinue).StartTime.Ticks"],
            capture_output=True, text=True, timeout=10,
        )
        ticks = result.stdout.strip()
        return f"win:{ticks}" if ticks else None
    except Exception:
        return None


def _read_lock(lock_path):
    """(pid, identity, возраст в часах) из файла замка. Понимает старый формат.

    Старый формат — голое число. Опознать по нему запуск нельзя, поэтому такие
    замки держатся только проверкой на жизнь и сроком годности.
    """
    try:
        with open(lock_path, encoding="utf-8") as f:
            raw = f.read().strip()
    except OSError:
        return None, None, 0.0
    try:
        age_hours = max(0.0, (time.time() - os.path.getmtime(lock_path)) / 3600.0)
    except OSError:
        age_hours = 0.0
    try:
        data = json.loads(raw)
        return int(data.get("pid", 0)) or None, data.get("identity"), age_hours
    except (ValueError, AttributeError):
        try:
            return int(raw), None, age_hours
        except ValueError:
            return None, None, age_hours


def acquire_run_lock(output_dir):
    """Stop two runs from writing into the same VOD folder at once.

    Running the same VOD twice concurrently makes both processes overwrite
    each other's buffer/clip files with identical names, corrupting both runs.
    Raises RuntimeError if another live process already holds the lock; a
    stale lock left by a crashed run is cleared automatically.
    """
    lock_path = os.path.join(output_dir, _LOCK_FILENAME)
    if os.path.exists(lock_path):
        old_pid, old_identity, age_hours = _read_lock(lock_path)
        holder_identity = process_identity(old_pid) if old_pid else None

        # Свой же брошенный замок забираем молча. Веб-сервер живёт долго и
        # обслуживает прогоны один за другим: если прошлый упал, не сняв замок,
        # отпечаток совпадёт с текущим процессом, и без этой ветки сервер
        # отказался бы повторить тот же VOD до собственного перезапуска.
        if old_pid == os.getpid():
            old_pid, old_identity = None, None

        if old_identity:
            # Новый формат: чужой запуск держит папку, только если по этому PID
            # выполняется ТОТ ЖЕ процесс, а не тот, кому потом достался номер.
            held = holder_identity is not None and holder_identity == old_identity
        else:
            held = bool(old_pid) and _pid_is_running(old_pid) \
                and age_hours < _LOCK_MAX_AGE_HOURS

        if held:
            raise RuntimeError(
                f"Эту папку VOD уже занял другой прогон (PID {old_pid}):\n"
                f"  {output_dir}\n"
                f"Дождитесь его окончания. Если прогон точно не идёт, удалите "
                f"файл {_LOCK_FILENAME} из этой папки."
            )

    with open(lock_path, "w", encoding="utf-8") as f:
        json.dump({"pid": os.getpid(),
                   "identity": process_identity(os.getpid()),
                   "started": datetime.now().isoformat(timespec="seconds")}, f)
    return lock_path


def release_run_lock(lock_path):
    try:
        if lock_path and os.path.exists(lock_path):
            os.remove(lock_path)
    except OSError:
        pass
