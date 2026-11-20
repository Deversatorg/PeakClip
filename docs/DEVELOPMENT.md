# Разработка и проверка

Как запускать стек, как гонять тесты рядом с живым стеком и какие правила действуют при работе с ветками. Состояние веток и worktree — в [BRANCHES.md](BRANCHES.md). Снимок: 2026-10-25.

## 1. Что где

- `app/` — бэкенд, тесты, `Dockerfile`, `docker-compose.yml`, зависимости.
- `frontend/` — React + Vite. Скрипты в `package.json`: `dev`, `build`, `lint` (oxlint), `preview`. Отдельного скрипта тестов и typecheck в `main` нет.
- `docs/` — карта документации (`docs/README.md`), деплой (`docs/DEPLOY.md`, `docs/PRE_DEPLOY_CHECKLIST.md`), аудиты (`docs/audits/`).
- `.agents/` — правила и навыки для AI-инструментов. Используются `rules/commit_style.md`, `rules/planning_control.md` и навыки `finish-feature`, `trigger-commit`, `using-git-worktrees` (см. раздел 6).
- `CLAUDE.md` в корне — правило про браузер (раздел 7).

## 2. Запуск стека

Стек — это `docker compose` из `app/` или из корня. Оба варианта дают **один и тот же проект `app`**:

- корневой `docker-compose.yml` содержит `name: app` и `include: app/docker-compose.yml`;
- из `app/` имя проекта берётся от папки — `app`.

Поэтому контейнеры, сеть `app_default` и том `app_ollama_storage` общие. Если имя задать иначе, появится второй стек, и запуск упрёт в жёсткий `container_name` Ollama (`peakclip_ollama`), который глобален на весь демон Docker. Это записано в комментарии корневого `docker-compose.yml`.

```bash
cd app
docker compose up --build
```

Откройте <http://localhost:8420>. Данные: результаты — `app/output`, кэш — `app/cache`.

Без NVIDIA (CPU) — из `app/`:

```bash
docker compose -f docker-compose.yml -f docker-compose.cpu.yml up --build
```

Вариант CPU из корня не проверен: корневой файл включает только `app/docker-compose.yml`.

Состав стека (службы из `app/docker-compose.yml`): `peakclip` (API, образ `peakclip-app:dev`), `peakclip-ml`, `peakclip-semantic`, `worker`, `render-worker`, `publisher` (публикация готовых клипов в хранилище, W01), `cleaner`, `postgres`, `redis`, `minio`, `ollama` и `ollama-pull-model`. Служба `migrate` стоит в профиле `migrate`.

Важные особенности dev-стека:

- **Живая перезагрузка.** Служба монтирует с хоста `src/`, `api/`, `jobs/`, `models/`, `migrations/`, `tests/` и другие папки. Правки в основном checkout сразу меняют работающий стек. Поэтому не правьте папку `app/` основного checkout, если стек нужен для проверки другой ветки.
- **Новые миграции Alembic** на работающую базу не применяются сами. Накат — отдельной командой:

  ```bash
  docker compose --profile migrate run --rm migrate
  ```

- **Интерфейс.** Собранный UI берётся из `frontend/dist` (монтируется в контейнер поверх `/app/dist` из образа). Перед первым запуском dev-стека и после правок интерфейса выполните `npm ci` (при первой установке) и `npm run build` в `frontend/` на хосте. Без этого свежий клон получит пустой `dist` и страницу 503. Для разработки интерфейса без пересборки: `npm run dev` в `frontend/` (порт 3000, запросы `/api` и `/files` проксируются на 8420).
- **Образ нужно собрать** до первого наката миграций и до тестов: `docker compose build` из `app/` (служба `migrate` использует `pull_policy: never`).
- **Уборка по сроку хранения (`cleaner`)** раз в час удаляет прогоны с истёкшим сроком вместе с файлами в хранилище. На стенде разработчика её включают осознанно: `docker compose up -d cleaner`.
- **Обновление стека на новый `main` с миграциями** (так переводили стек после слияния с production 30.10.2026):
  1. убедиться, что нет идущих задач, и снять копию базы: `docker exec app-postgres-1 pg_dump -U peakclip -Fc peakclip > peakclip-<дата>.dump`;
  2. остановить службы приложения: `docker compose -f docker-compose.yml -f docker-compose.cpu.yml stop peakclip worker render-worker publisher`;
  3. перевести `main` основного checkout (`git merge --ff-only origin/main`);
  4. накатить миграции (`--profile migrate run --rm migrate`), собрать интерфейс (`npm run build` в `frontend/`);
  5. поднять службы: `… up -d peakclip worker render-worker publisher`.

  Если `compose` при этом решит пересоздать сеть `app_default` (так бывает, когда стек создан старой версией файла), он остановит и `postgres`, `redis`, `minio`. После пересоздания проверьте, что у них есть имена служб: `docker inspect app-postgres-1 --format '{{range .NetworkSettings.Networks}}{{.DNSNames}}{{end}}'` должен показать `postgres`. Если имени нет — `docker network disconnect app_default app-postgres-1 && docker network connect --alias postgres app_default app-postgres-1` (так же `redis`, `minio`) и перезапуск служб приложения.
