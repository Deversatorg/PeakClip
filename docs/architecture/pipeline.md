# Медиа-пайплайн Peakclip

Документ для AI-агента или разработчика, который впервые открывает проект и должен
быстро понять, как из ссылки на запись получаются клипы. Факты проверены по коду
ветки `main` на 2026-10-25. Где проверить не удалось, стоит пометка «не проверено».
Пути даны от корня репозитория, номера строк — ориентиры.

## 0. Главное за минуту

- Ядро прогона — `app/src/pipeline.py`, функция `run_pipeline`. Её вызывают CLI
  (`app/run.py`), локальный режим (`app/jobs/local.py`) и воркер (`app/jobs/runner.py`).
- Прогон: запись (VOD, видео или клип) → поиск моментов → переранжирование (опционально)
  → нарезка каждого момента → вертикаль 9:16, субтитры, заголовок.
- Поиск моментов: пики чата (Twitch, Kick) или карта перемоток / подряд (YouTube).
- Клип режется из буфера, который yt-dlp скачивает с запасом. Горизонталь и вертикаль
  кодируются одним проходом ffmpeg.
- Кодировщик выбирается один раз за процесс: NVENC, если пробный прогон прошёл, иначе libx264.
- Файлы: папка прогона `app/output/` (в сервисе `output/<job_id>`), кэш `app/cache/`.
- Отмена мягкая: флаг, который проверяет пайплайн, и наблюдатель в воркере,
  который гасит текущий ffmpeg.

## 1. Общая схема потока

```
  ссылка ──► sources.normalize (проверка адреса)
                 │
                 ▼
  ┌──────────────────────── pipeline.run_pipeline ───────────────────────┐
  │ mode=clip ──► twitch_clip: метаданные, срез из записи или из клипа   │
  │                                                                      │
  │ 1. ПОИСК КАНДИДАТОВ (пул из candidate_count, по умолчанию 20)        │
  │    Twitch VOD : analyzer.analyze_twitch_vod   (пики чата)            │
  │    Kick VOD   : kick_analyzer.analyze_kick_vod (replay-чат Kick)     │
  │    YouTube    : youtube_analyzer (heatmap | главы | sequential)      │
  │ 2. ПЕРЕРАНЖИРОВАНИЕ  reranker = off | heuristic | ollama | local_ml  │
  │ 3. ВЫБОР top моментов, снимки (candidates.json, rerank_bundle.json)  │
  │ 4. ГРАНИЦЫ   cutter: окно цели ─► буфер yt-dlp ─► фразы ASR / паузы  │
  │ 5. КОДИРОВАНИЕ (encoder.py, один проход ffmpeg)                      │
  │      горизонталь 16:9 ─► <клип>.clean.mp4 [+ <клип>.mp4 с прожигом]  │
  │      вертикаль 9:16   ─► <клип>_vertical.clean.mp4 (vertical.py)     │
  │ 6. ОФОРМЛЕНИЕ  заголовок (speech.pick_title) · субтитры (.words.json)│
  │ 7. ЗАПИСЬ      clip_store / storage.py (SQLite), clips.csv,          │
  │                clip-version-<id>.json                                │
  └──────────────────────────────────────────────────────────────────────┘
                 │
                 ▼
  вывод: папка прогона ─► UI; в сервисе ─► объектное хранилище (jobs/uploads.py)
```

## 2. Точки входа и режимы исполнения

| Вход | Файл | Роль |
|---|---|---|
| CLI | `app/run.py` | флаги → `pipeline.run_pipeline` |
| HTTP API | `app/app.py`, `app/api/routers/public.py` | `POST /api/jobs`, отмена, перерисовка, дорезка |
| Служебные команды | `app/cli.py` | админы, тарифы, уборка (не пайплайн) |
| Воркер очереди | `app/worker.py` | очереди RQ `gpu` (прогоны, дорезка) и `render` (перерисовка) |

