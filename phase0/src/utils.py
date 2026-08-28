"""Helpers for naming and locating the per-VOD output folder."""
import os
import re
import subprocess

from config import YT_DLP, OUTPUT_DIR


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
    """Ask yt-dlp for the VOD title without downloading anything."""
    try:
        result = subprocess.run(
            [YT_DLP, "--print", "%(title)s", "--skip-download", "--no-warnings", url],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60,
        )
        lines = [l for l in (result.stdout or "").splitlines() if l.strip()]
        return lines[0].strip() if lines else ""
    except Exception:
        return ""


def get_vod_duration(url):
    """Total VOD length in seconds via yt-dlp, or None if it can't be read.

    Needed so chat sampling can span the whole stream instead of crawling
    only the beginning.
    """
    try:
        result = subprocess.run(
            [YT_DLP, "--print", "%(duration)s", "--skip-download", "--no-warnings", url],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120,
        )
        for line in (result.stdout or "").splitlines():
            line = line.strip()
            if line and line.replace(".", "", 1).isdigit():
                return float(line)
    except Exception:
        pass
    return None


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
    """Best-effort liveness check on Windows via tasklist (no extra deps)."""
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
