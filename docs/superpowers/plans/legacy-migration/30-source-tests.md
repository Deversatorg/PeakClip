# Опись тестов, которые читают исходники

Опись сделана по main (a4610e3; ветка миграции на ba9d7c0). В production (e3a9fa2) набор тестов шире; его машинный список с признаками чтения исходников: C:\projects\PeakClip\docs\audits\2026-10-19-production-react-compatibility\snapshot.json (сам снимок не разбирался, здесь только ссылка).

Дата: 2026-10-19. Опись для этапа 1 плана перехода (`00-plan.md`): «список тестов по тексту исходников».

## Итоги

| Показатель | Значение | В плане |
|---|---|---|
| Тестовых файлов Python (`app/tests/test_*.py`) | 92 | — |
| Python-тестов, которые читают текст исходников или конфигов | **12** | «~9» |
| Строк проверок в этих 12 файлах | 909 | — |
| из них проверяют текст файла | **93** | — |
| Файлов `.cjs` в `app/tests` | 9: 8 тестов и 1 ручной стенд | «9» |
| `.cjs`-тестов, которые читают текст исходников | **6** из 8 | «5 из 9» |
| тестовых блоков `.cjs`, зависящих от текста | **70** из 112 | — |
| файлов фронтенда, которые тесты читают как текст | **31** | — |
| файлов бэкенда и конфигов, которые тесты читают как текст | **37** (14 + 23) | — |
| текстовых проверок, которые охраняют поведение (то, что видит или получает пользователь: подписи, значения по умолчанию, адреса запросов, сверка контрактов) | **56** из 138 (Python 28 из 93; .cjs 28 из 45) | — |
| текстовых проверок, которые видят только расположение кода (имя, id, класс, токен, конфиг-директива, наличие файла) | **82** из 138 (Python 65 из 93; .cjs 17 из 45) | — |

Расхождения с планом разобраны в разделе «Расхождения с планом». Текстовых проверок всего 138: 93 в Python и 45 в 9 тестах `.cjs`. Четыре вырезки функций из legacy.js (61 тест) в эти числа не входят: они исполняют функции и проверяют поведение, текст нужен только для поиска функции по имени. Замены по файлам — в разделе «Чем заменить при переносе».

## Python: 12 файлов

Колонка «По тексту» — оценка по строкам проверок, где участвует текст файла (многострочная проверка считается одной строкой). Остальные проверки этих файлов проверяют поведение.

| Файл | Что читает (текст) | Как проверяет | Строк проверок | По тексту |
|---|---|---|---|---|
| test_security.py | api/routers/public.py, jobs/runner.py, src/cutter.py, Dockerfile, docker-compose.prod.yml, scripts/net/egress-guard.sh, Caddyfile | подстроки; 10 проверок поведения (deps.spend, TestClient) | 28 | 18 |
| test_parity.py | requirements*.txt, constraints.txt, Dockerfile, docker-compose.yml, docker-compose.cpu.yml | подстроки, разбор имён пакетов | 15 | 13 (две остальные: модуль subtitles и наличие OFL.txt) |
| test_vertical.py | api/schemas.py; страница main; frontend/public/i18n.js | regex, подстроки, счёт вхождений | 170 | 8 (и ещё проверка, что i18n.js найден) |
| test_title_style.py | api/schemas.py (ast), api/helpers.py, api/routers/public.py, jobs/rerender.py, src/subtitles.py, index.css, страница main | подстроки, regex, ast | 43 | 8 |
| test_context_reranker.py | страницы comparison, main, training | подстроки; 14 проверок в 2 методах из 41 | 142 | 14 |
| test_local_ml_output.py | страница main | подстроки; 15 проверок в 1 методе из 15 | 96 | 15 |
| test_context_ml.py | страницы comparison, training, main | подстроки; 4 проверки в 1 методе из 16 | 57 | 4 |
| test_graded_review.py | frontend/src/comparison.js | подстроки; 2 проверки в 1 методе из 17 | 68 | 2 |
| test_clip_feedback.py | frontend/src/clipRating.js, migrations/versions/f3c1a7e9b2d4_clip_ratings_grade.py, api/routers/account.py | regex, подстроки, счёт | 80 | 6 |
| test_footage.py | Caddyfile | подстроки | 85 | 3 |
| test_observability.py | obs/metrics.py; конфиги monitoring: prometheus.yml, grafana/alerting/rules.yml, contact-points.yml, policies.yml, dashboards/files/peakclip.json | подстрока по metrics.py; остальное разбирает YAML/JSON (это не текст) | 39 | 1 |
| test_subtitles.py | api/schemas.py | regex | 86 | 1 |
| **Итого** | | | **909** | **93** |