- **MinIO.** Официальные образы MinIO на Docker Hub и Quay больше не скачиваются (401), поэтому `docker-compose.yml` берёт `cgr.dev/chainguard/minio`. Он работает от непривилегированного пользователя (65532): том, созданный старым образом от root, перед переходом нужно отдать этому пользователю. Делайте это при остановленном MinIO, отдельным контейнером: `docker stop app-minio-1`, затем `docker run --rm -v app_minio_data:/data --entrypoint chown redis:7-alpine -R 65532:65532 /data`, затем `docker compose ... up -d --no-deps --force-recreate minio`. Любой запуск старого образа после `chown` снова создаёт в `.minio.sys` файлы root, и запись падает с `AccessDenied` (в `/api/ready` — `storage_probe_failed`). У этого образа алиас `mc` `local` без ключей: `docker exec -e MC_HOST_pc=http://<user>:<secret>@127.0.0.1:9000 app-minio-1 mc du pc/peakclip`.
- **Диск.** 2026-10-20 на диске C: оставалось 159 MiB, Docker сидел на сжатом VHDX и кэше сборок. Перед сборкой образа проверяйте свободное место (см. `docs/audits/2026-10-20-disk-cleanup.md`).
- **Docker завис.** Не удаляйте контейнеры, образы и тома. Порядок восстановления описан в `docs/audits/2026-10-19-docker-recovery/README.md`.

Для пилота лайв-нарезки запустите `python stream_watcher.py` и один
`python worker.py stream render gpu` из каталога `app`. Оба процесса используют
одинаковый стабильный `PEAKCLIP_STREAM_HOST_ID`, общую базу, очередь и том
`PEAKCLIP_OUTPUT_DIR`. Настройка `PEAKCLIP_GPU_STARVATION_SECONDS` задаёт
максимальный порог ожидания `gpu` перед сменой приоритета, по умолчанию 600 с.
`PEAKCLIP_STREAM_CUT_RESERVE_MIB` задаёт резерв одной резки на томе вывода,
`PEAKCLIP_STREAM_DRAIN_TIMEOUT_SECONDS` ограничивает время всей задачи drain.

## 3. Тесты

### 3.1. Python-тесты в образе рядом с живым стеком

Python-тесты запускаются в образе `peakclip-app:dev` в сети `app_default`, рядом с работающими Postgres, Redis и MinIO. Исходники монтируются из worktree, которого касаются правки.

**Обязательно: Redis DB 15.** Тесты используют `PEAKCLIP_REDIS_URL=redis://redis:6379/15`. **Никогда не указывайте DB 0** — это база живого стека. В `app/tests/test_queue.py` в блоке `finally` вызывается `redis_lib.Redis.from_url(REDIS_URL).flushdb()`, то есть очищается та база, которую задаёт переменная окружения. Значение по умолчанию в файле (строка 25) — DB 15, но переменная его перекрывает. Случай 2026-10-18 описан в заметке разработчика: тесты были направлены на DB 0, `flushdb` стёр регистрации RQ-воркеров (`/api/ready` стал `ok:false`), и после этого воркеры пришлось перезапускать. Проверяйте, что очереди пусты, и затем `docker restart app-worker-1 app-render-worker-1`.

