# Этап 2: вынос вычислений из `legacy.js`

Дата: 2026-10-20. Ветка `feat/legacy-stage2`, поверх этапа 1 (PR 28: TypeScript, Vitest, Testing Library; `50-tooling.md`). Правило этапа — `00-plan.md`: вычисления выносятся в чистые функции, старый интерфейс пользуется ими же, копий логики нет. Этап идёт срезами; каждый — отдельное проверяемое изменение, поведение для человека не меняется.

## Порядок срезов

1. Музыкальная лента (`test_music_lane.cjs`) — сделан, итог ниже.
2. Геометрия и ключи вставки (`test_footage_ui.cjs`: 13 чистых функций; `footageState` остаётся до этапа 4) — сделан, итог ниже.
3. Правила клипов и тексты отказов (`test_clip_manage_ui.cjs`: `clipServerKey`, `clipHidden`, `manageAllowed`, `clipDomKey`, `extendAllowed`, `replaceAllowed`, `extensionActive`, `extensionBusy`, `pendingTiles`, `deleteRefusalText`, `clipOpsRefusal`) — сделан, итог ниже.
4. Проверка и восстановление ссылок, хранилище клипа (`isNonEmptyString`, `isValidClipUrl`, чистая часть `recoverClipUrl`, `storeClipData`; первые два — ещё и мосты `window.*`, их не ломать) — сделан, итог ниже.
5. HTTP-модули `shared/api` — только после эталонов ответов (перенесённая задача в `00-plan.md`, §5 в `40-api-responses.md`) — ждёт эталонов ответов API, не начат.

Срезы 1–4 сделаны; срез 5 ждёт эталонов ответов API.

## Соглашения

- Модуль лежит по таблице целевой архитектуры из `00-plan.md`: `frontend/src/shared/media/`, `shared/api/`, `shared/storage/`, `features/*`. Тест — рядом: `Имя.test.ts`. Файлы `.ts` пишутся в стиле этапа 1 (без `;`, одинарные кавычки), строго, без DOM и глобалов.
- `legacy.js` импортирует модуль без расширения (`./shared/media/musicLane`). Копии логики в `legacy.js` не остаётся.
- Чтение DOM остаётся в `legacy.js` тонкими обёртками: прочитать данные карточки, вызвать чистую функцию. Имя и сигнатура обёртки прежние (места вызова не трогаются), чистое ядро импортируется под тем же именем с суффиксом `Of` (как уже принято в файле: `fileIdOf`, `rgbaOf`).
- Тест вырезки меняется в той же правке. Что шло через карточку, в `.test.ts` идёт чистой функцией с теми же значениями; смысл и сообщения каждого утверждения те же. Для чистой логики окружение `// @vitest-environment node`. `.cjs` удаляется, когда из него ушли все тесты: CI запускает `app/tests/test_*.cjs` по маске, `ci.yml` не меняется.
- То, что остаётся в `legacy.js` (например `footageState`), по-прежнему проверяется вырезкой, но помощником `frontend/src/test/legacySlice.ts`: он берёт текст функции из `legacy.js` (через `?raw`) и запускает её в пустом vm-контексте, где есть только то, что положил тест. Вынесенные функции тест подставляет туда из модулей под теми же именами, под которыми `legacy.js` их импортирует. Вырезка ищет конец функции так же, как `.cjs` (по первой `)` и парным `{}`): функция с вызовом в списке параметров вырезается обрывком — таковы `clipCard` и `clipTile` (`domKey = String(i)`); остальные 443 из 445 функций `legacy.js` вырезаются целиком.
- Типов Node в проекте нет (`tsconfig.json`: `types` — только `vite/client`; с `@types/node` `setTimeout` двоился бы с DOM), поэтому два вызова `node:vm` описаны в `frontend/src/test/node-vm.d.ts`.
- Файл настроек, от которого зависит сборка, добавляется в `COPY` стадии `frontend` в `app/Dockerfile` (в срезе 1 — `tsconfig.json`): образ собирается теми же настройками, что локальная сборка.
- Перед сдачей среза — разовая сверка старых функций (вырезка из `legacy.js` до правки) с новыми на случайных входах, включая мусор. В репозиторий она не входит.

## Срез 1: музыкальная лента

**Файлы.**

