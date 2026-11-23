"""Наблюдаемость: разбор падения, журнал, метрики, оповещения (этап 7).

    py tests/test_observability.py

Часть проверок работает без базы: разбор ошибки, формат журнала, разбор
файлов Prometheus и Grafana. Метрики, которым нужна настоящая таблица задач,
идут на своей базе и пропускаются, если PEAKCLIP_DATABASE_URL не задан —
правило то же, что у остальных тестов сервиса.

Главная проверка здесь — последняя: **каждое правило оповещения спрашивает у
Prometheus метрику, которую сервис действительно отдаёт**. Опечатка в имени
метрики не ломает ничего видимого: дашборд рисует пустой график, а правило
молчит ровно тогда, когда должно сработать. Такое находится в тот день, когда
на оповещение надеялись.
"""
import json
import logging
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.dirname(HERE)
sys.path.insert(0, APP)
sys.path.insert(0, os.path.join(APP, "src"))

import config  # noqa: F401,E402 — UTF-8 в консоли Windows

failures = []


def check(condition, message):
    if not condition:
        failures.append(message)


# --- разбор падения ---------------------------------------------------------

from obs import failures as fail_mod  # noqa: E402

# Путь сервера не должен уезжать на страницу постороннему человеку.
case = fail_mod.describe(RuntimeError(
    "Could not read video geometry from /app/output/7f3c-1122/buffer_0.mp4: boom"))
check("/app/output" not in case["human"], f"путь дошёл до человека: {case['human']}")
check("boom" in case["human"], f"причина потерялась целиком: {case['human']}")
check(case["kind"] == "RuntimeError", f"класс ошибки: {case['kind']}")
check("Traceback" in case["detail"] or "RuntimeError" in case["detail"],
      "стек не собран")

windows = fail_mod.describe(OSError(r"cannot open D:\vibe-programming\Peakclip\app\cache\x.wav"))
check("D:\\vibe" not in windows["human"], f"путь Windows дошёл до человека: {windows['human']}")

signed = fail_mod.describe(RuntimeError(
    "Media request https://usher.ttvnw.net/hls/demo.m3u8?sig=SECRET-SIGNATURE failed: HTTP 403"))
check("SECRET-SIGNATURE" not in signed["human"],
      f"подписанная ссылка дошла до человека: {signed['human']}")
check("HTTP 403" in signed["human"], "причина отказа потерялась целиком")
check("SECRET-SIGNATURE" in signed["detail"],
      "операторский стек должен сохранять детали для расследования")

# Известные исключения объясняются словами: «CalledProcessError» человеку не
# говорит ничего, а сама команда с путями ему тем более не нужна.
import subprocess  # noqa: E402

known = fail_mod.describe(subprocess.CalledProcessError(
    1, ["ffmpeg", "-i", "/app/output/7f3c/clip_1.mp4"]))
check("ffmpeg" not in known["human"], f"команда дошла до человека: {known['human']}")
check(known["kind"] == "CalledProcessError", known["kind"])

# Длинный вывод обрезается: ffmpeg умеет напечатать экран подряд.
long_one = fail_mod.describe(RuntimeError("ошибка " * 500))
check(len(long_one["human"]) <= fail_mod.MAX_HUMAN,
      f"длина причины {len(long_one['human'])}")

# Кончившееся место названо своим именем — человек не должен думать, что
# виноват он.
no_space = OSError(28, "No space left on device")
check("место" in fail_mod.describe(no_space)["human"].lower(),
      fail_mod.describe(no_space)["human"])


# --- журнал -----------------------------------------------------------------

from obs import journal  # noqa: E402

captured = []


class Collect(logging.Handler):
    def emit(self, record):
        captured.append(self.format(record))


journal.configure("test", json_mode=True)
handler = Collect()
handler.setFormatter(journal._JsonFormatter())
logging.getLogger().handlers = [handler]
logging.getLogger("peakclip").handlers = []
logging.getLogger("peakclip").propagate = True
logging.getLogger("peakclip.run").handlers = []
logging.getLogger("peakclip.run").propagate = True

journal.bind(job_id="job-1", user_id="user-1")
journal.event("job_started", platform="twitch")
journal.line("Скан чата: 120 сообщений")

