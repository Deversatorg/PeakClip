# Фронтенд Peakclip: архитектура и миграция `legacy.js`

Состояние на 2026-10-25: `main` на `958679f`. Ветки миграции сверены по git
(`git log main..<ветка>`, `git diff --stat main..<ветка>`) и по документам в
`docs/superpowers/plans/legacy-migration/`. Сборка и тесты фронтенда в этой
работе не запускались: факты взяты из кода, конфигов и итоговых записей в
планах. Где подтверждения нет, стоит пометка «не проверено».

## 1. Стек и сборка

Зависимости из `frontend/package.json`:

| Пакет | Версия (диапазон) | Зачем |
|---|---|---|
| react, react-dom | ^19.2.8 | интерфейс |
| react-router-dom | ^7.18.3 | маршруты (`BrowserRouter`) |
| jassub | ^2.5.18 | субтитры в редакторе; грузится лениво (`import()` в `subtitleOverlay.js`) |
| vite | ^8.3.0 | сборка и dev-сервер |
| @vitejs/plugin-react | ^6.1.1 | JSX |
| oxlint | ^1.81.0 | линтер (`npm run lint`) |

Скрипты на `main`: `dev` (vite), `build` (`vite build` в `dist/`), `lint`,
`preview`. На ветках миграции добавлены `typecheck`, `test` (Vitest),
`compare:legacy`, `measure:home`, `test:browser` (см. раздел 11).

Порты и прокси (`frontend/vite.config.js`):

- dev-сервер: `http://localhost:3000`;
- `/api`, `/files`, `/fonts` проксируются на `http://localhost:8420`
  (бэкенд). `/fonts` нужен, чтобы превью прожига набирало текст теми же
  шрифтами, что и сервер.
- порт бэкенда по умолчанию: 8420 (`app/settings.py`).

Продакшн-сборка:

- в `app/Dockerfile` стадия `node:22-slim` ставит зависимости и делает
  `npm run build`; в образ копируются `index.html`, `vite.config.js`,
  `public/`, `src/`, а результат `dist/` попадает в образ;
- dev Compose монтирует `../frontend/dist` поверх `/app/dist`, поэтому для
  запуска через `app/docker-compose.yml` нужен `npm ci && npm run build` на
  хосте до первого `docker compose up`; иначе образ содержит UI, но монтирование
  его скрывает;
- по `frontend/README.md` собранный `dist/` раздаёт `app/app.py` на
  `http://localhost:8420`. Сам код раздачи в `app.py` не проверен;
- `frontend/dist/` в git не хранится (`.gitignore`).

Вход приложения: `index.html` подключает Google Fonts (Unbounded, Manrope,
JetBrains Mono) и обычный скрипт `/i18n.js` до загрузки React. Затем
`src/main.jsx` вызывает `armMarkReveal()` (анимация мазков под заголовками) и
монтирует `<App />` в `#root`.

CI (`.github/workflows/ci.yml`, job `frontend`): Node 22, `npm ci`, `npm run build`,
`node --test tests/test_*.cjs` в `app/`.

## 2. Структура `frontend/`

| Путь | Содержимое |
|---|---|
| `index.html` | одна страница, `<div id="root">`, `data-src="twitch"` на `body` |
| `public/i18n.js` | словари семи языков и `window.setLanguage` (5 750 строк) |
| `public/demo/` | ролики и постеры первого экрана (см. `public/demo/README.md`) |
| `src/main.jsx`, `src/App.jsx` | точка входа и маршруты |
| `src/legacy.js` | императивный редактор клипов и форма запуска на главной, 10 688 строк |
| `src/components/` | разметка главной, шапка, окно клипа, окна входа |
| `src/pages/` | страницы маршрутов, `profile/` — вкладки профиля и истории |
| `src/*.js`, `src/use*.js` | чистые модули и хуки: квоты, оценки, субтитры, титры, аккаунт, лаборатория, режим разработчика |
| `src/training*.js`, `src/comparison.js` | лаборатория: разметка датасета и слепое сравнение моделей |