- `frontend/src/shared/media/musicLane.ts` (новый, 298 строк): 15 функций ленты. Чистые как были: `clampTo`, `clockFine`, `laneAt`, `slipTo`, `trimTo`, `findDrop`, `loudnessAt`. С чистым ядром, где длина клипа, пик, длина трека и форма звука приходят аргументами: `trackDuration(shape, pick)`, `clipDuration(raw)`, `clipPeak(raw)`, `musicFragment(pick, {trackLen, clipLen})`, `slipBase(pick, {trackLen, clipLen})`, `dropUnderPeak(pick, {shape, trackLen, clipLen, peak})`, `seatFragment(pick, {shape, trackLen, clipLen, peak})`. Экспортируются и `PREVIEW_SECONDS`, `LANE_MARGIN` (их читает остальной код ленты); `MIN_FRAGMENT` остался внутри.
- `frontend/src/shared/media/musicLane.test.ts` (новый): 13 тестов, 32 проверки — те же, что в `test_music_lane.cjs`.
- `frontend/src/legacy.js`: 10 688 → 10 595 строк (удалено 136, добавлено 43: импорт и обёртки). В файле остались `musicLane(card)` (поиск в DOM) и обёртки `trackDuration`, `clipDuration`, `clipPeak`, `musicFragment`, `slipBase`, `dropUnderPeak`, `seatFragment` плюс читатель `dropTarget` для двух последних: длины считаются сразу, форма звука и пик — геттеры, ядро читает их само и в прежнем порядке (форма первой, пик только если форма есть). Места вызова не менялись.
- `app/tests/test_music_lane.cjs` — удалён.
- `app/Dockerfile`: стадия `frontend` копирует `tsconfig.json` рядом с `vite.config.js`.
- `frontend/src/index.css`: в комментарии ссылка на `LANE_MARGIN` теперь указывает на модуль (байты сборки не меняются).

**Проверки (Node 25.6.1 на машине разработки).**

| Проверка | До | После |
|---|---|---|
| `npm run typecheck` | 0 ошибок | 0 ошибок |
| `npm test` (Vitest) | 2 файла, 6 тестов | 3 файла, 19 тестов (6 + 13 перенесённых) |
| `npm run lint` | 0 ошибок, 25 предупреждений | 0 ошибок, те же 25 (12 в `legacy.js`); в новых файлах чисто |
| `npm run build` | 119 модулей | 120 модулей |
| `index-*.js` | 802 184 байт (802,18 КБ, gzip 233,00) | 802 634 байт (802,63 КБ, gzip 233,18): +450 байт, +0,06% |
| `index-*.css` | 258 854 байт | 258 854 байт, хеш тот же |
| `node --test tests/test_*.cjs` (app) | 112 тестов, 8 файлов | 99 тестов, 7 файлов (минус 13 перенесённых), все прошли |
| Python в образе `peakclip-app:dev` (Redis DB 15): `test_context_ml`, `test_context_reranker`, `test_local_ml_output`, `test_title_style`, `test_vertical` | 5 из 5 | 5 из 5; заодно `test_parity` (читает `Dockerfile`) прошёл |

Сверка поведения (разовая, вне репозитория): 15 старых функций, вырезанных из `legacy.js` до правки так же, как делал `.cjs`, против новых обёрток из `legacy.js` и модуля. 1 020 002 сравнения на случайных карточках и выборах без допущений о разметке (нет ленты, нет блока `.clip__music`, `null`, `NaN`, строки, пустая и неполная форма звука): совпали результаты, исключения и состояние выбора после вызова, в том числе после падения. Отдельно 60 000 сравнений на карточке с лентой без блока `.clip__music`: форма звука есть — оба варианта падают одинаково, формы нет — оба молча возвращаются; совпадает, проверено. Чувствительность сверки проверена шестью намеренными поломками модуля (среди них чтение пика до проверки формы) — каждая ловится.

Сборка стадии `frontend` без образа: файлы, которые копирует `Dockerfile` (с `tsconfig.json`), собираются в тот же `index-*.js` побайтно, что и рабочая папка. Без `tsconfig.json` байты на этом модуле тоже те же (в нём только стираемые типы), поэтому файл нужен про запас: следующие `.tsx` зависят от `jsx` и `verbatimModuleSyntax`.

**Не проверено.**

- Образ не собирался (загрузка с Docker Hub обрывается), `npm ci` на Node 22 и Linux не запускался. CI не запускался.
- Браузер не открывался: перетаскивание ленты, стрелки, «Дроп под пик», новый выбор трека руками не пройдены. Вместо этого — сверка выше.
- Начальная загрузка не замерялась; размер файла её не заменяет (`00-plan.md`).
- `30-source-tests.md` — снимок на `a4610e3`; `test_music_lane.cjs` там ещё числится.

## Срез 2: геометрия, часы и ключи вставки

**Файлы.**