check(len(captured) == 2, f"записей в журнале: {len(captured)}")
for line in captured:
    entry = json.loads(line)
    check(entry["job_id"] == "job-1", f"нет job_id: {entry}")
    check(entry["user_id"] == "user-1", f"нет user_id: {entry}")
    check(entry["component"] == "test", f"нет имени процесса: {entry}")
# Строка пайплайна доезжает целиком, а не обрезается до «сообщения logging».
check(json.loads(captured[1])["msg"] == "Скан чата: 120 сообщений",
      f"строка прогона искажена: {captured[1]}")

# Многострочный стек — одним полем: иначе одна ошибка превращается в двадцать
# записей, между которыми вклинится чужая.
captured.clear()
try:
    raise ValueError("внутри")
except ValueError as exc:
    journal.exception("job_failed", exc, error_kind="ValueError")
entry = json.loads(captured[-1])
check("error_detail" in entry and "\n" in entry["error_detail"], "стек не одним полем")
check(len(captured) == 1, f"стек рассыпался на {len(captured)} записей")
check(entry.get("job_id") == "job-1", "стек потерял метку прогона")

# Прогон кончился — метки снимаются, иначе следующая задача в том же процессе
# унаследовала бы чужой job_id.
captured.clear()
journal.clear()
journal.event("worker_idle")
check("job_id" not in json.loads(captured[-1]),
      f"метка прогона пережила его конец: {captured[-1]}")


# --- формат метрик ----------------------------------------------------------

from obs import metrics, stream_metrics  # noqa: E402

text = metrics.render()
check(text.endswith("\n"), "ответ без перевода строки в конце")
check("peakclip_up 1" in text, "нет признака живости")

# Объявление метрики ровно одно на имя: повторный HELP — это ошибка разбора
# на стороне Prometheus, и весь ответ он отбросит целиком.
declared = re.findall(r"^# HELP (\w+)", text, re.M)
check(len(declared) == len(set(declared)), f"повторные объявления: {declared}")
for name in set(declared):
    check(re.search(rf"^# TYPE {name} (gauge|counter)$", text, re.M) is not None,
          f"у {name} нет типа")

# A storage outage must produce an alertable value. Previously the metric
# vanished, while Grafana's noDataState=OK silently cleared the backup alert.
with patch("blobs.enabled", return_value=True), \
     patch("blobs.client", side_effect=RuntimeError("bucket unreachable")):
    writer = metrics._Writer()
    metrics._backups(writer)
    backup_text = writer.text()
    check("peakclip_backup_readable 0" in backup_text,
          "недоступный бакет не отмечен в метриках")
    check("peakclip_backup_present 0" in backup_text,
          "недоступный бакет не включил правило отсутствия дампа")

class EmptyBucket:
    def list_objects_v2(self, **_kwargs):
        return {"Contents": []}

with patch("blobs.enabled", return_value=True), \
     patch("blobs.client", return_value=EmptyBucket()):
    writer = metrics._Writer()
    metrics._backups(writer)
    backup_text = writer.text()
    check("peakclip_backup_readable 1" in backup_text,
          "доступный пустой бакет назван недоступным")
    check("peakclip_backup_present 0" in backup_text,
          "пустой бакет не включил правило отсутствия дампа")


class OtherBackupObjects:
    def __init__(self, include_dump):
        self.include_dump = include_dump
        self.prefix = None

    def list_objects_v2(self, **kwargs):
        self.prefix = kwargs.get("Prefix")
        fresh = datetime.now(timezone.utc)
        objects = [{"Key": "backups/db/notes.txt", "LastModified": fresh},
                   {"Key": "backups/manual/snapshot.zip", "LastModified": fresh}]
        if self.include_dump:
            objects.append({"Key": "backups/db/peakclip-20261008T000000Z.dump",
                            "LastModified": fresh - timedelta(days=2)})
        return {"Contents": objects}


for include_dump in (False, True):
    bucket = OtherBackupObjects(include_dump)
    with patch("blobs.enabled", return_value=True), \
         patch("blobs.client", return_value=bucket):
        writer = metrics._Writer()
        metrics._backups(writer)
        backup_text = writer.text()
    check(bucket.prefix == "backups/db/peakclip-",
          "метрика бэкапа должна читать префикс дампов БД")
    if include_dump:
        age = re.search(r"^peakclip_backup_age_seconds ([\d.]+)$", backup_text, re.M)
        check("peakclip_backup_present 1" in backup_text and age
              and float(age.group(1)) > 86400,
              "свежий посторонний объект не должен скрывать старый дамп")
    else:
        check("peakclip_backup_present 0" in backup_text,
              "посторонние файлы не должны считаться дампом БД")


