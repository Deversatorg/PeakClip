# Сервисная часть бэкенда Peakclip

Состояние на 2026-10-25, ветка `main` (`958679f`). Факты взяты из кода и файлов развёртывания; пути указаны от корня репозитория. Где подтверждения нет, стоит «не проверено». Документ про сервисную часть: аккаунты, очередь, хранилище, квоты, бету. Пайплайн нарезки (`app/src/`) затрагивается только там, где сервис его вызывает.

## 1. Назначение

Бэкенд принимает ссылку на запись стрима или клип (Twitch, YouTube, Kick), ставит прогон нарезки в очередь и отдаёт человеку прогресс, журнал и готовые клипы. Один код работает в двух режимах: локальный инструмент на одного человека (`py app.py` на машине разработчика) и сервис с аккаунтами, Postgres, Redis, воркерами на видеокарте и S3-совместимым хранилищем (прод: `app/docker-compose.prod.yml`). Режим переключает переменная окружения; маршруты о нём не знают, это решают диспетчеры (`jobs/store.py`, `api/deps.py`, `blobs/__init__.py`).

## 2. Режимы работы

Главный переключатель — `PEAKCLIP_DATABASE_URL` (`app/settings.py`; `accounts_enabled()` в `app/api/deps.py`). Остальное:

| Что включается | Переключатель | Где проверяется |
|---|---|---|
| Аккаунты, история, квоты, владельцы папок | база задана | `app/app.py` (подключает `auth.router`, `account.router`), `app/api/deps.py` |
| Прогон через очередь и воркер (иначе прогон в потоке веб-процесса) | база задана (`service_mode()`) | `app/jobs/store.py` |
| Очередь RQ, прогресс и журнал в Redis | `PEAKCLIP_REDIS_URL` | `app/jobs/queue.py`, `app/jobs/bus.py` |
| Хранилище S3 (иначе файлы на диске и раздача `/files`) | `PEAKCLIP_STORAGE_BUCKET` | `app/blobs/__init__.py` |
| Лаборатория | `PEAKCLIP_LAB=true`, роль admin | `app/app.py`, `app/api/deps.py::require_admin` |
| Снятие лимитов тарифа (режим разработчика) | `PEAKCLIP_DEV_UNLIMITED` и заголовок `X-Peakclip-Dev: 1` | `app/jobs/quota.py::unlimited` |
| Музыка и чужие ролики | `PEAKCLIP_MUSIC_BURN`, `MUSIC_FULL`, `FOOTAGE_PRESETS`, `FOOTAGE_LINKS` | `app/settings.py`, `app/api/routers/public.py` |

Без базы (локальный инструмент): `app/app.py` печатает «аккаунтов нет, API открыт» и подключает только `public`, `metrics` и `spa`; прогон идёт в `app/jobs/local.py` (один прогон в памяти процесса, второй запуск — 409 в `create_job`); `/api/health` отдаёт `"auth": false`. С базой и без Redis старт проходит, но `POST /api/jobs` отвечает 503 (`app/jobs/service.py::create`); воркер без базы или Redis завершается с кодом 1 (`app/worker.py::main`).

При заданной базе `app/app.py` вызывает `settings.service_problems()` и при непустом списке выходит с кодом 1. Сейчас это `PEAKCLIP_CORS_ORIGINS=*` и не заданный явно `PEAKCLIP_MAIL_BACKEND`. Предупреждения (`service_warnings()`) старт не останавливают: почта `log`, кука без `Secure`, включённые музыкальные и футажные флаги, `DEV_UNLIMITED`.

## 3. Карта каталогов

### 3.1. Корень `app/`

| Путь | Назначение |
|---|---|
| `app.py` | Сборка FastAPI: CORS, проверка `Origin`, `X-Request-Id`, подключение роутеров по режиму, `uvicorn` в `__main__`. |
| `settings.py` | Все `PEAKCLIP_*` в классе `Settings` (pydantic-settings), `service_problems()`, `service_warnings()`, `secure_cookies`. |
| `db.py` | Движок и фабрика сессий SQLAlchemy (создаются лениво), `Base` с именами ограничений. |
| `worker.py` | Воркер RQ: `py worker.py [gpu render]`. На Windows `SimpleWorker`, на Linux `Worker`. Пишет в Redis возможности машины. |
| `cli.py` | Команды администратора (`COMMANDS`, около строки 459): роли, тарифы, инвайты, уборка, бэкапы, сводки беты. Требует базу. |
| `sources.py` | Разбор и нормализация адреса записи или клипа (`sources.normalize`); зовут и маршрут, и воркер. |
| `run.py`, `enrich_dataset.py`, `export_training.py`, `train_ranker.py` | Утилиты и обучение (не сервис, не разбирались). |
| `Dockerfile`, `Caddyfile`, `docker-compose*.yml`, `.env*.example` | Образ (ffmpeg, сборка фронтенда `dist`, Python 3.13), вход HTTPS, стеки dev, prod и CPU. |
| `alembic.ini`, `migrations/` | Миграции Postgres (раздел 5.4). |
| `monitoring/` | Prometheus, Grafana: дашборд, правила оповещений, контактные точки. |
| `obs/` | Журнал (`journal.py`), метрики Prometheus (`metrics.py`), классификация падений (`failures.py`). |
| `blobs/` | Хранилище файлов и подписанные ссылки. Назван не `storage`, чтобы не путать с `src/storage.py`. |
| `api/`, `auth/`, `jobs/`, `models/` | Разобраны ниже. |
| `src/` | Пайплайн и ML (не сервис). `src/storage.py` — SQLite лаборатории; `src/config.py` — `OUTPUT_DIR`, `CACHE_DIR`. |
| `tests/`, `bench/`, `scripts/`, `docs/`, `bin/`, `assets/` | Тесты, эксперименты, разовые скрипты, модели и шрифты. Не сервис. |

### 3.2. `app/api/`

