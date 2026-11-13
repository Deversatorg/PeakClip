# Фронтенд Peakclip: архитектура

Текущее устройство сверено с кодом ветки этапа 6 на `bf0e556` (2026-11-13).
Датированная таблица веток в разделе 6 сохраняет исторический снимок
2026-10-25; она не описывает работающую сейчас форму и редактор.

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

Скрипты `frontend/package.json`: `dev` (Vite), `build` (`dist/`), `lint`,
`typecheck`, `test` / `test:unit` (Vitest), `test:browser`, `measure:home` и
`preview`. Стенд `compare:legacy` удалён вместе с прежним файлом редактора;
проверки поведения перенесены в Vitest и браузерные сценарии (раздел 11).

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

CI (`.github/workflows/ci.yml`, job `frontend`): Node 22, `npm ci`, lint,
typecheck, Vitest, сборка, браузерные сценарии с обязательным Chromium и явный
набор совместимых Node-тестов из `frontend/tests/` и `app/tests/`.

## 2. Структура `frontend/`

| Путь | Содержимое |
|---|---|
| `index.html` | одна страница, `<div id="root">`, `data-src="twitch"` на `body` |
| `public/i18n.js` | словари семи языков и `window.setLanguage` (около 6 300 строк) |
| `public/demo/` | ролики и постеры первого экрана (см. `public/demo/README.md`) |
| `src/main.jsx`, `src/App.jsx` | точка входа и маршруты |
| `src/features/run/` | React-форма запуска, состояние и опрос задания (`RunForm`, `useRunController`, `runStore`, `jobWatch`) |
| `src/features/clips/` | колода, плитки, итог, моменты, удаление и дорезка |
| `src/features/clip-editor/` | провайдер, сборка страницы редактора, карточки, панели и долгие операции |
| `src/shared/` | запросы API, медиа-вычисления, ссылки и хранилище |
| `src/components/` | общая оболочка, шапка, окно клипа, окна входа |
| `src/pages/` | страницы маршрутов, `profile/` — вкладки профиля и истории |
| `src/*.js`, `src/use*.js` | чистые модули и хуки: квоты, оценки, субтитры, титры, аккаунт, лаборатория, режим разработчика |
| `src/training*.js`, `src/comparison.js` | лаборатория: разметка датасета и слепое сравнение моделей |

Хуки в `src/use*.js` общие для React-экранов. Запросы вынесены в `shared/api/`:
`jobs.ts` хранит попытку запуска в `sessionStorage` и отправляет
`Idempotency-Key`, `renderRequest.ts` делает то же для перерисовки клипа.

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
`Ticker`, `How`, `Shorts`, ленивая `RunForm`. Поля, площадки, методы, параметры,
запуск и сопровождение задания находятся в `features/run/`.

Окно клипа (`components/ClipStage.jsx`): нативный `<dialog>` на главной и во
вкладке истории. Оно читает `editorSession` и `stageManageStore`, а команды
получает от `editorProvider`.

История и профиль (`pages/ProfilePage.jsx`, `pages/profile/`):
`ClipHistoryTab.jsx` (использует `useEditorHost`), `PresetsTab.jsx`,
`SettingsTab.jsx` (там же `DevModeToggle`), `ClipVote.jsx`, `HistoryRun.jsx`.
Прочие страницы: `VerifyEmailPage`, `ResetPasswordPage`, `TrainingPage`
(`training.js`), `ComparePage` (`comparison.js`).

## 5. Редактор клипов и владение состоянием

`RunForm.tsx` и `ClipHistoryTab.jsx` создают `useEditorHost()` каждый для своей
страницы. Хост (`features/clip-editor/editorHost.ts`) лениво загружает
`editorPage.ts`; `editorProvider.ts` уже до загрузки держит канал результатов,
снимок прогона, сессию окна, команды и состояние доступности управления.
Поэтому ответ задания, пришедший до загрузки редактора, не теряется.

