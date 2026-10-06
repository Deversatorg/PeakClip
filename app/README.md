# Приложение Peakclip

Эта папка содержит весь исполняемый код. Команды ниже запускаются из `app/`.

## Основные точки входа

| Путь | Назначение |
|---|---|
| `app.py` | инициализация FastAPI, подключение роутеров и запуск сервера |
| `settings.py` | централизованная конфигурация окружения, портов и путей |
| `api/` | модульная маршрутизация (`public.py`, `lab.py`, `spa.py`), Pydantic-схемы и состояние |
| `run.py` | запуск нарезки из командной строки |
| `src/pipeline.py` | общий Twitch/YouTube-пайплайн обработки |
| `src/analyzer.py` | поиск моментов Twitch по чату |
| `src/cutter.py` | скачивание, границы, кодирование и субтитры |
| `src/title_engine.py`| ИИ-генерация заголовков и наложение оверлеев |
| `src/vertical.py` | каскад вертикального 9:16 кадрирования (`layout`, `asd`, `smart`, `blur`) |
| `src/framing.py`, `src/webcam.py` | детекция веб-камеры и расчет геометрии сплит-раскладки |
| `src/asd.py` | Active Speaker Detection (слежение за говорящим) |
| `../frontend/` | интерфейс на React: главная, профиль, обучение и сравнение моделей |
| `tests/` | автономные тестовые сценарии и общий раннер |
| `docs/` | ML, обучение, timing-эксперименты и архитектура |
| `bench/` | эталонные данные и веб-инструменты разметки диалогов и спикеров |

`cache/`, `output/`, `.venv/`, `bin/` и `assets/retention_footage/` создаются
или наполняются локально и не входят в репозиторий.

## Локальная установка

Нужны Python 3.13 (как в контейнере) и `ffmpeg`/`ffprobe` в `PATH`. На Windows
бинарники также можно положить в создаваемую вручную папку `bin/`.

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt -r requirements-asr.txt -r requirements-cv.txt -r requirements-asd.txt
cd ..\frontend; npm install; npm run build; cd ..\app   # интерфейс, один раз и после его правок
.\.venv\Scripts\python.exe app.py
```

Откройте <http://localhost:8420>. `app.py` раздаёт собранный интерфейс из
`../frontend/dist`; без сборки на странице будет подсказка, как её сделать. Этот набор совпадает с обычным контейнером;
версии закреплены в `constraints.txt`. Дополнительно:

- `requirements-asr-gpu.txt` — ASR на NVIDIA GPU (в контейнере включён по умолчанию);
- `requirements-ml.txt` — локальное обучение и сравнение LightGBM.

Без ASR приложение продолжает работать и ищет границы по паузам. Без CV
вертикальное кадрирование использует остальные сигналы. ML-зависимости обычной
нарезке не нужны.

## Docker

```bash
docker compose up --build
```

Обычный сервис включает ASR, CV, модель говорящего и GPU и сохраняет
`output/` и `cache/` на хосте. Профили для разработки модели описаны в
[docs/INTEGRATION.md](docs/INTEGRATION.md).

Контейнер обязан работать так же, как локальный запуск, поэтому:

- версии пакетов закреплены в `constraints.txt` — его читают и локальная
  установка, и образ;
- распознавание речи и кодирование идут на GPU (CUDA и NVENC), как локально.
  Это влияет на результат, а не только на скорость: на GPU и CPU
  распознавание работает в разных режимах, и субтитры и границы клипов
  выходят разными;
- субтитры прожигаются одним и тем же шрифтом из `assets/fonts`;
- тесты смонтированы в контейнер и запускаются там той же командой:

```bash
docker compose exec peakclip python tests/run_all.py --python-only
```

Без NVIDIA: `docker compose -f docker-compose.yml -f docker-compose.cpu.yml up --build`.
Код тот же — он сам проверяет железо и уходит на CPU, как и локально.

## CLI

```powershell
.\.venv\Scripts\python.exe run.py "https://www.twitch.tv/videos/VOD_ID"
.\.venv\Scripts\python.exe run.py "https://youtu.be/VIDEO_ID" --platform youtube
```

Полный список параметров: `.\.venv\Scripts\python.exe run.py --help`.
`Peakclip.bat` — короткий Windows-запуск для Twitch; если рядом есть `.venv`,
он автоматически использует её Python.

## Тесты

Сначала из `app/` установите полный набор тестовых зависимостей:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
```