## .cjs: 8 тестов и 1 стенд

| Файл | Тестов | Зависят от текста | Что читает | Как |
|---|---|---|---|---|
| test_clip_manage_ui.cjs | 27 | 27 | frontend/src/legacy.js | вырезает функции из legacy.js по имени (`indexOf('function имя(')`) и запускает в vm |
| test_footage_ui.cjs | 15 | 15 | legacy.js | то же |
| test_music_lane.cjs | 13 | 13 | legacy.js | то же |
| test_framing_burn_regression.cjs | 6 | 6 | legacy.js | то же (через createSandbox) |
| test_account_ui.cjs | 33 | 8 | бэкенд: api/routers/auth.py, api/deps.py, auth/google.py, jobs/quota.py; фронтенд: см. раздел ниже | подстроки и regex по тексту; словарь i18n.js исполняется в vm; 25 тестов проверяют поведение |
| test_training_preview.cjs | 6 | 1 | training.js, pages/TrainingPage.jsx | подстроки и regex в одном тесте; остальные 5 импортируют модули через load() |
| test_color_grade_ui.cjs | 3 | 0 | — (импорт frontend/src/colorGrade.js) | поведение |
| test_title_overlay.cjs | 9 | 0 | — (импорт titleOverlay.js и фикстура fixtures/title_overlay_cases.json) | поведение |
| preview_training.cjs | — | — | frontend/dist/index.html | ручной стенд, не тест |
| **Итого** | **112** | **70** | | |

## Что читают тесты: фронтенд (31 файл)

Через `page_source` из `app/tests/ui_sources.py` (страницы main, training, comparison), 11 файлов, пути от frontend/src:
legacy.js, clipGrades.js, components/RunTool.jsx, components/ClipStage.jsx, pages/TrainingPage.jsx, pages/TrainingPage.css, training.js, trainingRating.js, trainingPreview.js, pages/ComparePage.jsx, comparison.js.

Напрямую, 20 файлов (пути от frontend/src, кроме public/i18n.js):
clipRating.js, index.css, quota.js, quotaForm.js, resendMail.js, useAccount.js, components/auth/ResendVerification.jsx, components/auth/VerifyEmailNotice.jsx, components/auth/LoginPane.jsx, components/auth/AccountChip.jsx, components/header/TopNav.jsx, pages/VerifyEmailPage.jsx, pages/profile/ClipHistoryTab.jsx, pages/profile/HistoryRun.jsx, pages/profile/HistoryEmpty.jsx, pages/profile/ClearHistoryDialog.jsx, pages/profile/HistoryToasts.jsx, pages/profile/useHistoryActions.js, pages/profile/historyView.js, public/i18n.js.

Важно для миграции:
- legacy.js напрямую читают 5 `.cjs`-файлов (четыре вырезки и test_account_ui). Через `page_source("main")` его читают ещё 5 Python-файлов: test_context_ml, test_context_reranker, test_local_ml_output, test_title_style, test_vertical.
- В `ui_sources.py` ключи `auth` и `profile` (18 файлов) не вызывает ни один тест. Шесть из них (LoginPane, AccountChip, ClipHistoryTab, HistoryRun, HistoryEmpty, ClearHistoryDialog) читает test_account_ui напрямую; остальные 12 не читает ни один тест.

## Бэкенд и конфиги (37 файлов)

