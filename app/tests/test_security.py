"""Безопасность к открытию: ссылки, границы, что видно постороннему (этап 8).

    py tests/test_security.py

Большая часть проверок — без базы: разбор ссылок, настройка контейнера и
прокси. То, что требует аккаунтов (кому что показывает `/api/health`),
идёт на своей базе и пропускается без `PEAKCLIP_DATABASE_URL`.

Главная часть — первая. Прежняя проверка ссылки искала подстроку, и её
проходили адреса вроде `https://evil.example/videos/1`, после чего сервер сам
шёл по ним из своей сети. Такие случаи здесь перечислены поимённо: они
должны отбиваться, а обычные ссылки — работать.
"""
import ipaddress
import os
import re
import sys
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
from threading import Event, Lock
from unittest.mock import MagicMock, patch

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.dirname(HERE)
sys.path.insert(0, APP)
sys.path.insert(0, os.path.join(APP, "src"))

import config  # noqa: F401,E402 — UTF-8 в консоли Windows
import sources  # noqa: E402

failures = []


def check(condition, message):
    if not condition:
        failures.append(message)


# --- ссылки на видео (8.1) ---------------------------------------------------

# Каждый случай — способ, которым обходили прежнюю проверку. Комментарий
# объясняет чем, потому что без него строка выглядит случайной.
REJECTED = [
    # Есть подстрока «videos/<цифры>» — и этого прежней проверке хватало.
    ("https://evil.example/videos/1", "twitch"),
    # Есть подстрока «youtube.com», но в параметре, а не в адресе.
    ("https://evil.example/?ref=youtube.com", "youtube"),
    # Хост здесь evil.example: всё до @ — это логин, а не адрес.
    ("https://twitch.tv@evil.example/videos/1", "twitch"),
    # Внутренний адрес самой машины: то, ради чего такие обходы и ищут.
    ("http://127.0.0.1:8420/videos/1", "twitch"),
    ("http://169.254.169.254/videos/1", "twitch"),
    ("http://[::1]/videos/1", "twitch"),
    # Чужой домен, оканчивающийся на имя разрешённого.
    ("https://twitch.tv.evil.example/videos/1", "twitch"),
    ("https://notyoutube.com/watch?v=dQw4w9WgXcQ", "youtube"),
    # Схема, по которой ходить вообще нельзя.
    ("file:///etc/passwd", "twitch"),
    ("gopher://twitch.tv/videos/1", "twitch"),
    # Нестандартный порт у площадки — признак, что адрес ведёт не туда.
    ("https://twitch.tv:8080/videos/1", "twitch"),
    # urlparse откладывает проверку порта до обращения к parsed.port.
    ("https://twitch.tv:invalid/videos/1", "twitch"),
    ("https://twitch.tv:99999/videos/1", "twitch"),
    # Путь не той формы: это канал, а не запись.
    ("https://www.twitch.tv/somestreamer", "twitch"),
    ("https://www.youtube.com/watch?v=../../etc", "youtube"),
    ("", "twitch"),
    # Адрес без схемы получает https только с хостом из списка в начале.
    ("evil.example/videos/1", "twitch"),
    ("twitch.tv@evil.example/videos/1", "twitch"),
    ("twitch.tv:8080/videos/1", "twitch"),
    ("//twitch.tv/videos/1", "twitch"),
    ("javascript:alert(1)", "twitch"),
]

for url, platform in REJECTED:
    try:
        got = sources.normalize(url, platform)
        failures.append(f"пропущена ссылка {url!r} ({platform}) → {got!r}")
    except sources.SourceError:
        pass

