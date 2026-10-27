# Инструменты этапа 1: TypeScript, Vitest, Testing Library

Дата: 2026-10-19. Часть этапа 1 плана (`00-plan.md`): «TypeScript (strict для нового, `allowJs` для старого), Vitest и React Testing Library, команды в CI». Сделано поверх `main` (a4610e3) в рабочей папке ветки миграции. `legacy.js`, существующие компоненты и серверный код не менялись. Production (P) — `e3a9fa2`; требования к инструментам — строка P17 и раздел 6 аудита `C:\projects\PeakClip\docs\audits\2026-10-19-production-react-compatibility\README.md` (сам аудит не правился).

## Что поставлено

| Пакет | Диапазон | Установлено | Зачем |
|---|---|---|---|
| `typescript` | `~7.0.2` | 7.0.2 | `tsc --noEmit` |
| `vitest` | `^4.1.12` | 4.1.12 | запуск тестов |
| `jsdom` | `^29.1.1` | 29.1.1 | DOM для тестов компонентов |
| `@testing-library/react` | `^16.3.3` | 16.3.3 | отрисовка компонентов |
| `@testing-library/dom` | `^10.4.2` | 10.4.2 | обязательная пара к `react` (peer) |
| `@testing-library/jest-dom` | `^7.0.1` | 7.0.1 | матчеры `toHaveAttribute`, `toHaveAccessibleDescription` |
| `@testing-library/user-event` | `^14.6.8` | 14.6.8 | ввод и клики как у человека |

Пакеты, которые есть и в P, не тронуты и держат те же диапазоны: `@types/react ^19.2.18`, `@types/react-dom ^19.2.7`, `@vitejs/plugin-react ^6.1.1`, `oxlint ^1.81.0`, `vite ^8.3.0`. Так lockfile потом сливается без споров о версиях. Все семь новых пакетов — dev; в lockfile добавлено 112 записей, ни одна из 76 прежних не изменилась.

Почему именно эти версии (по `npm view` на 2026-10-19):

- **TypeScript 7.0.2** — текущий `latest` и версия из шаблона Vite (`create-vite` 9.3.0 ставит `typescript ~7.0.2` вместе с `oxlint`). Тильда, а не каретка: у TypeScript минорные версии ломают. В пакете 7.x только нативный компилятор: `require('typescript')` отдаёт два ключа, `createProgram` нет. Всё, что берёт `typescript` как библиотеку, на нём не заработает: peer у `typescript-eslint` — `<6.1.0`, у `openapi-typescript` — `^5.x`. Перед выбором генератора типов из OpenAPI это проверить.
- **Vitest 4.1.12, а не 5.0.5; jsdom 29.1.1, а не 30.1.3.** У Vitest 5 и jsdom 30 в `engines` нет Node 25 (`^22.12 || ^24 || >=26` и `^22.22.2 || ^24.15 || >=26`), а на машине разработки Node 25.6.1: каждая установка печатала бы `EBADENGINE`. У выбранных версий Node 22, 24 и 25 заявлены, CI и образ на Node 22. Перейти на 5 и 30 можно, когда локальный Node станет 24 LTS; ветка Vitest 4 ещё получает исправления (4.1.12 вышла 15.10, в один день с 5.0.5).
- `@types/node` не ставился: без него `tsc` проходит, а `vitest.config.ts` типизируется полностью.

## Что где лежит

| Файл | Что в нём |
|---|---|
| `frontend/tsconfig.json` | настройки типов; одна плоская конфигурация: `tsc --noEmit` без `-b` не обходит `references` |
| `frontend/vitest.config.ts` | настройки тестов, отдельным файлом |
| `frontend/src/test/setup.ts` | `jest-dom` для Vitest и `cleanup()` после каждого теста |
| `frontend/src/clipGrades.test.ts` | первый тест на TypeScript поверх старого JS (`clipGrades.js` не тронут) |
| `frontend/src/components/auth/AuthField.test.tsx` | первый тест компонента: отрисовка, подпись и ошибка поля, ввод, показ пароля |
| `frontend/package.json`, `package-lock.json` | скрипты и семь dev-пакетов |
| `.github/workflows/ci.yml` | два новых шага в job `frontend` |
| `frontend/README.md` | команды и строка про конфиги |

Команды в `frontend/`:

| Команда | Что делает |
|---|---|
| `npm run typecheck` | `tsc --noEmit` по `src` и `vitest.config.ts` |
| `npm run test:unit` | `vitest run`: только `src/**/*.test.{ts,tsx}` |
| `npm test` | сейчас то же, что `test:unit`; после слияния с production — Node-тесты P и Vitest (ниже) |
| `npm run lint`, `npm run build`, `npm run dev` | как были |