Хуки в `src/use*.js` общие для React-экранов. Чистые модули (`quota.js`,
`clipRating.js`, `jobRequests.js` и др.) не рисуют разметку; `jobRequests.js`
хранит попытку запуска в `sessionStorage` и отправляет `Idempotency-Key`.

## 3. Маршруты (`src/App.jsx`)

| Адрес | Что рисуется |
|---|---|
| `/` | главная (`LandingPage`) внутри `Layout` |
| `/login`, `/signup` | та же главная с открытым окном входа; отдельной страницы нет |
| `/history` | для гостя — `HistoryGuest`; вошедшего ведёт во вкладку профиля (по комментарию в файле) |
| `/profile` | `ProfilePage`: вкладки «История клипов», «Пресеты», «Настройки» (`?tab=`) |
| `/verify-email`, `/reset-password` | страницы по ссылкам из писем |
| `/training`, `/training.html` | `TrainingPage` — только если сервер отдаёт `lab` и включён режим разработчика |
| `/compare`, `/comparison.html` | `ComparePage` — то же условие |

Пока `/api/health` не ответил (`lab === null`), страницы лаборатории не
рисуются. Если лаборатории нет или режим выключен, происходит переход на `/`.

## 4. Карта страниц и компонентов

Оболочка (`components/Layout.jsx`): шапка (`header/TopNav.jsx`), меню
«язык и режим» (`header/HeaderSettings.jsx`), чип аккаунта (`auth/AccountChip.jsx`),
окно входа (`auth/AuthModal.jsx`, открывается событием `peakclip:open-auth`
через `openAuth.js`), подсказка «Чтобы нарезать, войдите» (событие
`peakclip:need-account`), футер. Подсветка раздела шапки — `useSectionSpy`.

Главная (`pages/LandingPage.jsx`): `Hero` (с `HeroStage.jsx` и `HeroDeco.jsx`),
`Ticker`, `How`, `Shorts`, `RunTool`. `RunTool.jsx` (1 024 строки) — разметка
формы запуска: поля, площадки, методы, параметры. Поведение формы живёт в
`legacy.js`. На ветке стадии 3 разметка формы переносится в React (раздел 6).

Окно клипа (`components/ClipStage.jsx`): нативный `<dialog>` на главной и во
вкладке истории; разметка здесь, поведение в `legacy.js`.

История и профиль (`pages/ProfilePage.jsx`, `pages/profile/`):
`ClipHistoryTab.jsx` (вызывает `initLegacy`), `PresetsTab.jsx`,
`SettingsTab.jsx` (там же `DevModeToggle`), `ClipVote.jsx`, `HistoryRun.jsx`.
Прочие страницы: `VerifyEmailPage`, `ResetPasswordPage`, `TrainingPage`
(`training.js`), `ComparePage` (`comparison.js`).

## 5. `legacy.js`: как устроен и почему его переносят

Что это. Один файл на 10 688 строк (замер в плане, `a4610e3`; на `main`
тот же объём), около 462 функций. Единственный экспорт — `initLegacy()`
(строка 83). Его вызывают `LandingPage.jsx` (статический импорт на `main`) и
`ClipHistoryTab.jsx`. Файл управляет:

- формой запуска: метод, модель, пул, предпросмотр YouTube и Twitch,
  субтитры, музыка, запуск (`startJob`, строка 1665) и опрос задания;
- колодой клипов: плитки, окно со стопкой карточек, рейтинги, выбор
  момента, график сигнала (`renderClips`, `openStage`, `clipCard`);
- редактором клипа: субтитры, заголовок, кадр, цвет, музыкальная лента,
  вставка («футаж»), версии, экспорт и скачивание;
- удалением с отменой (`DELETE_DELAY` 5 с, `PENDING_DELETES`), дорезкой
  «+ Ещё клип» (`EXTENSION`) и заменой клипа.

Как устроен. Состояние — модульные переменные и `Map` (`CLIP_STORE`,
`clipVersions`, `titleStyles`, `subtitleStates` и др.). Обработчики событий
на `document` вешаются при каждом `initLegacy` и снимаются через `let`-переменные
(`clipClickHandlers`, `downloadClickHandler` и т. д.), чтобы не копиться.
Связь с React идёт через `id` элементов (279 поисков по id в замере плана),
`dataset` (354 обращения), `innerHTML` (51 запись) и глобальные `window.*`
(17 присваиваний: `startJob`, `applyPreset`, `renderStudio`,
`recoverClipUrl`, `storeClipData` и др.). Перевод: `i18n.js` переписывает
`textContent` по `data-i18n`.