Бэкенд, 14 файлов (пути от app/):
api/routers/account.py, api/routers/auth.py, api/routers/public.py, api/schemas.py, api/helpers.py, api/deps.py, auth/google.py, jobs/rerender.py, jobs/runner.py, jobs/quota.py, src/subtitles.py, src/cutter.py, obs/metrics.py, migrations/versions/f3c1a7e9b2d4_clip_ratings_grade.py.

Конфиги, 23 файла (пути от app/):
Dockerfile, docker-compose.yml, docker-compose.cpu.yml, docker-compose.prod.yml, Caddyfile, scripts/net/egress-guard.sh, constraints.txt, requirements*.txt (11 файлов), monitoring/prometheus.yml, monitoring/grafana/alerting/rules.yml, monitoring/grafana/alerting/contact-points.yml, monitoring/grafana/alerting/policies.yml, monitoring/grafana/dashboards/files/peakclip.json.

## Не читают исходники, но важно для переноса

- test_framing_sequential_queue_flow.py не читает legacy.js. В его докстринге сказано, что тест повторяет логику applyFramingResult и applyBurnResult из legacy.js. Он проверяет Python-копию, поэтому изменения в legacy.js не увидит.
- test_title_overlay.cjs и test_color_grade_ui.cjs импортируют модули из frontend/src. Это поведение, а не текст; test_title_overlay читает ещё общую JSON-фикстуру.
- Тесты, которые читают только собственные выходы (ass, csv, json, кэш), например test_kick_source, test_title_hidden, test_detection, test_clip_contract, test_twitch_clip_source, test_beta_export.
- preview_training.cjs читает frontend/dist/index.html и раздаёт файлы: это ручной стенд, не тест.
- Тесты в `.agents/skills/*/scripts/tests` (14 Python-файлов) не относятся к app/tests. Они читают фикстуры и собственные выходы, исходники как текст не читают.

## Расхождения с планом

- Python: 12 против «~9». Семь из них читают фронтенд, пять читают только бэкенд и конфиги (test_footage, test_observability, test_parity, test_security, test_subtitles). Критерий плана в тексте не назван; по критерию «читает текст файла из репозитория» получается 12.
- `.cjs`: 6 из 8 тестов против «5 из 9». Девятый файл — стенд, не тест. Шесть: четыре вырезки legacy.js (61 тест), test_account_ui (8 тестов) и test_training_preview (1 тест). Если план не считал один из шести, стоит сверить с его автором.
- По `.cjs` зависит от текста больше половины тестов (70 из 112). По Python — около 10% строк проверок (93 из 909).

## Изменения после a4610e3

- main сейчас на 4f67ed3; a4610e3 — его предок (проверено merge-base). Между ними изменены test_beta_export.py и test_clip_feedback.py (+316 строк; строк проверок в test_clip_feedback 80 → 119). Новых чтений исходников в этих изменениях нет. frontend/src за это время не менялся.
- ba9d7c0 (ветка миграции): app/tests совпадает с a4610e3.

## Как собрано