ACCEPTED = {
    ("https://www.twitch.tv/videos/2859763958", "twitch"):
        "https://www.twitch.tv/videos/2859763958",
    # Метка времени нужна, схема поднимается до https.
    ("http://m.twitch.tv/videos/123?t=1h2m3s", "twitch"):
        "https://m.twitch.tv/videos/123?t=1h2m3s",
    # Чужие метки слежения отбрасываются: им незачем оседать в базе и журнале.
    ("https://youtu.be/dQw4w9WgXcQ?si=abc123", "youtube"):
        "https://youtu.be/dQw4w9WgXcQ",
    ("https://www.youtube.com/watch?v=dQw4w9WgXcQ&utm_source=spam", "youtube"):
        "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
    ("https://youtube.com/shorts/abc123DEF45", "youtube"):
        "https://youtube.com/shorts/abc123DEF45",
    # Без схемы — так ссылку часто копируют и так она написана в подсказке
    # формы. Раньше такая отбивалась «нужен адрес вида twitch.tv/videos/…».
    ("twitch.tv/videos/123", "twitch"): "https://twitch.tv/videos/123",
    ("www.youtube.com/watch?v=dQw4w9WgXcQ&si=x", "youtube"):
        "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
}

for (url, platform), expected in ACCEPTED.items():
    try:
        got = sources.normalize(url, platform)
        check(got == expected, f"{url!r} → {got!r}, ожидалось {expected!r}")
    except sources.SourceError as exc:
        failures.append(f"отбита обычная ссылка {url!r}: {exc}")

# Проверка и использование не должны расходиться: маршруты обязаны брать
# разобранный адрес, а не исходную строку. Иначе проверка теряет смысл —
# именно так такие обходы и работают.
routes = open(os.path.join(APP, "api", "routers", "public.py"), encoding="utf-8").read()
check("sources.normalize(req.url" in routes,
      "запуск прогона не заменяет ссылку разобранной")
runner = open(os.path.join(APP, "jobs", "runner.py"), encoding="utf-8").read()
check("sources.normalize(" in runner,
      "воркер не перепроверяет ссылку перед тем, как по ней пойти")


# --- потолки скачивания (8.1) ------------------------------------------------

cutter_src = open(os.path.join(APP, "src", "cutter.py"), encoding="utf-8").read()
check("--max-filesize" in cutter_src, "у скачивания нет потолка размера")
check("--socket-timeout" in cutter_src, "у скачивания нет таймаута сети")


# --- границы процесса (8.2) --------------------------------------------------

dockerfile = open(os.path.join(APP, "Dockerfile"), encoding="utf-8").read()
check("\nUSER " in dockerfile, "контейнер работает от root")
check("useradd" in dockerfile, "в образе не заведён отдельный пользователь")

compose = open(os.path.join(APP, "docker-compose.prod.yml"), encoding="utf-8").read()
check("PEAKCLIP_WORKER_MEMORY" in compose, "у воркера нет потолка памяти")
check("PEAKCLIP_WORKER_CPUS" in compose, "у воркера нет потолка по процессору")

# Подсеть стека и подсеть в правилах исходящего трафика — это одно и то же
# число в двух файлах. Разъехались — правило перестаёт защищать и молчит об
# этом: трафик просто пойдёт мимо него.
guard = open(os.path.join(APP, "scripts", "net", "egress-guard.sh"), encoding="utf-8").read()
subnet = ""
for line in guard.splitlines():
    if line.startswith("SUBNET="):
        subnet = line.split("=", 1)[1].strip().strip('"')
check(bool(subnet), "в правилах исходящего трафика не задана подсеть")
check(subnet and subnet in compose,
      f"подсеть {subnet!r} из egress-guard.sh не совпадает с docker-compose.prod.yml")
for blocked in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16",
                "127.0.0.0/8", "169.254.0.0/16", "100.64.0.0/10"):
    check(blocked in guard, f"внутренняя сеть {blocked} не закрыта воркеру")
check("bridge-nf-call-iptables" in guard and '!= "1"' in guard,
      "фильтрация между контейнерами не проверяет br_netfilter на хосте")
check('iptables -I "$HOST_CHAIN" 1 -s "$SUBNET" -m addrtype --dst-type LOCAL -j DROP' in guard,
      "контейнер может обратиться к публичному IP самого хоста")