Выбор режима — `app/jobs/store.py`. Если задан `PEAKCLIP_DATABASE_URL`, работает
`app/jobs/service.py`: задача — строка в Postgres, исполнение в воркере, прогресс и
журнал в Redis (`app/jobs/bus.py`). Иначе `app/jobs/local.py`: один прогон в потоке,
состояние в памяти процесса. Воркер перед запуском заново проверяет адрес через `sources.normalize`.

## 3. Поддерживаемые источники

Проверка — `app/sources.py`, `normalize(url, platform)`: только http/https, без логина
в адресе, хост сверяется со списком точно (`ALLOWED_HOSTS`), порт 80/443, затем форма пути.

| Источник | Адрес (пример) | Поиск моментов | Режимы | Примечания |
|---|---|---|---|---|
| Twitch VOD | `twitch.tv/videos/<цифры>` | пики чата (`analyzer.py`) | `highlights` | кэш `cache/chat_<id>.json`; допускает `local_ml*` |
| YouTube | `youtube.com/watch?v=…`, `youtu.be/…` | карта перемоток (`youtube_analyzer.get_heatmap_moments`), иначе главы или сетка | `highlights`, `sequential` | `sequential` — `get_sequential_moments` от `seq_start`; дорожки озвучки; `local_ml` только при карте перемоток |
| Kick | `kick.com/<канал>/videos/<uuid>` | `kick_analyzer.py` + `kick_vod.py` | `highlights` | только завершённые записи; live, каналы и Kick Clips отклоняются; минимум 20 сообщений от 5 авторов; см. `app/docs/KICK_VOD.md` |
| Готовый Twitch Clip | `clips.twitch.tv/<slug>`, `twitch.tv/<канал>/clip/<slug>` | не нужен: один момент, границы задал автор | `mode=clip` (только Twitch) | `top=1`, `reranker=off`, без пропуска начала и конца |
| Локальный файл | — | — | — | **По коду не поддерживается.** `UploadFile` в `api`, `app.py`, `jobs`, `src` не найден. `/api/footage/upload` — вставка для сплит-скрина, не источник клипов |

Отличия режимов: `highlights` режет вокруг самых «громких» моментов; `sequential` режет
подряд от `seq_start`, границы подтягиваются к фразам; `clip` ничего не ищет и режет
отрезок, заданный клипом Twitch.

## 4. Этапы пайплайна

**4.1. Вход (`pipeline.py`, `run_pipeline`).** Адрес приводится к виду `sources.normalize`.
Нужны ffmpeg, ffprobe и yt-dlp (`config.missing_tools`). Для `local_ml*`: `candidate_count`
в пределах `2*top..10*top`, `signal_mode` принудительно `early`. Создаётся
`run_id = <vod_id>-<12 hex>`, берётся замок папки (`utils.acquire_run_lock`, файл
`.peakclip.lock`), прогон записывается в SQLite (`storage.PeakclipStore.start_run`).

**4.2. Поиск кандидатов.**

- Twitch (`analyzer.py`): чат сканируется сеткой с шагом 15 с в 5 потоков; кэш
  `cache/chat_<vod_id>.json` дописывается. `score_windows`: вес сообщения
  `1 + reaction_weight * интенсивность`, один голос на пользователя в окне, скользящая
  база 180 с, z-оценка. Пропускаются первые `ignore_start` (300 с) и последние `ignore_end`.
  `refine_candidates` пересэмплирует лучшие регионы с шагом 5 с. `finish_chat_analysis`
  вычитает `delay_compensation` (15 с): событие случилось раньше реакции чата. Пики ближе
  `clip_gap_seconds` (30 с) объединяются. Пишется `engagement_plot.png`.
- Kick: тот же `score_windows`, окно 5 с. Автор с одним сообщением не считается реакцией.
- YouTube (`youtube_analyzer.py`): карта перемоток через yt-dlp (разбор ответа не проверен);
  при её отсутствии главы или сетка. Кандидаты получают `replay_source`.