| Модуль | Назначение |
|---|---|
| `deps.py` | Зависимости доступа: `optional_user`, `current_user`, `verified_user`, `require_admin`, `spend` (лимит частоты), `db_session`, `accounts_enabled`. |
| `state.py` | Состояние лаборатории (обучение, сравнение) и `PeakclipStore` (SQLite). Продуктовых прогонов здесь нет. |
| `schemas.py` | Тела запросов продукта: `JobRequest`, `ClipAddRequest`, `ClipReplaceRequest`, `ClipRatingRequest`, `RerenderTitleRequest`, `RerenderFramingRequest`, `FootageLinkRequest`; лабораторные схемы тоже здесь. |
| `schemas_auth.py` | `SignupRequest`, `LoginRequest`, `ForgotRequest`, `ResetRequest`, `ChangePasswordRequest`, `DeleteAccountRequest`. |
| `helpers.py` | `_attach_urls` (ссылки на файлы клипа), `_measure_title_box`, заголовки кэша, проверка адреса платформы. |
| `errors.py` | `fail(code, status)`: ошибка с машинным кодом, по нему интерфейс выбирает текст. |
| `logs.py` | Журнал доступа: вычищает токены и подписи из адресов. |
| `routers/public.py` | Продукт: прогоны, клипы, перерисовка, музыка, вставка, здоровье (1290 строк). |
| `routers/account.py` | «Моё»: история, клипы, ссылки, оценки, квота, экспорт. |
| `routers/auth.py` | Регистрация, вход, письма, сброс пароля, Google, удаление аккаунта. |
| `routers/metrics.py` | `/metrics` для Prometheus. |
| `routers/lab.py` | Лаборатория: подключается при `PEAKCLIP_LAB=true`, весь роутер за `require_admin`. |
| `routers/spa.py` | Отдача собранного интерфейса и catch-all. Подключается последним. |

### 3.3. `app/jobs/`

| Модуль | Назначение |
|---|---|
| `store.py` | Диспетчер: `service_mode()`; каждая функция уходит в `service.py` или `local.py`. |
| `service.py` | Режим сервиса: создание прогона (строка в `jobs` и постановка в RQ), отмена, просмотр, история, `active_for`, `force_stop`. |
| `local.py` | Режим локального инструмента: один прогон в памяти, поток вместо воркера. |
| `queue.py` | Очереди RQ (`gpu`, `render`), таймауты, постановка, `render_status`, `stop`, `render_touches`. |
| `bus.py` | Redis: прогресс, журнал (до 2000 строк), флаг отмены, возможности воркеров. Два клиента: строковый и байтовый (для RQ). |
| `runner.py` | Задача `run_job` в воркере: состояние в базе, пайплайн, публикация клипов, итог, учёт квоты, стук, отмена. |
| `sweeper.py` | Сборщик призраков: `running` без стука больше 3 минут становится `error` (`WorkerLost`). |
| `quota.py` | Тарифы: `check_start` (до очереди), `reserve` (воркер), `settle` (итог), `release` (возврат), режим разработчика. |
| `clip_versions.py` | История версий клипа и активная версия под главными именами. |
| `clip_files.py` | Клип как семейство файлов на диске; `clip_key()` — постоянный ключ клипа в прогоне. |
| `clip_manage.py` | Удаление клипа из набора прогона; блокировка строки прогона (`locked_job`). |
| `clip_passport.py` | Паспорт файла клипа (дорожки, длительности, сдвиг, громкость) и находки (`findings`). |
| `clip_feedback.py` | Оценки 0–3 (`rate`, `clear`), сигналы «скачал» и «удалил», снимок момента (`snapshot`). |
| `beta_export.py` | Выгрузка беты в обучающий CSV: `python -m jobs.beta_export`. |
| `history.py` | Список прогонов в профиле, активный прогон, занятое место (`usage_for`). |
| `history_manage.py` | Закрепление прогона, избранное клипа, удаление прогона, очистка истории. |
| `links.py` | Подписанные ссылки на файлы клипа при каждом чтении. |
| `uploads.py` | Заливка файлов в хранилище, строки `clips`, превью, срок хранения, `CONTENT_TYPES`. |
| `cleanup.py` | Уборка по сроку (`cleanup_expired`) и удаление файлов аккаунта (`remove_user_files`). |
| `moment_pool.py` | Пул моментов прогона, из которого дорезка берёт новые клипы; расширение пула. |
| `extend.py` | Дорезка (`kind=extend`): новые клипы и замена клипов в готовом прогоне через `params.ops`. |
| `rerender.py` | Перерисовка заголовка и повторный прожиг (очередь `render`, пакетная задача `run_batch`). |
| `rerender_framing.py` | Перекадрирование вертикали (smart, asd, blur, layout, manual) как новая версия клипа. |
| `__init__.py` | Докстринг пакета: состав модулей. |

### 3.4. `app/models/`

| Модуль | Таблицы и смысл |
|---|---|
| `user.py` | `users` (email, `password_hash`, `role` user или admin, `plan`, `deleted_at`, `email_verified_at`); `oauth_accounts`. |
| `session.py` | `sessions` (sha256 токена, `user_agent`, `ip`, `expires_at`); `email_tokens` (verify и reset, sha256, `used_at`). |
| `job.py` | `jobs`: `kind` (run или extend), `parent_id`, `status`, `params`, `result`, `progress`, `timings`, `facts`, `error`, `error_kind`, `error_detail`, `worker`, `heartbeat_at`, `pinned_at`, `favorite_clips`, `feedback_submitted`. |
| `clip.py` | `clips`: один файл клипа (горизонталь, вертикаль, субтитры, график, превью, слова), `storage_key`, `expires_at`. |
| `clip_feedback.py` | `clip_ratings` (grade 0–3, причины, заметка, снимок `moment`); `clip_events` (`download`, `delete`). |
| `usage.py` | `usage_events`: минуты по прогону (`reserved`, `final`, `released`, `unmetered`), `period` вида `YYYY-MM`, `UNIQUE(job_id)`. |
| `plan.py` | `plans`: `monthly_minutes`, `max_vod_minutes`, `max_clips`, `max_height`, `retention_days`. |
| `invitation.py` | `invitations`: закрытая бета, хэш токена, срок. |
| `audit.py` | `audit_log`: пишет `api/routers/auth.py`. |
| `preset.py` | `presets`: только модель, в маршрутах по grep не используется. |

## 4. Жизненный цикл прогона (job)

Путь от `POST /api/jobs` до клипа в режиме сервиса:

