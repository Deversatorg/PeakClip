# ML-часть Peakclip: карта

Снимок: 2026-10-25, ветка `main` (HEAD `958679f`). Факты взяты из кода,
реестров моделей и git-истории. Если документ расходится с кодом, прав код.
Пометка «не проверено» означает, что факт не удалось подтвердить в этом проходе.

## 1. Что делает ML

Peakclip находит моменты в VOD Twitch-стрима по реакции чата. Базовый поиск
(chat baseline) — эвристика по чату, она работает по умолчанию. ML решает две
задачи:

1. **Ранжирование кандидатов-моментов.** LightGBM LambdaRank переупорядочивает
   пул из chat-кандидатов. Включается явно, параметром `reranker=local_ml` или
   `local_ml_only` (`app/api/schemas.py`, строка 24). Значение по умолчанию —
   `off`, то есть порядок baseline.
2. **Уточнение границ клипа.** Модуля обучаемой модели границ нет. Есть
   диагностические эксперименты (`timing_refinement.py` и связанные), которые
   в выдачу не подключены (раздел 7).


## 2. Модели и что активно по умолчанию

Определено по коду: `app/api/schemas.py` (`reranker` по умолчанию `off`),
`app/run.py` (`--reranker` по умолчанию `off`), `app/src/ml_inference.py`.

| Компонент | Где в коде | Статус по умолчанию |
|---|---|---|
| Chat baseline | `src/pipeline.py`, ветка `reranker == "off"` | **Активен по умолчанию** для `/` |
| Heuristic reranker | `src/reranker.py`, `HeuristicReranker` | Opt-in (`reranker=heuristic`) |
| Ollama reranker | `src/reranker.py`, `OllamaReranker`, `DEFAULT_MODEL = "qwen2.5:3b"` | Opt-in, требует Ollama; в graded v3 не участвует |
| **Active early LightGBM** | `bin/models/ranker/model_registry.json` → `models.early` | Доступна через `local_ml`; `deployment_eligible: true` |
| Staged graded v3 | реестр → `staged_v3` | Только лаборатория (`model_track=staged_v3`); **не допущена** |

Текущая active-модель (реестр, снимок 2026-10-25):

- `20260901T184514Z-media-early-e6dc9d33`, `feature_set = media`, `signal_mode = early`;
- обучена на 14 VOD, 161 бинарная метка (`binary_labels`), `weak_labels = 0`;
- evaluation VOD: `2812816602`, `2837096294`, `2852399773`.

Текущая staged graded v3 (реестр, `staged_v3`):

- `20260905T004731Z-media-early-v3-a6d8254a`;
- `status = numeric_validation_failed`, `numeric_gate_passed = false`,
  `eligible_for_test = false`, `blind.status = not_applicable`.

**Расхождение с PROJECT_STATUS.** Там staged v3 записана как
`20260903T203141Z-media-early-v3-88135978`. Реестр и `report.json` показывают
`20260905T004731Z-media-early-v3-a6d8254a`. Старый идентификатор в PROJECT_STATUS
устарел.

### Какой реестр читается

`app/src/ml_inference.py`, `default_ml_root()`:

1. `CACHE_DIR/ml`, если в нём есть `model_registry.json`;
2. иначе `app/bin/models/ranker` (бандл в репозитории).

`staged_v3` ищется по реестрам отдельно: берётся первый реестр, где она есть.
`CACHE_DIR` задаёт `app/src/config.py`. Если существует legacy-каталог
`phase0/cache` рядом с `.git`, он имеет приоритет (`PEAKCLIP_CACHE_DIR`
переопределяет). В текущей рабочей копии оба реестра (`phase0/cache/ml` и бандл)
содержат одну и ту же active-модель и один и тот же `staged_v3`.

### Что делает каждая ветка выбора

`LocalCandidateRanker` (`ml_inference.py`):

- `model_track="active"` — действующая модель реестра (по умолчанию);
- `model_track="staged_v3"` — замороженная graded v3; лаборатория выбирает её
  для сессий с ролью `test` (`app/api/routers/lab.py`, `label_source == "test"`),
  обычный пайплайн её не использует;
- `signal_mode="auto"` выбирает `mature`, только если все кандидаты помечены
  `mature`, иначе `early`.

Режимы `local_ml` (union) и `local_ml_only` (только модель) разведены в
`src/pipeline.py` (строки около 94–98, 352–359). Детали поведения не проверены.

## 3. Признаки

Определено в `app/src/ml_features.py`. Версия схемы: `context-features-v1`.