- Готовый Twitch Clip (`twitch_clip.py`): `metadata()` через GraphQL, длина до 180 с.
  `videoOffsetSeconds` указывает примерно на **конец** клипа с ошибкой в секунды, поэтому
  начало ищется сопоставлением кадров (`best_shift`) с записью. Если записи нет или кадры
  не совпали, режется файл клипа, и `prepare_clip_file` срезает нижнюю полосу с субтитрами
  Twitch. Чистого варианта Twitch не отдаёт.

**4.3. Переранжирование (`reranker=`).**

- `off` — порядок чата, первые `top`.
- `heuristic`, `ollama` (`reranker.py`): LLM не выставляет итоговый балл, а отдаёт
  ограниченные компоненты. Версионированная формула (`ALGORITHM_VERSION`) собирает итог.
  Путь Ollama подтягивает lore (`lore.py`) и ASR (`candidate_media.py`).
- `local_ml` — чат-топ объединяется с порядком модели (до `2*top` клипов); `local_ml_only` —
  только порядок модели. `local_ml_output.rank_pool` считает признаки (`ml_features.py`) и
  вызывает `ml_inference.LocalCandidateRanker` (LightGBM из `cache/ml/`). Если модель
  вернула другой набор кандидатов, это ошибка.

**4.4. Границы (`cutter.py`).** Константы: `PRE_ROLL = 25`, `POST_ROLL = 15`,
`SETUP_LEAD = 6` (клип начинается за 6 с до реакции чата), `PADDING = 0.3`,
`DYNAMIC_DURATION_MAX_EXTEND = 8`.

- Цель (`_target_window`): highlights — `[clip_start − 6, clip_end]`, запас —
  `[event − 12, event + 20]`. Явное окно `final_window` важнее всего.
- Буфер (`_buffer_window`): highlights — `[event − 25, event + max_duration + 15]`;
  sequential — цель ± 10 и 15 с.
- Уточнение: `speech.snap_to_phrases` двигает границу к фразе не дальше 8 с (нужен ASR
  или субтитры YouTube). Без них — ближайшая пауза (`get_silences`).
- `max_duration` по умолчанию 45 с. Явное окно длиннее лимита отклоняется (`clip_contract.final_window`).

**4.5. Буферы.** Буфер — фрагмент записи, который yt-dlp скачивает по секундам
(`_download_cmd`). `_Prefetcher` качает буферы клипов `i..i+depth` в фоне; `depth` задаётся
`PEAKCLIP_PREFETCH_DEPTH` (по умолчанию 3, `0` — последовательно). Промах прогноза
добирается синхронно. Для YouTube метаданные видео сохраняются в `_ytinfo.json`.

**4.6. Кодирование и вертикаль.**

- Вертикаль (`vertical.render_vertical_from_source`) читает **буфер**, а не уже нарезанную
  горизонталь: иначе субтитры горизонтали попали бы в кадр для кропа.
- Один проход ffmpeg (`vertical.build_multi_output_cmd`, `vertical.Companions`) пишет
  несколько выходов: горизонталь чистая и с прожигом, вертикаль чистая и с прожигом.
- Режимы (`vertical.REQUEST_MODES`): `off`, `blur`, `crop`, `static`, `smart`, `speakers`,
  `asd`, `layout`, `auto`, `manual`, а также `native`. `auto` при лицах идёт каскадом
  `layout → asd → smart → static → blur`, без лиц — `blur` (`AUTO_CASCADE_*`). Запрошенный
  режим при сбое откатывается к `blur` (`_candidates_for`).
- Вспомогательные: `framing.py` (анализ кадра без ffmpeg), `asd.py` (Light-ASD, ONNX
  `bin/models/active_speaker_light_asd.onnx`), `webcam.py` (вебка стримера).