1. **Маршрут** `create_job` (`api/routers/public.py`, ответ 202). Проверки формы: Kick только `highlights`; режим `clip` только для Twitch; `local_ml` только для Twitch и Kick в `highlights`. Затем `verified_user` (неподтверждённый адрес получает 403 `email_not_verified`), `sources.normalize()` (результат заменяет присланный адрес), `quota.check_start()` (отказ 402 с числами), `spend()` (5 запусков в минуту, 20 в час; отказ 429). `Idempotency-Key` работает только при базе и Redis: повтор в течение 60 секунд возвращает тот же `job_id`.
2. **Строка и очередь** `service.create`. Сначала `sweep_stale()`. Если `queued` уже `PEAKCLIP_QUEUE_MAX_WAITING` (10), ответ 503 с `Retry-After: 30`. Строка `jobs` со статусом `queued`. Уникальный частичный индекс `uq_jobs_one_active_per_user` (статусы `queued` и `running`) даёт 409 при гонке. `queue.enqueue()` ставит `jobs.runner.run_job` в RQ с тем же `job_id` (таймаут 3600 с, результат хранится 24 ч). Если постановка не удалась, строка становится `error` с `error_kind=QueueUnavailable`, ответ 503.
3. **Воркер** `runner.run_job` (очередь `gpu`). Строка берётся `SELECT … FOR UPDATE`; `cancelled` — выход без работы. Статус `running`, `started_at`, `worker` (из `HOSTNAME`). Параметры `JobRequest` уходят в `src/pipeline.py::run_pipeline`. Фоновый `_supervisor` раз в секунду проверяет флаг отмены в Redis, раз в 30 секунд пишет `heartbeat_at`. `_Publisher` публикует снимок прогресса не чаще двух раз в секунду. `_LogStream` перехватывает `print` пайплайна и кладёт строки в журнал Redis. `_QuotaGate` получает длительность записи и вызывает `quota.reserve()`; при отказе прогон останавливается как отмена, итог — `QuotaRefused`.
4. **Клипы по мере готовности** (`_run_pipeline`, `publish`). Каждый клип заливается в хранилище в фоновом потоке (`uploads.store_clip`), появляется строка `clips`, `_save_partial` пишет список в `jobs.result.clips`. Страница видит клип до конца прогона.
5. **Итог**. Список клипов пересобирается из `result["clips"]` и доливаются только недостающие файлы; график (`plot_id`) уходит в хранилище.
6. **Запись итога** `_finish()`. `status` (`done`, `error`, `cancelled`), `error` (текст для страницы), `error_kind` и `error_detail` (для разбора; пути вычищает `obs/failures.py`), `progress`, `timings`, `facts` (кодировщик, `cpu_encoded`, `asr`, `degradation_reason`), `result`.
7. **Учёт квоты** `_settle()` → `quota.settle()`: `done` списывает занятое, `cancelled` списывает прочитанную долю, `error` возвращает всё. Ошибка учёта итог не отменяет.
8. **Чтение страницей** `GET /api/jobs/{id}?log_from=N`. Прогресс из Redis (или из базы, если Redis пуст), журнал с позиции `N`, клипы с подписанными ссылками (`links.sign`, 15 минут), оценки беты, флаги `sequential`, `single_clip`, активная дорезка `extension`.

Отмена (`service.cancel`). Если прогон в очереди, он сразу становится `cancelled` под блокировкой, RQ-задача снимается (`queue.stop`), ключи Redis чистятся. Если идёт, ставится флаг `job:<id>:cancel`; пайплайн и `_supervisor` видят его и гасят ffmpeg. `force_stop` (`service.py`) шлёт воркеру команду остановки задачи. Маршрута для него в `routers/` по grep не найдено (не проверено).

Падение воркера. Стук прекращается. Через 3 минуты `sweeper.sweep_stale()` (вызывается при постановке и при `active_for`) ставит `error` с `error_kind=WorkerLost`, возвращает минуты (`quota.release`) и помечает незавершённые операции дорезки как `failed`.

Дорезка (`kind=extend`, `jobs/extend.py`). Строка с `parent_id` = прогон ставится в ту же очередь `gpu`. Минуты не списываются, но число живых клипов ограничивает тариф (`check_clip_ops`). Новые нажатия дописывают операции в уже идущую дорезку.

Локальный режим (`jobs/local.py`): тот же путь без строки в базе и без RQ, прогон в потоке процесса.

## 5. Очереди, воркеры, Redis, Postgres, S3

### 5.1. RQ и воркеры

| Очередь | Функции | Таймаут | Кто слушает (prod compose) |
|---|---|---|---|
| `gpu` (`QUEUE_NAME`) | `jobs.runner.run_job`, `jobs.extend.run_extend` | 3600 с | `worker`: `python worker.py gpu` |
| `render` (`RENDER_QUEUE`) | `jobs.rerender.run_batch`, `jobs.rerender_framing.run_framing` | 1800 с | `render-worker`: `python worker.py render` |

Без аргументов `worker.py` слушает обе очереди, перерисовку первой. Результат прогона хранится 24 часа, перерисовки — 1 час. `render_status` отвечает одинаково на чужой и несуществующий `render_id`: сверяется `meta.user_id`. На Linux воркер ветвится на задачу (`Worker`), на Windows работает `SimpleWorker` (без ветвления).

При старте `worker.capabilities()` пишет в Redis кодировщик, наличие ASR, лиц и ASD. `/api/ready` собирает их по живым воркерам; без живого воркера очереди `gpu` отвечает 503. Остановка: `worker` ждёт текущий прогон до 1 часа (`stop_grace_period`), `render-worker` — 30 минут.

### 5.2. Redis

Redis — шина и кэш на сутки, а не хранилище состояния: очереди RQ; `job:<id>:progress`, `job:<id>:log` (список), `job:<id>:log_total`, `job:<id>:cancel` (TTL 24 ч); `workers:caps` (хеш возможностей воркеров); счётчики лимитов из `auth/ratelimit.py` (без Redis они в памяти процесса, а в проде Redis обязателен); ключи идемпотентности `idempotency:job:<user>:<key>` (TTL 60 с). В compose Redis запущен без персистентности (`--save ""`, `--appendonly no`).

### 5.3. Postgres

Движок в `db.py` создаётся лениво, пул 5 + 5, `pool_pre_ping`, `prepare_threshold=None` (комментарий в файле: без этого psycopg даёт `DuplicatePreparedStatement`). Сессия на запрос — `get_session()`; у воркера — своя сессия на шаг. `jobs.result` и `jobs.params` — JSON; итоговые клипы лежат в `result` и служат источником истины для страницы.

### 5.4. Миграции (Alembic)

Линейная цепочка в `migrations/versions/`, голова `f3c1a7e9b2d4`: `11b2116213e7` (схема продукта) → `82a14d69c363` (результат задачи, флаг отзыва) → `5c1e0a7d2b94` (тарифы и квота) → `9d3f6b1a4c27` (free без ограничения качества) → `3a7c9e51d8f2` (факты и детали ошибки) → `e71f83a21b40` (инвайты) → `b4d2e8f61c07` (вид задачи и родитель) → `c5e9a1f3b7d2` (закрепление и избранное) → `d41f7a2c9e63` (оценки и события клипов) → `b7e2c4f19a85` (снимок момента в оценке) → `f3c1a7e9b2d4` (оценка 0–3). В проде накат делает служба `migrate` до остальных. По `docs/DEPLOY.md`, миграции должны быть совместимы со старым кодом.

### 5.5. Хранилище S3 (`blobs/__init__.py`)