Затем из корня репозитория:

```powershell
$env:MPLBACKEND = 'Agg'
$env:PYTHONIOENCODING = 'utf-8'
.\app\.venv\Scripts\python.exe app\tests\run_all.py
```

Навигация по ML и экспериментальным документам находится в
[docs/ML_GUIDE.md](docs/ML_GUIDE.md) и [../docs/README.md](../docs/README.md).

## Vertical framing: one Smart 9:16 router

`auto` first makes one cheap visual pass, chooses one template from the scene
around the peak, validates it against the complete clip and keeps that template
for the whole result. It runs Light-ASD only for scenes with 2–4 meaningful
participants; webcam/screen layouts and groups with more than four people skip
that expensive stage.

| internal template | result |
|---|---|
| `webcam_screen` | large persistent webcam above the complete streamer screen |
| `conference_speaker` | active call participant above a compact full call grid |
| `speaker_focus` | cuts between confidently detected speakers |
| `dual_people` | rare fallback for two distant people when speaker evidence is weak |
| `group_overview` | preserves the complete group instead of guessing among 5+ faces |
| `face_smart_crop` / `smart_crop` | tracks the person or the visually important action |

Manual `blur`, `crop`, `static`, `smart`, `speakers`, `asd` and `layout` API/CLI
modes remain available for compatibility and diagnostics. The result includes
`vertical_template`, confidence and a decision reason; detailed stage timings
are written to the run log.

Measured on 15 human-labelled clips (share of speech time with the person who
is actually talking inside the frame): the cascade went from **53% to 69%**.
See `docs/superpowers/plans/` for the numbers behind each step.

The `asd` rung needs `requirements-asd.txt` plus face detection. Without either
it declines and the framing behaves exactly as it did before — check
`/api/health`, which reports `asr`, `faces` and `asd` separately, each with
which half is missing.

The model is `bin/models/active_speaker_light_asd.onnx` (Light-ASD, CVPR 2023,
MIT), committed to the repo because we exported it ourselves and it is not
downloadable anywhere. To rebuild it see `tools/export_asd_model.py`.

Compare rungs on a clip yourself — renders every rung and stacks them side by
side, which is the only way to judge framing that a number cannot:

```bash
py src/vertical.py "some clip.mp4" --bench
```

## Labelling "who is speaking" (bench)

The framing rung that follows the speaker can only be judged against clips
where a human has said who actually spoke. That labelling now happens in a
browser instead of a text editor:

Only clips with **two or more people** are worth labelling — in gameplay or
dashcam footage there is nobody to pick between. The reference set has just two
such clips, so the real material comes from your own runs:

```bash
py bench/find_dialogue.py output          # find clips that actually have a conversation
py bench/label_ui.py --dialogue output/<stream>/dialogue_clips.json
```

`find_dialogue.py` probes eight frames per clip, keeps the ones where the
detector reliably sees two or more faces, and drops repeats of the same moment
(one event gets re-cut on every run, so a folder holds ten files of the same
scene). Labelling the reference clips or one file directly still works:

```bash
py bench/label_ui.py                                  # the reference clips
py bench/label_ui.py "output/Some stream_123/clip_4.mp4"   # a single clip
py bench/label_ui.py "output/Some stream_123"              # a whole run
```

Open the printed address. Phrase boundaries come from ASR, people are shown as
face thumbnails, and one keypress (`1`…`9`, or `0` for unclear) assigns a
speaker and moves on. Every answer is written to `<clip>.speakers.json`
immediately. Score the result with `py bench/score_speakers.py`.