**4.7. Субтитры и заголовки.** Клип рендерится **чистым**; субтитры — правка окна. Слова
сохраняются в `<клип>.words.json`, стиль применяется при прожиге (`subtitles.py`, ASS).
Прожиг — отдельный проход с фильтром `ass` (`cutter._burn_clip_subtitles`,
`jobs/rerender.py:burn`), шрифт в `_fonts/` (раздел 9). Заголовок (`speech.pick_title`):
LLM (`title_engine.py`, Ollama по умолчанию, облако только при `PEAKCLIP_ALLOW_EXTERNAL_LLM=1`)
или резерв — самая длинная фраза у punchline. Цветокоррекция (`encoder.color_grade_filter`)
ставится до ass.

**4.8. Версия клипа.** `clip_contract.clip_version`: идентификатор — sha256 от момента,
окон, источника границ и настроек, 24 символа; имена файлов в него не входят. Рецепт
пишется в `clip-version-<id>.json`, в SQLite — `clip_store.save_clip_version`, который
отказывает, если версия относится к другому источнику или событию.

**4.9. Завершение.** `clips.csv` пишется после цикла (`create_clips`, `write_index`).
Статусы: `empty`, `ok`, `degraded` (ранжировщик откатился), `partial` (нарезано меньше
выбранного). Если моменты выбраны, а клипов нет, — `RuntimeError`. В `finally`:
`sweep_work_files` удаляет рабочие файлы, `timings.report()` печатает стадии, снимается замок.

## 5. Карта модулей

### 5.1. `app/src/`

| Файл | Назначение |
|---|---|
| **`pipeline.py`** | оркестратор прогона: вход, скан, ранжирование, нарезка, статусы |
| **`analyzer.py`** | пики чата Twitch: скан, оценка окон, уточнение, кандидаты |
| **`kick_analyzer.py`**, **`kick_vod.py`** | пики записи Kick; метаданные и replay-чат Kick (эндпоинты сайта, не публичный API) |
| **`youtube_analyzer.py`**, **`youtube_captions.py`** | моменты YouTube (карта перемоток, главы, sequential); субтитры для границ |
| **`twitch_clip.py`**, `twitch_clips.py` | готовый Twitch Clip; снимки публичных клипов как слабые сигналы |
| **`cutter.py`** | границы, буферы, кодирование, субтитры, заголовки, запись клипов |
| **`encoder.py`** | выбор NVENC/libx264, аргументы кодирования, потоки ffmpeg |
| **`vertical.py`** | вертикаль 9:16: геометрия, каскад режимов, один проход ffmpeg |
| **`framing.py`**, `webcam.py`, `asd.py` | где в кадре важное; вебка стримера; кто говорит (Light-ASD) |
| **`speech.py`** | ASR (faster-whisper), фразы, `pick_title`, выбор GPU/CPU |
| **`subtitles.py`**, **`title_engine.py`** | слова → субтитры и ASS; LLM-заголовки |
| **`media_timing.py`** | точное декодирование окна медиа с меткой в кэше, без stream copy |
| **`clip_contract.py`**, **`clip_store.py`** | контракты версий (окна, `final_window`, id); версии и оценки в SQLite |
| **`storage.py`** | SQLite: прогоны, кандидаты, лор, сравнения (`cache/peakclip.sqlite3`) |
| **`progress.py`**, `timings.py` | состояние прогона для UI и отмена; замер стадий |
| **`config.py`**, **`utils.py`** | пути `OUTPUT_DIR`/`CACHE_DIR`, инструменты, cookies YouTube; id, имена папок, метаданные yt-dlp, замок |
| `candidate_media.py` | кэш аудио и транскрипта на кандидата, акустические признаки |
| `local_ml_output.py`, `ml_inference.py`, `ml_features.py` | модель умного отбора: готовность, признаки, LightGBM-инференс |
| `ml_training.py`, `training.py`, `weak_supervision.py` | обучение ранжировщика; сбор превью для ревью; слабые метки |
| `reranker.py`, `lore.py` | детерминированный и Ollama-ранжировщик; локальный лор для LLM |
| `music_trends.py`, `music_full.py`, `footage.py` | подсказка треков, полный трек (`PEAKCLIP_MUSIC_FULL`), фон для сплит-скрина |
| `timing_refinement.py`, `timing_experiment.py` | диагностика и слепой A/B границ; границы прода не меняют |
| `boundary_*.py` (3 файла) | opt-in эксперименты границ; импортируются из `scripts/` |
| `chat_recall_*.py`, `graded_evaluation.py` | офлайн-аудит полноты поиска и метрики, отдельно от сервиса |
| `model_comparison.py`, `project_audit.py`, `cache_consolidation.py` | сравнение моделей, отчёт о проекте, уборка кэшей |