Почему переносят (из `00-plan.md`):

- DOM служит хранилищем состояния: форма, карточка и редактор читают друг
  друга через атрибуты и классы;
- файл самый часто меняемый: 25 из 67 коммитов с 1 октября 2026 (замер плана);
- тесты читают исходники как текст: ~9 Python-тестов и 5 из 9 `.cjs`
  проверяют строки, а не поведение;
- ответы API не типизированы: у 92 маршрутов нет `response_model`;
- `window.*`, слушатели и `id` образуют скрытый контракт с React-разметкой.

Вынесено в модули (ветка стадии 2): музыкальная лента, геометрия вставки,
правила клипов и тексты отказов, ссылки на клип, HTTP-операции над клипами.

## 6. Стадии миграции и статус веток

План принят 2026-10-19 (`00-plan.md`, ветка `feat/legacy-migration`). Цель:
заменить `legacy.js` компонентами React и TypeScript, сохранив внешний вид,
функции, серверные API и настройки пользователей. Полный перенос (стадии 3–6)
идёт отдельной очередью после первой обратной связи беты; до беты делаются
только подготовка и вынос вычислений.

| Стадия | Содержание по плану |
|---|---|
| 1 | Карты поведения (`10`–`13`), мосты (`20`), тесты по тексту (`30`), эталоны API (`40`), инструменты (`50`): TypeScript, Vitest, Testing Library, CI |
| 2 | Вынос вычислений и HTTP-запросов в чистые функции и `shared/`; старый интерфейс пользуется теми же функциями |
| 3 | Форма запуска и сопровождение обработки в React |
| 4 | Редактор клипа по панелям; ленивая загрузка; первая панель — субтитры |
| 5 | Результаты и история на один React-редактор; удаление временных адаптеров |
| 6 | Удаление `legacy.js`, глобальных команд и мостов; словарь и семь языков сохраняются |

Целевые модули: `features/run`, `features/clips`, `features/clip-editor`,
`shared/api`, `shared/media`, `shared/storage`.

Ветки (проверены по git на 2026-10-25):

| Ветка | Коммитов сверх `main` | Диффстат к `main` | Что сделано | Что не сделано |
|---|---|---|---|---|
| `feat/legacy-migration` (стадия 1) | 13 | 18 файлов, +3 580 / −81 | план и карты поведения (`docs/superpowers/plans/legacy-migration/`); TypeScript, Vitest, Testing Library рядом с JS (`0b29f22`); lint с проверками миграции в CI (`4ca9a2a`) | — |
| `feat/legacy-stage2` (стадия 2) | 24 (включает стадию 1) | 167 файлов, +18 723 / −1 729 | срезы 1–5: музыкальная лента (`shared/media/musicLane.ts`), геометрия вставки, правила клипов, ссылки и хранилище клипа, HTTP-операции над клипами (`shared/api`); стенд сравнения `frontend/tools/legacy-compare` | срез 6 (запуск) перенесён в стадию 3; `legacy.js` после среза 5 — 10 407 строк |
| `feat/legacy-stage3` (стадия 3), worktree `.worktrees/legacy-migration` | 70 (включает стадии 1–2) | 322 файла, +32 330 / −2 529 | React-форма запуска за флагом `?runForm=react` (по умолчанию `legacy`, `formVersion.ts`); общий опрос задания, отмена, восстановление, `Idempotency-Key`; ленивая загрузка формы; браузерные сценарии формы | шаг д2 (включение React по умолчанию) и шаг ж (удаление старой формы) не сделаны; е2 не завершён (сценарии S3–S12 не параметризованы для обеих форм); ручная приёмка редактора и настоящий MP4 не проверены |
| `codex/legacy-stage4` (стадия 4), worktree `.worktrees/legacy-stage4` | 97 (включает стадию 3) | 378 файлов, +39 439 / −5 042 | панели редактора в React (`features/clip-editor/`: заголовок, вкладки, субтитры, титры, кадр, цвет, музыка, вставка, версии, экспорт); редактор грузится лениво (`d0dee00`, `import('../legacy')` в `RunForm.tsx`, `LandingPage.jsx`, `ClipHistoryTab.jsx`) | в `legacy.js` (9 166 строк на ветке) остаются колода клипов (`renderClips`, `clipCard`, `clipTile`), `openStage`, удаление с отменой; стадии 5–6 не начаты; отдельного итога стадии 4 в ветке нет (статус по коммитам, не проверено полностью) |