## Настройки и причины

- **Строго для нового, старое как есть.** `strict`, `noUncheckedIndexedAccess`, `noUnusedLocals/Parameters`, `noFallthroughCasesInSwitch`, `erasableSyntaxOnly` (без `enum` и `namespace`, как в шаблоне Vite), `verbatimModuleSyntax` (типы только через `import type`). `allowJs: true`, `checkJs: false`: `legacy.js` (572 КБ) входит в программу, чтобы новые файлы видели экспорты старых, но сам не проверяется. Проверено на пробном файле вне репозитория: `string` в `number`, неявный `any` и `xs[0]` без проверки дают ошибки.
- **`tsc` не входит в `build`.** Сборка по-прежнему `vite build`; `tsconfig.json` её байты не меняет (см. «Результаты»).
- **Vitest отдельным файлом, а не в `vite.config.js`.** `app/Dockerfile` копирует в сборку образа ровно `index.html`, `vite.config.js`, `public/` и `src/`; настройки тестов там ни к чему. И P `vite.config.js` не менял, так что конфликтов с ним не будет. Плагины берутся из `vite.config.js` через `mergeConfig`.
- **`include` строго `src/**/*.test.{ts,tsx}`, `exclude` добавляет `tests/**`.** Это разводит раннеры: у P в `frontend/tests/` лежат Node-тесты (`*.test.js`, `node:test`), Vitest их не берёт. Обратное — в разделе про слияние.
- **jsdom для всех файлов, `globals` выключены.** Тесты импортируют `describe`, `it`, `expect`, `vi` из `vitest`; поэтому очистка после теста вызывается явно в `setup.ts`. Чистой логике окружение можно сменить строкой `// @vitest-environment node` в начале файла.
- **`restoreMocks` и `unstubGlobals`.** Шпионы `vi.spyOn` и подмены `vi.stubGlobal` (например, `fetch`) не переходят в следующий тест. Фальшивые таймеры так не сбрасываются: `vi.useRealTimers()` вызывать самому.

Как писать тесты поверх старого кода:

- Тест лежит рядом с файлом: `Имя.test.ts` или `Имя.test.tsx`.
- Старый JS-модуль импортируется как есть, типы выводятся из JS (`clipGrades.test.ts`).
- Старый JSX-компонент TypeScript видит с пропсами без значения по умолчанию, обязательными и `any`: `AuthField` в TSX без `onBlur`, `autoComplete` и других не отрисовать. На границе со старым кодом описывают те пропсы, которыми пользуются: `const AuthField = AuthFieldJs as ComponentType<{ … }>` (пример в `AuthField.test.tsx`). Когда компонент переписывается в TSX, приведение уходит.

## Результаты (2026-10-19)

| Проверка | Итог |
|---|---|
| `npm run typecheck` | 0 ошибок; в программе все файлы `src`, включая `legacy.js` |
| `npm test` | 2 файла, 6 тестов — прошли (Node 25.6.1) |
| `npm run build` | собрано, 119 модулей; все 19 файлов `dist` совпали побайтно (sha256) со сборкой до установки инструментов |
| `npm run lint` | 0 ошибок, 25 предупреждений; все старые (`legacy.js`, `comparison.js`, `training.js`, `HeroStage`, `HeroDeco`, `AuthModal`, `useRunActive`), новые файлы чистые |

Размеры сборки (`dist`, до и после совпадают): `index-*.js` 802,18 КБ (gzip 233,00), `index-*.css` 258,85 КБ (gzip 48,30), `index.html` 1,33 КБ; отдельным скриптом грузится `i18n.js` (383 464 байта). Это размеры файлов, а не замер начальной загрузки.

Граница проверки:

- CI на Node 22 не запускался. Локально: Node 25.6.1 (`typecheck`, `test`, `build`, `lint`) и Node 24.21.0 (`typecheck` и `vitest run --pool=threads`, прошли). Lockfile содержит Linux-пакеты (`@typescript/typescript-linux-x64` 7.0.2 и прежние `oxlint`, `rolldown`, `lightningcss`), но `npm ci` на Linux не гонялся.
- Один раз, когда на машине почти не было свободной памяти (1,6 из 15,6 ГБ) и работал Defender, старт воркера Vitest не уложился в минуту: «Timeout waiting for worker to respond» (значение зашито в Vitest). Остальные запуски, включая первый после свежего `npm ci`, проходили за 2–15 секунд. CI это не касается.
- Перед открытием PR добавлен `npm run lint` в job `frontend`, сразу после `npm ci`. Линтер теперь проверяется вместе с типами, тестами и сборкой; в P этот шаг тоже есть, при объединении оставить один запуск.
- Образ: `tsconfig.json` в сборку образа не копируется (см. Dockerfile в разделе про слияние).

