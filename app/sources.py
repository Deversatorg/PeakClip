"""Откуда сервису можно брать видео (8.1 плана).

Здесь была настоящая дыра, и стоит объяснить её целиком, потому что выглядела
она как работающая проверка. Было так:

    if platform == "youtube":
        return bool(re.search(r"(youtube\\.com|youtu\\.be)", url, re.I))
    return bool(re.search(r"videos/\\d+", url))

Это проверка не адреса, а формы строки. Её проходят, например:

    https://evil.example/videos/1          — есть «videos/<цифры>»
    https://evil.example/?ref=youtube.com  — есть «youtube.com»
    https://twitch.tv@evil.example/videos/1 — хост тут evil.example

После проверки по такому адресу идёт `yt-dlp` — от имени сервера, из его сети.
Пока сервис был локальным, ссылку вводил его владелец, и это ничего не
значило. С того момента, как ссылку вводит посторонний, это способ заставить
чужую машину постучаться куда угодно, включая её собственную внутреннюю сеть.

Поэтому адрес теперь разбирается, а не сопоставляется с образцом:

    1. схема — только http или https (http переписывается на https);
    2. в адресе нет логина с паролем (`user@host` — классический обход
       проверки по подстроке);
    3. хост совпадает со списком **точно**, а не входит в него подстрокой;
    4. и только после этого — проверка вида пути (`videos/<цифры>` у Twitch,
       `watch?v=…` и родня у YouTube);
    5. из адреса вычищается всё лишнее: чужие параметры слежения, ссылки
       внутри ссылки, якорь. В журнал и в базу уезжает то, что нужно для
       работы, и ничего сверх.

Чего этот модуль **не** закрывает: перенаправление. Список хостов проверяет
первый адрес, а `yt-dlp` пойдёт туда, куда его перенаправят. Это лечится не
здесь, а правилами исходящего трафика воркера (см. docs/DEPLOY.md и 8.1).
"""
import re
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

# Точный список. Не «домен и все поддомены»: у Twitch и YouTube поддоменов
# много, и каждый из них — отдельное обещание, которое здесь незачем давать.
# Нужен новый адрес — он добавляется строкой, и это видно в diff.
ALLOWED_HOSTS = {
    "twitch": (
        "twitch.tv", "www.twitch.tv", "m.twitch.tv",
    ),
    "youtube": (
        "youtube.com", "www.youtube.com", "m.youtube.com",
        "music.youtube.com", "youtu.be", "www.youtu.be",
    ),
    "kick": ("kick.com", "www.kick.com"),
    # Готовый Twitch Clip — отдельный вид источника, а не ещё одна форма
    # «twitch»: запись по номеру и клип режутся по-разному, и ссылка на клип
    # в режиме поиска моментов должна отбиваться, а не тихо уходить в скан.
    "twitch_clip": (
        "twitch.tv", "www.twitch.tv", "m.twitch.tv", "clips.twitch.tv",
    ),
}

# Slug клипа: «AdjectiveNounName-AbCdEf123_xyz». Ограничение длины — чтобы в
# путь и в базу не уехала простыня.
TWITCH_CLIP_SLUG = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,99}")

# Параметры, которые имеют смысл для нас. Всё остальное отбрасывается: метки
# кампаний, идентификаторы сессий площадки и прочий хвост, который иначе
# осел бы в базе и в журнале (6.9 плана про то же).
KEEP_QUERY = {"v", "t", "list", "index"}

TWITCH_HINT = ("Ссылка не похожа на Twitch VOD (нужен адрес вида "
               "twitch.tv/videos/12345)")
YOUTUBE_HINT = ("Ссылка не похожа на YouTube (нужен адрес вида "
                "youtube.com/watch?v=... или youtu.be/...)")
KICK_HINT = ("Нужна ссылка на завершённую запись Kick вида "
             "kick.com/канал/videos/xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx. "
             "Канал, текущий эфир и готовый Kick Clip не подходят")
TWITCH_CLIP_HINT = ("Нужна ссылка на Twitch Clip вида "
                    "twitch.tv/канал/clip/... или clips.twitch.tv/...")


class SourceError(ValueError):
    """Ссылку брать нельзя. Текст — для человека, он уйдёт в ответ 400."""


def hint(platform: str) -> str:
    return {"youtube": YOUTUBE_HINT, "kick": KICK_HINT,
            "twitch_clip": TWITCH_CLIP_HINT}.get(platform, TWITCH_HINT)


def normalize(url: str, platform: str) -> str:
    """Проверенный и очищенный адрес — или SourceError с объяснением.

    Возвращает именно новый адрес, а не «да/нет»: дальше по коду должен идти
    разобранный адрес, а не исходная строка. Иначе проверка и использование
    расходятся — классический способ обойти любую проверку.
    """
    parsed, host = _parse_url(url, platform, hint(platform))
    path = parsed.path
    query = [(key, value) for key, value in parse_qsl(parsed.query, keep_blank_values=False)
             if platform in ("twitch", "youtube") and key in KEEP_QUERY]
    if not _path_fits(host, path, dict(query), platform):
        raise SourceError(hint(platform))
    if platform == "twitch_clip":
        # Одна каноническая форма на клип, какой бы из адресов ни прислали:
        # по ней клип узнаётся в истории и кэше, и yt-dlp её понимает.
        return f"https://clips.twitch.tv/{twitch_clip_slug(path, host)}"

    # Схема всегда https: хост из списка, и отдавать его по открытому каналу
    # незачем. Якорь отбрасывается — он живёт только в браузере.
    return urlunparse(("https", host, path, "", urlencode(query), ""))