check('iptables -I "$CHAIN" 1 -s "$SUBNET" -d "$SUBNET" -j RETURN' not in guard,
      "широкое разрешение всей сети обходит запрет приватных адресов")
check(re.search(r"enable_ipv6:\s*false", compose) is not None,
      "IPv4-фильтр нельзя использовать при включённом IPv6 на сети стека")
static_ips = set(re.findall(r"ipv4_address:\s*([0-9.]+)", compose))
expected_ips = {
    "api": "172.31.240.10", "postgres": "172.31.240.11",
    "redis": "172.31.240.12", "grafana": "172.31.240.13",
    "prometheus": "172.31.240.14", "node-exporter": "172.31.240.15",
    "gpu-exporter": "172.31.240.16", "minio": "172.31.240.17",
    "caddy": "172.31.240.18", "worker": "172.31.240.19",
    "render-worker": "172.31.240.20", "cleaner": "172.31.240.21",
    "migrate": "172.31.240.22", "backup": "172.31.240.23",
    "publisher": "172.31.240.24", "stream-watcher": "172.31.240.25",
}
service_section = compose.split("\nservices:\n", 1)[1].split("\nnetworks:\n", 1)[0]
service_blocks = re.split(r"(?m)^  ([a-z][a-z-]*):\s*$", service_section)
service_ips = {}
for index in range(1, len(service_blocks), 2):
    address = re.search(r"ipv4_address:\s*([0-9.]+)", service_blocks[index + 1])
    if address:
        service_ips[service_blocks[index]] = address.group(1)
check(service_ips == expected_ips,
      f"статические адреса контейнеров разошлись с сетевой политикой: {service_ips!r}")
api_block = service_blocks[service_blocks.index("api") + 1]
proxy_allow = re.search(r'"--forwarded-allow-ips",\s*"([^"]+)"', api_block)
check(proxy_allow is not None and proxy_allow.group(1) == service_ips.get("caddy"),
      "API должен доверять proxy-заголовкам только от фиксированного IP Caddy")
permit_block = re.search(r'^PERMITS="(.*?)"', guard, re.MULTILINE | re.DOTALL)
permits = permit_block.group(1).split() if permit_block else []
check(bool(permits), "для служебных соединений нужны точные исключения")
watcher_ip = expected_ips["stream-watcher"]
check({entry for entry in permits if entry.startswith(f"{watcher_ip}:")} == {
    f'{watcher_ip}:{expected_ips["postgres"]}:5432',
    f'{watcher_ip}:{expected_ips["redis"]}:6379',
}, "исключения watcher во внутреннюю сеть должны разрешать только Postgres и Redis")
for entry in permits:
    parts = entry.split(":")
    check(len(parts) == 3, f"исключение {entry!r} должно задавать источник, цель и порт")
    if len(parts) != 3:
        continue
    source, address, port = parts
    check(source in static_ips and address in static_ips
          and ipaddress.ip_address(source) in ipaddress.ip_network(subnet)
          and ipaddress.ip_address(address) in ipaddress.ip_network(subnet)
          and port.isdigit(),
          f"исключение {entry!r} не привязано к двум статическим IP стека")
    check(not (source in {"172.31.240.10", "172.31.240.19", "172.31.240.20",
                              "172.31.240.24", watcher_ip}
               and address in {"172.31.240.10", "172.31.240.13", "172.31.240.14",
                               "172.31.240.15", "172.31.240.16"}),
          f"загрузчик из API/воркера может попасть на внутренний HTTP-порт: {entry!r}")
check("remove_legacy_permits" in guard,
      "старые широкие исключения не удаляются при обновлении правил")


# --- браузерная часть (8.3, 8.5) ---------------------------------------------

