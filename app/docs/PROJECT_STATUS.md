# Peakclip: проверяемый статус проекта

> **Устарело (снимок 2026-09-03).** Активная модель, id staged v3 и gate изменились. Актуальная картина — в [../../docs/architecture/ml.md](../../docs/architecture/ml.md). Файл сохранён как исторический.

Сгенерировано: `2026-09-03T20:32:45.764727+00:00`

## Единый источник истины

- SQLite: `C:\projects\PeakClip\phase0\cache\peakclip.sqlite3`
- Model registry: `C:\projects\PeakClip\phase0\cache\ml\model_registry.json`
- Runs: 26; candidates: 605; annotations: 401; VOD с оценками: 20.
- Graded 0–3: `{"0": 179, "1": 68, "2": 127, "3": 19}`; invalid: 8; known viral: 4.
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
| 2841629233 | training | blind full-pool review |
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
| 2862465156 | training | blind full-pool review |
| 2863314107 | training | blind full-pool review |

## Доступность признаков

- Media status: `{"missing": 60, "no_speech": 21, "ok": 524}`
- Кандидатов с текстом транскрипта: 524
- Twitch status: `{"error": 305, "missing": 300}`

## Модели

- Active `early`: `20260901T184514Z-media-early-e6dc9d33`, features `media`, trained VOD: 14, deployment gate: True.
- Graded v3: `numeric_validation_failed` / `20260903T203141Z-media-early-v3-88135978`.

### Последняя graded v3

- Training labels: 277; validation labels: 116.
- Числовой gate: `False`; проверки: `{"mean_ndcg_at_10_margin": false, "beats_heuristic_ndcg_at_10": true, "precision_at_10_not_lower": true, "known_viral_recall_not_lower": false, "worst_vod_drop_within_limit": false, "three_validation_vods": true}`.
- Known-viral Recall@10 baseline/v3: `0.8333333333333333` / `0.16666666666666666`; худшая per-VOD потеря NDCG@10: `-0.26975457388200524`.

| Метод | NDCG@5 | NDCG@10 | Precision@10 | Recall@10 |
|---|---:|---:|---:|---:|
| baseline | 0.599 | 0.649 | 0.600 | 0.382 |
| heuristic | 0.539 | 0.556 | 0.600 | 0.396 |
| ml_oof | 0.641 | 0.652 | 0.633 | 0.408 |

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

1. Текущая v3 имеет статус `numeric_validation_failed` и не допускается к test.
2. Разобрать per-VOD ошибки, известные вирусные моменты и дефицит оценок 3.
3. Зафиксировать следующую гипотезу до нового обучения; не подбирать модель по test.
4. Production baseline и active early-модель оставить без изменений.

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

Validation gate состоит из двух независимых ступеней. Сначала числовая: +0.05 среднего NDCG@10 к baseline; NDCG@10 выше heuristic; Precision@10 и known-viral Recall@10 не ниже baseline; худшая потеря одного VOD не ниже -0.10. Только после неё создаются три новые слепые baseline-v3 пары из уже готовых preview; финальный gate требует минимум две победы v3 и ни одного поражения. Старые A/B между baseline и предыдущей active-моделью не используются.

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
# Ручной пересчёт gate (API делает это после каждого нового голоса)
python train_ranker.py --finalize-validation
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
- `GET /api/graded-v3/validation` — новые слепые baseline-v3 пары без mapping/ranks.
- `POST /api/graded-v3/validation/{comparison_id}/feedback` — неизменяемый A/B/tie и пересчёт gate.
- `GET /api/data/status` — реальные пути и счётчики единого хранилища.