- `frontend/src/shared/media/footage.ts` (новый, 199 строк): геометрия холста предпросмотра и часы ролика — `footageGeometry`, `footageBand`, `footageCover`, `footagePlacement`, `footageClock`, `footageDrift`, `footageCatchUp`, `footageCleanUrl`; чистые как были. Здесь же типы выбора (`FootagePick`, `FootageLayout`) и умолчания `FOOTAGE_DEFAULTS`: их читают и память браузера, и `pickFootage`, который остаётся в `legacy.js` и импортирует константу отсюда.
- `frontend/src/shared/storage/footageStore.ts` (новый, 64 строки): `footageStoreKey` и `readFootageState(memory, runId, candidate, domKey)` — та часть `restoreFootageState`, что читает запись из памяти браузера и разбирает её. Память приходит аргументом (нужен только `getItem`). Формат ключа прежний: по нему чистит историю `storedKeysFor` в `historyView.js`.
- `frontend/src/features/clip-editor/footageLayout.ts` (новый, 75 строк): `footageLayoutKey(pick)`, `footageSummary(pick, label)`, `footageForBurn(pick, isVertical)`.
- `frontend/src/legacy.js`: 10 595 → 10 517 строк (удалено 104, добавлено 26: импорты и обёртки). Десять функций (`footageStoreKey`, `footageLayoutKey`, `footageClock`, `footageCleanUrl`, `footageGeometry`, `footageBand`, `footageCover`, `footagePlacement`, `footageDrift`, `footageCatchUp`) и константа `FOOTAGE_DEFAULTS` теперь импортируются под прежними именами — места вызова не менялись. Обёртками с прежними именами и сигнатурами остались три, которые читают перевод, карточку или `localStorage`: `footageSummary(pick, tr)`, `footageForBurn(card)`, `restoreFootageState(domKey, runId, candidate)`. Порядок чтений прежний: подпись положения и признак «вертикальный клип» уходят в ядро функциями, без выбора они не вызываются (карточка без `classList` и без выбора не падает, как и раньше); в `readFootageState` отдаётся сам `localStorage`, а ключ собирается внутри, после обращения к `getItem`. На месте до этапа 4: `footageState`, `footagePositionLabel`, `storeFootage`, `footageStates`.
- `app/tests/test_footage_ui.cjs` — удалён. Его 15 тестов и 65 проверок (43 `assert` и 22 `close`), с теми же утверждениями и сообщениями, перешли в Vitest: `shared/media/footage.test.ts` (7 тестов: часы, чистый мастер, раскладка холста, полоса, заполнение, масштаб, догон), `features/clip-editor/footageLayout.test.ts` (1: раскладка одной строкой) и `frontend/src/legacy.footage.test.ts` (7: всё, что идёт через `footageState` — прожиг, сводка, память браузера, фото; функции вырезаются из `legacy.js`, вынесенные подставляются из модулей). Стенд у каждого вырезанного теста свой: прежний файл передавал состояние `'a'` из первого теста в тринадцатый. В тесте с фото поле `has_audio`, которое никто не читает, названо настоящим `hasAudio`.
- `frontend/src/test/legacySlice.ts` (новый, 54 строки) и `frontend/src/test/node-vm.d.ts` (7 строк): помощник вырезки для этого и следующих срезов, см. «Соглашения».
- `app/jobs/rerender.py`: в комментарии `footage_placement` указатель `legacy.js: footagePlacement` заменён на `frontend/src/shared/media/footage.ts` (код не тронут).

**Проверки (Node 25.6.1 на машине разработки).**

| Проверка | До | После |
|---|---|---|
| `npm run typecheck` | 0 ошибок | 0 ошибок |
| `npm test` (Vitest) | 3 файла, 19 тестов | 6 файлов, 34 теста (19 + 15 перенесённых) |
| `npm run lint` | 0 ошибок, 25 предупреждений | 0 ошибок, те же 25 (12 в `legacy.js`); в новых файлах чисто |
| `npm run build` | 120 модулей | 123 модуля |
| `index-*.js` | 802 634 байт (802,63 КБ, gzip 233,18) | 802 795 байт (802,79 КБ, gzip 233,31): +161 байт, +0,02% |
| `index-*.css` | 258 854 байт | 258 854 байт, хеш тот же |
| `node --test tests/test_*.cjs` (app) | 99 тестов, 7 файлов | 84 теста, 6 файлов (минус 15 перенесённых), все прошли |
| Python в образе `peakclip-app:dev` (Redis DB 15): `test_context_ml`, `test_context_reranker`, `test_local_ml_output`, `test_title_style`, `test_vertical`, `test_framing_sequential_queue_flow`, `test_graded_review`, `test_clip_feedback`, `test_history_contract` (читают фронтенд), `test_parity` (читает `Dockerfile`), `test_footage`, `test_rerender_framing_api`, `test_rerender_title_api` (читают `rerender.py`) | 13 из 13 (тексты фронтенда — с HEAD) | 13 из 13 |