caddy = open(os.path.join(APP, "Caddyfile"), encoding="utf-8").read()
check("Content-Security-Policy" in caddy, "нет политики содержимого")
check("frame-ancestors 'none'" in caddy, "страницу можно вставить в чужую рамку")
check("object-src 'none'" in caddy, "не запрещены встраиваемые объекты")
# 'unsafe-inline' у скриптов обесценил бы всю политику: именно от подставленного
# скрипта она и защищает.
script_src = caddy.split("script-src", 1)[1].split(";", 1)[0] if "script-src" in caddy else ""
check("unsafe-inline" not in script_src, f"скриптам разрешено inline: {script_src!r}")
check("'wasm-unsafe-eval'" in script_src,
      "предпросмотр субтитров JASSUB заблокирован политикой CSP")
check("max_size" in caddy, "нет потолка размера запроса")
check("respond 404" in caddy, "метрики не закрыты снаружи")


# --- частота дорогих действий (8.5) ------------------------------------------

check('spend(request, user, "jobs"' in routes, "у запуска прогона нет счётчика частоты")
check('spend(request, user, "render"' in routes, "у перерисовки нет счётчика частоты")

from fastapi import HTTPException  # noqa: E402

from api import deps  # noqa: E402


class _FakeRequest:
    class client:
        host = "203.0.113.7"


too_many = None
for attempt in range(7):
    try:
        deps.spend(_FakeRequest(), None, f"test-limit-{os.getpid()}", 5, window_seconds=60)
    except HTTPException as exc:
        too_many = exc
        break
check(too_many is not None and too_many.status_code == 429,
      f"лимит не сработал после шести попыток при потолке в пять: {too_many}")
check(too_many is not None and too_many.headers.get("Retry-After") == "60",
      "лимитер не сообщил браузеру, сколько ждать до повтора")


# --- что сервис рассказывает постороннему (8.4) ------------------------------