`startEditorPage(provider)` собирает страницу в строгом порядке:

1. `createEditorPageContext` создаёт действия карточек (`editorPageCards.ts`),
   долгие операции (`editorPageActions.ts`), модель карточки, словарь и вид
   результатов. Контекст держит `AbortSignal` страницы и её экземпляр
   `clipCardShellHost`.
2. `wireEditorPage` связывает действия и создаёт `renderResults.ts`. Тот
   раскладывает серверный снимок по `ClipDeck`, `ClipStage` и хранилищам
   карточек. React-компоненты читают снимки; локальные правки сохранённой
   карточки сверяются с новым ответом сервера.
3. После сборки привязывается `editorResultChannel`, затем
   `editorPageEffects.ts` ставит слушатели документа и окна на сигнал страницы.

Форма запуска и опрос задания принадлежат `features/run/`: `useRunController`
передаёт ответы в канал редактора, а `runStore`/`jobWatch` держат один цикл
опроса. Колоду и плитки рисуют `features/clips/ClipDeck.tsx` и `ClipTile.jsx`;
карточку, панели, плеер и холст вставки — `features/clip-editor/ClipCardShell.jsx`
и его дочерние компоненты. Удаление с «Отменить» — `clipDeletes.ts`, дорезка и
замена — `clipExtension.ts`, прожиг — `titleBurn.ts` и `frameRender.ts`, версии
— `versionActions.ts`, пакетный экспорт — `exportActions.ts`.

При уходе `editorHost.dispose()` снимает провайдер. `startEditorPage.dispose()`
сначала останавливает ресурсы проводки: музыку и видео, таймеры прожига,
опрос дорезки, тосты, поздние ответы истории, оценки и панели моментов;
освобождает порты графика и пакетного прожига только если они ещё принадлежат
этой странице. Затем отвязывает канал результатов. Контекст прерывает свой
сигнал (слушатели, ожидание перерисовки и поздние эффекты) и освобождает
только свои карточки. Уже принятый сервером прожиг продолжается. Неотправленное
удаление при уходе досылается один раз, без поздних сообщений на новой странице.
Код снятия: `editorPage.ts:28`, `editorPageWiring.ts:181`,
`editorPageContext.ts:79`, `editorProvider.ts:74` на `bf0e556`.

## 6. Стадии миграции и исторический снимок веток

План принят 2026-10-19 (`00-plan.md`). На `bf0e556` этап 6 завершён:
`legacy.js`, `initLegacy`, временные `legacySlice` и `compare:legacy` удалены.
Ход переноса и его проверки записаны в `80-stage4.md`, `85-stage5.md` и
`86-stage6.md` каталога планов. Таблица ниже — исходный план, а следующая
таблица веток — сохранённый снимок 2026-10-25, не текущий статус `main`.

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

Исторические замеры начальной загрузки стадий 3–4 (`measurements/` в каталоге
плана, см. README там):

- стадия 3, React-форма выбрана: JS передаётся больше старого на ~18,7 КБ
  (размер чанка `RunForm`); времена три прогона, разница не доказана;
- стадия 4, React-форма без задания: JS 376 733 → 303 481 байт (−19,4%),
  `legacy-*.js` не загружается; основной файл всё ещё 585 КБ, выше порога
  Vite в 500 КБ. Поздние замеры стадий 5–6 лежат в том же каталоге.

Рабочие деревья. `.worktrees/legacy-migration` — это ветка `feat/legacy-stage3`,
а не `feat/legacy-migration`. `.worktrees/legacy-stage4` — `codex/legacy-stage4`.
Ветки стадий 1–4 есть на `origin`.