Замеры начальной загрузки (`measurements/` на ветках стадий 3–4, см. README там):

- стадия 3, React-форма выбрана: JS передаётся больше старого на ~18,7 КБ
  (размер чанка `RunForm`); времена три прогона, разница не доказана;
- стадия 4, React-форма без задания: JS 376 733 → 303 481 байт (−19,4%),
  `legacy-*.js` не загружается; основной файл всё ещё 585 КБ, выше порога
  Vite в 500 КБ. Новый замер нужен после удаления старой формы.

Рабочие деревья. `.worktrees/legacy-migration` — это ветка `feat/legacy-stage3`,
а не `feat/legacy-migration`. `.worktrees/legacy-stage4` — `codex/legacy-stage4`.
Ветки стадий 1–4 есть на `origin`.

PR. По заметке в памяти пользователя стадия 1 — PR 28, стадия 2 со стендом —
PR 29 (поверх 28). В локальном git номера PR не найдены (`gh` не установлен,
на `main` видны только merge-коммиты #2 и #27). Номера PR стадий 3 и 4 не
проверены.

Правило переходного периода (`00-plan.md`): изменения маленькие и сразу в
`main`, без долгой ветки миграции, потому что `legacy.js` правят и сессии с
починкой багов. Пока старый редактор обслуживает людей, блокеры и баги беты
доходят до него; общая логика исправляется один раз в общем модуле.

Ветка `production-v1.0` (пилот) и незакоммиченная публикация
`.worktrees/production-pilot` учитываются при приёмке переноса: в них есть
исправления восстановления, изоляции аккаунтов и доступа к файлам, которых нет
в `main`. Объединять по поведению, а не заменой файлов целиком. Аудит
совместимости лежит вне git: `docs/audits/2026-10-19-production-react-compatibility/`
(на `main` папка `docs/audits/` не отслеживается).

## 7. Правила миграции

Из `00-plan.md`, `60-stage2.md` и памяти пользователя (правила ревью от
2026-10-20):

- модули возвращают данные, а не HTML; единственное известное исключение —
  `pendingTiles` в `clipRules.ts`, его исправляют при переносе колоды в React;
- `frontend/src/test/legacySlice.ts` — временный мост: вырезает функции из
  `legacy.js` по тексту и запускает в пустом `vm`. Новых вырезок не добавлять;
  при переносе компонента тесты переписываются на поведение, а `legacySlice`
  удаляется вместе с последним вырезающим тестом;
- HTTP-модули переносятся только после того, как готовы эталоны ответов
  (`40-api-responses.md`, §5); FastAPI молча отрезает поля, которых нет в
  модели, поэтому `response_model` добавляется по одному маршруту с тестом на
  полный ответ;
- сравнение старого и нового кода — команда, которая лежит в репозитории:
  `npm run compare:legacy -- --slice N` (и `--mutations`) в `frontend/tools/legacy-compare`.
  Старый `legacy.js` берётся из git по коммиту. Разовые скрипты во временной
  папке не считаются;
- `id` в JSX — контракт со скриптами, пока `legacy.js` жив (`frontend/README.md`);
  переименовывать только вместе с ними;
- перед релизом браузерный сценарий: удаление → отмена, дорезка и замена
  (`extend/replace`), перекадрирование → заголовок → скачивание. Тесты
  отдельных функций не доказывают, что редактор работает. На ветке стадии 4
  есть браузерные сценарии редактора и формы (см. раздел 11), сценарий
  «удаление → отмена» по grep не найден (не проверено полностью);
- вид и удобство принимает пользователь на десктопе и на узком экране;
  браузерные тесты с подменённым API не доказывают совместимость с
  настоящим сервером, поэтому нужна отдельная ручная приёмка с настоящим MP4.

## 8. i18n

Словари лежат в `frontend/public/i18n.js` и подключаются обычным скриптом до
React. Языки: `ru`, `en`, `pl`, `uk`, `de`, `es`, `fr`. Порядок и подписи в
меню — `src/components/header/langs.js` (English, Deutsch, Español, Français,
Polski, Русский, Українська).

- выбор хранится в `localStorage` под ключом `ui_lang`; по умолчанию `ru`;
- `window.setLanguage(lang)` обходит DOM и меняет узлы с `data-i18n` и
  `data-i18n-content`, затем шлёт событие `peakclip:lang`;
- новые React-экраны читают `window.translations` напрямую через `useI18n()`
  и слушают `peakclip:lang`; второго словаря нет;
- `useI18n` ищет ключ в языке, затем в `en`, затем в `ru`, затем берёт текст по умолчанию;
- `legacy.js` берёт словарь через `currentTr()` и переопределяет
  `window.updateDynamicI18n` (строки 838 и 2786);
- при переносе компонента его переводы переезжают вместе с ним (`00-plan.md`).

В `RunTool.jsx` 159 атрибутов `data-i18n` поверх React-разметки (замер плана).
Таблица отказов запуска общая для старой и новой формы.

## 9. Режим разработчика и лаборатория

Режим разработчика (`src/useDevMode.js`):

- ключ `localStorage` — `peakclip_dev_mode`, значение `'1'` включено; тот же
  ключ читает `legacy.js` (`storedDevMode`);
- `applyDevMode(on)` ставит класс `is-dev` на `body`, пишет ключ и шлёт событие
  `peakclip:devmode`;
- переключателей два: пункт меню «язык и режим» в шапке (`HeaderSettings.jsx`)
  и `DevModeToggle` в настройках профиля (`SettingsTab.jsx`). Оба зовут одну
  функцию и слушают одно событие;
- в `legacy.js` методы `heuristic` и `ollama` доступны только в режиме
  разработчика (`DEV_ONLY_METHODS`, строка 478), а локальные ML-режимы
  описаны в `LOCAL_ML_MODES` (строка 477).

Лаборатория (`src/useLab.js`). Фронтенд спрашивает `/api/health` один раз
на страницу (запрос кэшируется в модуле). Поля ответа: `lab`, `auth`,
`google`.

- `lab` — есть ли на сервере обучение и слепое сравнение (`PEAKCLIP_LAB`);
  без него маршруты `/training` и `/compare` не подключены;
- `auth` — настроена ли база аккаунтов; без неё окна входа нет, и приложение
  работает как локальный инструмент (`Layout.jsx`);
- `google` — настроен ли вход через Google (`useGoogleAuth`); без ключей
  кнопки нет.

До ответа сервера хуки возвращают `null` и ничего не рисуют; если запрос
упал, все три флага становятся `false`.

## 10. Связь с API

Все запросы идут на адреса от корня (`/api/...`). В разработке их проксирует
Vite; в продакшне, по `frontend/README.md`, `dist/` раздаёт сам бэкенд. Куки сессии ставит сервер, они
`httpOnly`, поэтому фронтенд их не читает: состояние аккаунта — это ответ
`GET /api/auth/me`. Ошибки приходят кодами (`email_taken`,
`credentials_invalid`, `rate_limited` и др.), текст подбирает
`components/auth/messages.js`. Для `429` учитывается `Retry-After`.

Основные эндпоинты, которые вызывает фронтенд (собрано по коду `main`, список
не исчерпывающий):

| Группа | Маршруты |
|---|---|
| Здоровье и квоты | `/api/health`, `/api/account/quota`, `/api/account/storage` |
| Аккаунт | `/api/auth/me`, `/api/auth/login`, `/signup`, `/logout`, `/email/verify`, `/email/resend`, `/password/forgot`, `/password/reset`, `/password/change`, `/account/delete`, `/api/auth/google/start` |
| Запуск и задания | `/api/jobs` (POST с `Idempotency-Key`), `/api/jobs/active`, `/api/jobs/{id}?log_from=`, `/api/jobs/{id}/moments`, `/api/jobs/{id}/cancel`, `DELETE /api/jobs/{id}/clips/{ключ}` |
| Источники | `/api/youtube/info?url=`, `/api/twitch/clip-info`, `/api/clips/source?…` |
| Клипы | `/api/clips/rerender-framing`, `/rerender-title`, `/switch-version`, `/api/clips/subtitles?…`, `/api/clips/{id}/url`, `/api/clips/{id}/download` |
| Прогоны и оценки | `/api/runs`, `/api/runs/active`, `/api/runs/clear`, `/api/runs/{id}`, `/api/runs/{id}/pin`, `/api/runs/{id}/candidates/…`, `PUT /api/runs/{id}/clips/{ключ}/rating`, `…/favorite` |
| Музыка | `/api/music/trends`, `/api/music/search?q=`, `/api/music/track/{id}`, `/api/music/peaks/{id}`, `/api/music/audio/{id}`, `/api/music/full/{id}` |
| Вставка (футаж) | `/api/footage`, `/api/footage/upload`, `/api/footage/link`, `/api/footage/{id}/thumb`, `…/teaser`, `…/preview`, `…/prepare`, `/api/footage/{id}` |
| Модель и настройки | `/api/model/status?track=`, `/api/lore/status`, `/api/lore/refresh`, `/api/title-style` |
| Лаборатория (только при `lab`) | `/api/training/*`, `/api/model-comparison/*`, `/api/graded-v3/validation/*` |

`/files/…` — готовые клипы и предпросмотры; `/fonts` — шрифты прожига.

Требование M04 из аудита production (`00-plan.md`): ожидание `queued` и
`running` конечно — очередь 15 минут, всё ожидание 35 минут. Соблюдение этого
в коде на `main` не проверено.

## 11. Тесты фронтенда

На `main` автоматических тестов фронтенда внутри `frontend/` нет.

- `app/tests/*.cjs` (9 файлов: `test_clip_manage_ui.cjs`, `test_footage_ui.cjs`,
  `test_music_lane.cjs`, `test_training_preview.cjs` и др.) запускаются
  `node --test tests/test_*.cjs` из `app/` в CI. Часть из них читает исходники
  как текст;
- Python-тесты через `app/tests/ui_sources.py` тоже читают исходники
  фронтенда (`frontend/README.md`).

На ветках миграции (проверено по `package.json` и файлам):

- `npm run typecheck` (`tsc --noEmit`, TypeScript 7), `npm test` / `test:unit`
  (`vitest run`, jsdom, файлы `src/**/*.test.{ts,tsx}`, настройка
  `src/test/setup.ts`, `restoreMocks` и `unstubGlobals`);
- `npm run test:browser`: `node --test --test-concurrency=1` для
  `app/tests/test_run_form_browser.cjs` и `app/tests/test_clip_editor_browser.cjs`;
  Chromium через Playwright, API подменён эталонами, которые сняты с
  настоящих ответов;
- `npm run compare:legacy` — стенд сверки старого и нового кода (148 008
  сравнений и 82 намеренных поломки по README ветки стадии 4);
  `npm run measure:home` — замер начальной загрузки.

Требование production (`00-plan.md`, P17): browser-smoke с
`PEAKCLIP_BROWSER_SMOKE_REQUIRED=1` сохраняется.
Не запускалось: `npm ci`, сборка, тесты, стенд, браузерные сценарии. Цифры
взяты из планов и README веток.

## 12. Открытые вопросы

- Шаги д2 и ж стадии 3 ждут срока беты и приёмки вида (`70-stage3.md`).
- Колода клипов, `openStage` и удаление с отменой остаются в `legacy.js`
  на ветке стадии 4; это стадия 5, не начата.
- Основной JS после ленивой загрузки редактора выше порога 500 КБ.
- Номера и состояние PR стадий 3 и 4 не проверены.
- Сценарий «удаление → отмена» по grep на ветках не найден; уточнить.
- Настоящий MP4 и ручная приёмка редактора не проверены.