Ключ объекта: `users/<user_id>/runs/<job_id>/<файл>`; версии правок лежат в подкаталоге `v<N>/`. Удаление аккаунта — один префикс `users/<id>/`. Подписанные ссылки живут `PEAKCLIP_STORAGE_URL_SECONDS` (900 с); подпись идёт на `PEAKCLIP_STORAGE_PUBLIC_ENDPOINT` (адрес для браузера), сервер ходит на `PEAKCLIP_STORAGE_ENDPOINT`. Типы файлов задаются явно (`CONTENT_TYPES`), иначе видео откроется как `octet-stream`.

Срок хранения: `Clip.expires_at` по тарифу владельца (`quota.retention_days`), без тарифа — `PEAKCLIP_RETENTION_DAYS` (7). Уборка `cli.py cleanup-expired` раз в час (служба `cleaner`) удаляет объекты, строки `clips` и локальную папку. Правило жизненного цикла бакета стоит на сутки дольше как страховка. Без бакета файлы лежат в `OUTPUT_DIR/<job_id>/` и раздаются `GET /files/{path}` (`routers/public.py::clip_file`), который проверяет владельца папки через `service.owns_folder`. С бакетом этот маршрут отвечает 404.

### 5.6. Лайв-сессии

`kind='stream'` занимает обычный слот активного запуска пользователя. В пилоте на стабильном `PEAKCLIP_STREAM_HOST_ID` может идти одна лайв-сессия, пока другие пользователи запускают VOD. Начать лайв может администратор при `PEAKCLIP_STREAM=true`. Лайв учитывается как `unmetered`. Просмотр и остановка существующего запуска доступны при выключенном флаге.

`stream_sessions` хранит аренду watcher на 120 с. Watcher продлевает её каждые 30 с и раз в 15 с запускает восстановление. `stream_moments` хранит закреплённые окна, статусы и отдельные токены аренды резки. Снимок детектора и индекс HLS лежат в общем томе `output`. После перезапуска watcher продолжает с последнего снимка и учитывает пропуск чата. Источником состояния остаётся Postgres, а Redis передаёт объединённый сигнал в очередь `stream`.

GPU-воркер чередует `render` и `stream`. Он выбирает `gpu`, когда обе пусты или ожидание старейшей задачи достигло `PEAKCLIP_GPU_STARVATION_SECONDS` (600 с по умолчанию). Завершение резки и создание `PublicationItem` отмечаются одной транзакцией. Ручная остановка и естественный конец эфира переводят запуск в финализацию с общим дедлайном для резки и публикации. При удалении из истории запуск скрывается сразу, а файлы и объекты удаляются после завершения. Плановая очистка подбирает оставшиеся данные.

## 6. Аккаунты, сессии, роли, квоты

### 6.1. Вход и сессии

Пароли — argon2id (`auth/passwords.py`), длина 8–128. Сессия — непрозрачный токен в куке `peakclip_session`; в базе хранится sha256 (`auth/sessions.py`). Срок `PEAKCLIP_SESSION_DAYS` (30), продление не чаще раза в сутки. Кука `Secure` ставится по `secure_cookies` (явная настройка или `https` в `PEAKCLIP_BASE_URL`). `logout-all` отзывает все сессии; смена пароля (`password/change`) отзывает все, кроме текущей (`keep_token`).

Токены из писем (`auth/tokens.py`): подтверждение адреса живёт 24 часа, сброс пароля — 1 час. В базе только хэш; токен одноразовый (`used_at`), просроченный и несуществующий неразличимы снаружи. Почта (`auth/mail.py`): `log` печатает письмо целиком; `resend` и `smtp` шлют настоящее письмо, SMTP повторяет до 5 раз.

Google (`auth/google.py`): OAuth 2.0 с PKCE, состояние и верификатор в куке `peakclip_oauth` на 600 с; кнопки нет, если не заданы оба ключа (`settings.google_enabled`). Закрытая бета: при `PEAKCLIP_INVITES_REQUIRED=true` регистрация требует инвайт (`cli.py invite-create`, срок `PEAKCLIP_INVITE_DEFAULT_HOURS`, 72 ч).

Удаление аккаунта (`POST /api/auth/account/delete`): требует пароль (или ввод адреса для аккаунта без пароля), строка помечается `deleted_at`, затем `cleanup.remove_user_files()` удаляет объекты, строки клипов и локальные папки.

### 6.2. Роли и зависимости (`api/deps.py`)

| Зависимость | Требует | Где |
|---|---|---|
| `optional_user` | ничего; пользователь или `None` | `/api/health`, `/api/model/status`, `/api/jobs/{id}` (гость видит часть) |
| `current_user` | вход (401); без базы — `None` | большинство `/api/*` продукта, `account.py` |
| `verified_user` | вход и подтверждённый адрес (403) | запуск прогона, перерисовка, перекадрирование, смена версии |
| `require_admin` | роль admin (403); без базы пропускает | лаборатория, `/api/runs/.../versions` |
| `spend(...)` | лимит частоты по человеку (по адресу без базы), 429 | запуск, перерисовка, оценки |

Роли: `user` (умолчание) и `admin` (`cli.py grant-admin`). Администратор видит внутренние поля `/api/health` и `/api/model/status`. Защита от подделки запроса: middleware `check_origin` в `app.py` отвечает 403 на небезопасный метод с чужим `Origin`; запросы без `Origin` проходят.

### 6.3. Тарифы и квоты (`jobs/quota.py`)

Единица — минута исходной записи, а не клипа. Тарифы — строки таблицы `plans` (меняются `cli.py plan-set <тариф> <поле> <значение>`). Начальные значения из миграции `5c1e0a7d2b94`, после `9d3f6b1a4c27` у free потолок высоты 1080:

| Тариф | Минут в месяц | Макс. запись, мин | Клипов | Высота | Хранение, дней |
|---|---|---|---|---|---|
| `free` | 300 | 180 | 5 | 1080 | 7 |
| `pro` | 3000 | 720 | 20 | 1080 | 30 |

Учёт (`usage_events`, одна строка на прогон). Проверка до очереди (`check_start`, в маршруте) смотрит остаток, число клипов и высоту; длину записи API не знает, это сетевой запрос к площадке. Отказ — 402 с числами. Резерв делает воркер, когда длина записи известна (`reserve`): минуты округляются вверх, пропущенные начало и конец не считаются; не влезло — `QuotaRefused`, минуты не списываются. Итог (`settle`): `done` списывает занятое, `cancelled` — прочитанную долю, `error` возвращает всё. Режим разработчика (`unlimited`) требует и заголовок `X-Peakclip-Dev: 1`, и право сервера (роль admin или `PEAKCLIP_DEV_UNLIMITED=true`); такие прогоны пишутся как `unmetered` и в остаток не входят.

## 7. Версии клипов и паспорт файла

### 7.1. Версии (`jobs/clip_versions.py`)