## Tests
```bash
py tests/run_all.py              # Python and Node.js tests, with a summary
py tests/run_all.py framing asr  # only files matching those names
py tests/run_all.py --python-only # app container without Node.js
py tests/test_framing.py         # one file, while working on it
```
Tests are scripts with their own checks, not pytest functions — they read as
reasoning rather than as a list of assertions. Each runs in its own process,
because they patch module globals (`speech.get_speech_segments`,
`cutter.subprocess.run`) and sharing one process would make the run order
matter.

`pytest tests` works too and collects the same files (see `tests/conftest.py`).
On Windows prefix it with `PYTHONIOENCODING=utf-8`, otherwise pytest prints the
Cyrillic in failure reports escaped.

## Running the stages separately
```bash
py src/analyzer.py "https://www.twitch.tv/videos/VOD_ID"          # peaks + plot
py src/cutter.py   "https://www.twitch.tv/videos/VOD_ID" --times 0:09:45 0:12:00
```

## Заголовки, стилизация и быстрый прожиг (Titling & NVENC)

Приложение автоматически генерирует контекстные вирусные заголовки клипов с помощью LLM (поддерживаются локальные модели через Ollama — Qwen2.5/DeepSeek, а также OpenAI и Gemini при наличии API-ключей в `settings.py` / `.env`).

В веб-интерфейсе доступны:
- **Интерактивный редактор заголовка**: мгновенный оверлей поверх видео без рендера файла.
- **Настройка стилей (Title Styles)**: выбор шрифта, размера, цвета текста и обводки, плашки (подложки) и положения на экране (верх/центр/низ).
- **Быстрый аппаратный пере-прожиг**: эндпоинт `/api/jobs/{job_id}/clips/{clip_id}/burn-title` пересобирает MP4 через NVENC (`h264_nvenc`) за доли секунды. Для рендера используются чистые мастер-клипы (`master_clean`), что исключает наслоение плашек или дублирование субтитров.
- **Пакетный прожиг («Burn All»)**: кнопка и эндпоинт `/api/jobs/{job_id}/burn-all-titles` для параллельного применения выбранного стиля и текста ко всем клипам прогона.

## Модульная архитектура бэкенда (`app/api/`)

Бэкенд разделен на независимые модули с единой точкой владения состоянием:
- `settings.py` — централизованная конфигурация окружения, портов, директорий и API-ключей.
- `api/schemas.py` — строгая валидация Pydantic-моделей входящих запросов и ответов.
- `api/state.py` — потокобезопасное хранение глобального состояния прогонов и задач.
- `api/routers/public.py` — публичные маршруты жизненного цикла задач (`/api/jobs`), проверка здоровья железа (`/api/health`), сохранение фидбека и прожиг заголовков.
- `api/routers/lab.py` — исследовательские эндпоинты обучения ML (`/api/training/*`), слепого сравнения моделей (`/api/model-comparison/*`) и разметки.
- `api/routers/spa.py` — статическая раздача собранного React frontend и SPA-маршрутизация.
- `obs/` — наблюдаемость сервиса: `failures.py` разводит ошибку прогона на
  причину для человека и стек для разбора, `journal.py` помечает каждую запись
  журнала `job_id` (в проде — по объекту на строку), `metrics.py` считает
  числа для Prometheus в момент запроса. Дашборд и правила оповещений лежат
  файлами в `monitoring/` и заводятся при старте стека, а не кликами.

План перехода сервиса к многопользовательской продакшен-архитектуре (PostgreSQL, фоновые воркеры на GPU через Redis/RQ, приватное хранилище S3/R2 с presigned URL) подробно описан в [../docs/superpowers/plans/2026-09-14-backend-deploy-plan.md](../docs/superpowers/plans/2026-09-14-backend-deploy-plan.md).
