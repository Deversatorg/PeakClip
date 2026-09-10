# Peakclip

Peakclip находит сильные моменты в Twitch VOD по активности чата и нарезает
клипы. Для YouTube доступны нарезка по Most Replayed и последовательный режим.
Границы уточняются по речи или паузам; приложение также умеет делать субтитры,
заголовки и вертикальные версии роликов.

## Что скачает новый разработчик

```text
Peakclip/
├── app/                  приложение, зависимости и тесты
│   ├── app.py            веб-сервер и API
│   ├── run.py            CLI
│   ├── src/              рабочий код
│   ├── web/              интерфейс
│   ├── tests/            автоматические проверки
│   ├── docs/             документация ML и timing
│   └── bench/            небольшие эталонные данные для тестов
├── docs/                 карта документации и история решений
├── .agents/              правила для AI-инструментов разработки
├── CLAUDE.md             локальные правила работы с интерфейсом
└── README.md             этот файл
```

Код находится только в `app/`. Папки `cache/`, `output/`, `.venv/`, `bin/` и
`.worktrees/` локальные и в Git не входят. Они могут появиться после установки
или запуска. Датасеты, модели, скачанные видео и секреты также не публикуются.

## Самый простой запуск

Нужны Docker Desktop и Git:

```bash
git clone https://github.com/AlexandrGarkaviy/Peakclip.git
cd Peakclip/app
docker compose up --build
```

После запуска откройте <http://localhost:8420>. Результаты появятся в
`app/output`, кэш — в `app/cache`.

Контейнер по умолчанию использует видеокарту NVIDIA — так же, как локальный
запуск на той же машине: распознавание речи на CUDA и кодирование через NVENC.
На машине без NVIDIA:

```bash
docker compose -f docker-compose.yml -f docker-compose.cpu.yml up --build
```

## Запуск через Python

Нужны Python 3.13 (та же версия, что в контейнере) и `ffmpeg`/`ffprobe` в
`PATH`. `yt-dlp` устанавливается из requirements. На Windows можно вместо
`PATH` положить `ffmpeg.exe` и `ffprobe.exe` в локальную папку `app/bin/`.

```powershell
git clone https://github.com/AlexandrGarkaviy/Peakclip.git
cd Peakclip\app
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

## Где что искать

- Обычная разработка приложения: [app/README.md](app/README.md)
- ML, обучение и timing: [app/docs/ML_GUIDE.md](app/docs/ML_GUIDE.md)
- Актуальное состояние ML: [app/docs/PROJECT_STATUS.md](app/docs/PROJECT_STATUS.md)
- Карта всей документации: [docs/README.md](docs/README.md)
- История объединения веток и локальные данные: [app/docs/INTEGRATION.md](app/docs/INTEGRATION.md)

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

Для JavaScript-теста нужен Node.js 18+. Python-тесты не обращаются к реальным
VOD. `requirements-dev.txt` включает ML/ASR-библиотеки только для полного
тестирования; данные и модели он не скачивает. Внешний вид интерфейса
проверяется вручную согласно `CLAUDE.md`.