| Набор | Состав | Текст (TF-IDF+SVD) |
|---|---|---|
| `chat` | `CHAT_FEATURES` (чат: `raw_score`, `z_score`, `rank_score`, `reaction_share` и др.) | нет |
| `clips` | чат + `TWITCH_EARLY_FEATURES` / `TWITCH_MATURE_FEATURES` (Twitch Clips) | нет |
| `media` | чат + `MEDIA_FEATURES` (акустика, речь, паузы, длительность) | да |
| `combined` | чат + media + Twitch | да |
| `replay`, `replay_text` | `REPLAY_FEATURES` + media (YouTube, перемотки) | `replay_text` — да |

Active-модель использует набор `media` с текстовой частью: в её
`feature_names` есть `text_svd_00 … text_svd_15`. TF-IDF обучается внутри
fold; словарь не строится по validation и test (`PROJECT_STATUS.md`,
раздел «Graded LightGBM v3»; код: `ml_training.py`, `_fit_ranker`).

`RANKER_PARAMS` (`ml_training.py`): `lambdarank`, 120 деревьев, `num_leaves=7`,
`max_depth=3`, `label_gain=[0, 1, 3, 7]`.

## 4. Схема разметки 0–3

Источник: `app/docs/ACTIVE_TRAINING.md`, `app/docs/PROJECT_STATUS.md`,
`ml_training.py` (`label_gain`).

| relevance | Смысл | Вес в обучении |
|---:|---|---|
| 0 | Мимо, публиковать не стоит | 1.0 |
| 1 | Интересное есть, но клип слабый | 1.0 |
| 2 | Хороший клип, оставил бы для публикации | 1.0 |
| 3 | Очень сильный клип | 1.0 |
| invalid | Видео или звук технически испорчены; это **не ноль** | исключён |
| skip | Пропуск | не обучает модель |

- Старые бинарные ответы `approve`/`reject` мигрируют в 2/0 с весом **0.5**.
  Повысить вес можно только после повторной разметки.
- Кнопка «Не уверен» не превращается в invalid.
- Схема записи: `relevance-v2`, `sample_weight = 1.0`.
- Дополнительно сохраняются тип момента, issue tags, `known_viral`, правки
  границ ±30 с и заметка. Заметки и URL в graded v3 не участвуют.

## 5. Правила validation и test gate

Главное правило: **не подбирать модель по test**. Test нужен один раз, для
уже выбранной и заморозенной модели.

### Роли VOD

- `validation`: `DEFAULT_EVALUATION_VOD_IDS` в `ml_training.py` — три VOD
  (`2812816602`, `2837096294`, `2852399773`). Роли пишутся в SQLite.
- `test`: отдельная роль. В реестре `test_vod_ids` для текущего `staged_v3`
  пуст (`report.json`). Состояние таблицы ролей в БД не проверено.
- `load_labeled_rows()` по умолчанию исключает `validation` и `test` строки
  (`include_protected=False`) и VOD из `evaluation_vod_ids`. Это защита на уровне
  loader-а, а не только соглашение.

### Ступень 1: числовой gate (`run_graded_v3`, `ml_training.py`)

Все проверки должны пройти:

- `mean_ndcg_at_10_margin`: средний NDCG@10 модели ≥ baseline + 0.05;
- `beats_heuristic_ndcg_at_10`: NDCG@10 выше heuristic;
- `precision_at_10_not_lower`: Precision@10 не ниже baseline;
- `known_viral_recall_not_lower`: Recall@10 по известным вирусным моментам не ниже baseline;
- `worst_vod_drop_within_limit`: худшая потеря NDCG@10 по одному VOD ≥ −0.10;
- `three_validation_vods`: ровно три validation VOD.

Результат текущей staged v3 (`report.json`):

| Метод | NDCG@10 (macro) |
|---|---:|
| baseline | 0.649 |
| heuristic | 0.556 |
| ml_oof | 0.678 |

Gate не пройден: запас +0.029 меньше требуемых +0.05; худшая потеря по VOD
−0.208 (лимит −0.10); known-viral Recall не ниже baseline не выполнен.

Обучение v3 шло на 26 training VOD (382 метки), validation — 116 меток.

### Ступень 2: слепая проверка baseline против v3

Открывается только после пройденной ступени 1. Нужны три новые слепые пары
baseline-v3 из уже готовых превью (`finalize_graded_v3_validation`):

- все три пары отправлены;
- `v3_wins >= 2` и `baseline_wins == 0`;
- тогда `status = ready_for_test`, `eligible_for_test = true`.

Старые A/B-голоса между baseline и предыдущей active-моделью не учитываются.

### Ступень 3: одноразовый test (`finalize_graded_v3_test`)

- допускается только при `eligible_for_test = true`;
- тестовый VOD не должен входить в training или validation;
- модель не переобучается; оценка одноразовая;
- запускается командой `train_ranker.py --finalize-test RUN_ID`.

