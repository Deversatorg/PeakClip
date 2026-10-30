"""Движок снятия эталонов ответов API.

Контракт — docs/superpowers/plans/legacy-migration/40-api-responses.md, §5.
Здесь нет ни одного маршрута: только то, что у всех одинаково, — реестр
сценариев, нормализация, формат файла и index.json. Маршруты добавляются
сценариями в соседних модулях пакета (`clips.py` и следующие): сценарий делает
один настоящий запрос и возвращает ответ, остальное движок берёт из самого
ответа (`response.request` — что было отправлено).

Нормализация (§5.5) нужна, чтобы повторный запуск давал те же байты:
идентификаторы, время, ссылки и секреты заменяются на метки. Метки с номером
(`<uuid:1>`) нумеруются в пределах одного файла по порядку появления: путь,
запрос, заголовки и тело запроса, затем заголовки и тело ответа.
"""
import hashlib
import json
import os
import re
from dataclasses import dataclass
from urllib.parse import parse_qsl

# --- реестры: их наполняют модули-сценарии -----------------------------------

SCENARIOS = []    # Scenario
SKIPPED = []      # сценарий, который не снимается, с причиной
EXCEPTIONS = []   # маршрут, у которого эталона не будет, с причиной


@dataclass
class Scenario:
    route: str        # "DELETE /api/jobs/{job_id}/clips/{key}" — как в коде приложения
    name: str         # "ok", "run_active", ...
    status: int       # ожидаемый статус: расхождение — ошибка снятия, а не молчаливый файл
    code: object      # ожидаемый код отказа (detail.code или строка detail); None — не проверять
    area: str         # подкаталог эталонов: clips, auth, runs, ...
    source: str       # m | p | synthetic
    notes: str
    run: object       # run(world) -> httpx.Response
    sha: str | None = None  # если сценарий появился после общей базы каталога


def scenario(route, name, status, *, area, code=None, source="m", notes="", sha=None):
    """Зарегистрировать сценарий. Функция получает мир (`world.World`) и
    возвращает ответ TestClient — тот самый, что станет эталоном."""
    def register(function):
        key = (source, route, name)
        if any((s.source, s.route, s.name) == key for s in SCENARIOS):
            raise ValueError(f"сценарий уже есть: {key}")
        SCENARIOS.append(Scenario(route, name, status, code, area, source, notes, function, sha))
        return function
    return register


def skipped(route, name, reason, source="m"):
    """Сценарий, который из сервисного режима не снять, — в index.json, с причиной."""
    SKIPPED.append({"route": route, "scenario": name, "source": source, "reason": reason})


def exception(routes, reason, source="m"):
    """Маршрут без эталона: `"GET,HEAD /docs"`. Причина обязательна."""
    methods, path = routes.split(" ", 1)
    for method in methods.split(","):
        EXCEPTIONS.append({"route": f"{method} {path}", "method": method, "path": path,
                           "source": source, "reason": reason})


# --- нормализация --------------------------------------------------------------

