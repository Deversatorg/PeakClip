"""Helpers for naming and locating the per-VOD output folder."""
import json
import os
import re
import subprocess

from config import YT_DLP, OUTPUT_DIR, BASE_DIR


def extract_vod_id(url):
    """Pull the numeric VOD id out of a Twitch URL."""
    match = re.search(r'videos/(\d+)', url)
    return match.group(1) if match else "unknown"


def sanitize_filename(name):
    """Turn an arbitrary stream title into a safe Windows folder name."""
    name = re.sub(r'[<>:"/\\|?*\n\r\t]', '', name)   # illegal chars
    name = re.sub(r'\s+', ' ', name).strip()          # collapse whitespace
    name = name.strip('. ')                           # no trailing dots/spaces
    return name[:80]                                  # keep it short-ish


def get_vod_title(url):
    """VOD title (may be empty if Twitch/yt-dlp doesn't expose one)."""
    return get_vod_info(url)[0]


_META_CACHE = {}


def get_vod_info(url):
    """(title, duration) for a VOD in ONE yt-dlp call, cached on disk.

    Each yt-dlp invocation costs ~4s, and title + duration used to be two
    separate calls made on every run — even when the chat scan itself came
    straight from cache.
    """
    vod_id = extract_vod_id(url)
    if vod_id in _META_CACHE:
        return _META_CACHE[vod_id]

    cache_dir = os.path.join(BASE_DIR, "cache")
    cache_path = os.path.join(cache_dir, f"meta_{vod_id}.json")

    if os.path.exists(cache_path):
        try:
            with open(cache_path, encoding="utf-8") as f:
                info = json.load(f)
            result = (info.get("title") or "", info.get("duration"))
            _META_CACHE[vod_id] = result
            return result
        except (OSError, ValueError):
            pass

    title, duration = "", None
    try:
        proc = subprocess.run(
            [YT_DLP, "--print", "%(title)s\t%(duration)s", "--skip-download",
             "--no-warnings", url],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120,
        )
        for line in (proc.stdout or "").splitlines():
            if "\t" not in line:
                continue
            raw_title, _, raw_duration = line.rpartition("\t")
            title = raw_title.strip()
            raw_duration = raw_duration.strip()
            if raw_duration.replace(".", "", 1).isdigit():
                duration = float(raw_duration)
            break
    except Exception:
        pass

    if duration:
        try:
            os.makedirs(cache_dir, exist_ok=True)
            with open(cache_path, "w", encoding="utf-8") as f:
                json.dump({"title": title, "duration": duration}, f)
        except OSError:
            pass

    _META_CACHE[vod_id] = (title, duration)
    return title, duration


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


def acquire_run_lock(output_dir):
    """Stop two runs from writing into the same VOD folder at once.

    Running the same VOD twice concurrently makes both processes overwrite
    each other's buffer/clip files with identical names, corrupting both runs.
    Raises RuntimeError if another live process already holds the lock; a
    stale lock left by a crashed run is cleared automatically.
    """
    lock_path = os.path.join(output_dir, _LOCK_FILENAME)
    if os.path.exists(lock_path):
        try:
            with open(lock_path) as f:
                old_pid = int(f.read().strip())
        except (ValueError, OSError):
            old_pid = None
        if old_pid and _pid_is_running(old_pid):
            raise RuntimeError(
                f"Another Peakclip run (PID {old_pid}) is already processing this VOD:\n"
                f"  {output_dir}\n"
                f"Close that window first, or wait for it to finish, before starting a new one."
            )
    with open(lock_path, "w") as f:
        f.write(str(os.getpid()))
    return lock_path


def release_run_lock(lock_path):
    try:
        if lock_path and os.path.exists(lock_path):
            os.remove(lock_path)
    except OSError:
        pass