Каждая правка клипа (прожиг, перекадрирование, смена заголовка) становится версией рядом с клипом: `<клип>.vN.mp4`, `<клип>_vertical.vN.mp4`, `<клип>_vertical.clean.vN.mp4` (вертикаль без прожига, из неё прожигают заново), `<клип>.vN.ass`. Манифест — `<клип>.versions.json`, пишется через временный файл и `os.replace`.

Активная версия стоит под главными именами (`<клип>.mp4` и т.д.) через жёсткую ссылку (`_place`). Главное имя никогда не пишется на месте, только подменяется `os.replace`: запись поверх файла с общими данными испортила бы версию. v1 — исходник нарезки, не удаляется. Из остальных хранятся последние `KEEP` = 10, активная — всегда (`_prune`). Остальной код работает с главными именами и о версиях не знает. В хранилище версии правок лежат в `v<N>/` (`uploads.store_version`).

### 7.2. Клип в прогоне (`jobs.result.clips`)

Ключ клипа — `clip_key(record)`: у новых прогонов это `uid` (появился 2026-10-04), у старых — имя файла. Имя не меняется при перерисовке заголовка. Файлы клипа — `record["files"]` вида `{вид: id строки clips}`. Удаление клипа (`clip_manage.delete_clip`) пишет `ClipEvent(delete)` в той же транзакции, блокирует строку прогона (`locked_job`) и идёт в порядке база, затем хранилище и диск. Моменты удалённых и заменённых клипов уходят в `result.rejected`, чтобы не предлагаться снова.

### 7.3. Паспорт файла (`jobs/clip_passport.py`)

Снимается в минуту оценки «0 · сломан» с файлов, которые человек видел (активная версия под главными именами). Причина: клипы живут `retention_days`, и после уборки сломанный файл уже не проверить. `passport()` записывает версию, кодировщик и результат `describe()` по каждому файлу (ffprobe, громкость через `volumedetect` по первой звуковой дорожке). `findings()` выносит словесные находки по порогам: `missing`, `unreadable`, `no_video`, `no_audio`, `silent` (пик ниже −50 дБ), `offset` (сдвиг звука больше 0,1 с), `length` (разница длительностей больше 0,5 с). Паспорт хранится в `clip_ratings.moment.file` и переживает файлы. Пороги можно менять и пересчитывать по старым паспортам. Таймауты: 15 с на probe, 30 с на громкость.

## 8. Бета-оценки и экспорт

### 8.1. Что собирается (`jobs/clip_feedback.py`)

Оценка `clip_ratings`: `grade` 0–3 (0 — сломан, 1 — слабый, 2 — хороший, 3 — очень сильный), причины (`REASONS_BY_GRADE`: списки есть только у 0 и 1), заметка. Одна на человека и клип, повтор заменяет (upsert по `uq_clip_ratings_user_clip`). Сигналы `clip_events`: `download` пишется, когда сервер выдал ссылку (файл браузер берёт из хранилища сам), `delete` — в транзакции удаления. Скачиваний за час учитывается не больше 300 на человека.

Снимок момента (`snapshot`, схема `beta-moment-v3`): поля записи клипа из `CLIP_FIELDS`, параметры прогона, видимая версия (`seen_version`), место в выдаче, кто поставил момент (`picked_by`), модель (`model_track`). Благодаря снимку строка годна для датасета без базы воркера. Оценка сильнее действий: при ней сигналы метку не меняют.

Маршруты в `account.py`: `PUT /api/runs/{run}/clips/{key}/rating` (поставить или заменить), `DELETE` того же пути (снять), `PUT …/favorite`, `GET /api/clips/{id}/url`, `GET` и `POST /api/clips/{id}/download`. Старые маршруты оценок версий (`/api/runs/{run}/candidates/...`) только для admin и относятся к лаборатории.

### 8.2. Экспорт (`jobs/beta_export.py`)

Запуск: `docker compose exec peakclip python -m jobs.beta_export` (dev) или `docker compose -f docker-compose.prod.yml exec api python -m jobs.beta_export`. Нужен только Postgres. Скрипт перекладывает оценки и сигналы в формат `storage.export_graded_csv` (его читает `ml_training.load_labeled_rows`) и не переобучает модель.

Шкала: оценка 0 становится `invalid` (в обучение не идёт), 1, 2 и 3 — как есть. Веса: оценка 1.0, «скачал» 0.5 (метка 2), «удалил» 0.2 (метка 0). Строки помечаются `label_source=beta`; загрузчик считает их слабой разметкой, если не указан `include_weak`. `--with-lab` смешивает бету с лабораторной разметкой осознанно. `cli.py beta-summary` и `cli.py beta-broken` дают сводки в терминале.

## 9. Метрики, журнал, оповещения

### 9.1. Журнал (`obs/journal.py`, `api/logs.py`)

`PEAKCLIP_LOG_FORMAT`: `text` (умолчание, для машины разработчика) или `json` (прод: одна строка на запись с полями). Контекст хранится в `contextvars`: `request_id` (берётся из `X-Request-Id` от Caddy либо генерируется и возвращается в ответе), `job_id`, `user_id`. Записи API и воркера связываются по `job_id`. События: `job_started`, `job_finished`, `job_failed` (со стеком), `extend_started`, `extend_finished`, `extend_failed`, `extend_op_failed`, `worker_started`, `worker_idle`. Токены, ссылки из писем и подписанные ссылки в журнал не попадают.

### 9.2. Метрики (`obs/metrics.py`, `routers/metrics.py`)

`GET /metrics` отдаёт формат Prometheus 0.0.4. Доступ — `Authorization: Bearer <PEAKCLIP_METRICS_TOKEN>` с сравнением постоянного времени. Без ключа при базе маршрут отвечает 404, без базы (разработка) отдаёт. Caddy на `/metrics` тоже отвечает 404. Ничего не копится в памяти: всё считается при запросе из Postgres, Redis и бакета, поэтому три процесса uvicorn не расходятся в ответах. Счётчики только у итогов за всё время, остальное — гейджи за окно 24 часа. Основные имена: `peakclip_up`, `peakclip_jobs_total`, `peakclip_jobs_active`, `peakclip_runs_window`, `peakclip_runs_degraded_window`, `peakclip_runs_cpu_encoded_window`, `peakclip_job_failures_window`, `peakclip_queue_depth`, `peakclip_queue_wait_seconds`, `peakclip_workers`, `peakclip_workers_nvenc`, `peakclip_storage_bytes`, `peakclip_backup_age_seconds`.

Prometheus (`monitoring/prometheus.yml`) опрашивает `api:8420` с ключом, а также `node-exporter` и `gpu-exporter` (профиль `gpu-metrics`). Срок хранения 30 дней взят из `docs/DEPLOY.md` (в конфиге не проверено).

### 9.3. Оповещения (`monitoring/grafana/alerting/`)