class TruncatedDumpListing:
    def list_objects_v2(self, **_kwargs):
        return {"IsTruncated": True, "Contents": [{
            "Key": "backups/db/peakclip-20261008T000000Z.dump",
            "LastModified": datetime.now(timezone.utc),
        }]}


with patch("blobs.enabled", return_value=True), \
     patch("blobs.client", return_value=TruncatedDumpListing()):
    writer = metrics._Writer()
    metrics._backups(writer)
    backup_text = writer.text()
    check("peakclip_backup_readable 0" in backup_text
          and "peakclip_backup_present 0" in backup_text,
          "неполный список S3 не должен выдавать ложное подтверждение бэкапа")


# --- метрики на настоящей базе ----------------------------------------------

emitted = set(declared)
database = os.environ.get("PEAKCLIP_DATABASE_URL", "")
if database:
    import uuid as uuid_mod

    from sqlalchemy import text as sql

    from db import session_factory
    from models import Job, UsageEvent, User

    with session_factory()() as db:
        user = User(email=f"obs-{uuid_mod.uuid4().hex[:8]}@example.com",
                    password_hash="x", display_name="obs")
        db.add(user)
        db.flush()
        # Прогон, кодировавший на процессоре: ровно то, что должна поймать
        # метрика тихой деградации.
        job = Job(user_id=user.id, status="done", platform="twitch",
                  source_url="https://twitch.tv/videos/1", vod_id="1",
                  params={}, facts={"cpu_encoded": True, "encoder": "libx264",
                                    "asr": False, "degradation_reason": "ollama_unreachable"},
                  timings={"stages": {"encode": [12.5, 2]}, "elapsed": 100.0})
        db.add(job)
        db.flush()
        db.add(UsageEvent(user_id=user.id, job_id=job.id, period="2099-01",
                          source_minutes=10, kind="reserved"))
        db.execute(sql("UPDATE jobs SET finished_at = now() - interval '10 minutes' "
                       "WHERE id = :id"),
                   {"id": job.id})
        db.commit()
        job_id, user_id = job.id, user.id

    text = metrics.render()
    emitted = set(re.findall(r"^# HELP (\w+)", text, re.M))
    check("peakclip_runs_cpu_encoded_window" in text,
          "прогон на процессоре не посчитан")
    check(re.search(r"peakclip_runs_cpu_encoded_window (\d+)", text)
          and int(re.search(r"peakclip_runs_cpu_encoded_window (\d+)", text).group(1)) >= 1,
          "счётчик процессорного кодирования остался нулём")
    check('peakclip_stage_seconds_avg{stage="encode"}' in text,
          "стадия прогона не попала в метрики")
    check("peakclip_runs_degraded_window" in text, "деградация не посчитана")
    unsettled = re.search(r"peakclip_quota_unsettled (\d+)", text)
    check(unsettled and int(unsettled.group(1)) >= 1,
          "завершённый прогон с резервом минут не обнаружен")
    check("peakclip_storage_bytes" in text, "нет занятого места")
    check("peakclip_deletions_pending" in text,
          "нет счётчика неоконченных удалений")

    # Ключ: сервису без ключа метрики отдавать нельзя, иначе посторонний
    # узнаёт обороты и состав установки.
    from fastapi.testclient import TestClient

    import app as webapp
    from settings import settings

    client = TestClient(webapp.app)
    settings.metrics_token = ""
    check(client.get("/metrics").status_code == 404,
          "метрики отданы сервису без ключа")
    settings.metrics_token = "secret-token"
    check(client.get("/metrics").status_code == 404, "пустил без заголовка")
    check(client.get("/metrics", headers={"Authorization": "Bearer wrong"}
                     ).status_code == 404, "пустил с чужим ключом")
    ok = client.get("/metrics", headers={"Authorization": "Bearer secret-token"})
    check(ok.status_code == 200 and "peakclip_up" in ok.text,
          f"с верным ключом: {ok.status_code}")
    settings.metrics_token = ""

    with session_factory()() as db:
        db.execute(sql("DELETE FROM jobs WHERE id = :id"), {"id": job_id})
        db.execute(sql("DELETE FROM users WHERE id = :id"), {"id": user_id})
        db.commit()