## Объединение с production

В P уже есть то, что должно пережить слияние: `frontend/tests/*.test.js` на встроенном раннере Node (5 файлов, 7 проверок, скрипт `"test": "node --test"`), `playwright ^1.62.1`, обязательные browser-smoke в CI (`PEAKCLIP_BROWSER_SMOKE_REQUIRED=1`) и отдельный `.github/workflows/publish-production-image.yml`. `package.json`, lockfile и `ci.yml` объединяет один исполнитель (раздел 6 аудита).

Порядок проверен без изменения репозитория, на копии `frontend/` из `e3a9fa2` с файлами этого этапа: тексты — `git merge-file` (база `cc3618d`), lockfile — `npm install` и `npm ci`, затем Node-тесты, Vitest, `typecheck`, `lint`, `build`. Конфликтов три: два в `package.json`, один в `ci.yml`. Всё остальное из P (включая `publish-production-image.yml`) git добавляет сам.

### Общий `test`: Node-тесты P плюс Vitest

Итог для `scripts`:

```json
"lint": "oxlint src vite.config.js vitest.config.ts",
"typecheck": "tsc --noEmit",
"test:node": "node --test \"tests/**/*.test.js\"",
"test:unit": "vitest run",
"test": "npm run test:node && npm run test:unit",
```

- `test:node` — тесты P, но не голый `node --test` (так у P) и не `node --test tests/`. Голый берёт по умолчанию все `*.test.js` и `*.test.ts` и всё внутри любого каталога `test/`: в слитом дереве он подхватил `src/clipGrades.test.ts` и `src/test/setup.ts` и упал на этих двух файлах (7 проверок P прошли). Каталог аргументом не поддерживается: «Cannot find module …/tests» (Node 24.21 и 25.6). Нужен glob в кавычках: тогда его раскрывает Node. Без кавычек при вложенном каталоге в `tests/` `sh` раскроет `**` как `*` и потеряет файлы прямо в `tests/` (проверено), а `cmd` на Windows glob не раскрывает вовсе. Glob-аргументы `--test` поддерживаются в Node 21 и новее; CI на Node 22, там эта команда не запускалась.
- Раннеры разведены с обеих сторон: Node берёт только `tests/**/*.test.js`, Vitest — только `src/**/*.test.{ts,tsx}`. Новый Node-тест P класть в `tests/`, тест Vitest — рядом с кодом, расширение `.ts`/`.tsx`. Если Node-тесты P появятся вне `tests/`, расширить glob.
- `test` запускает Node-тесты первыми и Vitest вторым; если упал первый набор, второй не запускается.
- `lint`: форма P (`oxlint src vite.config.js`) плюс `vitest.config.ts`; тесты Vitest лежат в `src`, их `lint` уже видит.

Проверка на слитом дереве: `npm run test:node` — 7 проверок, как у P; `npx vitest list --filesOnly` — только `src/clipGrades.test.ts` и `src/components/auth/AuthField.test.tsx`; `npm test` — оба набора, ошибок нет.

### Зависимости и lockfile

`devDependencies` — объединение двух списков, диапазоны общих пакетов те же:

```json
"@testing-library/dom": "^10.4.2",
"@testing-library/jest-dom": "^7.0.1",
"@testing-library/react": "^16.3.3",
"@testing-library/user-event": "^14.6.8",
"@types/react": "^19.2.18",
"@types/react-dom": "^19.2.7",
"@vitejs/plugin-react": "^6.1.1",
"jsdom": "^29.1.1",
"oxlint": "^1.81.0",
"playwright": "^1.62.1",
"typescript": "~7.0.2",
"vite": "^8.3.0",
"vitest": "^4.1.12"
```

Lockfile руками не сливать (около 3000 строк JSON). Порядок:

1. Решить `package.json` (выше).
2. Взять lockfile P: `git show e3a9fa2:frontend/package-lock.json > frontend/package-lock.json` (вместо `e3a9fa2` — коммит production, который объединяется).
3. В `frontend/`: `npm install --no-audit --no-fund`. npm достроит lockfile пакетами этапа, не трогая записи P.
4. Проверить, что записи P не менялись, и что `npm ci` проходит. Сравнение (старый lock сохранить до шага 3 как `old-lock.json`):

```bash
node -e "const r=p=>JSON.parse(require('fs').readFileSync(p,'utf8')).packages;const [a,b]=['old-lock.json','package-lock.json'].map(r);let n=0;for(const k in a)if(k&&JSON.stringify(a[k])!==JSON.stringify(b[k])){n++;console.log('изменено:',k)}console.log('изменённых записей:',n)"
```

На копии: 79 записей P без изменений, 112 добавлено, `npm ci` проходит, `playwright` и `playwright-core` 1.62.1 на месте.