Сверка поведения (разовая, вне репозитория): 13 старых функций, вырезанных из `legacy.js` до правки так же, как делал `.cjs`, против новых — экспорты модулей и обёртки, вырезанные из правленного `legacy.js` (список импортов разобран из самого файла, а не задан вручную). 1 300 000 сравнений, по 100 000 на функцию, на случайных входах без допущений о разметке: числа с `NaN`, `±Infinity`, `−0` и огромными значениями; строки (пустые, числовые, мусор); `null` и `undefined`; `Symbol`, `BigInt`, объекты с бросающими `valueOf` и `toString`; выборы без полей и с мусором в полях; карточки без `dataset`, `clipKey`, `classList`, `contains`, с геттерами, которые пишут журнал чтений, с бросающим `contains`; `localStorage` отсутствующий, с бросающим геттером, без `getItem`, `null`, с бросающим `getItem` и с `getItem`, который отдаёт не строку; записи не-JSON, массивы, примитивы, ключи `__proto__`, выбор без `id`. Сравнивались результат, исключение, состояние `footageStates`, аргументы после вызова (мутации) и журнал чтений карточки и `getItem`. Расхождений нет. Исключения совпадают по типу и случаю; в тексте одного V8 вписывает имя вызванного выражения (`footagePositionLabel(...)` в старом `footageSummary`, `label(...)` в новом) — при сравнении оно не учитывается. Сверка нашла одно настоящее расхождение в первой версии `readFootageState(memory, key)`: при `localStorage === null` старый код падал, не собрав ключ, а новый собирал ключ до обращения к `getItem` (заметно только по побочным эффектам `toString` аргументов); ключ теперь собирается внутри, после `memory.getItem`. Чувствительность проверена 25 намеренными поломками (16 в модулях и 9 в обёртках и импортах `legacy.js`: `||` → `??`, ранний вызов подписи и проверки класса карточки, не тот класс, пустое состояние при отсутствующей записи, ключ без `domKey`, опечатка в имени импорта и другие) — каждая ловится. Отдельно: правило `no-undef` в `oxlint` по умолчанию выключено, поэтому потерянное имя после переноса lint не показал бы. `oxlint -D no-undef` на старом и новом `legacy.js` даёт один и тот же набор из 26 «неопределённых» имён (глобалы браузера), копия без импорта `footageDrift` добавляет 27-е.

Сборка стадии `frontend` без образа: файлы, которые копирует `Dockerfile` (`index.html`, `vite.config.js`, `tsconfig.json`, `public/`, `src/`), собираются в тот же `index-*.js` и `index-*.css` побайтно, что и рабочая папка.

**Не проверено.**

- Образ не собирался, `npm ci` на Node 22 и Linux не запускался. CI не запускался.
- Браузер не открывался: выбор ролика, ручки раскладки, ролик в предпросмотре, прожиг с вставкой и возврат выбора после перезагрузки руками не пройдены. Вместо этого — сверка выше.
- Начальная загрузка не замерялась; размер файла её не заменяет (`00-plan.md`).
- Python-тесты гонялись выборочно (те, что читают фронтенд или `rerender.py`), весь набор — нет.
- `30-source-tests.md` и карты `12`, `13`, `20` — снимок на `a4610e3`: `test_footage_ui.cjs`, имена и номера строк функций вставки там прежние.

## Срез 3: правила клипов и тексты отказов

**Файлы.**