else:
    print("  (метрики на базе пропущены: PEAKCLIP_DATABASE_URL не задан)")


# --- настройка Prometheus и Grafana -----------------------------------------

MONITORING = os.path.join(APP, "monitoring")

dashboard_path = os.path.join(MONITORING, "grafana", "dashboards", "files", "peakclip.json")
dashboard = json.load(open(dashboard_path, encoding="utf-8"))
check(len(dashboard["panels"]) <= 8,
      f"панелей {len(dashboard['panels'])}: дашборд, на который смотрят раз в "
      f"день, — это шесть графиков, а не шестьдесят (7.7 плана)")

try:
    import yaml
except ImportError:
    yaml = None

if yaml is None:
    print("  (разбор yaml пропущен: PyYAML не установлен)")
else:
    prometheus = yaml.safe_load(open(os.path.join(MONITORING, "prometheus.yml"),
                                     encoding="utf-8"))
    jobs = {item["job_name"] for item in prometheus["scrape_configs"]}
    check("peakclip" in jobs, f"сервис не опрашивается: {jobs}")

    rules_path = os.path.join(MONITORING, "grafana", "alerting", "rules.yml")
    rules = yaml.safe_load(open(rules_path, encoding="utf-8"))
    all_rules = [rule for group in rules["groups"] for rule in group["rules"]]
    check(len(all_rules) >= 5,
          f"правил {len(all_rules)}: список 7.6 плана называет пять")

    # Вот ради чего весь файл. Правило, спрашивающее метрику с опечаткой в
    # имени, молчит — и молчит убедительно: график пустой, оповещений нет,
    # выглядит как «всё хорошо». Поэтому каждое имя метрики из правил
    # сверяется с тем, что сервис отдаёт на самом деле.
    ours = set()
    for rule in all_rules:
        for query in rule["data"]:
            expr = query.get("model", {}).get("expr")
            if expr:
                ours |= set(re.findall(r"\b(peakclip_\w+)", expr))
    for panel in dashboard["panels"]:
        for target in panel.get("targets", []):
            ours |= set(re.findall(r"\b(peakclip_\w+)", target.get("expr", "")))

    # Сверка двойная, и вторая половина не лишняя. Часть метрик появляется
    # только при своей настройке: возраст дампа — лишь там, где заведено
    # хранилище. Такую в этом прогоне не увидеть, но опечатку в её имени
    # поймать всё равно нужно — иначе правило будет молчать убедительно.
    source = "\n".join(Path(module.__file__).read_text(encoding="utf-8")
                       for module in (metrics, stream_metrics))
    unknown = sorted(name for name in ours
                     if name not in emitted and f'"{name}"' not in source)
    check(not unknown,
          f"правила и дашборд спрашивают метрики, которых сервис не отдаёт: {unknown}")
    if not database:
        print("  (сверка с живыми метриками пропущена: проверены только имена в коде)")

    # Каждое правило должно куда-то приводить: без условия и порога оно
    # существует в списке, но не срабатывает никогда.
    for rule in all_rules:
        check(rule.get("condition"), f"{rule['title']}: нет условия")
        check(any(item["refId"] == rule["condition"] for item in rule["data"]),
              f"{rule['title']}: условие ссылается в пустоту")

    points = yaml.safe_load(open(os.path.join(MONITORING, "grafana", "alerting",
                                              "contact-points.yml"), encoding="utf-8"))
    receiver = points["contactPoints"][0]["receivers"][0]
    check(receiver["type"] == "email", f"оповещения уходят не почтой: {receiver['type']}")
    policies = yaml.safe_load(open(os.path.join(MONITORING, "grafana", "alerting",
                                                "policies.yml"), encoding="utf-8"))
    check(policies["policies"][0]["receiver"] == points["contactPoints"][0]["name"],
          "маршрут оповещений ведёт к несуществующему получателю")


if failures:
    print("ПРОВАЛЫ:")
    for line in failures:
        print(" -", line)
    sys.exit(1)

print("наблюдаемость: ошибка разведена на причину и стек, журнал помечен "
      "прогоном, метрики читаются, правила оповещений сходятся с ними")
