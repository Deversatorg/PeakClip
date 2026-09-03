# Peakclip: проверяемый статус проекта

Сгенерировано: `2026-09-03T15:39:25.732907+00:00`

## Единый источник истины

- SQLite: `C:\projects\PeakClip\phase0\cache\peakclip.sqlite3`
- Model registry: `C:\projects\PeakClip\phase0\cache\ml\model_registry.json`
- Runs: 23; candidates: 485; annotations: 281; VOD с оценками: 17.
- Graded 0–3: `{"0": 129, "1": 36, "2": 96, "3": 16}`; invalid: 4; known viral: 4.
- Старые verdict: `{"approve": 66, "reject": 95, "skip": 24}`.

## Роли VOD

| VOD | Роль | Примечание |
|---|---|---|
| 2810402852 | training | registered model training VOD |
| 2812816602 | validation | protected graded validation VOD |
| 2828710559 | training | registered model training VOD |
| 2833694987 | training | registered model training VOD |
| 2837096294 | validation | protected graded validation VOD |
| 2838081978 | training | registered model training VOD |
| 2840607471 | training | registered model training VOD |
| 2842369291 | training | registered model training VOD |
| 2844190712 | training | registered model training VOD |
| 2847839882 | training | registered model training VOD |
| 2848779052 | training | registered model training VOD |
| 2849652587 | training | registered model training VOD |
| 2852399773 | validation | protected graded validation VOD |
| 2854332317 | training | registered model training VOD |
| 2858844591 | training | registered model training VOD |
| 2859763958 | training | registered model training VOD |
| 2861625404 | training | registered model training VOD |

## Доступность признаков

- Media status: `{"missing": 60, "no_speech": 18, "ok": 407}`
- Кандидатов с текстом транскрипта: 407
- Twitch status: `{"error": 305, "missing": 180}`

## Модели

- Active `early`: `20260901T184514Z-media-early-e6dc9d33`, features `media`, trained VOD: 14, deployment gate: True.
- Graded v3 ещё не обучена: validation готова, нужны три новых training VOD.

## Зафиксированный validation-отчёт

- Полностью размечено VOD: 3; готово для v3: True.
- A/B: `{"baseline": 1, "reranked": 1, "tie": 1}`.
- Candidate misses: 1; ranking misses: 0.
- Худшая разница ML − baseline по NDCG@10: `-0.25319494597070114`.

| Метод | NDCG@5 | NDCG@10 | Precision@10 | Recall@10 | Viral Recall@10 |
|---|---:|---:|---:|---:|---:|
| baseline | 0.599 | 0.649 | 0.600 | 0.382 | 0.833 |
| heuristic | 0.539 | 0.556 | 0.600 | 0.396 | 0.833 |
| ml | 0.538 | 0.645 | 0.667 | 0.438 | 0.167 |

## Намеренно не участвует в graded v3

- Twitch Clips
- weak labels
- Ollama
- Telegram lore
- manual notes
- external URLs
- streamer_id as a numeric feature

## Следующий проверяемый шаг

1. Validation зафиксирована и не переносится в training.
2. Разметить по 40 кандидатов на трёх новых VOD с ролью `training`.
3. Запустить `python train_ranker.py --graded-v3 --experimental`.
4. Только если v3 проходит gate, проверить её на одном новом VOD с ролью `test`.

## Реализованный поток `/compare`

```text
VOD Бустера → 40 чатовых кандидатов → media/early признаки
→ 40 кэшируемых 720p-превью → слепая оценка каждого по шкале 0–3
→ слепой top-10 A/B → submit → раскрытие baseline/ML и full-pool метрики
```

- До submit API не возвращает mapping, названия алгоритмов, ranks или ML score.
- Порядок карточек случаен, стабилен для run и восстанавливается после перезагрузки.
- Черновик сохраняется после каждого действия; submit требует ответ по каждому готовому preview.
- `invalid` исключается из обучения и используется для сломанного видео/звука.
- Главная страница по-прежнему использует baseline; ML v3 там не активируется.

## Схема разметки

| relevance | Значение |
|---:|---|
| 0 | Плохой момент, публиковать не стоит |
| 1 | Есть интересное, но клип слабый |
| 2 | Хороший клип |
| 3 | Очень сильный клип |

Дополнительно хранятся типы момента, issue tags, `known_viral`, ссылка, правки границ ±30 секунд и заметка. Старые reject/approve мигрируют в 0/2 с весом 0.5; новые оценки имеют вес 1.0; skip не обучает модель.

## Graded LightGBM v3

- LambdaRank, `label_gain=[0,1,3,7]`, группировка по VOD.
- Признаки: чат, акустика, статистики транскрипта, fold-local TF-IDF+SVD.
- Validation/test исключаются loader-ом. Validation/test текст не участвует в словаре TF-IDF.
- Twitch Clips, weak labels, Ollama, lore, заметки и URL не входят в v3.
- Bundle содержит LightGBM, препроцессор и версионированную схему признаков.
- Обученная v3 сохраняется как `staged_v3`; active early-модель не заменяется.

Validation gate одновременно требует: +0.05 среднего NDCG@10 к baseline; NDCG@10 выше heuristic; Precision@10 и known-viral Recall@10 не ниже baseline; худшая потеря одного VOD не ниже -0.10; минимум две A/B победы ML и ни одного поражения.

## Команды

Из каталога `phase0`:

```powershell
# Проверить расхождение двух cache без изменений
python scripts/consolidate_cache.py
# Сделать timestamped backup и применить идемпотентное слияние
python scripts/consolidate_cache.py --apply
# Перегенерировать этот Markdown и машиночитаемый JSON
python scripts/audit_project.py
# После полной разметки validation и training
python train_ranker.py --graded-v3 --experimental
# Ручной повтор финализации уже отправленного одноразового test
python train_ranker.py --finalize-test RUN_ID
```

Native worktree автоматически использует канонический cache. Явно путь можно задать через `PEAKCLIP_CACHE_DIR`; Docker использует `PEAKCLIP_CACHE_HOST_DIR` и `/app/cache`.

## API нового review

- `POST /api/model-comparison/jobs` — создать full-pool run.
- `GET /api/model-comparison/jobs/{job_id}` — прогресс и готовые карточки.
- `GET /api/model-comparison/runs/{run_id}` — восстановить run.
- `PUT /api/model-comparison/runs/{run_id}/draft` — autosave.
- `POST /api/model-comparison/runs/{run_id}/submit` — атомарная разметка и reveal.
- `POST /api/model-comparison/runs/{run_id}/missed-moments` — candidate-recall аудит.
- `GET /api/data/status` — реальные пути и счётчики единого хранилища.
