"""Снять эталоны ответов API: настоящие ответы приложения (FastAPI TestClient) на
своей одноразовой базе, нормализованные и записанные в frontend/test/fixtures/api/.

Контракт — docs/superpowers/plans/legacy-migration/40-api-responses.md, §5.
Что снято и сколько осталось — там же, §5.7. Новые маршруты добавляются
сценариями в app/tools/api_fixtures/ (образец — clips.py); этот файл и движок
не правятся.

Запуск — в образе проекта, в сети живого стека, Redis только DB 15 (память
проекта tests-in-docker; DB 0 — живой стек, тесты уже стёрли его однажды):

    MSYS_NO_PATHCONV=1 docker run --rm --user 0 --network app_default \\
      -e HOME=/tmp -e PYTHONIOENCODING=utf-8 \\
      -e PEAKCLIP_DATABASE_URL=postgresql+psycopg://peakclip:peakclip@postgres:5432/peakclip \\
      -e PEAKCLIP_REDIS_URL=redis://redis:6379/15 -e PEAKCLIP_MAIL_BACKEND=log \\
      -e PEAKCLIP_CORS_ORIGINS=http://localhost:8420 \\
      -v "<рабочая папка>\\app:/app" -v "<рабочая папка>\\frontend:/frontend" \\
      -w /app --entrypoint python peakclip-app:dev tools/capture_api_fixtures.py --sha <коммит>

Монтировать надо app и frontend ЭТОЙ рабочей папки, не основной
(C:\\projects\\PeakClip\\app): её читает живой стек.

База из PEAKCLIP_DATABASE_URL нужна только как сервер: скрипт создаёт на нём
свою базу, накатывает миграции и удаляет её в конце. Данные живого стека не
читаются и не пишутся. Папки вывода и кэша — временные.

    --check   ничего не писать: сравнить снятое с тем, что лежит в каталоге (код
              возврата 1, если ответы изменились, — так видно, что бэкенд ушёл
              от эталонов)
    --list    показать сценарии и выйти (без базы и без Redis)

Повторный запуск на том же бэкенде даёт те же байты: время снятия обновляется,
только если изменилось что-то ещё.
"""
import argparse
import datetime
import json
import os
import shutil
import subprocess
import sys
import tempfile
import logging
import traceback
import uuid
from urllib.parse import urlparse

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.dirname(HERE)
DEFAULT_OUT = os.path.join(os.path.dirname(APP), "frontend", "test", "fixtures", "api")

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        pass


# TestClient пишет в журнал каждый запрос: на сотню сценариев это шум поверх отчёта.
logging.getLogger("httpx").setLevel(logging.WARNING)


def die(message):
    print(message, file=sys.stderr)
    sys.exit(2)


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--out", default=DEFAULT_OUT, help="каталог эталонов")
    parser.add_argument("--source", default="m", choices=("m", "p", "synthetic"),
                        help="чьи сценарии снимать (по умолчанию m)")
    parser.add_argument("--sha", default=os.environ.get("PEAKCLIP_FIXTURE_SHA"),
                        help="коммит бэкенда, с которого снимаем (в meta.sha)")
    parser.add_argument("--captured-at", default=datetime.datetime.now(datetime.timezone.utc).date().isoformat(),
                        help="дата снятия, ГГГГ-ММ-ДД")
    parser.add_argument("--check", action="store_true", help="не писать, только сравнить")
    parser.add_argument("--list", action="store_true", help="показать сценарии")
    args = parser.parse_args()
    if not args.list and not args.sha:
        parser.error("нужен --sha: коммит бэкенда, с которого снимаются ответы")
    return args


def guard_environment():
    """Остановиться, если окружение может задеть живой стек."""
    redis = os.environ.get("PEAKCLIP_REDIS_URL", "")
    if urlparse(redis).path.strip("/") != "15":
        die("PEAKCLIP_REDIS_URL должен указывать на Redis DB 15 (redis://redis:6379/15). "
            "DB 0 — живой стек: счётчики и очередь снятия смешались бы с его данными.")
    if not os.environ.get("PEAKCLIP_DATABASE_URL"):
        die("не задан PEAKCLIP_DATABASE_URL: нужен сервер Postgres, на котором скрипт заведёт свою базу")