Шесть правил: сервис не отвечает; очередь ждёт дольше 15 минут; падает больше пятой части прогонов; прогон кодировался на процессоре; на диске меньше 20 % свободного; дамп базы не обновлялся сутки с лишним. Получатель — `PEAKCLIP_ALERT_EMAIL`. Пустой адрес означает, что оповещения считаются, но никуда не уходят. SMTP для Grafana задаётся в compose через `PEAKCLIP_ALERT_SMTP` и `PEAKCLIP_ALERT_FROM`.

### 9.4. Метрики лайва

`peakclip_stream_clip_lag_seconds` показывает p95 от события на шкале эфира до подтверждения публикации за последние 30 минут. `peakclip_stream_cut_lag_seconds` измеряет время от готовности момента до публикации. `peakclip_stream_clip_lag_samples` показывает размер выборки. Без наблюдений p95 не публикуется. `peakclip_stream_drain_queue_wait_seconds` показывает возраст старейшего ожидающего сигнала RQ.

`peakclip_stream_sessions_active`, `peakclip_stream_watcher_overdue` и `peakclip_stream_capture_paused{reason}` показывают текущее состояние. `peakclip_stream_moments_total{status}`, `peakclip_stream_moments_skipped_total{reason}` и `peakclip_stream_chat_gaps_total` считаются по сохранённым строкам Postgres. Это gauge: значения могут уменьшаться при удалении истории. Средние VOD и его алерт падений исключают лайв.

Алерты лайва срабатывают при p95 выше 300 с в течение 15 минут, просроченной аренде watcher дольше минуты, паузе записи из-за диска дольше пяти минут или доле технических пропусков выше 40% в течение 10 минут. Последнее правило требует хотя бы пять исходов за час и исключает штатную остановку и удаление.

## 10. HTTP-роутеры и префиксы

Порядок подключения в `app/app.py`; `spa` последним, иначе съел бы весь API.

| Роутер | Префикс и пути | Когда подключён | Файл |
|---|---|---|---|
| `auth` | `/api/auth`: `signup` (201), `login`, `logout`, `logout-all`, `me`, `email/verify`, `email/resend`, `password/forgot`, `password/reset`, `password/change`, `google/start`, `google/callback`, `account/delete` | база задана | `api/routers/auth.py` |
| `account` | `/api` (все под `current_user`): `runs` (список, `active`, `{id}`, `clear`, `pin`, `clips/{key}/favorite`, `clips/{key}/rating` PUT и DELETE), `clips/{id}/url`, `clips/{id}/download`, `renders/{id}`, `account/storage`, `account/export`, `account/quota` | база задана | `api/routers/account.py` |
| `public` | без префикса: `/api/jobs` (POST 202, `active`, `{id}`, `{id}/cancel`, `{id}/clips` POST 202, `{id}/clips/{key}` DELETE, `{id}/clips/{key}/replace` POST 202, `{id}/moments`, `{id}/feedback`); `/api/clips/` (`source`, `subtitles`, `rerender-title`, `restore-title`, `rerender-title-batch`, `rerender-framing`, `switch-version`); `/api/live`, `/api/ready`, `/api/health`, `/api/model/status`, `/api/title-style`; `/api/youtube/info`, `/api/twitch/info`, `/api/twitch/clip-info`, `/api/kick/info`; `/api/music/*`; `/api/footage/*` (список, `thumb`, `preview`, `teaser`, `prepare`, `upload`, `link`, DELETE); `/files/{path}`; `/fonts/subtitle*.ttf` | всегда | `api/routers/public.py` |
| `metrics` | `/metrics` | всегда (отвечает по ключу) | `api/routers/metrics.py` |
| `lab` | без префикса: `/api/training/*`, `/api/graded-v3/*`, `/api/model-comparison/*`, `/api/data/status`, `/api/lore/*`; весь за `require_admin` | `PEAKCLIP_LAB=true` | `api/routers/lab.py` |
| `spa` | catch-all `/{path}` | всегда | `api/routers/spa.py` |

Маршруты версий слепого сравнения (`/api/runs/{run}/candidates/{cid}/versions...`) доступны только admin, а для слепого сравнения отвечают 409.

## 11. Переменные окружения `PEAKCLIP_*`

Все переменные из `Settings` читаются один раз при импорте `settings.py`; имя поля — это имя переменной без префикса в нижнем регистре. «Где читается» — файлы с обращением к значению (по grep, без тестов).

### 11.1. Ядро, запуск, адреса

| Переменная (умолчание) | Назначение | Где читается |
|---|---|---|
| `PEAKCLIP_LAB` (`false`) | Лабораторные маршруты | `settings.py`; `app.py`; `routers/public.py` (поле `lab` в health) |
| `PEAKCLIP_PORT` (`8420`) | Порт API | `settings.py`; `app.py`; `Dockerfile` (ENV) |
| `PEAKCLIP_RELOAD` (`true`) | Перезагрузка при правке кода (в проде `false`) | `app.py` (`__main__`) |
| `PEAKCLIP_CORS_ORIGINS` (`*`) | Разрешённые адреса; `*` при базе запрещён | `settings.py` (`service_problems`); `app.py` |
| `PEAKCLIP_BASE_URL` (`http://localhost:8420`) | Адрес сервиса: ссылки в письмах, redirect Google, решение о `Secure` | `settings.py`; `app.py`; `auth/google.py`; `auth/mail.py`; `cli.py` |
| `PEAKCLIP_COOKIE_SECURE` (пусто) | Явный `Secure` у куки; пусто — по `https` в адресе | `settings.py` (`secure_cookies`); `auth/sessions.py`; `routers/auth.py` |
| `PEAKCLIP_LOG_FORMAT` (`text`) | `text` или `json` | `settings.py`; `obs/journal.py` |

### 11.2. Данные, очередь, лимиты