- `frontend/src/features/clips/clipRules.ts` (новый, 180 строк): `clipServerKey`, `clipDomKey`, `extensionActive` — чистые как были. Остальное получает состояние страницы аргументами: `clipHidden(c, job, pending, gone)`; `manageAllowed(run)`, `extendAllowed(run)`, `replaceAllowed(run)`, где `run` — флаги прогона (`SERVICE_MODE`, `RUN_SETTLED`, `RUN_COMPARISON`, `CURRENT_JOB`, `RUN_UNION`, `RUN_SINGLE`, `RUN_SEQUENTIAL`) и функция `deck()` — поиск колоды, который зовётся, только когда флаги разрешили (как `$('clipDeck')` в конце цепочки `&&`); `extensionBusy(ext, openOps)` и `pendingTiles(clips, run, read)`, где операции, `isNativeVertical`, `esc` и подпись по переводу приходят функциями: операции не спрашиваются, пока дорезка идёт сама, и заготовок нет, пока набор менять нельзя. Разметка заготовки прежняя, вместе с отступами внутри шаблонной строки.
- `frontend/src/shared/api/clipRefusals.ts` (новый, 79 строк): `deleteRefusalText(code, say)` и `clipOpsRefusal(status, detail, texts)` — таблицы кодов и порядок проверок. Перевод (`say`), текст отказа по тарифу (`quotaRefusal`) и текст формы входа (`errorText(tk, …)`) приходят аргументами: модуль не знает ни `quotaForm.js`, ни `messages.js`.
- Тесты: `features/clips/clipRules.test.ts` (9), `shared/api/clipRefusals.test.ts` (5) и `frontend/src/legacy.clips.test.ts` (23: всё, что идёт через `requestClipDelete`, `requestClipOps`, `applyRunUpdate` и остальное, что осталось в `legacy.js`; функции вырезаются помощником `legacySlice`, вынесенные подставляются из модулей под именами, которые их импортирует `legacy.js`).
- `app/tests/test_clip_manage_ui.cjs` — удалён (433 строки). Его 27 тестов и 103 утверждения перешли в Vitest с теми же значениями и сообщениями; тест «отказы сервера — словами, лимиты тарифа с числом» разделён: ход через `requestClipOps` остался в `legacy.clips.test.ts`, четыре прямых вызова `clipOpsRefusal` ушли в `clipRefusals.test.ts`. Вынесенные функции, которые прежний файл проверял только на ходу (`clipHidden`, `clipDomKey`, `extensionActive`, `extensionBusy`, `pendingTiles`, словарь страницы и лимиты тарифа в отказах), получили 9 прямых тестов; хеш `clipDomKey` закреплён значением.
- `frontend/src/legacy.js`: 10 517 → 10 474 строки (удалено 94, добавлено 51: импорты и обёртки). `clipServerKey`, `clipDomKey`, `extensionActive` теперь импортируются под прежними именами. Обёртками с прежними именами и сигнатурами остались восемь функций, которые читают переменные страницы или перевод: `clipHidden`, `manageAllowed`, `extendAllowed`, `replaceAllowed`, `extensionBusy`, `pendingTiles`, `deleteRefusalText`, `clipOpsRefusal`; четыре из них (`manageAllowed`, `extendAllowed`, `replaceAllowed`, `pendingTiles`) берут флаги прогона у общего читателя `runRules()`. Места вызова не менялись. В `legacy.js` без изменений остались остальные функции `test_clip_manage_ui.cjs` (`requestClipDelete`, `commitClipDelete`, `undoClipDelete`, `esc`, `openOps`, `replacingTargets`, `adoptExtension`, `announceOps`, `requestClipOps`, `requestClipReplace`, `watchExtension`, `stopExtensionWatch`, `pollExtension`, `applyRunUpdate`): они держат состояние страницы и таймеры, их черёд — этапы 5–6; `openOps` отдаётся ядру `extensionBusy` и `pendingTiles` функцией.

**Проверки (Node 25.6.1 на машине разработки).**

| Проверка | До | После |
|---|---|---|
| `npm run typecheck` | 0 ошибок | 0 ошибок |
| `npm test` (Vitest) | 6 файлов, 34 теста | 9 файлов, 71 тест (34 + 28 перенесённых + 9 новых) |
| `npm run lint` | 0 ошибок, 25 предупреждений | 0 ошибок, те же 25 (12 в `legacy.js`); в новых файлах чисто |
| `npm run build` | 123 модуля | 125 модулей |
| `index-*.js` | 802 795 байт (802,79 КБ, gzip 233,31) | 803 415 байт (803,41 КБ, gzip 233,74): +620 байт, +0,08% |
| `index-*.css` | 258 854 байт | 258 854 байт |
| `node --test tests/test_*.cjs` (app) | 84 теста, 6 файлов | 57 тестов, 5 файлов (минус 27 перенесённых), все прошли |
| Python в образе `peakclip-app:dev` (Redis DB 15): `test_context_ml`, `test_context_reranker`, `test_local_ml_output` (ищет `clipDomKey`), `test_title_style`, `test_vertical` (читают `legacy.js` через `page_source`), `test_framing_sequential_queue_flow`, `test_graded_review`, `test_clip_feedback`, `test_history_contract` | 9 из 9 (в составе 13 из 13 среза 2) | 9 из 9 |