- Только read-only git на a4610e3, 4f67ed3 и ba9d7c0: `ls-tree`, `grep`, `show`, `diff --stat`, `merge-base`. Ветки, рабочие копии и stash не трогались.
- «Читает текст» означает: тест открывает файл из репозитория и проверяет его содержимое подстрокой, регэкспом, AST, счётом вхождений или вырезкой функции по имени.
- Не считаются: фикстуры (app/tests/fixtures), файлы, которые тест пишет сам во временную папку, и выходы программы (ass, csv, json).
- Строки проверок: строки, начинающиеся с check(, check_true(, self.assert* или assert. Числа «по тексту» — оценка по строкам, где участвует текст файла.
- snapshot.json не открывался и не разбирался.

## Чем заменить при переносе

Правило этапа 2: когда функция выносится из legacy.js, тест, который её вырезает, меняется в той же правке. Обозначения: «импорт» — тест импортирует вынесенную функцию; «RTL» — компонентный тест React Testing Library (сетевые запросы подменяет MSW); «браузер» — сценарий в CI с подменённым API. В скобках — этап по 00-plan.md: 2 — чистые функции и HTTP-модули; 3 — форма и сопровождение обработки; 4 — редактор; 5 — результаты, история и отложенные операции. Модули — из той же таблицы плана.

### 1. Вырезки legacy.js: 61 тест, 61 функция

#### test_clip_manage_ui.cjs — 27 тестов, 25 функций

| Функция | Вызов в тестах | Модуль | Замена (этап) |
|---|---|---|---|
| clipServerKey | напрямую, 6 | features/clips | импорт (2) |
| clipHidden | напрямую, 2 | features/clips | импорт (2) |
| manageAllowed | напрямую, 5 | features/clips | импорт (2); «в слепом сравнении удалить нельзя» — RTL (5) |
| deleteRefusalText | напрямую, 3 | shared/api | импорт (2) |
| requestClipDelete | напрямую, 12 | features/clips | RTL с таймером (5) |
| commitClipDelete | косвенно, через таймер | shared/api, features/clips | MSW на запрос (2); отложенная часть — RTL (5) |
| undoClipDelete | напрямую, 1 | features/clips | RTL (5) |
| esc | не вызывается | — | не нужна: React экранирует текст, innerHTML уходит |
| clipDomKey | напрямую, 1 | features/clips | импорт (2) |
| extendAllowed | напрямую, 4 | features/clips | импорт (2) |
| replaceAllowed | напрямую, 3 | features/clips | импорт (2) |
| extensionActive | косвенно | features/clips | импорт (2), если чистая; иначе RTL (5) |
| openOps | косвенно | features/clips | RTL (5) |
| extensionBusy | напрямую, 1 | features/clips | импорт (2) |
| replacingTargets | напрямую, 1 | features/clips | RTL (5) |
| adoptExtension | напрямую, 1 | features/clips | RTL и MSW (5) |
| announceOps | косвенно | features/clips | RTL (5) |
| pendingTiles | через хелпер tileKeys | features/clips | импорт (2) |
| clipOpsRefusal | напрямую, 4 | shared/api | импорт (2) |
| requestClipOps | напрямую, 8 | shared/api, features/clips | MSW на запрос (2); заготовки и опрос — RTL (5) |
| requestClipReplace | напрямую, 5 | shared/api, features/clips | MSW на запрос (2); замена — RTL (5) |
| watchExtension | косвенно | features/clips | фейковые таймеры, один опрос на задание (5) |
| stopExtensionWatch | косвенно | features/clips | RTL с размонтированием (5) |
| pollExtension | косвенно, через интервал | shared/api, features/clips | MSW и фейковые таймеры (5) |
| applyRunUpdate | напрямую, 4 | features/clips | RTL и MSW (5) |

#### test_footage_ui.cjs — 15 тестов, 15 функций

| Функция | Вызов в тестах | Модуль | Замена (этап) |
|---|---|---|---|
| footageStoreKey | косвенно, внутри restoreFootageState | shared/storage | импорт (2) |
| footageState | напрямую, 7 | features/clip-editor | RTL (4) |
| restoreFootageState | напрямую, 4 | shared/storage | импорт (2) для памяти браузера; панель — RTL (4) |
| footageLayoutKey | напрямую, 8 | features/clip-editor | импорт (2) |
| footageClock | напрямую, 4 | shared/media | импорт (2) |
| footageCleanUrl | напрямую, 4 | shared/media | импорт (2) |
| footagePositionLabel | не вызывается | features/clip-editor | тест не нужен; подпись проверяется в RTL панели (4) |
| footageSummary | напрямую, 3 | features/clip-editor | импорт (2) |
| footageForBurn | напрямую, 5 | features/clip-editor | импорт (2); прожиг с вставкой — браузер (4) |
| footageGeometry | напрямую, 2 | shared/media | импорт (2); сверка с ffmpeg остаётся контрактом |
| footageBand | напрямую, 2 | shared/media | импорт (2) |
| footageCover | напрямую, 2 | shared/media | импорт (2) |
| footagePlacement | напрямую, 4 | shared/media | импорт (2) |
| footageDrift | напрямую, 3 | shared/media | импорт (2) |
| footageCatchUp | напрямую, 5 | shared/media | импорт (2) |

#### test_music_lane.cjs — 13 тестов, 15 функций

| Функция | Вызов в тестах | Модуль | Замена (этап) |
|---|---|---|---|
| clampTo | косвенно | shared/media | импорт (2) |
| musicLane | косвенно | shared/media | импорт (2) |
| clockFine | напрямую, 2 | shared/media | импорт (2) |
| trackDuration | косвенно | shared/media | импорт (2) |
| clipDuration | косвенно | shared/media | импорт (2); длина станет аргументом, а не чтением карточки |
| clipPeak | косвенно | shared/media | импорт (2); пик станет аргументом |
| laneAt | напрямую, 3 | shared/media | импорт (2) |
| musicFragment | напрямую, 4 | shared/media | импорт (2) |
| slipBase | напрямую, 4 | shared/media | импорт (2) |
| slipTo | напрямую, 7 | shared/media | импорт (2); перетаскивание ленты — браузер (4) |
| trimTo | напрямую, 4 | shared/media | импорт (2) |
| findDrop | напрямую, 2 | shared/media | импорт (2) |
| dropUnderPeak | напрямую, 2 | features/clip-editor (панель «Музыка») | импорт (2); кнопка — RTL (4) |
| seatFragment | напрямую, 3 | features/clip-editor (панель «Музыка») | импорт (2) |
| loudnessAt | напрямую, 3 | shared/media | импорт (2) |

#### test_framing_burn_regression.cjs — 6 тестов, 6 функций

| Функция | Вызов в тестах | Модуль | Замена (этап) |
|---|---|---|---|
| isNonEmptyString | напрямую, 8 | shared/api | импорт (2) |
| isValidClipUrl | напрямую, 6 | shared/api | импорт (2) |
| recoverClipUrl | напрямую, 6 | features/clips | импорт (2) для чистой части; карточка — RTL (5) |
| storeClipData | напрямую, 2 | features/clips | импорт (2); ключ по прогону и кандидату |
| applyBurnResult | напрямую, 2 | features/clip-editor (экспорт) | RTL и MSW (4); сценарий прожига — браузер (4) |
| applyFramingResult | напрямую, 6 | features/clip-editor (панель «Кадр», версии) | RTL и MSW (4) |

Заглушки createSandbox (settleFootage, setClipVersions, markBaked, applySubtitlePreview, syncTileTitle, markTileBurned и др.) — это соседние панели. Когда функции выйдут из legacy.js, заглушки станут аргументами или контекстом, и тест переписывается целиком на этапе 4.

### 2. Текстовые тесты в test_account_ui.cjs и test_training_preview.cjs

| Тест (строка) | Что читает | Охраняет (поведение) | Модуль | Замена (этап) | Поведение / расположение |
|---|---|---|---|---|---|
| 108 · каждый код ошибки входа | api/routers/auth.py, api/deps.py, auth/google.py (регэксп по кодам); messages.js (импорт) | каждый код ошибки входа показан словами | shared/api (ошибки) | импорт errorText уже есть; коды — фикстура, которую пишет бэкенд-тест (сейчас) | 1 / 2 |
| 257 · каждый отказ тарифа | jobs/quota.py (регэксп QuotaError); quota.js (импорт) | каждый отказ тарифа объясняется своим текстом | shared/api (ошибки тарифа) | импорт quotaErrorText (2); коды — фикстура от бэкенд-теста (сейчас) | 1 / 1 |
| 274 · тексты квот ru и en | quota.js, quotaForm.js (регэксп t('quota_…')); i18n.js | ключи квот есть в ru и en | features/run (форма с квотами) | RTL в ru и en (3); словарь остаётся | 1 / 1 |
| 287 · повторное письмо | resendMail.js, ResendVerification.jsx, VerifyEmailNotice.jsx, VerifyEmailPage.jsx, legacy.js, auth.py | кнопка шлёт письмо на существующий маршрут; отказ запуска показывает кнопку | shared/api (resendMail); features/run (отказ запуска) | MSW: клик отправляет POST (3); RTL: отказ email_not_verified показывает кнопку (3) | 3 / 9 |
| 458 · история ru и en | pages/profile: ClipHistoryTab, HistoryRun, HistoryEmpty, ClearHistoryDialog, HistoryToasts, useHistoryActions; i18n.js | тексты истории в ru и en; формы «прогон» и «клип» склоняются | features/clips (история) | RTL в ru и en (5) | 9 / 1 |
| 531 · идущий прогон ru и en | legacy.js, HistoryRun.jsx, historyView.js, TopNav.jsx, AccountChip.jsx; i18n.js | тексты прогресса и шапки в ru и en | features/run (прогресс) | RTL в ru и en (3) | 1 / 1 |
| 547 · «Забыли пароль?» | LoginPane.jsx, useAccount.js, auth.py; i18n.js | кнопка шлёт письмо сброса; заглушки нет; ключи есть в ru и en | shared/api (сброс); экран входа вне legacy | MSW: клик отправляет POST на сброс (сейчас) | 4 / 1 |
| 589 · каждый en-текст есть в ru | public/i18n.js (исполняется в vm) | русский экран не показывает английский текст | словарь (остаётся по плану) | не меняется переносом | 1 / 0 |
| test_training_preview.cjs · «training page» (1 из 6) | training.js, pages/TrainingPage.jsx (регэксп) | умолчания селектов; адрес сохранения оценок; выбранный отбор уходит в запрос | страница обучения вне рамок плана | остаётся текстовым до переноса обучения; потом RTL | 7 / 1 |
| **Итого: 9 тестов, 45 проверок** | | | | | **28 / 17** |

### 3. Python: проверки по тексту фронтенда — 57 проверок в 7 файлах

| Тест / раздел | Что ищется | Какое поведение охраняет | Чем заменить (этап) | Модуль | Поведение / расположение |
|---|---|---|---|---|---|
| test_context_ml · test_context_controls_are_visible_without_main_page_ratings | id signalMode и contextAvailability на сравнении; id signalMode на обучении; нет value="approve" на главной | контролы сигнала и контекста есть на сравнении и обучении; на главной нет кнопки «одобрить» | главная: RTL клипа без «одобрить» (5); сравнение и обучение вне рамок, текст остаётся | features/clips (оценки); остальное вне рамок | 1 / 3 |
| test_context_reranker · test_comparison_page_explains_shared_candidate_pool | /api/model-comparison/jobs; «Модель не сканирует видео»; «участвовал в обучении» | запуск сравнения по общему пулу и объяснение, что модель не сканирует видео | вне рамок: сравнение не переносится; при переносе — RTL | вне рамок плана | 3 / 0 |
| test_context_reranker · test_rating_controls_live_only_on_training_page, часть главной | на главной нет /api/training/runs/ и value="approve", есть «Мимо» | с главной не уходят оценки обучения; подпись «Мимо» на клипе та же, что на обучении | RTL и MSW: клип на главной не шлёт запрос оценки и берёт подписи из общего словаря (5) | features/clips (оценки, clipGrades.js) | 3 / 0 |
| то же, часть обучения | /api/training/runs/, «Мимо», «Очень сильный», /annotations, «Информативный отбор», «Расхождение алгоритмов», aspect-ratio 16/9, id candidateCount | страница обучения сохраняет оценки в /annotations и показывает подписи шкалы и варианты отбора | вне рамок: обучение не переносится; текст остаётся | вне рамок плана | 6 / 2 |
| test_local_ml_output · test_public_contract_and_ui_expose_the_mode (15 проверок на главной) | defaultValue local_ml_only и staged_v3; /api/model/status?track=staged_v3; dualCut; return 'local_ml'; chatClips и mlClips; ключи chat- и ml-; clip__rating и clip__grade; CURRENT_RUN_ID; model_track; answer.allowed; js_model_seen_vod | «Умный отбор» выбран по умолчанию; двойная нарезка даёт два набора; статус модели запрашивается по выбранной дорожке; оценка доступна на клипе | форма по умолчанию и сборка запроса: RTL и импорт (3); статус модели: MSW (3); два набора и оценка на карточке: RTL (5); ключи карточек: импорт clipDomKey (2); флаг памяти по имени: shared/storage (3) | features/run (форма, модель), features/clips (результаты, ключи, оценки), shared/api (статус), shared/storage | 3 / 12 |
| test_graded_review · test_comparison_ui_formats_structured_api_errors | Array.isArray(detail) есть в comparison.js; new Error(body.detail нет | ошибка 422 с массивом деталей показывается текстом, а не «[object Object]» | импорт функции разбора ошибок (2) и MSW с 422-массивом; страница сравнения вне рамок | shared/api (ошибки) | 0 / 2 |
| test_title_style · сборка строки стиля, стр. 72 и 76 | строка TitleOverlay собирается только в subtitles.title_style_line (счёт по файлам); prepare_subtitle_burn в web-слое | стиль заголовка собирается одним путём | бэкенд: поведенческий тест выхода ASS (не React) | бэкенд (src/subtitles.py) | 0 / 2 |
| test_title_style · CSS заголовка, стр. 86 и 101 | блок .clip__title-overlay; цвета CSS равны цветам прожига для каждого стиля | предпросмотр показывает те же цвета, что уйдут в файл | одна таблица цветов в shared/media; тест сверяет её с фикстурой ASS (4) | shared/media, features/clip-editor (панель заголовка) | 1 / 1 |
| test_title_style · раскладка, стр. 122 | formatTitleForOverlay есть на главной | превью переносит строки так же, как прожиг | уже покрыто test_title_overlay.cjs (импорт и общая фикстура); текстовую проверку убрать (2) | shared/media (оверлей) | 0 / 1 |
| test_title_style · холст, стр. 132 | _ass_canvas в web-слое | сетка холста считается одинаково | бэкенд: поведенческий тест ASS (не React) | бэкенд | 0 / 1 |
| test_title_style · ручки оформления, стр. 169 и 188 | модель TitleStyle найдена; пределы ползунков равны пределам схемы | ползунок не предлагает значения, которые сервер отвергнет | контракт по OpenAPI вместо разбора ast (4) | shared/api (типы из OpenAPI), features/clip-editor (ползунки) | 1 / 1 |
| test_vertical · раздел «режимы, которые можно заказать, одни и те же везде», стр. 524–545 (8 проверок) | REQUEST_MODES равны Literal в схеме; defaultValue auto; layout js_rung_layout в VERT_KEY; vertical_template и TEMPLATE_KEY на главной; 4 ключа в 7 языках | выбранный режим доходит до сервера; форма по умолчанию «auto»; карточка показывает шаблон; подписи есть на 7 языках | контракт по OpenAPI для запроса (2); RTL формы по умолчанию (3); импорт сборщика запроса для layout (2); RTL карточки (5); ключи, которые рендерит форма, есть в словаре на 7 языках (3) | features/run (форма, режимы, подписи), shared/api (типы из OpenAPI), features/clips (карточка) | 6 / 2 |
| test_clip_feedback · раздел «коды совпадают», стр. 136, 137, 139 | ступени и причины на странице равны базе | человек выбирает только те оценки и причины, которые сервер принимает | импорт clipRating.js и JSON-фикстуры из бэкенда (сейчас, не зависит от legacy.js) | features/clips (оценки) | 3 / 0 |
| test_clip_feedback · раздел «коды совпадают», стр. 143 | CHECK grade BETWEEN 0 AND 3 в миграции | база не примет оценку вне 0–3 | поведенческий тест БД: вставка оценки 4 падает | бэкенд (миграция) | 0 / 1 |
| test_clip_feedback · раздел «маршруты», стр. 149–150 | spend('clip-rating') два раза; note_download(via="link") в account.py | оценка и её снятие тратят счётчик; скачивание по ссылке даёт сигнал | API-тест счётчика квот и сигнала | бэкенд (api/routers/account.py) | 0 / 2 |
| **Итого: 57 проверок в 7 файлах** | | | | | **27 / 30** |

### 4. Бэкенд и конфиги

test_security, test_parity, test_footage, test_observability и test_subtitles (36 проверок по тексту: поведение 1, расположение 35) переносом на React не затрагиваются: меняются только вместе с бэкендом и конфигами.