STREAM_HINT = ("Нужна ссылка на канал Twitch или Kick, например "
               "twitch.tv/имя_канала или kick.com/имя_канала.")
_STREAM_RESERVED = frozenset("""
about account admin api browse categories channel clip clips community dashboard
directory discover downloads drops embed events following friends help home
inventory jobs legal login logout moderation moderator music p partners payment
privacy products search settings signup store subscriptions support terms turbo
videos wallet watch
""".split())
_STREAM_PATHS = {"twitch": r"/([A-Za-z0-9_]{4,25})/?",
                 "kick": r"/([A-Za-z0-9_-]{1,50})/?"}


def normalize_stream(url: str, platform: str) -> str:
    """Canonical public channel URL for live capture."""
    if platform not in _STREAM_PATHS:
        raise SourceError(STREAM_HINT)
    parsed, _ = _parse_url(url, platform, STREAM_HINT)
    match = re.fullmatch(_STREAM_PATHS[platform], parsed.path)
    if (parsed.username is not None or parsed.password is not None or parsed.params
            or not match or match[1].lower() in _STREAM_RESERVED):
        raise SourceError(STREAM_HINT)
    host = "www.twitch.tv" if platform == "twitch" else "kick.com"
    return f"https://{host}/{match[1].lower()}"


def _parse_url(url, platform, error):
    raw = (url or "").strip()
    if not raw:
        raise SourceError(error)
    # Адрес без схемы — «twitch.tv/videos/123», «www.youtube.com/watch?v=…»:
    # так его часто копируют, и ровно так он написан в подсказке формы. Раньше
    # такой отбивался словами «нужен адрес вида twitch.tv/videos/12345».
    # Схема дописывается только к строке, начинающейся с хоста из списка, —
    # дальше хост и путь проверяются как обычно.
    head = raw.split("/", 1)[0].lower()
    if "://" not in raw and head in ALLOWED_HOSTS.get(platform, ()):
        raw = "https://" + raw
    try:
        parsed = urlparse(raw)
    except ValueError:
        raise SourceError(error) from None

    if parsed.scheme.lower() not in ("http", "https"):
        # Сюда попадают file:, data:, gopher: и прочее, чем такие проверки
        # обходят чаще всего.
        raise SourceError(error)
    if parsed.username or parsed.password:
        raise SourceError(error)

    host = (parsed.hostname or "").lower().rstrip(".")
    if host not in ALLOWED_HOSTS.get(platform, ()):
        raise SourceError(error)
    # Нестандартный порт у площадки — признак того, что адрес ведёт не туда,
    # куда написано.
    try:
        port = parsed.port
    except ValueError:
        # urllib.parse проверяет номер порта лениво: неверная строка или
        # число > 65535 не должны превращать пользовательский ввод в HTTP 500.
        raise SourceError(error) from None
    if port not in (None, 80, 443):
        raise SourceError(error)

    return parsed, host


def _path_fits(host, path, query, platform):
    parts = [item for item in path.split("/") if item]
    if platform == "twitch":
        # Единственная форма, которую умеет пайплайн: запись по номеру.
        return len(parts) == 2 and parts[0] == "videos" and parts[1].isdigit()
    if platform == "twitch_clip":
        return twitch_clip_slug(path, host) is not None
    if platform == "kick":
        return re.fullmatch(
            r"/[A-Za-z0-9_-]{1,80}/videos/"
            r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}/?",
            path,
        ) is not None
    if platform != "youtube":
        return False
    if host in ("youtu.be", "www.youtu.be"):
        return len(parts) == 1 and _looks_like_video_id(parts[0])
    if not parts:
        return False
    if parts[0] == "watch":
        return _looks_like_video_id(query.get("v", ""))
    # shorts/<id>, live/<id>, embed/<id> — те же формы, что понимает
    # extract_vod_id в utils.py.
    return len(parts) == 2 and parts[0] in ("shorts", "live", "embed") \
        and _looks_like_video_id(parts[1])


def twitch_clip_slug(path, host):
    """Slug клипа из пути или None.

    Формы, которые даёт сам Twitch: «Поделиться» на сайте —
    twitch.tv/<канал>/clip/<slug>, мобильная — m.twitch.tv/clip/<slug>,
    старая короткая — clips.twitch.tv/<slug>.
    """
    parts = [item for item in path.split("/") if item]
    if host == "clips.twitch.tv":
        slug = parts[0] if len(parts) == 1 else None
    elif len(parts) == 3 and parts[1] == "clip":
        slug = parts[2]
    elif len(parts) == 2 and parts[0] == "clip":
        slug = parts[1]
    else:
        slug = None
    if not slug or slug.lower() == "embed" or not TWITCH_CLIP_SLUG.fullmatch(slug):
        return None
    return slug


def _looks_like_video_id(value):
    if not value or len(value) > 24:
        return False
    return all(char.isalnum() or char in "-_" for char in value)


def is_allowed(url: str, platform: str) -> bool:
    """Годится ли ссылка. Для мест, где нужен ответ, а не разобранный адрес."""
    try:
        normalize(url, platform)
        return True
    except SourceError:
        return False