def create_database():
    from sqlalchemy import create_engine, text
    from sqlalchemy.engine import make_url

    source = make_url(os.environ["PEAKCLIP_DATABASE_URL"])
    name = f"peakclip_fixtures_{uuid.uuid4().hex[:8]}"
    admin = create_engine(source.set(database="postgres"), isolation_level="AUTOCOMMIT")
    with admin.connect() as connection:
        connection.execute(text(f'CREATE DATABASE "{name}"'))
    # Настройки приложения читаются при импорте его модулей: адрес — до них.
    os.environ["PEAKCLIP_DATABASE_URL"] = source.set(database=name).render_as_string(hide_password=False)
    return admin, name


def drop_database(admin, name):
    from sqlalchemy import text
    with admin.connect() as connection:
        connection.execute(text("SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                                "WHERE datname = :name"), {"name": name})
        connection.execute(text(f'DROP DATABASE IF EXISTS "{name}"'))
    admin.dispose()


def migrate():
    done = subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], cwd=APP,
                          env=dict(os.environ, PYTHONIOENCODING="utf-8"),
                          capture_output=True, text=True, encoding="utf-8", errors="replace")
    if done.returncode != 0:
        raise RuntimeError("миграции не накатились:\n" + done.stderr[-800:])


def app_routes(webapp):
    """(метод, путь) всех маршрутов приложения — как зарегистрированы в коде."""
    found = []
    for route in webapp.app.routes:
        methods, path = getattr(route, "methods", None), getattr(route, "path", None)
        if methods and path:
            found.extend((method, path) for method in sorted(methods - {"OPTIONS"}))
    return found


def build_index(engine, old, args, records, routes):
    """index.json: снятое, «ещё не снято», исключения и пропущенные сценарии (§5.5)."""
    captured = {record["route"] for record in records}
    exceptions = [e for e in engine.EXCEPTIONS if e["source"] == args.source]
    excepted = {e["route"] for e in exceptions}
    pending = []
    for method, path in routes:
        route = f"{method} {path}"
        if route in captured or route in excepted:
            continue
        pending.append({"id": f"{args.source}.pending.{method.lower()}__{engine.path_tail(path)}",
                        "file": None, "route": route, "method": method, "path": path,
                        "scenario": None, "status": None, "source": args.source,
                        "kind": "pending", "notes": ""})
    skipped = [s for s in engine.SKIPPED if s["source"] == args.source]

    def keep(items):   # записи других сторон остаются как были
        return [item for item in (old or {}).get(items, []) if item.get("source") != args.source]

    def ordered(items):
        return sorted(items, key=lambda item: (item["source"], item.get("id") or item["route"],
                                               item.get("scenario") or ""))

    replacements = engine.BUILTIN_REPLACEMENTS + [
        {"name": rule.name, "placeholder": f"<{rule.name}:N>", "what": rule.what}
        for rule in engine.VOLATILE]
    generated = dict((old or {}).get("generated") or {})
    generated[args.source] = {"script": "app/tools/capture_api_fixtures.py", "sha": args.sha,
                              "capturedAt": args.captured_at, "mode": "service", "lab": True}
    return {
        "version": 1,
        "about": ("Манифест эталонов ответов API. Пишется app/tools/capture_api_fixtures.py, руками не "
                  "правится. Контракт — docs/superpowers/plans/legacy-migration/40-api-responses.md, §5."),
        "generated": generated,
        "replacements": replacements,
        "records": ordered(keep("records") + records + pending),
        "exceptions": ordered(keep("exceptions") + exceptions),
        "skipped": ordered(keep("skipped") + skipped),
    }


def run_scenarios(engine, webapp, scenarios, args):
    from api_fixtures.world import World

    world = World(webapp.app)
    fixtures, records, failures = {}, [], []
    try:
        for sc in scenarios:
            try:
                path, content, record = engine.execute(sc, world, sha=args.sha,
                                                       captured_at=args.captured_at)
            except Exception as exc:  # noqa: BLE001 — собираем все отказы, а не первый
                detail = str(exc) if isinstance(exc, engine.Mismatch) else traceback.format_exc()[-700:]
                failures.append(f"{sc.route} [{sc.name}]: {detail}")
                print(f"  FAIL {sc.route} [{sc.name}]")
                continue
            fixtures[path] = content
            records.append(record)
            print(f"  ok   {sc.route} [{sc.name}] -> {record['status']} {record['kind']}")
    finally:
        world.close()
    return fixtures, records, failures