if os.environ.get("PEAKCLIP_DATABASE_URL"):
    import uuid as uuid_mod

    from fastapi.testclient import TestClient
    from sqlalchemy import text as sql

    import app as webapp
    from auth import passwords, ratelimit, sessions
    from db import session_factory
    from models import User

    client = TestClient(webapp.app)

    # Гость: ни списка отсутствующих программ, ни причин словами, ни путей к
    # файлам модели и номеров записей, на которых её учили.
    guest = client.get("/api/health").json()
    for field in ("missing_tools", "asd_problems", "faces_status", "context"):
        check(field not in guest, f"гостю видно поле {field}")
    check("asr" in guest and "lab" in guest and "auth" in guest,
          "у гостя пропали поля, без которых форма запуска врёт про себя")
    check(set(guest.get("local_ml", {})) <= {"available", "reason"},
          f"гостю видно устройство модели: {guest.get('local_ml')}")

    model = client.get("/api/model/status").json()
    check(set(model) <= {"available", "reason"},
          f"гостю видно состояние ранкера целиком: {sorted(model)}")

    # Причина недоступности — без путей к файлам модели («Файл модели не
    # найден: /app/models/…»): путь — та же внутренняя кухня.
    import ml_inference
    real_status = ml_inference.LocalCandidateRanker.status
    ml_inference.LocalCandidateRanker.status = lambda self, *a, **k: {
        "available": False, "reason": "Файл модели не найден: /app/models/ranker/model.txt"}
    try:
        for answer in (client.get("/api/health").json()["local_ml"],
                       client.get("/api/model/status").json()):
            check("/app/" not in answer.get("reason", ""),
                  f"гостю виден путь к файлу модели: {answer.get('reason')}")
    finally:
        ml_inference.LocalCandidateRanker.status = real_status

    # Администратор: всё как раньше — иначе чинить установку нечем.
    with session_factory()() as db:
        admin = User(email=f"sec-{uuid_mod.uuid4().hex[:8]}@example.com",
                     password_hash=passwords.hash_password("check-this-pass"),
                     display_name="sec", role="admin",
                     email_verified_at=sessions.now())
        invited = User(email=f"invited-{uuid_mod.uuid4().hex[:8]}@example.com",
                       password_hash=passwords.hash_password("check-this-pass"),
                       display_name="invited", role="user",
                       email_verified_at=sessions.now())
        db.add(admin)
        db.add(invited)
        db.flush()
        token = sessions.create(db, admin, "test", None)
        invited_token = sessions.create(db, invited, "test", None)
        db.commit()
        admin_id = admin.id
        invited_id = invited.id

    client.cookies.set(sessions.COOKIE_NAME, token)
    seen = client.get("/api/health").json()
    for field in ("missing_tools", "asd_problems", "faces_status"):
        check(field in seen, f"администратору не видно поле {field}")
    full = client.get("/api/model/status").json()
    check("modes" in full or "reason" in full,
          "администратору не видно состояние ранкера")

    private_path = "/srv/private/models/pilot-ranker.joblib"
    missing_model = {"available": False,
                     "reason": f"Файл модели не найден: {private_path}",
                     "modes": {"early": {"feature_set": "media"}}}
    with patch("api.routers.public.LocalCandidateRanker.status",
               return_value=missing_model), \
         TestClient(webapp.app) as guest_browser, \
         TestClient(webapp.app) as invited_browser:
        invited_browser.cookies.set(sessions.COOKIE_NAME, invited_token)
        for actor, browser in (("гость", guest_browser),
                               ("приглашённый", invited_browser)):
            for route in ("/api/health", "/api/model/status"):
                answer = browser.get(route)
                check(answer.status_code == 200 and private_path not in answer.text,
                      f"{actor} увидел внутренний путь модели через {route}: {answer.text}")
        admin_status = client.get("/api/model/status")
        check(admin_status.status_code == 200 and private_path in admin_status.text,
              "администратор потерял подробную диагностику модели")
        with patch("utils.get_vod_info", return_value=("synthetic VOD", 3600)), \
             patch("jobs.queue.available", return_value=True), \
             patch("local_ml_output.ready_model", side_effect=ValueError(missing_model["reason"])):
            refused = invited_browser.post("/api/jobs", json={
                "url": "https://www.twitch.tv/videos/123", "platform": "twitch",
                "mode": "highlights", "reranker": "local_ml", "top": 1,
                "candidate_count": 5, "resolution": "720p",
            })
            check(refused.status_code == 503 and private_path not in refused.text,
                  f"отказ запуска раскрыл путь модели приглашённому: {refused.status_code} {refused.text}")

    # Старые версии хранятся в общей SQLite без владельца. Ни приглашённый,
    # ни администратор не должны читать/менять их через продуктовые маршруты.
    legacy = MagicMock()
    legacy.review_session.return_value = None
    legacy.run_candidates.return_value = [{"candidate_id": "c1"}]
    legacy.clip_versions.return_value = [{"version_id": "v1", "private": "recipe"}]
    legacy.clip_rating_history.return_value = [{"relevance": 3}]
    versions = "/api/runs/r1/candidates/c1/versions"
    ratings = f"{versions}/v1/ratings"
    with patch("api.state._store", legacy), TestClient(webapp.app) as peer:
        peer.cookies.set(sessions.COOKIE_NAME, invited_token)
        for actor, browser in (("администратор", client), ("приглашённый", peer)):
            for method, path, kwargs in (("get", versions, {}),
                                         ("get", ratings, {}),
                                         ("post", ratings, {"json": {"relevance": 2}})):
                response = getattr(browser, method)(path, **kwargs)
                check(response.status_code == 404,
                      f"{actor} получил доступ к общей SQLite: {method} {path} -> {response.status_code}")
    check(not legacy.rate_clip_version.called,
          "оценка общей версии была записана из сервисного маршрута")

    # Предварительная проверка VOD запускает yt-dlp из API. Ошибка внешней
    # команды не должна возвращать путь к cookies, а число вызовов ограничено.
    marker = "secret-cookie-path"
    youtube = "/api/youtube/info?url=https://youtu.be/dQw4w9WgXcQ"
    twitch = "/api/twitch/info?url=https://www.twitch.tv/videos/123"
    kick = ("/api/kick/info?url=https://kick.com/test_channel/videos/"
            "a15a5db2-1319-4c7a-a185-6b1a3968ef9a")
    with patch("api.routers.public.fetch_youtube_metadata", side_effect=RuntimeError(marker)):
        response = client.get(youtube)
        check(response.status_code == 502 and marker not in response.text,
              f"ошибка YouTube раскрыла детали команды: {response.status_code} {response.text}")
    with patch("utils.get_vod_info", side_effect=RuntimeError(marker)):
        response = client.get(twitch)
        check(response.status_code == 502 and marker not in response.text,
              f"ошибка Twitch раскрыла детали команды: {response.status_code} {response.text}")
    with patch("kick_vod.metadata", side_effect=RuntimeError(marker)):
        response = client.get(kick)
        check(response.status_code == 502 and marker not in response.text,
              f"ошибка Kick раскрыла детали команды: {response.status_code} {response.text}")
    with patch("api.routers.public.fetch_youtube_metadata",
               return_value={"id": "x", "duration": 100, "title": "test"}) as yt_fetch, \
         patch("utils.get_vod_info", return_value=("test", 100)) as tw_fetch, \
         patch("kick_vod.metadata", return_value={"title": "test", "duration": 100}) as kick_fetch, \
         TestClient(webapp.app) as peer:
        peer.cookies.set(sessions.COOKIE_NAME, invited_token)
        statuses = [peer.get(youtube).status_code for _ in range(2)]
        statuses += [peer.get(twitch).status_code for _ in range(2)]
        statuses += [peer.get(kick).status_code for _ in range(2)]
        check(statuses == [200, 200, 200, 200, 200, 429],
              f"предварительные проверки VOD не ограничены общим счётчиком: {statuses}")
        check(yt_fetch.call_count + tw_fetch.call_count + kick_fetch.call_count == 5,
              "после исчерпания лимита вызван внешний источник")

    # Лимит частоты не ограничивает число одновременных yt-dlp. Две проверки
    # держим внутри источника; следующая должна сразу освободить API-поток.
    from api.routers import public
    ratelimit.reset(f"source-info:minute:{admin_id}")
    ratelimit.reset(f"source-info:{admin_id}")
    release = Event()
    entered = Event()
    lock = Lock()
    calls = [0]

    def slow_metadata(_url):
        with lock:
            calls[0] += 1
            if calls[0] == 2:
                entered.set()
        release.wait(5)
        return {"id": "x", "duration": 100, "title": "test"}

    with patch("api.source_preview.settings.redis_url", ""), \
         patch("api.routers.public.fetch_youtube_metadata", side_effect=slow_metadata):
        with ThreadPoolExecutor(max_workers=3) as pool:
            first = [pool.submit(public.youtube_info,
                                 "https://youtu.be/dQw4w9WgXcQ", _FakeRequest(), admin)
                     for _ in range(2)]
            started = entered.wait(4)
            third = pool.submit(public.youtube_info,
                                "https://youtu.be/dQw4w9WgXcQ", _FakeRequest(), admin)
            try:
                third.result(timeout=1)
                busy_status = 200
            except HTTPException as exc:
                busy_status = exc.status_code
            except FutureTimeout:
                busy_status = None
            finally:
                release.set()
            for pending in first:
                pending.result(timeout=5)
            if busy_status != 503:
                third.result(timeout=5)
    check(started and busy_status == 503 and calls[0] == 2,
          f"предварительные запросы выполнялись параллельно без потолка: "
          f"started={started}, status={busy_status}, calls={calls[0]}")

    with session_factory()() as db:
        for user_id in (admin_id, invited_id):
            db.execute(sql("DELETE FROM sessions WHERE user_id = :id"), {"id": user_id})
            db.execute(sql("DELETE FROM users WHERE id = :id"), {"id": user_id})
        db.commit()
else:
    print("  (проверки видимости пропущены: PEAKCLIP_DATABASE_URL не задан)")


if failures:
    print("ПРОВАЛЫ:")
    for line in failures:
        print(" -", line)
    sys.exit(1)

print("безопасность: обходы проверки ссылок отбиты, контейнер не от root, "
      "политика содержимого на месте, посторонний не видит устройство установки")