### 5.2. `app/jobs/`

| Файл | Назначение |
|---|---|
| `store.py`, `local.py`, `service.py` | выбор режима; один прогон в памяти; постановка в очередь, статусы, отмена |
| `runner.py` | задача воркера: наблюдатель отмены и стука, квота, загрузка, итог |
| `queue.py`, `bus.py` | очереди RQ `gpu` и `render`; прогресс, журнал и отмена в Redis |
| `sweeper.py`, `quota.py`, `cleanup.py` | прогоны без стука дольше 3 минут; минуты по тарифу; уборка по сроку |
| `rerender.py`, `rerender_framing.py` | перерисовка заголовка и субтитров; перекадрирование вертикали |
| `clip_versions.py`, `clip_files.py`, `clip_manage.py` | версии файлов клипа (`vN`); семейство файлов; удаление клипа |
| `extend.py`, `moment_pool.py` | дорезка и замена клипов; пул моментов для них |
| `clip_passport.py`, `clip_feedback.py`, `beta_export.py` | оценки клипов закрытой беты (вне пайплайна) |
| `uploads.py`, `links.py` | заливка в объектное хранилище; подписанные ссылки |

## 6. Промежуточные данные и выходные файлы

**Пути (`config.py`).** `OUTPUT_DIR` — `PEAKCLIP_OUTPUT_DIR`, по умолчанию `app/output`.
`CACHE_DIR` — `PEAKCLIP_CACHE_DIR`, при git-корне репозитория по умолчанию `app/cache`.
Папка прогона локально: `output/<название>_<vod_id>/` (`utils.get_output_dir`); в сервисе:
`output/<job_id>/` (`runner.job_output_dir`), поэтому два человека, режущих один стрим,
не пишут в одну папку.

**Папка прогона.**

| Файл | Что это |
|---|---|
| `buffer_*.mp4` | буферы yt-dlp, временные |
| `clip_<N>_<метка>[_<заголовок>].mp4` | горизонталь (с прожигом, если включён) |
| `….clean.mp4` | горизонталь без субтитров: мастер для прожига и перекадрирования |
| `…_vertical.mp4`, `…_vertical.clean.mp4` | вертикаль с прожигом и без |
| `….ass`, `….srt`, `….words.json` | субтитры для прожига и скачивания; слова с таймингом |
| `….vN.mp4`, `….vN.ass`, `clip-version-<id>.json` | версии после правок и их рецепты |
| `clips.csv` | индекс клипов, UTF-8 с BOM, колонка `clip_version` в JSON |
| `candidates.json`, `rerank_bundle.json`, `comparison.json`, `local_ml_run.json` | кандидаты и решения ранжирования |
| `engagement_plot.png`, `_ytinfo.json`, `_fonts/`, `_burn_subs*`, `_wide_*` | график чата и рабочие файлы |
| `.peakclip.lock` | замок: PID и отпечаток процесса; старше 24 ч считается брошенным |

**Кэш (`app/cache/`).**

| Файл или папка | Кто пишет | Что хранит |
|---|---|---|
| `chat_<vod_id>.json` | `analyzer.py` | сообщения чата и покрытие сканом |
| `twitch_clip_<slug>.json`, `kick_meta_<id>.json`, `kick_chat_<id>.json` | `twitch_clip.py`, `kick_vod.py` | метаданные клипов; метаданные и чат Kick |
| `meta_<id>.json`, `yt_<id>.json` | `utils.py`, `youtube_analyzer.py` | метаданные yt-dlp (чтение) |
| `candidates/<vod_id>/`, `twitch_clips/`, `ml/`, `music/`, `footage/` | соответствующие модули | аудио кандидатов, снимки, модели, музыка, фон |
| `peakclip.sqlite3` | `storage.py`, `clip_store.py` | прогоны, кандидаты, версии, оценки |
| `youtube-cookies.txt` | вручную | cookies YouTube при проверке «не бот» |

