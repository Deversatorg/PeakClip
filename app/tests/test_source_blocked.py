"""Отказ YouTube («подтвердите, что вы не бот») и cookies для yt-dlp.

Раньше такой отказ ловился как обычная ошибка одного клипа: все пять загрузок
падали по очереди, а прогон через 40 секунд рапортовал «готово» без клипов.
Теперь загрузка узнаёт отказ и обрывает прогон с понятной причиной, а yt-dlp
получает cookies, если они положены.

    py tests/test_source_blocked.py
"""
import os
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

import config  # noqa: E402
import cutter  # noqa: E402

failures = []


def check_true(name, condition, detail=""):
    if condition:
        print(f"  ok   {name}")
    else:
        print(f"  FAIL {name} {detail}")
        failures.append(name)


def raised(fn):
    try:
        fn()
    except Exception as exc:  # noqa: BLE001 — тест смотрит на класс
        return type(exc)
    return None


class FakeProc:
    def __init__(self, stderr):
        self.stderr_text = stderr
        self.returncode = 1

    def communicate(self):
        return None, self.stderr_text


BOT = ("ERROR: [youtube] _65J9Lr9TbU: Sign in to confirm you’re not a bot. "
       "Use --cookies-from-browser or --cookies for the authentication.")
AGE = "ERROR: [youtube] abc: Sign in to confirm your age. This video may be inappropriate"

tmp = tempfile.mkdtemp()
cookie_file = os.path.join(tmp, "cookies.txt")
missing_file = os.path.join(tmp, "missing.txt")
real_popen = subprocess.Popen

try:
    print("без cookies")
    os.environ["PEAKCLIP_YTDLP_COOKIES"] = missing_file
    check_true("обычная ошибка — не блокировка",
               cutter.source_blocked_reason("ERROR: fragment 3 not found") is None)
    check_true("пустой stderr — не блокировка",
               cutter.source_blocked_reason("") is None and cutter.source_blocked_reason(None) is None)
    reason = cutter.source_blocked_reason(BOT) or ""
    check_true("проверка на бота просит cookies", "не бот" in reason and "cookies" in reason, reason)
    check_true("возрастное ограничение — тоже отказ", "входа" in (cutter.source_blocked_reason(AGE) or ""))
    check_true("флага --cookies нет, пока нет файла", "--cookies" not in config.yt_dlp_cmd("--version"))

    subprocess.Popen = lambda *a, **kw: FakeProc(BOT)
    check_true("загрузка с отказом бросает SourceBlocked",
               raised(lambda: cutter._run_download("https://youtu.be/x", "buf.mp4", 0, 60))
               is cutter.SourceBlocked)
    subprocess.Popen = lambda *a, **kw: FakeProc("ERROR: HTTP Error 500")
    check_true("прочий сбой остаётся CalledProcessError (ошибка одного клипа)",
               raised(lambda: cutter._run_download("https://youtu.be/x", "buf.mp4", 0, 60))
               is subprocess.CalledProcessError)
    subprocess.Popen = real_popen

    print("с cookies")
    with open(cookie_file, "w", encoding="utf-8") as f:
        f.write("# Netscape HTTP Cookie File\n")
    os.environ["PEAKCLIP_YTDLP_COOKIES"] = cookie_file
    cmd = config.yt_dlp_cmd("--version")
    check_true("yt_dlp_cmd добавляет --cookies",
               cmd[0] == config.YT_DLP and cmd[1:3] == ["--cookies", cookie_file] and cmd[-1] == "--version",
               repr(cmd))
    download = cutter._download_cmd("https://youtu.be/x", "buf.mp4", 0, 60)
    check_true("загрузка буфера идёт с cookies",
               download[1:3] == ["--cookies", cookie_file] and download[-1] == "https://youtu.be/x",
               repr(download[:4]))
    check_true("отказ при cookies говорит, что они устарели",
               "устарели" in (cutter.source_blocked_reason(BOT) or ""))

    print("загрузка по сохранённому JSON видео")
    os.environ["PEAKCLIP_YTDLP_COOKIES"] = missing_file
    cmd = cutter._download_cmd("https://youtu.be/x", "buf.mp4", 0, 60, info_json="/tmp/_ytinfo.json")
    check_true("с JSON — --load-info-json вместо ссылки",
               cmd[-2:] == ["--load-info-json", "/tmp/_ytinfo.json"] and "https://youtu.be/x" not in cmd,
               repr(cmd[-3:]))

    seen = []

    def popen_json_fails(cmd, *a, **kw):
        seen.append("json" if "--load-info-json" in cmd else "url")
        proc = FakeProc("ERROR: HTTP Error 403: Forbidden")
        if seen[-1] == "url":
            proc.returncode = 0
        return proc

    subprocess.Popen = popen_json_fails
    check_true("JSON протух — одна попытка по ссылке, и она проходит",
               raised(lambda: cutter._run_download("https://youtu.be/x", "buf.mp4", 0, 60,
                                                   info_json="/tmp/_ytinfo.json")) is None
               and seen == ["json", "url"], repr(seen))
    seen.clear()
    subprocess.Popen = lambda cmd, *a, **kw: (seen.append("x"), FakeProc(BOT))[1]
    check_true("отказ площадки по JSON не повторяется по ссылке",
               raised(lambda: cutter._run_download("https://youtu.be/x", "buf.mp4", 0, 60,
                                                   info_json="/tmp/_ytinfo.json"))
               is cutter.SourceBlocked and seen == ["x"], repr(seen))
    subprocess.Popen = real_popen

    print("IPv6 по переменной")
    os.environ.pop("PEAKCLIP_YTDLP_FORCE_IPV6", None)
    check_true("без переменной — без --force-ipv6",
               "--force-ipv6" not in config.yt_dlp_cmd("--version"))
    os.environ["PEAKCLIP_YTDLP_FORCE_IPV6"] = "1"
    cmd = cutter._download_cmd("https://youtu.be/x", "buf.mp4", 0, 60)
    check_true("с переменной — загрузка буфера идёт с --force-ipv6",
               "--force-ipv6" in cmd and cmd[-1] == "https://youtu.be/x", repr(cmd[:4]))
    os.environ["PEAKCLIP_YTDLP_FORCE_IPV6"] = "0"
    check_true("PEAKCLIP_YTDLP_FORCE_IPV6=0 выключает",
               "--force-ipv6" not in config.yt_dlp_cmd("--version"))
    os.environ.pop("PEAKCLIP_YTDLP_FORCE_IPV6", None)

    print("журнал упавшей загрузки")
    tail = cutter._stderr_tail("Input #0, mov from 'https://rr1.googlevideo.com/x?sig=1':\n"
                               "frame= 10 fps=1\rframe= 20 fps=2\nERROR: fragment 3 not found\n")
    check_true("без прогресса ffmpeg и подписанных ссылок",
               tail == "ERROR: fragment 3 not found", repr(tail))
finally:
    subprocess.Popen = real_popen
    os.environ.pop("PEAKCLIP_YTDLP_COOKIES", None)
    os.environ.pop("PEAKCLIP_YTDLP_FORCE_IPV6", None)

print()
if failures:
    print(f"{len(failures)} FAILED: {', '.join(failures)}")
    sys.exit(1)
print("all checks passed")
