# Peakclip — локальный поиск моментов Twitch

Peakclip находит кандидатов по реакции чата, режет превью и позволяет честно
сравнить baseline с локальной LightGBM-моделью. Обычная страница `/` по-прежнему
использует baseline по умолчанию.

Текущий экспериментальный этап — `/compare`:

```text
VOD Бустера → 40 чатовых кандидатов → transcript + acoustics
→ 40 кэшируемых 720p-превью → слепые оценки 0–3/invalid
→ слепой top-10 A/B → reveal → graded LightGBM v3
→ числовой gate → отдельный слепой baseline-v3 gate на готовых preview
```

Twitch Clips, Ollama и Telegram-лор в graded v3 не участвуют. Validation и test
защищены от попадания в обучение на уровне loader-а. Новая модель сохраняется
как staged и не заменяет production baseline автоматически. Старые A/B-голоса
относятся к предыдущей active-модели и не допускают новую v3 к test.

Фактические числа, роли VOD, схема разметки, API, gate модели и команды находятся
в подробном документе [PROJECT_STATUS.md](PROJECT_STATUS.md).
Машиночитаемый снимок: [project-audit.json](project-audit.json).

## Быстрый запуск

Из каталога `app`:

```powershell
py -m pip install -r requirements.txt
py app.py
```

Откройте:

- `http://localhost:8420/` — обычная нарезка;
- `http://localhost:8420/compare` — новая слепая проверка 40 кандидатов;
- `http://localhost:8420/training` — старый бинарный интерфейс, оставленный для совместимости.

ML-зависимости:

```powershell
py -m pip install -r requirements-ml.txt
```

Docker:

```powershell
docker compose up --build
```

## Данные и аудит

В новом клоне хранилище создаётся в `app/cache`. В старом checkout после
переезда автоматически используется существующий `phase0/cache`, чтобы не
потерять датасет; путь можно явно задать через `PEAKCLIP_CACHE_DIR`.

```powershell
# Dry-run объединения старого worktree cache
python scripts/consolidate_cache.py

# Backup обеих SQLite и применение идемпотентного слияния
python scripts/consolidate_cache.py --apply

# Перегенерировать документацию из SQLite/model registry
python scripts/audit_project.py
```

## Тесты

```powershell
python -m unittest discover -s tests -v
docker compose config
docker compose --profile ml config
docker compose --profile semantic config
```