## 6. Путь данных

Лабораторные API — `app/api/routers/lab.py`. Флаг `lab` в `app/settings.py`
по умолчанию выключен; как он гейтит роутер, не проверено.

1. **Сбор.** `src/training.py`: `prepare_training_vod`, `create_training_previews`,
   `select_training_candidates`. Режим `active12` (по умолчанию в `/training`)
   выбирает 12 моментов из пула 40 по квотам (см. `app/docs/ACTIVE_TRAINING.md`).
   Кэш: `src/candidate_media.py` (аудио, транскрипт, акустика), превью 720p.
   Дозаполнение контекста для старых превью — `app/enrich_dataset.py`.
2. **Разметка.**
   - `/training` — оценки 0–3 (`POST .../annotations`); ML_GUIDE называет её
     старым бинарным интерфейсом, это устарело;
   - `/compare` — слепой full-pool review: `POST /api/model-comparison/jobs`,
     `submit` с атомарным reveal, `missed-moments` для аудита полноты;
   - бета-оценки (`clip_ratings` в Postgres) через `app/jobs/beta_export.py`.
     Эти оценки слабый источник: в обучение идут только по явному
     `--beta-labels`, в оценку не идут никогда.
3. **Экспорт.** `storage.export_graded_csv` (SQLite → снимок для graded-обучения).
   `app/export_training.py` — старый бинарный CSV.
4. **Обучение.** `app/train_ranker.py`:
   - `--graded-v3 --experimental` — обучение v3 и числовой gate;
   - `--finalize-validation` — пересчёт blind-gate после голосов;
   - `--finalize-test RUN_ID` — одноразовый test;
   - `--beta-labels PATH`, `--include-comparison`, `--include-weak` — явные
     опции для экспериментов и набора ablation.
5. **Реестр.** `ml_training.write_model_registry` пишет `models.early` и
   `staged_v3`. Staged-модель не заменяет active автоматически.
6. **Инференс.** `ml_inference.LocalCandidateRanker` в пайплайне (`reranker`
   `local_ml*`), в лаборатории и в `local_ml_output.ready_model` (проверка
   платформы и набора признаков).

`app/jobs/moment_pool.py` в этот путь не входит: он не ML, а пул кандидатов
для дорезки и замены клипа (см. раздел 8).

## 7. Тайминг и границы: эксперименты

Все перечисленные ниже эксперименты не подключены к рабочей выдаче.

- `src/timing_refinement.py` — диагностика: предлагает окно по чатовым пикам и
  речи, production-границы не меняет. Слепые проверки версий 1, 2 и 3 порог не
  прошли (`app/docs/TIMING_REFINEMENT.md`). В документе есть раздел «Данные
  для будущей ML-модели границ», то есть обучаемой модели границ пока нет.
- `src/timing_experiment.py` (слепой A/B по времени), `src/media_timing.py`
  (точность времени превью), `src/boundary_shift.py` (поздние события) — все
  не подключены; описания в `MEDIA_TIMING_EXPERIMENT.md`,
  `BOUNDARY_PRESERVE_EXPERIMENT.md`, `LATE_ANCHOR_EXPERIMENT.md`.
- Аудит полноты чатового поиска (`src/chat_recall_audit.py`,
  `CHAT_RECALL_AUDIT.md`) — не обучение и не gate; рабочую базу не меняет.

## 8. Что намеренно не входит в обучение graded v3

Источник: `app/docs/PROJECT_STATUS.md` (раздел «Намеренно не участвует»),
`ml_training.py`.

- Twitch Clips (признаки `clips`), weak labels (`src/weak_supervision.py`;
  в экспериментах только явным `--include-weak`), Ollama, Telegram lore
  (`src/lore.py`), ручные заметки, внешние URL;
- `streamer_id` как числовой признак (в схеме только метаданные);
- `skip`, `invalid` и `comparison` (кроме `--include-comparison`);
- бета-оценки без явного `--beta-labels`; строки validation и test.

Не ML, но часто путают: `app/jobs/moment_pool.py` (пул для дорезки и замены
клипа) и `app/bench/` (стенды ASR, спикеров, вертикального кадрирования).

## 9. Документы: что актуально, что историческое

Статусы выставлены по содержимому. Даты — последнее изменение в git; у большинства
файлов это интеграция 2026-09-09, поэтому они не говорят о свежести текста.