**Сервис.** Postgres (`app/db.py`, `app/models`): задачи, история, клипы. Объектное
хранилище (`app/blobs/`, `jobs/uploads.py`) включается через `blobs.enabled()`; ссылки
подписываются при каждом чтении (живут 15 минут). Срок хранения — `retention_days` (7).

## 7. Переранжирование, перерисовка, дорезка, версии

- **Переранжирование без нового скана:** пул уже в `candidates.json` и `result.candidates`.
- **Перерисовка заголовка и субтитров** (`jobs/rerender.py:burn`): переписывает `.ass`,
  прожигает из `…clean.mp4` (при его отсутствии — из резервной копии исходника). Версия
  создаётся через `clip_versions.add`. Маршруты: `POST /api/clips/rerender-title`,
  `…-batch` (одна задача на пачку, очередь `render`), `…/restore-title`.
- **Перекадрирование** (`rerender_framing.py:render_framing`): пересчитывает вертикаль из
  чистого мастера выбранным режимом; для `manual`, `blur`, `crop` анализ лиц не запускается.
  Маршрут `POST /api/clips/rerender-framing`, переключение версии — `…/switch-version`.
- **Версии файлов** (`clip_versions.py`): v1 — исходник; хранится до 10 версий, активная не
  удаляется. Активная ставится жёсткой ссылкой под обычные имена; главный файл не
  переписывается на месте, а подменяется через `os.replace`.
- **Дорезка и замена** (`extend.py`): задача `kind='extend'` с `parent_id` = прогон, в той же
  очереди `gpu`; операции `add` и `replace` в `params.ops`. Моменты из пула
  (`moment_pool.py`), пул один раз расширяется (`widen`). Минуты не списываются, действует
  лимит клипов тарифа. Маршруты: `POST /api/jobs/{id}/clips`, `…/clips/{key}/replace`,
  `GET …/moments`. В локальном режиме — 501.
- **Удлинение клипа.** Отдельной функции нет. Ближайшее: явное окно `final_window` и
  `dynamic_duration` для sequential. Не проверено, есть ли сценарий, который задаёт окно вручную.

## 8. GPU, CPU, FFmpeg

- **Видео** (`encoder.py`): NVENC, если `_nvenc_works()` закодировал секунду `testsrc`;
  иначе libx264. Выбор кэшируется на процесс и един для всех трёх мест кодирования.
  NVENC: `-preset p4 -rc vbr -cq 27`. libx264: `-preset veryfast -crf 20`. Для заголовка:
  NVENC `p1` или libx264 `ultrafast -threads 4`. Ручной выбор: `PEAKCLIP_ENCODER`.
  Замер в `encoder.py`: на RTX 3050 Ti NVENC в ~2.5 раза быстрее libx264 при `cq 27`.
- **Потоки ffmpeg:** `cpu_budget()` читает квоту из `/sys/fs/cgroup/cpu.max`. Декодер —
  `PEAKCLIP_DECODE_THREADS`, граф — `PEAKCLIP_FILTER_THREADS` (по умолчанию `min(4, cpu_budget)`).
- **Речь** (`speech.py`): на GPU, если `ctranslate2.get_cuda_device_count()` > 0 и CUDA
  работает; иначе CPU. На GPU `float16`, на CPU `int8`. `PEAKCLIP_ASR_DEVICE=cpu` отключает GPU.
  Документы фиксируют: GPU и CPU дают разные субтитры и границы.