PR. По заметке в памяти пользователя стадия 1 — PR 28, стадия 2 со стендом —
PR 29 (поверх 28). В локальном git номера PR не найдены (`gh` не установлен,
на `main` видны только merge-коммиты #2 и #27). Номера PR стадий 3 и 4 не
проверены.

Правило переходного периода (`00-plan.md`) объясняло небольшие порции:
пока старый редактор обслуживал людей, исправления беты переносились и в него,
и в общие модули. Сейчас этот переходный слой удалён.

При переносе учитывалась ветка `production-v1.0` (пилот): отличия по
восстановлению, изоляции аккаунтов и доступу к файлам объединялись по
поведению. Исторический аудит совместимости — в
`docs/audits/2026-10-19-production-react-compatibility/`.

## 7. Проверка изменений редактора

Переходный стенд `legacySlice`/`compare:legacy` использовался для сверки
переноса и удалён на этапе 6. Теперь изменения проверяются тестами самого
модуля, связкой страницы и браузерными сценариями из `app/tests/`. При
изменении HTTP-ответа эталоны лежат в `frontend/test/fixtures/api/`, а
серверный `response_model` проверяется на полный ответ.

Особенно важны сквозные пути: удаление → «Отменить», дорезка и замена,
перекадрирование → заголовок → скачивание, уход со страницы при запросе и
поздний ответ прежней страницы. Тесты с подменённым API не заменяют ручную
приёмку с настоящим MP4. Вид и удобство на десктопе и узком экране принимает
пользователь.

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
- редактор получает словарь из `window.translations` при сборке
  `editorPageContext.ts:56`; `editorPageText.ts` даёт `currentTr`, `t` и `tk`;
- переводы формы и компонентов читают тот же словарь, отдельной копии нет.

`data-i18n` ещё используется для статической разметки; React-экраны
обновляются по событию `peakclip:lang`.

## 9. Режим разработчика и лаборатория

Режим разработчика (`src/useDevMode.js`):

- ключ `localStorage` — `peakclip_dev_mode`, значение `'1'` включено;
- `applyDevMode(on)` ставит класс `is-dev` на `body`, пишет ключ и шлёт событие
  `peakclip:devmode`;
- переключателей два: пункт меню «язык и режим» в шапке (`HeaderSettings.jsx`)
  и `DevModeToggle` в настройках профиля (`SettingsTab.jsx`). Оба зовут одну
  функцию и слушают одно событие;
- доступность `heuristic` и `ollama` определяют `formModel.ts:69` и
  `MethodCard.tsx`; локальные ML-режимы тоже выбирает React-форма.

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

Основные эндпоинты фронтенда (список не исчерпывающий):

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

Ожидание перерисовки конечно: `shared/api/renderPolling.ts` ограничивает
очередь 15 минутами, всё ожидание — 35 минутами; при уходе страницы её сигнал
останавливает клиентский опрос, не серверный рендер.

## 11. Тесты фронтенда

`frontend/package.json` даёт `npm run typecheck`, `npm run lint`,
`npm run test:unit` (Vitest с `src/test/setup.ts`), `npm run build`,
`npm run test:browser` (последовательные Playwright-сценарии из `app/tests/`)
и `npm run measure:home`. Браузерные сценарии подменяют API снятыми эталонами;
это проверяет интерфейс, но не живую обработку MP4. В CI отдельно идут
совместимые Node-тесты и Python-проверки исходников через
`app/tests/ui_sources.py`. Срезы бывшего стенда перенесены в адресные
модульные и браузерные тесты.

В CI браузерные сценарии обязательны через
`PEAKCLIP_BROWSER_SMOKE_REQUIRED=1`; приёмка с настоящим сервером и файлом
проводится отдельно.

## 12. Граница проверки

Этап 6 удалил переходный редактор и стенд сравнения. Поведение покрыто
модульными и браузерными сценариями; они не заменяют приёмку внешнего вида и
работы с настоящим MP4 на целевом сервере. Замеры загрузки главной до и
после переноса лежат в `docs/superpowers/plans/legacy-migration/measurements/`.
