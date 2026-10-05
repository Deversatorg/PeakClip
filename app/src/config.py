"""Central path configuration for the Peakclip application.

Resolves all paths relative to this file's location, so scripts work
no matter what the current working directory is.
"""
import os
import shutil
import sys

# Force UTF-8 console output so Cyrillic/emoji stream titles never crash prints
# on a legacy Windows code page (cp1252/cp1251).
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

SRC_DIR = os.path.dirname(os.path.abspath(__file__))
BASE_DIR = os.path.dirname(SRC_DIR)  # the app folder

BIN_DIR = os.path.join(BASE_DIR, "bin")
_legacy_output = os.path.join(os.path.dirname(BASE_DIR), "phase0", "output")
OUTPUT_DIR = os.path.abspath(os.environ.get(
    "PEAKCLIP_OUTPUT_DIR",
    _legacy_output if os.path.isdir(_legacy_output) else os.path.join(BASE_DIR, "output"),
))


def _default_cache_dir():
    """Reuse existing datasets across the phase0 rename and nested worktrees.

    Legacy data wins until explicitly migrated. Never create a new empty ML
    database just because the source directory was renamed to app.
    """
    base = os.path.abspath(BASE_DIR)
    marker = f"{os.sep}.worktrees{os.sep}"
    root = base.split(marker, 1)[0] if marker in base else os.path.dirname(base)
    if os.path.exists(os.path.join(root, ".git")):
        legacy = os.path.join(root, "phase0", "cache")
        if os.path.isdir(legacy):
            return legacy
        return os.path.join(root, "app", "cache")
    return os.path.join(base, "cache")


CACHE_DIR = os.path.abspath(
    os.environ.get("PEAKCLIP_CACHE_DIR", _default_cache_dir())
)


def _resolve_tool(name):
    """Locate an external tool both in local Windows dev (bundled .exe in
    bin/) and in a Linux container (installed on PATH via apt/pip).

    The bundled .exe is only a candidate on Windows. The container mounts
    parts of the host checkout, and a bin/ffmpeg.exe that happens to be
    visible there would otherwise be picked over the real Linux ffmpeg and
    fail on the first call with "Exec format error"."""
    bundled = os.path.join(BIN_DIR, f"{name}.exe")
    if os.name == "nt" and os.path.exists(bundled):
        return bundled
    # A venv-installed yt-dlp lives beside the active Python executable. A
    # launcher that calls `.venv\\Scripts\\python.exe app.py` directly does not
    # necessarily prepend that Scripts directory to PATH.
    runtime_name = f"{name}.exe" if os.name == "nt" else name
    runtime_tool = os.path.join(os.path.dirname(sys.executable), runtime_name)
    if os.path.exists(runtime_tool):
        return runtime_tool
    found = shutil.which(name)
    if found:
        return found
    return bundled  # fall through so error messages show the expected path


FFMPEG = _resolve_tool("ffmpeg")
FFPROBE = _resolve_tool("ffprobe")
YT_DLP = _resolve_tool("yt-dlp")

# YouTube время от времени отвечает «Sign in to confirm you're not a bot» на
# любой запрос с адреса, который счёл подозрительным, — и тогда без входа не
# отдаёт ни одного видео. Единственный выход у yt-dlp — cookies вошедшего
# браузера (файл cookies.txt в формате Netscape). Путь задаётся переменной
# PEAKCLIP_YTDLP_COOKIES; без неё берётся cache/youtube-cookies.txt, если он
# есть. Папка cache в Docker смонтирована с хоста и доступна на запись — yt-dlp
# дописывает в файл обновлённые cookies.
DEFAULT_YT_DLP_COOKIES = os.path.join(CACHE_DIR, "youtube-cookies.txt")


def yt_dlp_cookies():
    """Путь к cookies.txt для yt-dlp или None. Проверяется при каждом вызове:
    положить файл можно, не перезапуская воркер."""
    path = os.environ.get("PEAKCLIP_YTDLP_COOKIES") or DEFAULT_YT_DLP_COOKIES
    return path if os.path.isfile(path) else None


# Блокировка «подтвердите, что вы не бот» вешается на адрес, и IPv4 и IPv6
# у одной машины YouTube оценивает порознь: 2026-10-04 домашний IPv4 был
# заблокирован, а IPv6 того же подключения отдавал видео без cookies. В
# Docker у контейнеров адрес IPv6 внутренний (fd00::/8), и система выбирает
# IPv4, даже когда IPv6 есть, — поэтому IPv6 приходится требовать явно.
# Включается PEAKCLIP_YTDLP_FORCE_IPV6=1; без IPv6 в сети yt-dlp с этим
# флагом не скачает ничего.
def yt_dlp_force_ipv6():
    value = os.environ.get("PEAKCLIP_YTDLP_FORCE_IPV6", "")
    return value.strip().lower() in {"1", "true", "yes", "on"}


def yt_dlp_cmd(*args):
    """Команда yt-dlp с общими для всех вызовов параметрами (cookies, IPv6)."""
    cmd = [YT_DLP]
    cookies = yt_dlp_cookies()
    if cookies:
        cmd += ["--cookies", cookies]
    if yt_dlp_force_ipv6():
        cmd.append("--force-ipv6")
    return cmd + list(args)


def missing_tools():
    """External tools that aren't available. Empty list means we're good.

    Without these the pipeline can't read a VOD's length or download video at
    all, so it's worth saying so loudly instead of failing deep inside a run.
    """
    missing = []
    for name, path in (("ffmpeg", FFMPEG), ("ffprobe", FFPROBE), ("yt-dlp", YT_DLP)):
        if not (os.path.exists(path) or shutil.which(name)):
            missing.append(name)
    return missing

# Make sure the output folder always exists before anyone writes to it.
os.makedirs(OUTPUT_DIR, exist_ok=True)
os.makedirs(CACHE_DIR, exist_ok=True)