Почему за основу lockfile P: по нему `npm ci` собирает production-образ, версии, уже ушедшие в production, не должны сдвинуться. Если взять lockfile `main` и добавить `playwright`, версии P не гарантированы; тогда сравнить результат с lockfile P тем же скриптом.

В lockfile появятся 20 платформенных записей `@typescript/typescript-*` (npm записывает все, ставится одна по платформе); `linux-x64` среди них есть, Linux-CI получит свой бинарник.

### CI

Конфликт один, в job `frontend`: между `npm run build` и `node --test tests/test_*.cjs` (в `app`) main вставил `typecheck` и `test:unit`, P — `npm test`. Итог: оставить `npm run typecheck` (main) и `npm test` (P), а `npm run test:unit` убрать: `npm test` уже запускает Vitest, второй шаг был бы повторным прогоном. Итоговая последовательность job `frontend`:

```text
npm ci                                                 (frontend)
npm run lint                                           (frontend, P)
npm run build                                          (frontend)
npm run typecheck                                      (frontend, main)
npm test                                               (frontend, P: Node-тесты P и Vitest)
node --test tests/test_*.cjs                           (app)
npx playwright install --with-deps chromium            (frontend, P)
node --test app/tests/test_invited_pilot_browser.cjs   (P, smoke, обязательный)
node --test app/tests/test_auth_response_order.cjs     (P, smoke, обязательный)
```

Что сохранить из P при разборе конфликта и всего файла:

- Оба smoke-шага с `PEAKCLIP_BROWSER_SMOKE_REQUIRED: "1"` и `PEAKCLIP_PLAYWRIGHT_PATH: ${{ github.workspace }}/frontend/node_modules/playwright`. При `=1` отсутствие Playwright — падение теста, а не `t.skip` (так в `app/tests/test_invited_pilot_browser.cjs` и `test_auth_response_order.cjs`). Не добавлять `continue-on-error` и `if:`. `playwright` должен остаться в `frontend/package.json`: путь указывает в `frontend/node_modules`. Шаг `npx playwright install --with-deps chromium` перед ними.
- В `on.push` — `branches: ['**']` и комментарий в начале файла. Релизный тег `pilot-image-v*` не должен заново запускать полный CI.
- Остальное из P приходит без конфликтов и откатывать «в пользу main» нельзя: проверки Caddyfile и Compose, `run_all.py --python-only`, закреплённые по digest образы Caddy, Postgres и Redis, образ MinIO и ожидание его готовности.
- `publish-production-image.yml` — новый файл P. Не менять и не заменять обычным frontend-CI. Он выпускает образ только по тегу `pilot-image-vX.Y.Z` и только если тег указывает на HEAD ветки `production-v1.0` и для этого commit есть успешный запуск workflow `ci.yml` по событию `push` на этой ветке. Значит файл остаётся `ci.yml`, имя `ci`, push-триггер по веткам не отключать, ветку `production-v1.0` не переименовывать.

### Dockerfile

`app/Dockerfile` (у P то же плюс `ARG VITE_MUSIC_TRENDS_ENABLED`) на стадии `frontend` ставит `npm ci` по `package.json` и lockfile, затем копирует только `index.html`, `vite.config.js`, `public/`, `src/` и запускает `npm run build`. Отсюда:

- `vitest.config.ts` и `tsconfig.json` в сборку образа не попадают, и сборка от них не зависит (bundle совпал побайтно).
- Когда в `src/` появится первый `.ts`/`.tsx`, который импортирует само приложение, добавить `COPY --from=frontend-src tsconfig.json ./` рядом с `vite.config.js`. Иначе образ и локальная сборка могут разойтись: опции `tsconfig` влияют на преобразование TypeScript.
- Стадия сборки теперь ставит и dev-инструменты (`node_modules` вырос с 70 до 138 МБ); в итоговый образ они не попадают.

### Что проверить после слияния

```bash
cd frontend && npm ci && npm run lint && npm run typecheck && npm run build && npm test
npx vitest list --filesOnly                                  # только src/**/*.test.{ts,tsx}
node --test "tests/**/*.test.js"                             # проверок P не меньше, чем было (на e3a9fa2 — 7 в 5 файлах)
git diff e3a9fa2 -- .github/workflows/publish-production-image.yml   # пусто
```

Затем в самом CI: оба browser-smoke выполняются, а не пропускаются (`PEAKCLIP_BROWSER_SMOKE_REQUIRED=1`), и `npm test` показывает оба набора. Генерации типов из OpenAPI пока нет; когда появится, это отдельный скрипт, не часть `build` и `test`, с проверкой совместимости с TypeScript 7 (см. выше).