| Файл | Статус | Дата (git) |
|---|---|---|
| `app/docs/ML_GUIDE.md` | Актуален как входная точка; ссылается на PROJECT_STATUS за деталями | 2026-09-09 |
| `app/docs/PROJECT_STATUS.md` | **Устарел**: снимок 2026-09-03, staged v3 с другим id, пути `phase0\cache` | 2026-09-09 (сгенерирован 2026-09-03) |
| `app/docs/project-audit.json` | **Устарел**: машинный снимок того же 2026-09-03 | 2026-09-09 |
| `app/docs/ACTIVE_TRAINING.md` | Актуален: разметка `/training`, режим active12, шкала 0–3 | 2026-09-09 |
| `docs/contextual-reranker.md` | **Частично устарел**: статус «на 1 сентября», но заявлен как «актуальный источник истины»; Ollama и Telegram описаны как отложенные | 2026-09-09 |
| `app/docs/CHAT_RECALL_AUDIT.md` | Актуален как описание инструмента; последний прогон не проверен | 2026-09-09 |
| `app/docs/TIMING_REFINEMENT.md` | Актуален как отчёт экспериментов; статус «не в выдаче» | 2026-09-09 |
| `app/docs/MEDIA_TIMING_EXPERIMENT.md` | Актуален как описание эксперимента (ветка `codex/timing-boundaries`) | 2026-09-09 |
| `app/docs/BOUNDARY_PRESERVE_EXPERIMENT.md` | Актуален как описание эксперимента; не подключён | 2026-09-09 |
| `app/docs/LATE_ANCHOR_EXPERIMENT.md` | Актуален как описание эксперимента; не подключён | 2026-09-09 |
| `app/docs/INTEGRATION.md` | Историческая инструкция интеграции веток, полезна для работы с ветками | 2026-09-11 |
| `docs/next-training-batch.md` | **Исторический**: батч от 1 сентября, статус «завершён» | 2026-09-09 |
| `docs/archive/ml-project-context.md` | **Архив**: MVP 3.0, помечен как неактуальный | 2026-09-09 |
| `docs/archive/project_context_export.md` | **Архив**: снимок 2026-08-31 | 2026-09-08 |
| `docs/archive/OPTIMIZATION_PLAN.md` | **Архив**: план скорости пайплайна, не ML | 2026-09-08 |
| `docs/archive/*.png` | **Архив**: скриншоты старого интерфейса | — |
| `docs/audits/` | Не ML; не закоммичен (`??`), содержимое не проверено | — |
| `docs/README.md` | Актуален как указатель документов | — |

## 10. Ветки ml и codex/backup-*

Проверено командами `git merge-base`, `git merge-base --is-ancestor`, `git rev-list --count`,
`git ls-tree`.

- **`main`** (`958679f`, 2026-10-19). Содержит весь ML-код в каталоге `app/`,
  включая интеграцию `362d552` (2026-09-09), бандл active-модели `bce8914`,
  `jobs/beta_export.py` и исправления беты (`0494969`, `9068cba`, `44a9372`).
  Это текущая рабочая линия. Здесь же `app/bin/models/ranker` с реестром и
  graded-v3 отчётом.
- **`ml`** (`820de4c`, 2026-09-09). Каталог `app/`, но история **не связана с
  main**: `git merge-base main ml` пуст. Содержит graded v3 и тайминг-эксперименты
  (те же версии `ml_training.py`, `reranker.py`, `graded_evaluation.py`,
  `model_comparison.py`, `timing_refinement.py`, что и в backup-ветках), плюс
  Active Speaker Detection (`dab8cac`), вертикальный роутер и правки структуры.
  В `ml` нет `jobs/beta_export.py` и нет бандла `app/bin/models/ranker`;
  `ml_training.py` короче (1061 строка против 1225 в main), `ml_inference.py`
  тоже короче (243 против 275).
- **`codex/backup-ml-20260909`** (`4db3ddb`). Снимок ML-работы в каталоге
  `phase0/`: active training, graded v3, chat recall. Ancestor ветки `ml`
  (`git merge-base --is-ancestor` подтверждён). Не содержит `362d552` из main.
- **`codex/backup-timing-20260909`** (`afb0c15`). Ровно один коммит поверх
  `backup-ml` (`git rev-list --count 4db3ddb..afb0c15` = 1). Добавляет
  тайминг-эксперименты (`timing_refinement`, `media_timing`, boundary-тесты).
  Тоже в `phase0/`. Ancestor ветки `ml`.

Итог: `backup-ml` ⊂ `backup-timing` ⊂ `ml`. Ветки бэкапа — снимки в старой
структуре `phase0/`. Ветка `ml` содержит их историю плюс позднейшие изменения
структуры и ASD. `main` — отдельная линия, в которой ML-код переехал в `app/`
и получил позднейшие изменения (бандл модели, бету). Прямой `git diff main ml`
неинформативен: он показывает переезд каталогов (около 718 файлов).

Перенос изменений между линиями делать по содержимому файлов, а не по merge.