| Переменная (умолчание) | Назначение | Где читается |
|---|---|---|
| `PEAKCLIP_DATABASE_URL` (пусто) | Postgres; её наличие включает режим сервиса | `settings.py`; `db.py`; `app.py`; `worker.py`; `api/deps.py`; `jobs/store.py`; `migrations/env.py`; `cli.py`; `jobs/beta_export.py`; `jobs/quota.py`; `jobs/rerender.py`; `obs/metrics.py`; `blobs/__init__.py` |
| `PEAKCLIP_REDIS_URL` (пусто) | Очередь, прогресс, журнал, счётчики | `settings.py`; `jobs/bus.py`; `jobs/queue.py`; `jobs/service.py`; `auth/ratelimit.py`; `routers/public.py`; `obs/metrics.py` |
| `PEAKCLIP_SESSION_DAYS` (`30`) | Срок сессии | `settings.py`; `auth/sessions.py` |
| `PEAKCLIP_RETENTION_DAYS` (`7`) | Срок хранения без тарифа | `settings.py`; `blobs/__init__.py`; `jobs/uploads.py` |
| `PEAKCLIP_INVITES_REQUIRED` (`false`) | Инвайт при регистрации | `settings.py`; `routers/auth.py` |
| `PEAKCLIP_INVITE_DEFAULT_HOURS` (`72`) | Срок инвайта | `settings.py`; `cli.py` |
| `PEAKCLIP_LOGIN_ATTEMPTS_PER_MINUTE` (`5`) | Попытки входа в минуту | `settings.py`; `routers/auth.py` |
| `PEAKCLIP_JOB_STARTS_PER_MINUTE` (`5`) | Запуски в минуту | `settings.py`; `routers/public.py` |
| `PEAKCLIP_JOB_STARTS_PER_HOUR` (`20`) | Запуски в час | `settings.py`; `routers/public.py` |
| `PEAKCLIP_RENDERS_PER_HOUR` (`60`) | Перерисовки в час | `settings.py`; `routers/public.py` |
| `PEAKCLIP_CLIP_RATINGS_PER_HOUR` (`600`) | Оценки в час | `settings.py`; `routers/account.py` |
| `PEAKCLIP_QUEUE_MAX_WAITING` (`10`) | Потолок ожидающих прогонов | `settings.py`; `jobs/service.py` |

### 11.3. Почта и Google

| Переменная (умолчание) | Назначение | Где читается |
|---|---|---|
| `PEAKCLIP_MAIL_BACKEND` (`log`) | `log`, `resend` или `smtp`; при базе задаётся явно | `settings.py`; `auth/mail.py` |
| `PEAKCLIP_MAIL_FROM` | Адрес отправителя | `settings.py`; `auth/mail.py` |
| `PEAKCLIP_RESEND_API_KEY` | Ключ Resend | `settings.py`; `auth/mail.py` |
| `PEAKCLIP_SMTP_HOST`, `_PORT` (`587`), `_USERNAME`, `_PASSWORD` | Сервер и логин SMTP | `settings.py`; `auth/mail.py` |
| `PEAKCLIP_SMTP_SECURITY` (`starttls`) | `starttls`, `ssl` или `none` | `settings.py`; `auth/mail.py` |
| `PEAKCLIP_GOOGLE_CLIENT_ID`, `_CLIENT_SECRET` | Вход через Google (оба или ни один) | `settings.py`; `auth/google.py` |

### 11.4. Хранилище и файлы

| Переменная (умолчание) | Назначение | Где читается |
|---|---|---|
| `PEAKCLIP_STORAGE_BUCKET` (пусто) | Бакет; пусто — файлы на диске | `settings.py`; `blobs/__init__.py`; `routers/public.py`; `cli.py`; `obs/metrics.py` |
| `PEAKCLIP_STORAGE_ENDPOINT` | Адрес S3 для сервера | `settings.py`; `blobs/__init__.py` |
| `PEAKCLIP_STORAGE_PUBLIC_ENDPOINT` | Адрес для подписи ссылок браузеру | `settings.py`; `blobs/__init__.py`; `Caddyfile` (CSP) |
| `PEAKCLIP_STORAGE_ACCESS_KEY`, `_SECRET_KEY` | Ключи доступа | `settings.py`; `blobs/__init__.py` |
| `PEAKCLIP_STORAGE_REGION` (`us-east-1`) | Регион (`auto` для R2) | `settings.py`; `blobs/__init__.py` |
| `PEAKCLIP_STORAGE_URL_SECONDS` (`900`) | Срок подписанной ссылки | `settings.py`; `blobs/__init__.py` |
| `PEAKCLIP_OUTPUT_DIR` | Папка результатов на диске | `src/config.py` |
| `PEAKCLIP_CACHE_DIR` | Кэш: модели, скан чата, служебная SQLite | `src/config.py`; `src/project_audit.py` |
| `PEAKCLIP_BACKUP_DIR` | Куда кладутся дампы базы | `cli.py` |
| `PEAKCLIP_FOOTAGE_UPLOAD_MB` (`500`) | Потолок загрузки ролика | `settings.py`; `routers/public.py` |

### 11.5. Наблюдаемость и флаги

| Переменная (умолчание) | Назначение | Где читается |
|---|---|---|
| `PEAKCLIP_METRICS_TOKEN` (пусто) | Ключ `/metrics` | `settings.py`; `routers/metrics.py`; `monitoring/prometheus.yml` (через compose) |
| `PEAKCLIP_ALERT_EMAIL` (пусто) | Адрес оповещений | `monitoring/grafana/alerting/contact-points.yml` (поле `settings.alert_email` в Python не читается) |
| `PEAKCLIP_DEV_UNLIMITED` (`false`) | Снимать лимиты тарифа по заголовку DEV | `settings.py`; `jobs/quota.py` |
| `PEAKCLIP_MUSIC_BURN` (`false`) | Вшивать превью чужой музыки в клип | `settings.py`; `routers/public.py`; `jobs/rerender.py`; `src/music_trends.py`; `api/schemas.py` |
| `PEAKCLIP_MUSIC_FULL` (`false`) | Скачивать полные треки | `settings.py`; `routers/public.py`; `jobs/rerender.py`; `src/music_full.py`; `src/music_trends.py` |
| `PEAKCLIP_FOOTAGE_PRESETS` (`false`) | Библиотека чужих роликов | `settings.py`; `routers/public.py`; `jobs/rerender.py`; `src/footage.py` |
| `PEAKCLIP_FOOTAGE_LINKS` (`false`) | Скачивание ролика по ссылке | `settings.py`; `routers/public.py` |
| `PEAKCLIP_FOOTAGE_DIR` | Папка библиотеки роликов | `src/footage.py` |
| `PEAKCLIP_ALLOW_EXTERNAL_LLM` (`false`) | Разрешить отправку наружу к облачной модели заголовков | `src/title_engine.py` (через `os.environ`) |
| `PEAKCLIP_YTDLP_COOKIES` | Файл cookies YouTube для yt-dlp | `src/config.py`; `src/cutter.py` |
| `PEAKCLIP_YTDLP_FORCE_IPV6` | Принудительно IPv6 для yt-dlp | `src/config.py` |

### 11.6. Пайплайн и лаборатория (для полноты)

`PEAKCLIP_ENCODER`, `PEAKCLIP_DECODE_THREADS`, `PEAKCLIP_FILTER_THREADS` (`src/encoder.py`); `PEAKCLIP_ASR_DEVICE` (`src/encoder.py`, `src/speech.py`); `PEAKCLIP_PREFETCH_DEPTH` (`src/cutter.py`); `PEAKCLIP_LORE_SOURCES` (`src/lore.py`, лаборатория); `PEAKCLIP_CACHE_HOST_DIR` (`src/project_audit.py` и compose).