Сверка поведения (разовая, вне репозитория): 11 старых функций, вырезанных из `legacy.js` на HEAD до правки так же, как делал `.cjs`, против новых — экспорты модулей (типы стёрты `node:module.stripTypeScriptTypes`) и обёртки, вырезанные из правленного `legacy.js` (список импортов разобран из самого файла, а не задан вручную). 55 000 сравнений, по 5 000 на функцию, на случайных входах без экзотики: флаги `true`, `false`, `0`, `1`, `''`, `null`, `undefined`, `NaN`; прогон `null`, `undefined`, пустой, числовой; клипы без полей и с `null`, `NaN`, числами и пустыми строками в ключах, сам клип `null`, `undefined`, `''`; дорезка `null`, без `ops`, с `ops` не списком, с `null`, `undefined` и дырами среди операций, со статусами-мусором; коды отказа `constructor`, `__proto__`, `toString`, числа, `null`; `detail` — объект, строка, `null`, число, массив, `allowed` — `undefined`, `NaN`, `'$&'`, `''`; переводы пустые, с не-строками, `null`. Сравнивались результат, исключение, журнал вызовов заглушек (`$`, `currentTr`, `t`, `esc`, `isNativeVertical`, `quotaRefusal`, `errorText`), аргументы после вызова и `PENDING_DELETES`, `GONE_CLIPS`, `EXTENSION` после него. Расхождений нет. В 11 случаях `clipOpsRefusal` (перевод вернул не строку) отличается только текст исключения: V8 вписывает в него вызванное выражение (`t(...).replace is not a function` и `texts.say(...).replace is not a function`) — тот же `TypeError` в том же месте. Чувствительность проверена 10 намеренными поломками: пять в `clipRules.ts` (`clip` раньше `uid`, забытый прогон в `manageAllowed`, `clipHidden` без удалённых, операции дорезки спрашиваются заранее, половина «вертикальных»), две в `clipRefusals.ts` (потерян разбор 429, пустое место вместо `undefined` в лимите) и три в обёртках `legacy.js` (`replaceAllowed` зовёт ядро `extendAllowed`, `runRules` читает `RUN_UNION` вместо `RUN_SINGLE`, `clipOpsRefusal` теряет текст тарифа) — каждая ловится. `oxlint -D no-undef` на старом и новом `legacy.js` даёт один и тот же набор «неопределённых» имён (глобалы браузера): потерянного импорта нет.

Как было, так и осталось: `known[code]` в обоих отказах ищет и среди свойств `Object.prototype`, поэтому код `constructor` или `__proto__` по-прежнему падает с `TypeError` (в сверку такие коды входят, падают одинаково). Не чинилось: срез не меняет поведение.

Новые файлы лежат в `src/`, который `Dockerfile` копирует целиком; сам `Dockerfile` не менялся.

**Не проверено.**

- Образ не собирался, `npm ci` на Node 22 и Linux не запускался. CI не запускался.
- Браузер не открывался: удаление с «Отменить», «+ Ещё клип», «Заменить», заготовки в колоде и тексты отказов руками не пройдены. Вместо этого — сверка выше.
- Начальная загрузка не замерялась; размер файла её не заменяет (`00-plan.md`). Размеры «до» взяты из итога среза 2, HEAD заново не собирался.
- Python-тесты гонялись выборочно (те, что читают `legacy.js` или ищут `clipDomKey`), весь набор — нет.
- `30-source-tests.md` и карты `11`, `13` — снимок на `a4610e3`: `test_clip_manage_ui.cjs`, имена и номера строк функций клипов там прежние.

## Срез 4: проверка и восстановление ссылок, хранилище клипа

**Файлы.**