- **Контейнер** (`app/Dockerfile`, `docker-compose.yml`): ffmpeg из сборки BtbN с NVENC
  (Debian ffmpeg 7.1, по комментарию, неверно читает VOD с DMCA-заглушками). `WITH_GPU=true`
  ставит CUDA-библиотеки; NVENC требует capability `video`. Без GPU — `docker-compose.cpu.yml`.
- **Особенности ffmpeg:** шрифт субтитров в `_fonts/` и `fontsdir=_fonts`; цветокоррекция
  до ass; фон вертикали на копии 1/4 размера (`BLUR_DOWNSCALE`); точная нарезка без stream
  copy (`media_timing.py`). `--copy` в CLI несовместим с `final_window`.

## 9. Инцидент OOM-зависания и его урок

Источник: `docs/INCIDENT_2026-09-16_OOM_FREEZE.md` (16.09.2026). Интерфейс зависал при
нарезке 10-го клипа длинного VOD с прожигом заголовков; прожиг 1080p и 1920p падал с `SIGKILL: 9`.

Причины:

1. Шрифт копировался в папку клипов, а фильтр получал `:fontsdir=.`. libass сканирует
   все файлы текущей папки как шрифты. В папке лежали десятки видео по 50–120 МБ; один
   ffmpeg рос до 3.6 ГБ.
2. Два параллельных ffmpeg (горизонталь и вертикаль) и неограниченные потоки x264
   (`-threads 0`) давали 7+ ГБ при лимите WSL2 7.57 ГБ. Ядро убивало процесс.
3. Uvicorn с `PEAKCLIP_RELOAD` не реагировал на смерть дочернего процесса.

Исправления по документу: шрифт в изолированной `_fonts/` (память одного ffmpeg с 3632 МБ
до 260 МБ, `cutter.py:prepare_subtitle_burn`); `-threads 4` для x264 при прожиге заголовка
(`encoder.py`); прожиг горизонтали и вертикали — последовательно (документ ссылается на `app/app.py`).

Урок: никогда не давать libass/fontconfig папку с видео как `fontsdir`; ограничивать потоки
ffmpeg явно; не запускать несколько тяжёлых кодирований параллельно в одном процессе сервера;
проверять память на реальной папке прогона.

Проверено в текущем коде: `fontsdir=_fonts` и `-threads 4` на месте. Параллельный прожиг
остался: `app/jobs/rerender.py`, около строки 694, `ThreadPoolExecutor(max_workers=len(indexed_targets))`
жжёт горизонталь и вертикаль одновременно. Последовательного варианта в `app/app.py` не найдено.
Память на CPU-пути при двух процессах libx264 не проверена; на NVENC риск иной, два процесса на одном чипе.

## 10. Отмена (Stop) и частичные результаты

1. Кнопка «Stop» → `POST /api/jobs/{id}/cancel` (`app/api/routers/public.py`).
2. Сервис (`jobs/service.py:cancel`): задача в очереди сразу становится `cancelled` и
   снимается из RQ; идущая получает мягкий флаг в Redis (`bus.request_cancel`). Локально —
   `progress.request_cancel()` (`jobs/local.py:cancel`).
3. Пайплайн проверяет флаг через `progress.check_cancelled()` (`cutter.py`, `kick_vod.py`,
   `local_ml_output.py`, `jobs/extend.py`) и бросает `InterruptedError`.
4. Наблюдатель в воркере (`runner.py:_supervisor`) раз в секунду проверяет флаг и вызывает
   `progress.request_cancel()`. Тот терминирует зарегистрированные процессы, то есть текущий
   ffmpeg. Без этого отмена ждала бы конца кодирования (в комментарии замерено 52 с).
5. `force_stop` (`service.py:281`) шлёт RQ `send_stop_job_command`. Вызова из API не найдено:
   не проверено, откуда её используют.

Итог: `cancelled` (в `pipeline` — через `store.finish_run`, в `runner` — текст «Задача отменена
пользователем»). Отказ квоты даёт `error` с причиной тарифа.