def settle_files(engine, args, fixtures, index):
    """Записать (или сверить) файлы. Возвращает (изменено, без_изменений, лишних)."""
    changed, same = [], 0
    wanted = dict(fixtures)
    for path, content in wanted.items():
        target = os.path.join(args.out, path)
        old = engine.read_text(target)
        text = engine.settle(old, content)
        if text == old:
            same += 1
            continue
        changed.append(path)
        if not args.check:
            engine.write_text(target, text)
    index_path = os.path.join(args.out, "index.json")
    old_index = engine.read_text(index_path)
    text = engine.settle(old_index, index, engine.dump_index)
    if text != old_index:
        changed.append("index.json")
        if not args.check:
            engine.write_text(index_path, text)
    extra = [p for p in engine.list_fixture_files(args.out, args.source) if p not in wanted]
    if extra and not args.check:
        for path in extra:
            os.remove(os.path.join(args.out, path))
    return changed, same, extra


def main():
    args = parse_args()
    sys.path.insert(0, HERE)
    import api_fixtures
    from api_fixtures import engine

    api_fixtures.load_scenarios()
    scenarios = [sc for sc in engine.SCENARIOS if sc.source == args.source]
    if args.list:
        for sc in scenarios:
            print(f"{sc.route} [{sc.name}] -> {sc.status}")
        print(f"сценариев: {len(scenarios)}")
        return 0
    if not scenarios:
        die(f"нет сценариев для стороны {args.source}")

    guard_environment()
    work = tempfile.mkdtemp(prefix="peakclip-fixtures-")
    # Всё, что приложение пишет на диск, — во временную папку, не в app/.
    os.environ.update({
        "PEAKCLIP_LAB": "true",           # маршруты лаборатории тоже в списке маршрутов
        "PEAKCLIP_MAIL_BACKEND": "log",   # письма не уходят никуда
        "PEAKCLIP_STORAGE_BUCKET": "",    # без хранилища: эталоны не про S3
        "PEAKCLIP_OUTPUT_DIR": os.path.join(work, "output"),
        "PEAKCLIP_CACHE_DIR": os.path.join(work, "cache"),
    })
    os.environ.setdefault("PEAKCLIP_CORS_ORIGINS", "http://testserver")

    admin, database = create_database()
    try:
        migrate()
        sys.path.insert(0, APP)
        sys.path.insert(0, os.path.join(APP, "src"))
        import app as webapp

        routes = app_routes(webapp)
        known = {f"{method} {path}" for method, path in routes}
        unknown = [f"{sc.route} [{sc.name}]" for sc in scenarios if sc.route not in known]
        if unknown:
            die("сценарии про маршруты, которых нет в приложении: " + "; ".join(unknown))

        print(f"снимаем {len(scenarios)} сценариев ({args.source}, коммит {args.sha})")
        fixtures, records, failures = run_scenarios(engine, webapp, scenarios, args)
        if failures:
            print("\nЭталоны не записаны — сценарии не прошли:", file=sys.stderr)
            for failure in failures:
                print("  " + failure, file=sys.stderr)
            return 1

        old_text = engine.read_text(os.path.join(args.out, "index.json"))
        old = json.loads(old_text) if old_text else None
        index = build_index(engine, old, args, records, routes)
        changed, same, extra = settle_files(engine, args, fixtures, index)
    finally:
        drop_database(admin, database)
        shutil.rmtree(work, ignore_errors=True)

    pending = sum(1 for r in index["records"] if r["kind"] == "pending" and r["source"] == args.source)
    done = len({r["route"] for r in index["records"] if r["kind"] != "pending" and r["source"] == args.source})
    print(f"\nмаршрутов приложения: {len(routes)}; сняты: {done}; ещё не снято: {pending}; "
          f"исключений: {sum(1 for e in index['exceptions'] if e['source'] == args.source)}")
    verb = "расходятся" if args.check else "записаны"
    print(f"файлов: {len(fixtures)}; {verb}: {len(changed)}; без изменений: {same}; лишних: {len(extra)}")
    for path in changed:
        print(f"  {'≠' if args.check else '+'} {path}")
    for path in extra:
        print(f"  {'?' if args.check else '-'} {path}")
    return 1 if args.check and (changed or extra) else 0


if __name__ == "__main__":
    sys.exit(main())