- `frontend/src/shared/api/clipUrls.ts` (новый, 33 строки): `isNonEmptyString` и `isValidClipUrl` — чистые как были. Обе возвращают `boolean`, а не предикат типа: «не годная ссылка» не значит «не строка», и ветка `false` не должна сужать тип у будущих вызывающих. Пустой `catch {}` получил комментарий: ссылка с оборванным %-кодом по-прежнему считается годной.
- `frontend/src/features/clips/clipStore.ts` (новый, 125 строк): ключи записей `candidateKey`, `cardKey`, `fileKey` (внутри прогона — `run:<прогон>:cand|key|clip:…`, без прогона — общие `cand:…`, `key:…`), `storeClipData(store, c, i, runId, currentRun, mediaUrl)` и `storedClipUrl(store, runId, candidateId, clipKey)`. Второе — чистая часть `recoverClipUrl`: шаг 3, поиск в хранилище сначала по кандидату, потом по ключу клипа, строго в своём прогоне; запись с негодной ссылкой пропускается. Хранилище (`Map`), прогон страницы и `mediaUrl` приходят аргументами, `clipDomKey` модуль берёт из `clipRules`. Порядок чтений прежний: поля клипа читаются в том же порядке (`run_id`, `url`, `vertical_url`, `candidate_id`, `clipDomKey`, `clip`, `subtitle_url`), у хранилища сначала `has`, потом `get`. Комментарий о правиле «по одному имени файла не ищем» перенесён в заголовок модуля.
- `frontend/src/legacy.js`: 10 474 → 10 419 строк (удалено 71, добавлено 16: импорты, обёртка и вызов). `isNonEmptyString` и `isValidClipUrl` теперь импортируются под прежними именами — места вызова (десятки) не менялись. `storeClipData(c, i, runId = '')` осталась обёрткой с прежней сигнатурой: берёт `CLIP_STORE`, `mediaUrl` и прогон страницы (`CURRENT_RUN_ID` с тем же `typeof`) и зовёт ядро `storeClipDataOf`. `recoverClipUrl(card)` читает карточку, как читала: шаги 1, 2 и 4 (собственная исходная ссылка, парные карточки, ссылка 16:9 в разметке с запретом угадывать вертикаль по `_vertical`) на месте, а шаг 3 — один вызов `storedClipUrl`. Остальное в `recoverClipUrl` читает и пишет карточку, поэтому ядром не стало: его черёд — этап 5 (RTL). `applyBurnResult` и `applyFramingResult` без изменений, до этапа 4.
- Мосты `window.*`: все пять имён из `20-bridges.md` присваиваются теми же строками в конце `initLegacy`: `isNonEmptyString` и `isValidClipUrl` теперь указывают на импортированные функции, `recoverClipUrl` и `storeClipData` — на обёртки, `CLIP_STORE` — на ту же `Map`. Читателей снаружи `legacy.js` нет (по `20-bridges.md`; повторный поиск по `frontend`, `app` и `.github` нашёл только `legacy.js` и удалённый `.cjs`), Python-тестов с этими именами тоже нет.
- `app/tests/test_framing_burn_regression.cjs` — удалён (408 строк). Его 6 тестов и 43 утверждения (42 `assert.equal` и один `assert.notEqual`) перешли в Vitest с теми же значениями и сообщениями: проверка ссылок — в `shared/api/clipUrls.test.ts` (1 тест, 13), остальные пять — в `frontend/src/legacy.framing.test.ts` (30). Там `applyBurnResult`, `applyFramingResult`, `recoverClipUrl` и `storeClipData` вырезаются помощником `legacySlice`, а `isNonEmptyString`, `isValidClipUrl`, `storedClipUrl` и ядро `storeClipData` подставляются из модулей под теми же именами, под которыми их импортирует `legacy.js`; заглушки прежние, кроме `clipDomKey`: он был нужен только прежнему `storeClipData`, а теперь стоит внутри модуля. Строгая изоляция по прогону (шаг 3 последнего теста) закреплена ещё и чистой функцией, с теми же значениями и сообщениями, — в `features/clips/clipStore.test.ts`.
- Новые тесты, 12: `clipUrls.test.ts` (2: не строки, раскодирование %-кодов, оборванный %-код), `clipStore.test.ts` (8: формат ключей, одна запись под тремя ключами, порядок выбора прогона, пустой клип и отсутствие клипа, изоляция по прогону, порядок кандидат — ключ клипа и пропуск негодной записи, общие записи против записей прогона, хранилище не спрашивается без кандидата и ключа), `legacy.framing.test.ts` (2: обёртки с прогоном страницы и ссылки 16:9 в разметке, включая запрет вертикали; мосты `window.*` на месте и копии проверок в `legacy.js` нет).

**Проверки (Node 25.6.1 на машине разработки).**

