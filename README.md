# Peakclip

> **Публічна копія для показу.** Робочий репозиторій приватний. Історію
> перенесено повністю: 1 039 комітів, починаючи з 29.08.2026 — див.
> [HISTORY.md](HISTORY.md). Далі в цьому README і в `docs/` — робоча
> документація російською.

## Про проєкт коротко

PeakClip — сервіс, який сам нарізає стріми на вертикальні кліпи для TikTok і
YouTube Shorts. Користувач дає посилання на запис або прямий ефір (Twitch, Kick,
YouTube) і отримує готові кліпи 9:16 із субтитрами й заголовками.

- **Пошук моментів:** сплески чату й ранжувальник LightGBM LambdaRank на ознаках
  чату, звуку, мовлення й тексту.
- **Монтаж:** межі кліпу й субтитри за розпізнаванням мовлення (faster-whisper),
  кадр 9:16 зі стеженням за мовцем (Active Speaker Detection, ONNX), заголовки
  від локальної LLM.
- **Live-нарізка** Twitch і Kick під час ефіру.
- **Сервіс:** FastAPI, PostgreSQL, черга Redis/RQ на GPU (NVENC), S3, Docker;
  інтерфейс на React 19.
- **Розробка з AI-агентами:** Codex пише код, Claude робить рев'ю, людина ставить
  задачі й ухвалює рішення — див. [HISTORY.md](HISTORY.md#як-ведеться-розробка).

---

Peakclip находит сильные моменты в Twitch VOD по активности чата и нарезает
клипы. Для YouTube доступны нарезка по Most Replayed и последовательный режим.
Границы уточняются по речи или паузам; приложение также умеет делать динамические субтитры,
генерировать и редактировать стильные заголовки (с быстрым аппаратным пере-прожигом в MP4)
и создавать вертикальные 9:16 версии роликов с умной раскладкой «вебка + геймплей»
и трекингом говорящего (Active Speaker Detection).

## Что скачает новый разработчик

```text
Peakclip/
├── app/                  бэкенд: пайплайн, модульный API, зависимости и тесты
│   ├── app.py            точка запуска FastAPI сервера
│   ├── settings.py       централизованная конфигурация окружения и портов
│   ├── api/              модульная маршрутизация (public, lab, spa), схемы и состояние
│   ├── run.py            CLI
│   ├── src/              ядро (пайплайн, нарезка, субтитры, заголовки, кадрирование)
│   ├── tests/            автоматические проверки и сценарии
│   ├── docs/             документация ML, таймингов и архитектуры
│   └── bench/            инструменты разметки и эталонные данные (ASD, диалоги)
├── frontend/             интерфейс: React + Vite (главная, профиль, обучение, сравнение)
├── docs/                 карта документации, архитектурные планы и история решений
├── .agents/              правила и навыки для AI-инструментов разработки
├── CLAUDE.md             локальные правила работы с интерфейсом
└── README.md             этот файл
```

Бэкенд находится в `app/`, интерфейс — в `frontend/`. Папки `cache/`,
`output/`, `.venv/`, `bin/`, `.worktrees/`, `frontend/node_modules/` и
`frontend/dist/` локальные и в Git не входят. Они могут появиться после установки
или запуска. Датасеты, модели, скачанные видео и секреты также не публикуются.

## Самый простой запуск

Нужны Docker Desktop, Git и Node.js 22+ (dev-стек монтирует собранный
`frontend/dist` с хоста поверх файлов интерфейса в образе):

```bash
git clone https://github.com/Deversatorg/PeakClip.git
cd PeakClip/frontend
npm ci
npm run build
cd ../app
docker compose up --build
```

После запуска откройте <http://localhost:8420>. Интерфейс также собирается внутри
образа, но в dev-стеке его закрывает монтирование `frontend/dist` с хоста.
Результаты появятся в `app/output`, кэш — в
`app/cache`.

Контейнер по умолчанию использует видеокарту NVIDIA — так же, как локальный
запуск на той же машине: распознавание речи на CUDA и кодирование через NVENC.
На машине без NVIDIA:

```bash
docker compose -f docker-compose.yml -f docker-compose.cpu.yml up --build
```

## Запуск через Python

Нужны Python 3.13 (та же версия, что в контейнере), Node.js 22+ и
`ffmpeg`/`ffprobe` в `PATH`. `yt-dlp` устанавливается из requirements. На
Windows можно вместо `PATH` положить `ffmpeg.exe` и `ffprobe.exe` в локальную
папку `app/bin/`.

```powershell
git clone https://github.com/Deversatorg/PeakClip.git
cd Peakclip\frontend
npm install
npm run build
cd ..\app
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt -r requirements-asr.txt -r requirements-cv.txt -r requirements-asd.txt
.\.venv\Scripts\python.exe app.py
```

С NVIDIA добавьте `-r requirements-asr-gpu.txt`. Этот набор совпадает с
содержимым контейнера. Версии всех пакетов закреплены в
`app/constraints.txt`: локальная установка и образ получают одни и те же.

ASR можно не устанавливать: тогда приложение использует поиск пауз. Без
`requirements-cv.txt` и `requirements-asd.txt` вертикальное кадрирование
работает проще: без слежения за лицами и за говорящим.

Для работы над интерфейсом не нужно пересобирать его после каждой правки:
запустите бэкенд (`app.py`) и в `frontend/` — `npm run dev`, затем откройте
<http://localhost:3000>. Vite обновляет страницу сам, а запросы к `/api` и
`/files` проксирует на порт 8420.

## Где что искать

- AI-агенту и новому разработчику сначала: [docs/AI_HANDOFF.md](docs/AI_HANDOFF.md)
- Ветки и рабочие деревья: [docs/BRANCHES.md](docs/BRANCHES.md); разработка и тесты: [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md)
- Архитектура: [docs/architecture/](docs/architecture/) (бэкенд, пайплайн, фронтенд, ML)
- Обычная разработка приложения: [app/README.md](app/README.md)
- Интерфейс: [frontend/README.md](frontend/README.md)
- ML, обучение и timing: [app/docs/ML_GUIDE.md](app/docs/ML_GUIDE.md)
- Актуальное состояние ML: [app/docs/PROJECT_STATUS.md](app/docs/PROJECT_STATUS.md)
- Карта всей документации: [docs/README.md](docs/README.md)
- История объединения веток и локальные данные: [app/docs/INTEGRATION.md](app/docs/INTEGRATION.md)
- План перехода к multi-user бэкенду: [docs/superpowers/plans/2026-09-14-backend-deploy-plan.md](docs/superpowers/plans/2026-09-14-backend-deploy-plan.md)

## Проверка изменений

Для первого полного прогона установите зависимости разработки:

```powershell
cd Peakclip\app
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
cd ..
```

```powershell
$env:MPLBACKEND = 'Agg'
$env:PYTHONIOENCODING = 'utf-8'
.\app\.venv\Scripts\python.exe app\tests\run_all.py
node --test app\tests\test_training_preview.cjs
```

Часть Python-тестов и JavaScript-тест читают исходники из `frontend/src`.
Python-тесты не обращаются к реальным
VOD. `requirements-dev.txt` включает ML/ASR-библиотеки только для полного
тестирования; данные и модели он не скачивает. Внешний вид интерфейса
проверяется вручную согласно `CLAUDE.md`.
