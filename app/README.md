# Приложение Peakclip

Эта папка содержит весь исполняемый код. Команды ниже запускаются из `app/`.

## Основные точки входа

| Путь | Назначение |
|---|---|
| `app.py` | FastAPI, веб-страницы и HTTP API |
| `run.py` | запуск нарезки из командной строки |
| `src/pipeline.py` | общий Twitch/YouTube-пайплайн |
| `src/analyzer.py` | поиск Twitch-моментов по чату |
| `src/cutter.py` | скачивание, границы, кодирование и субтитры |
| `web/` | главная, обучение и сравнение моделей |
| `tests/` | автономные тестовые файлы и общий раннер |
| `docs/` | ML, обучение и timing-эксперименты |
| `bench/` | небольшие эталонные данные ASR/framing |

`cache/`, `output/`, `.venv/`, `bin/` и `assets/retention_footage/` создаются
или наполняются локально и не входят в репозиторий.

## Локальная установка

Нужны Python 3.10+ и `ffmpeg`/`ffprobe` в `PATH`. На Windows бинарники также
можно положить в создаваемую вручную папку `bin/`.

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m pip install -r requirements-asr.txt
.\.venv\Scripts\python.exe app.py
```

Откройте <http://localhost:8420>. Дополнительные возможности:

- `requirements-cv.txt` — лица при вертикальном кадрировании;
- `requirements-asr-gpu.txt` — ускорение ASR на совместимой NVIDIA GPU;
- `requirements-ml.txt` — локальное обучение и сравнение LightGBM.

Без ASR приложение продолжает работать и ищет границы по паузам. Без CV
вертикальное кадрирование использует остальные сигналы. ML-зависимости обычной
нарезке не нужны.

## Docker

```bash
docker compose up --build
```

Обычный сервис включает ASR и CV и сохраняет `output/` и `cache/` на хосте.
Профили для разработки модели описаны в [docs/INTEGRATION.md](docs/INTEGRATION.md).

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
node --test app\tests\test_training_preview.cjs
```

Навигация по ML и экспериментальным документам находится в
[docs/ML_GUIDE.md](docs/ML_GUIDE.md) и [../docs/README.md](../docs/README.md).