Что остаётся: клипы, уже опубликованные через `on_clip`, сохраняются (в сервисе — в
`Job.result.clips` через `_save_partial`; локально — в памяти задачи). Файлы уже нарезанных
клипов остаются, `clips.csv` не пишется (индекс после цикла). Как UI показывает такой прогон,
не проверено. Рабочие файлы убирает `sweep_work_files`. Ошибка одного клипа не роняет
остальные (прогон получает `partial`), но `InterruptedError`, `MemoryError`, `SourceBlocked`
и `ENOSPC` пробрасываются.

### 10.1. Лайв-нарезка Twitch и Kick

CPU-процесс `stream-watcher` пишет HLS в `output/<job>/stream/` и подаёт в причинный детектор события Twitch IRC или Kick Centrifugo. Кольцо хранит шесть минут, а окна ждущих моментов закрепляют нужные сегменты. Пересекающиеся окна используют одни файлы. Лимит spool составляет 2 ГиБ на сессию, под временные файлы резки выделяется отдельный резерв. Реклама и потери сегментов становятся разрывами. Склейка возвращает фактические границы, и cutter пропускает момент, если событие осталось за ними или доступный клип слишком короткий.

Postgres хранит очередь моментов. RQ-задача в `stream` даёт GPU-воркеру сигнал взять готовое окно. За проход берётся до двух моментов, а когда в `render` или `gpu` ждут задачи, берётся один. Готовые файлы передаются publisher. Клип появляется в интерфейсе после подтверждения загрузки в S3.

Кнопка «Закончить поиск моментов» и конец эфира фиксируют границу записи. Захват прекращается, свободные сегменты удаляются, оставшиеся моменты дорезаются и публикуются в пределах трёх минут. После финализации освобождаются закреплённые файлы и остаток spool. Нарезка записи эфира при наличии архива запускается отдельно с обычными квотами.

## 11. Ловушки

1. ASR по умолчанию расходится: `run.py --asr-model` — `small`, `pipeline.run_pipeline` и
   `api/schemas.py` — `large-v3-turbo`. CLI и сайт дают разные субтитры.
2. `mode=sequential` для Twitch и Kick не отклоняется ни схемой, ни `create_job`. Пайплайн
   для Twitch идёт в `analyze_twitch_vod`, и режим молча становится `highlights`.
3. `local_ml` — только Twitch и Kick (highlights, без слепого A/B) и YouTube с картой
   перемоток. Модель YouTube-replay несовместима с Kick.
4. `--copy` несовместим с `final_window`. `delay_compensation` вычитается из пика: ранние пики упираются в 0.
5. `videoOffsetSeconds` у Twitch Clip — примерно конец клипа, а не начало.
6. Повторный запуск того же VOD в одной папке даёт `RuntimeError` из-за замка.
7. `sources.py` проверяет только первый адрес; перенаправления yt-dlp не проверяются
   (защита — правила исходящего трафика воркера, `docs/DEPLOY.md`).
8. YouTube может требовать вход («не бот»): `cache/youtube-cookies.txt` или `PEAKCLIP_YTDLP_COOKIES`.
9. `vertical.py` — не пакет: запуск как `py src/vertical.py`. Режим `auto` без лиц даёт `blur`.
10. `docs/superpowers/` описывает решения и планы, а не текущее поведение. Факты — в коде.

## 12. Не проверено

- UI после отмены без `clips.csv` (раздел 10); безопасность параллельного прожига на CPU (раздел 9).
- Разбор ответа yt-dlp в `get_heatmap_moments`; алгоритм `get_silences`.
- Полный список переменных окружения (найден по grep, со справочником не сверен).
- Списание минут при отмене (`quota.settle`); фронтенд (`frontend/`) не читался.

## 13. Где читать дальше

`docs/INCIDENT_2026-09-16_OOM_FREEZE.md` (память и прожиг); `app/docs/KICK_VOD.md` (Kick);
`app/README.md` (установка, CLI, вертикаль); `docs/superpowers/specs/2026-08-30-vertical-format-design.md`
(спецификация вертикали); `docs/DEPLOY.md` (выкат и исходящий трафик).