Команда (`<worktree>` — корень проверяемого checkout, например `C:\projects\PeakClip`; префикс `MSYS_NO_PATHCONV=1` нужен только для Git Bash):

```bash
MSYS_NO_PATHCONV=1 docker run --rm --user 0 --network app_default \
  -e HOME=/tmp -e MPLBACKEND=Agg -e PYTHONIOENCODING=utf-8 \
  -e PEAKCLIP_DATABASE_URL=postgresql+psycopg://peakclip:peakclip@postgres:5432/peakclip_integration \
  -e PEAKCLIP_REDIS_URL=redis://redis:6379/15 \
  -e PEAKCLIP_MAIL_BACKEND=log \
  -e PEAKCLIP_CORS_ORIGINS=http://localhost:8420 \
  -e PEAKCLIP_TEST_STORAGE_ENDPOINT=http://minio:9000 \
  -e PEAKCLIP_TEST_STORAGE_KEY=peakclip \
  -e PEAKCLIP_TEST_STORAGE_SECRET=peakclip-dev-secret \
  -v "<worktree>\app:/app" -v "<worktree>\frontend:/frontend" \
  -w /app --entrypoint python peakclip-app:dev tests/run_all.py [шаблоны]
```

Пояснения:

- База `peakclip_integration`, а не `peakclip`: часть тестов (`test_security` и другие) работает с базой из `PEAKCLIP_DATABASE_URL` напрямую, и рабочая база стенда от них страдает. Создать один раз: `docker exec app-postgres-1 createdb -U peakclip peakclip_integration`, затем накатить миграции на неё (служба `migrate` с этой переменной).

- `-v …\frontend:/frontend` нужен, потому что часть тестов читает исходники `frontend/src` (так описано в корневом `README.md`). В CI фронтенд тоже монтируется.
- `[шаблоны]` — фильтр по части имени файла: `tests/run_all.py framing asr` запускает только совпадающие `test_*.py`.
- Один файл: тот же `docker run` с `tests/test_framing.py` вместо `tests/run_all.py`.
- Переменные `PEAKCLIP_MAIL_BACKEND` и `PEAKCLIP_CORS_ORIGINS` обязательны: без них `test_security` не стартует.
- Postgres-тесты создают и удаляют свои базы. Это записано в заметке разработчика, в коде не перепроверено.

Локальный запуск через venv (`app/README.md`) тоже описан, но в этом снимке он не проверялся; приёмку веток удобнее вести в образе, как выше.

Как устроен раннер (`app/tests/run_all.py`): каждый `test_*.py` запускается отдельным процессом и смотрит на код возврата; вывод успешного теста не печатается, вывод упавшего — целиком. Тесты написаны скриптами со своими проверками, поэтому `pytest` без адаптера их не видит. `app/tests/conftest.py` добавляет каждый файл как элемент pytest, который запускает тот же процесс (`pytest tests` работает). На Windows добавляйте `PYTHONIOENCODING=utf-8`, иначе кириллица в отчёте экранируется.

Пропущенные тесты не считаются проверенными. Проверки аккаунтов, очереди, квот и хранилища требуют настоящих Postgres, Redis и MinIO; без них они пропускаются (комментарий в `.github/workflows/ci.yml`).

### 3.2. JavaScript-тесты

Тесты `*.cjs` в `app/tests/` запускаются на хосте (Node 22+):

```bash
cd app
node --test tests/test_*.cjs
```

Файлы `*.cjs` `run_all.py` не запускает. Команда совпадает с CI: `preview_training.cjs` в `app/tests/` — скрипт просмотра, не тест, и в `test_*.cjs` не входит. Тесты читают модули из `frontend/src` через `import()`.

Сборка и lint фронтенда:

```bash
cd frontend
npm ci
npm run build
npm run lint
```

В CI выполняются `npm ci`, `npm run build` и `node --test`; **`npm run lint` в CI не запускается** (проверено по `ci.yml`).

### 3.3. Что проверяет CI (`.github/workflows/ci.yml`)

Запуск на каждый `push` и `pull_request`. Три задания:

- **test** — собирает образ без CUDA (`WITH_GPU=false`, `WITH_ASR`, `WITH_CV`, `WITH_ML` = true). Поднимает Postgres 16, Redis 7 и MinIO в сети `ci`, накатывает миграции (`alembic upgrade head`) и запускает `tests/run_all.py` внутри образа. Redis в CI — DB 15, как и локально.
- **audit** — `pip-audit --strict` по установленным в образе пакетам.
- **frontend** — Node 22: `npm ci`, `npm run build`, `node --test tests/test_*.cjs`.

Образ в CI собирается из `app/`, `frontend/` подключается как дополнительный контекст `frontend-src`. Зависимости закреплены в `app/constraints.txt`, все файлы `requirements*.txt` начинаются с `-c constraints.txt`. `test_parity.py` проверяет, что `Dockerfile` и файлы зависимостей не расходятся.

Зелёный CI относится только к своему SHA. Для веток миграции это важно: приёмка ведётся по содержимому и по объединённому поведению (см. аудит совместимости в `docs/audits/2026-10-19-production-react-compatibility/`).

## 4. Что проверять руками

Тесты не заменяют просмотр интерфейса и настоящий рендер. Для проверки конечного результата (MP4, версии, субтитры, публикация) нужен настоящий прогон на стенде. Аудит совместимости прямо требует «настоящего рендера с подтверждением MP4» перед переключением.

## 5. Ветки и порядок слияний

- **Слияния идут main → production-v1.0**, не наоборот. Пилотная линия получает изменения main, а не наоборот.
- **Пушит и открывает PR пользователь сам.** Навыки `finish-feature` и `trigger-commit` в `.agents/skills/` предлагают `git push origin main` и `git push` — **эти шаги не выполнять**, если пользователь не попросил явно.
- Ветки миграции (`feat/legacy-migration` → `feat/legacy-stage2` → `feat/legacy-stage3` → `codex/legacy-stage4`) стекой: каждая содержит предыдущую.
- Рабочие деревья лежат в `.worktrees/` (папка в `.gitignore`) и в `.claude/worktrees/`. Перед удалением worktree или ветки проверьте, нет ли в нём незакоммиченной работы (`git status --short`). В `production-pilot` её сейчас 35 файлов.
- Команды, которые удаляют ветки, worktree или файлы, выполняются только по явной просьбе пользователя.
- Состояние веток, worktree и рекомендации — в [BRANCHES.md](BRANCHES.md).

## 6. Коммиты

- `.agents/rules/commit_style.md` требует **не использовать префиксы Conventional Commits** (`feat:`, `fix:`, `docs:`) и начинать сообщение с глагола.
- В истории `main` и веток принят **другой стиль**: `feat(beta): …`, `fix(pilot): …`, `docs(pilot): …`, `ci(frontend): …`. Примеры: `4f67ed3`, `2482e85`, `e3a9fa2`.

Правило и практика расходятся. Какой стиль применять, решает пользователь; до решения пишите в стиле последних коммитов ветки, в которой работаете.

Коммит делается только по просьбе пользователя. Правило из `.agents/rules/planning_control.md`: по плану изменений не выполнять, пока пользователь явно не подтвердит (например, «Выполняй»).

## 7. Браузер и приёмка интерфейса

Правило из `CLAUDE.md` в корне (изменено 2026-09-18):

- открывать браузер по делу — разобрать поломку, прочитать ошибку в консоли, убедиться, что экран рисуется;
- не открывать страницу «на всякий случай» после обычной правки вёрстки и не пересказывать, как она выглядит;
- показ и удобство интерфейса пользователь проверяет сам — браузер не заменяет приёмку.

## 8. Язык

Документация и комментарии в коде — на русском (как в текущих файлах проекта). Имена функций, переменных и API — по-английски.

## 9. Памятка перед коммитом или пушем

1. `git status --short` в нужном worktree — что изменено и не потеряется ли чужая работа.
2. Тесты в образе с `REDIS…/15`, а не `/0`.
3. JS-тесты `node --test tests/test_*.cjs` в `app/`; сборка `npm run build` в `frontend/`, если менялся интерфейс.
4. Новая миграция Alembic — отдельно накатить сервисом `migrate`.
5. Сообщение коммита — по стилю, согласованному с пользователем.
6. Пуш и PR — делает пользователь.