| Проверка | До | После |
|---|---|---|
| `npm run typecheck` | 0 ошибок | 0 ошибок |
| `npm test` (Vitest) | 9 файлов, 71 тест | 12 файлов, 89 тестов (71 + 6 перенесённых + 12 новых) |
| `npm run lint` | 0 ошибок, 25 предупреждений | 0 ошибок, те же 25 (12 в `legacy.js`); в новых файлах чисто |
| `npm run build` | 125 модулей | 127 модулей |
| `index-*.js` | 803 415 байт (803,41 КБ, gzip 233,74) | 803 326 байт (803,32 КБ, gzip 233,80): −89 байт, −0,01% (gzip +0,06 КБ) |
| `index-*.css` | 258 854 байт | 258 854 байт, хеш тот же |
| `node --test tests/test_*.cjs` (app) | 57 тестов, 5 файлов | 51 тест, 4 файла (минус 6 перенесённых), все прошли |
| Python в образе `peakclip-app:dev` (Redis DB 15): `test_context_ml`, `test_context_reranker`, `test_framing_sequential_queue_flow`, `test_graded_review`, `test_history_contract`, `test_local_ml_output`, `test_title_style`, `test_vertical` (читают `legacy.js` или фронтенд через `page_source`), `test_clip_feedback`, `test_parity` | 9 из 9 в срезе 3 (HEAD заново не гонялся) | 10 из 10 |

Сверка поведения (разовая, вне репозитория): 4 старые функции, вырезанные из `legacy.js` на HEAD (4fc53a9) до правки так же, как делал `.cjs`, против новых — экспорты модулей (типы стёрты `node:module.stripTypeScriptTypes`) и обёртки, вырезанные из правленного `legacy.js`. 20 000 сравнений, по 5 000 на функцию (`isNonEmptyString`, `isValidClipUrl`, `storeClipData`, `recoverClipUrl`), на случайных входах без экзотики: ссылки годные и негодные (`''`, пробелы, `undefined`, `null` словами и с пробелами, `%75ndefined`, `%20`, оборванный %-код, подписанные и вертикальные), `null`, `undefined`, `NaN`, `0`, `1`, `true`, `false`, склейки обрывков; клипы без полей и с мусором в полях, сам клип `null`, `undefined`, `''`, `0`, `NaN`, строка; прогон клипа, переданный и страницы (`CURRENT_RUN_ID` и вовсе не определён, `null`, `''`, `'r1'`); карточки без `dataset`, `querySelector`, `querySelectorAll`, без поля, с пустыми и повреждёнными ссылками, с парными карточками и без `twinCards`; хранилище с записями под всеми видами ключей, с записью `{}`, `null` и `undefined`. Сравнивались результат, исключение (тип и текст), журнал вызовов хранилища (`has`, `get`, `set`), `mediaUrl`, `twinCards` и чтений и записей полей клипа и `dataset` карточки (через прокси), состояние хранилища и `dataset` после вызова. Расхождений нет; различий только в тексте исключений тоже нет. Что дошло до веток (`recoverClipUrl`): исключение в 333 случаях, строка в 1 967, `null` в 2 700; хранилище прочитано в 389, ссылки в разметке в 2 498, `twinCards` в 3 662. Чувствительность проверена пятью намеренными поломками (по 3 000 случаев на функцию): `isValidClipUrl` без проверки раскодированного «null», `storedClipUrl` с ключом клипа раньше кандидата, `storeClipData` с переданным прогоном раньше прогона клипа, обёртка `recoverClipUrl` без записи найденной ссылки в карточку, обёртка `storeClipData` без прогона страницы — каждая ловится. `oxlint -D no-undef` на старом и новом `legacy.js` даёт один и тот же набор из 26 «неопределённых» имён (глобалы браузера): потерянного импорта нет.

Как было, так и осталось: запись в `CLIP_STORE` без объекта (например `undefined` под существующим ключом) роняет `recoverClipUrl` с `TypeError` на `item.url`; ссылка с оборванным %-кодом считается годной. Не чинилось: срез не меняет поведение.

Новые модули лежат в `src/`, который `Dockerfile` копирует целиком; сам `Dockerfile` не менялся.

**Не проверено.**

- Образ не собирался, `npm ci` на Node 22 и Linux не запускался. CI не запускался.
- Браузер не открывался: восстановление ссылки у повреждённой карточки, перерендер кадрирования, правка названия с парной карточкой и скачивание руками не пройдены. Вместо этого — сверка и вырезанные тесты выше.
- Начальная загрузка не замерялась; размер файла её не заменяет (`00-plan.md`). Размеры «до» собраны на HEAD перед правкой и совпали с итогом среза 3.
- Python-тесты гонялись выборочно (те, что читают `legacy.js` или фронтенд), весь набор — нет.
- `30-source-tests.md` и карты `11`, `13`, `20` — снимок на `a4610e3`: `test_framing_burn_regression.cjs`, имена и номера строк функций ссылок и хранилища там прежние.
- Разбор карточки в `recoverClipUrl` (шаги 1, 2, 4) и `applyBurnResult`, `applyFramingResult` ядром не стали и проверяются только вырезанными тестами и сверкой: до этапов 4–5.