UUID_RE = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
TS_RE = re.compile(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?")
CACHE_BUST_RE = re.compile(r"([?&]t=)\d+")
EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
SIGNED_RE = re.compile(r"X-Amz-Signature=|[?&]signature=", re.IGNORECASE)
SECRET_KEYS = frozenset({"password", "current_password", "new_password", "token",
                         "invite_token", "authorization", "cookie"})


@dataclass(frozen=True)
class Volatile:
    """Значение, которое меняется от запуска к запуску, но по форме узнаётся.

    `pattern` должен совпасть со всей строкой, `keys` — значение лежит под
    одним из этих ключей, `under` — и где-то внутри ключа с этим именем."""
    name: str
    pattern: str
    keys: tuple = ()
    under: str = ""
    what: str = ""


VOLATILE = []


def volatile(name, pattern, *, keys=(), under="", what=""):
    """Добавить правило нормализации (из модуля-сценария, где это значение встречается)."""
    VOLATILE.append(Volatile(name, pattern, tuple(keys), under, what))


# Описание замен для index.json (§5.5: «таблица замен сохраняется в index.json»).
BUILTIN_REPLACEMENTS = [
    {"name": "uuid", "placeholder": "<uuid:N>",
     "what": "UUID в любом месте строки; N — по порядку появления в файле"},
    {"name": "ts", "placeholder": "<ts>",
     "what": "время ISO 8601 и числовой параметр t= в ссылках на файлы"},
    {"name": "signed-url", "placeholder": "<signed-url>",
     "what": "подписанная ссылка хранилища (в ней подпись и срок)"},
    {"name": "redacted", "placeholder": "<redacted>",
     "what": "значение cookie, пароли, токены, e-mail"},
]


class Normalizer:
    """Замены для одного файла. Номера меток общие для всех его частей."""

    def __init__(self):
        self.seen = {}

    def label(self, name, value):
        table = self.seen.setdefault(name, {})
        return f"<{name}:{table.setdefault(value, len(table) + 1)}>"

    def text(self, value, key=None, under=()):
        if key is not None and str(key).lower() in SECRET_KEYS and value:
            return "<redacted>"
        for rule in VOLATILE:
            if ((not rule.keys or key in rule.keys) and (not rule.under or rule.under in under)
                    and re.fullmatch(rule.pattern, value)):
                return self.label(rule.name, value)
        if SIGNED_RE.search(value):
            return "<signed-url>"
        value = EMAIL_RE.sub("<redacted>", value)
        value = UUID_RE.sub(lambda m: self.label("uuid", m.group(0).lower()), value)
        value = CACHE_BUST_RE.sub(r"\1<ts>", value)
        return TS_RE.sub("<ts>", value)

    def walk(self, value, key=None, under=()):
        if isinstance(value, dict):
            inner = under + (key,) if key is not None else under
            return {self.text(k): self.walk(v, k, inner) for k, v in value.items()}
        if isinstance(value, list):
            return [self.walk(item, key, under) for item in value]
        if isinstance(value, str):
            return self.text(value, key, under)
        return value


# --- один эталон ------------------------------------------------------------------

RESPONSE_HEADERS = ("content-type", "cache-control", "location", "retry-after", "etag",
                    "content-disposition", "x-content-type-options")
# Заголовки клиента, которые ничего не говорят о запросе.
REQUEST_NOISE = frozenset({"host", "user-agent", "accept", "accept-encoding", "connection",
                           "content-length"})


def split_route(route):
    method, path = route.split(" ", 1)
    return method, path


def path_tail(path):
    """`runs.run_id.pin` — путь без /api/, скобки убраны, «/» заменён на «.» (§5.5)."""
    tail = path[len("/api/"):] if path.startswith("/api/") else path.lstrip("/")
    return re.sub(r"\{(\w+)(?::\w+)?\}", r"\1", tail).replace("/", ".")


def file_stem(method, path, scenario_name):
    """`put__runs.run_id.pin__ok` — имя по §5.5: метод, путь, сценарий."""
    return f"{method.lower()}__{path_tail(path)}__{scenario_name}"


def error_code(response):
    """Код отказа: detail.code у объекта, сама строка detail у строки, иначе None."""
    try:
        detail = response.json().get("detail")
    except (ValueError, AttributeError):
        return None
    if isinstance(detail, dict):
        return detail.get("code")
    return detail if isinstance(detail, str) else None


def classify(response):
    kind_by_type = response.headers.get("content-type", "")
    if 300 <= response.status_code < 400 and "location" in response.headers:
        return "redirect"
    if not response.content:
        return "empty"
    if "json" in kind_by_type:
        return "json"
    return "text" if kind_by_type.startswith("text/") else "binary"


def _request_part(request, norm):
    query = dict(parse_qsl(request.url.query.decode()))
    path = norm.text(request.url.path)
    query = norm.walk(query)
    headers = {}
    for name, value in request.headers.items():
        name = name.lower()
        if name in REQUEST_NOISE:
            continue
        if name == "cookie":
            # В файл — только имена кук: значение сессии — секрет.
            headers[name] = "; ".join(f"{part.split('=', 1)[0].strip()}=<redacted>"
                                      for part in value.split(";") if part.strip())
            continue
        headers[name] = norm.text(value, name)
    body = None
    if request.content:
        try:
            body = norm.walk(json.loads(request.content))
        except ValueError:
            body = {"raw_size": len(request.content)}
    return {"method": request.method, "path": path, "query": query, "headers": headers, "body": body}


def _response_part(response, kind, norm):
    headers = {}
    for name in RESPONSE_HEADERS:
        if name in response.headers:
            headers[name] = norm.text(response.headers[name], name)
    cookies = [item.split("=", 1)[0] for item in response.headers.get_list("set-cookie")]
    if cookies:
        headers["set-cookie"] = cookies   # только имена: значение — секрет
    part = {"status": response.status_code, "headers": headers, "body": None}
    if kind == "json":
        part["body"] = norm.walk(response.json())
    elif kind == "text":
        part["body"] = norm.text(response.text)
    elif kind == "binary":
        part["bodyInfo"] = {"size": len(response.content),
                            "sha256": hashlib.sha256(response.content).hexdigest()}
    return part


def make_fixture(sc, response, *, sha, captured_at):
    """(имя файла без каталога, содержимое, запись для index.json) одного сценария."""
    method, template = split_route(sc.route)
    norm = Normalizer()
    request = _request_part(response.request, norm)
    kind = classify(response)
    reply = _response_part(response, kind, norm)
    stem = file_stem(method, template, sc.name)
    fixture_id = f"{sc.source}.{sc.area}.{stem}"
    content = {
        "meta": {"id": fixture_id, "source": sc.source, "sha": sha, "route": sc.route,
                 "scenario": sc.name, "capturedAt": captured_at, "notes": sc.notes},
        "request": request,
        "response": reply,
    }
    path = f"{sc.source}/{sc.area}/{stem}.json"
    record = {"id": fixture_id, "file": path, "route": sc.route, "method": method,
              "path": request["path"], "scenario": sc.name, "status": response.status_code,
              "source": sc.source, "kind": kind, "notes": sc.notes}
    return path, content, record


# --- запуск ---------------------------------------------------------------------------

class Mismatch(Exception):
    """Сервер ответил не так, как заявлено в сценарии: эталон не пишется."""


def execute(sc, world, *, sha, captured_at):
    """Выполнить сценарий на чистом состоянии и снять эталон."""
    world.reset()
    try:
        response = sc.run(world)
        code = error_code(response)
        if response.status_code != sc.status or (sc.code is not None and code != sc.code):
            raise Mismatch(f"ждали {sc.status} {sc.code!r}, пришло {response.status_code} "
                           f"{code!r}: {response.text[:300]}")
        return make_fixture(sc, response, sha=sc.sha or sha, captured_at=captured_at)
    finally:
        world.reset()


# --- файлы -------------------------------------------------------------------------------

def dump(obj):
    return json.dumps(obj, ensure_ascii=False, indent=2) + "\n"


def dump_index(index):
    """Записи index.json — по одной на строку: манифест читается и сверяется глазами."""
    parts = []
    for key, value in index.items():
        if isinstance(value, list) and value and isinstance(value[0], dict):
            rows = ",\n".join("    " + json.dumps(item, ensure_ascii=False) for item in value)
            parts.append(f'  {json.dumps(key)}: [\n{rows}\n  ]')
        else:
            text = json.dumps(value, ensure_ascii=False, indent=2).replace("\n", "\n  ")
            parts.append(f"  {json.dumps(key)}: {text}")
    return "{\n" + ",\n".join(parts) + "\n}\n"


def _without_time(obj):
    """Содержимое без времени снятия: по нему решают, менять ли файл."""
    if not isinstance(obj, dict):
        return obj
    clean = json.loads(json.dumps(obj))
    if isinstance(clean.get("meta"), dict):
        clean["meta"].pop("capturedAt", None)
    for entry in (clean.get("generated") or {}).values():
        if isinstance(entry, dict):
            entry.pop("capturedAt", None)
    return clean


def settle(old_text, new_obj, dumper=dump):
    """Текст файла. Если с прошлого снятия не изменилось ничего, кроме времени, —
    прежний, байт в байт: повторный запуск не пачкает git."""
    if old_text is not None:
        try:
            old = json.loads(old_text)
        except ValueError:
            old = None
        if old is not None and _without_time(old) == _without_time(new_obj):
            return old_text
    return dumper(new_obj)


def read_text(path):
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8", newline="") as handle:
        return handle.read()


def write_text(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


def list_fixture_files(root, source):
    base = os.path.join(root, source)
    found = []
    for folder, _dirs, names in os.walk(base):
        for name in names:
            if name.endswith(".json"):
                found.append(os.path.relpath(os.path.join(folder, name), root).replace(os.sep, "/"))
    return sorted(found)