### 11.7. Только в compose и примерах `.env` (в Python не читаются)

`PEAKCLIP_TAG` (тег образа), `PEAKCLIP_SITE_ADDRESS` (адрес Caddy), `PEAKCLIP_WORKER_CPUS`, `PEAKCLIP_WORKER_MEMORY`, `PEAKCLIP_GRAFANA_USER`, `PEAKCLIP_GRAFANA_PASSWORD`, `PEAKCLIP_ALERT_SMTP`, `PEAKCLIP_ALERT_FROM` (SMTP Grafana). Файлы: `app/docker-compose.prod.yml`, `app/docker-compose.yml`, `app/.env.prod.example`.

## 12. Стек развёртывания

Прод (`app/docker-compose.prod.yml`): `caddy` (HTTPS, заголовки, вход), `api` (uvicorn, `--workers 3`, порт не опубликован), `worker` (`gpu`), `render-worker` (`render`), `cleaner` (раз в час: уборка и дампы), `migrate` (разовый накат схемы), `backup` (дамп Postgres раз в сутки), `postgres`, `redis`, `prometheus`, `grafana`, `node-exporter`; по профилям `gpu-exporter` и `minio` (репетиция, не на проде). Выкат и откат — по тегу `PEAKCLIP_TAG` (`docs/DEPLOY.md`). Чеклист перед открытием — `docs/PRE_DEPLOY_CHECKLIST.md`.

Dev (`app/docker-compose.yml`): те же службы плюс `peakclip-ml` и `peakclip-semantic` (профили), `ollama` и `minio`; образ запускает `python app.py`. Корневой `docker-compose.yml` только подключает `app/docker-compose.yml` с `name: app`.

## 13. Типичные ловушки

1. **Два хранилища.** Продукт (аккаунты, прогоны, клипы, оценки) живёт в Postgres. `src/storage.py` и `api/state.py` — SQLite лаборатории. Не путать `PeakclipStore` с моделями `app/models/`.
2. **Устаревшие комментарии.** Докстринг `app/app.py` говорит «один прогон за раз, Phase 0», докстринг `api/state.py` — что модуль исчезнет. Фактически продуктовый прогон живёт в `jobs/` (база и RQ), один активный на человека держит уникальный индекс. Замок `_lock` в `local.py` — только для локального режима.
3. **Режим определяется базой, а не очередью.** С базой и без Redis старт проходит, а `POST /api/jobs` отвечает 503.
4. **Старт сервиса может быть отказом.** Выход с кодом 1 при `PEAKCLIP_CORS_ORIGINS=*` или без явного `PEAKCLIP_MAIL_BACKEND`. Это намеренно.
5. **Тариф проверяется дважды.** Маршрут отвечает 402 по остатку и числам клипов; воркер отказывает (`QuotaRefused`) уже по длине записи. Минуты API не резервирует.
6. **Сиротские `queued` не лечатся автоматикой (по коду, на стенде не проверено).** `sweeper` трогает только `running`. Если RQ потеряла задачу (например, после перезапуска Redis без персистентности), строка останется `queued` и займёт единственный слот человека: новый запуск даёт 409. Выход — отмена через `service.cancel`, которая для `queued` снимает строку без RQ.
7. **Идемпотентность только в сервисе.** `Idempotency-Key` при отсутствии базы или Redis игнорируется.
8. **Папка результата = `job_id`.** Два прогона одного стрима не пишут в одну папку. Старые папки по названиям стримов никому не принадлежат (`owns_folder` отвечает 404).
9. **`/files` при бакете молчит.** С `PEAKCLIP_STORAGE_BUCKET` маршрут отвечает 404; файлы идут только по подписанным ссылкам.
10. **Подписанные ссылки не хранятся.** Их выписывают при каждом чтении (`links.sign`), иначе протухнут через 15 минут.
11. **Порядок удаления: база, потом хранилище и диск.** Сбой хранилища оставит объект без строки, что безопасно. Обратный порядок оставил бы строку без файла.
12. **Главное имя версии не пишется на месте.** Только `os.replace` через временный файл, иначе испортится версия, которая делит данные по жёсткой ссылке.
13. **Ключ клипа зависит от возраста прогона.** Для прогонов до 2026-10-04 ключ — имя файла, для новых — `uid`. Код обязан понимать оба.
14. **Паспорт снимается один раз.** Файлы уходят с уборкой, поэтому паспорт оценки «0» — единственная копия фактов о поломке.
15. **Флаги, опасные для прода:** `PEAKCLIP_DEV_UNLIMITED`, `PEAKCLIP_MUSIC_BURN`, `PEAKCLIP_MUSIC_FULL`, `PEAKCLIP_FOOTAGE_PRESETS`, `PEAKCLIP_FOOTAGE_LINKS`, `PEAKCLIP_LAB`. Первые пять дают предупреждение при старте с базой; `LAB` предупреждения не даёт.
16. **Заголовок `X-Peakclip-Dev` сам ничего не снимает.** Нужно и право сервера.
17. **Лаборатория закрыта двойным замком.** `PEAKCLIP_LAB` решает, есть ли маршруты, `require_admin` — кому они доступны.
18. **`/metrics` без ключа при базе отвечает 404, а не 401.** Это намеренно.
19. **Журнал прогона собирается из двух процессов.** Без `PEAKCLIP_LOG_FORMAT=json` связка по `job_id` в проде не работает.
20. **Вывод пайплайна перехватывается только в `sys.stdout`.** `_LogStream` подменяет `sys.stdout` воркера; записи в `sys.stderr` и в обход `print` на страницу прогона не попадают.
21. **Остановка воркера ждёт прогон.** `stop_grace_period` 1 час: выкат не обрывает прогон, но и не ускоряет его.
22. **Миграции — только совместимые со старым кодом** (`docs/DEPLOY.md`): сначала добавить, потом убрать.
23. **Windows — `SimpleWorker`.** Прогон идёт в процессе воркера без ветвления: для разработки достаточно, для прода нет.
24. **Google без обоих ключей.** Кнопка скрыта, при заданном одном ключе в журнал пишется предупреждение.

## 14. Что не проверено

- Поведение на живом стенде: восстановление после падения Redis, срабатывание оповещений, полный состав полей `GET /api/jobs/{id}`.
- Пайплайн `src/pipeline.py` описан только через вызов.
- `routers/lab.py` и большая часть `routers/public.py` разобраны по декораторам и заголовкам, не построчно.
- Точное содержимое `jobs.progress` и `jobs.timings` (пишет пайплайн).
- Срок хранения метрик Prometheus (30 дней) взят из `docs/DEPLOY.md`.
- Маршрут для `force_stop` в `routers/` не найден.
