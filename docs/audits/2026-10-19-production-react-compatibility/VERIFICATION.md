# Проверка production перед переносом на React

Дата: 2026-10-19. Проверен **только** коммит `e3a9fa28fc5f9ca4fe7dc796a611eb2997a8d703`. Результат не распространяется автоматически на последующие изменения production, W01 или React-миграцию.

Существующие выбранные проверки прошли: **37 Node-проверок, 18 браузерных сценариев, 6 Python-файлов**. Сборка прошла. Отдельный набор воспроизведения подтвердил **три проблемы совместимости** из статической карты: M03, M04, M05. Его пять падающих проверок — условия будущей приёмки, а не падения существующего набора проекта.

## Подтверждённые риски

| ID | Воспроизведение на P | Ожидаемое поведение после объединения |
| --- | --- | --- |
| M03 | Запускаем открытие A, затем B под одним аккаунтом. Ответ B приходит первым, A — последним. Функция открывает **B → A**, `CURRENT_JOB` становится A. | Последний выбор B остаётся открытым; сохранить одновременно защиту последнего выбора из main и защиту аккаунта из production. |
| M04 | Сервер всегда отвечает `queued` либо всегда `running`. После **7200 опросов / 7201 виртуальной секунды** ожидание прерывает только ограничитель самого теста. | Конечное ожидание в интерфейсе: в main предел очереди 15 минут, общего ожидания 35 минут. Это не отмена серверного задания; принятая попытка рендера и её ключ должны сохраняться. |
| M05 | Запрос файла получает 403 либо 404. `forceDownload` возвращает false, но также вызывает click ссылки с `target="_blank"` на тот же адрес. | Известный HTTP-отказ не должен открывать страницу ошибки файла. Сохранить обработку 401 своего API из production. Отдельно определить fallback для сетевого/CORS-отказа. |

Исходники приложения не изменялись. [Набор воспроизведения](production-regressions.test.mjs) содержит 9 проверок: **5 упали, 4 контрольные прошли**. [Полный результат](production-regressions.tap). Контрольные случаи: успешный рендер, 401 своего API, отбрасывание ответа после смены аккаунта, последовательное открытие A → B.

Границы этих воспроизведений: polling и download импортируются из настоящих модулей P; время и сеть подменены. Функция `openRunForEditing` извлекается без изменения из P и выполняется в VM с заглушками соседнего интерфейса. Это доказательство поведения функций, **не дополнительный браузерный E2E**. Проверка download фиксирует попытку перехода, а не поведение браузерного блокировщика вкладок. При переносе в React заменить VM-оболочку компонентным/браузерным тестом. Первый запуск оболочки выявил неверное ожидание одного microtask для VM; оно заменено ожиданием фактического вызова fetch. Финальный TAP относится к исправленной оболочке, контрольные случаи прошли.

## Запущенный существующий набор

| Набор | Результат | Свидетельство |
| --- | --- | --- |
| 14 JS-файлов: транспорт запуска/рендера, polling, аккаунт, приглашения, retry, субтитры, скачивание, истёкшие ссылки/сессии | 37/37, без пропусков | [production-node-tests.tap](production-node-tests.tap) |
| `test_invited_pilot_browser.cjs` и `test_auth_response_order.cjs` | 18/18, без пропусков; настоящий Chromium/Vite, API подменён | [production-browser-tests.tap](production-browser-tests.tap) |
| `test_clip_version_crash_recovery.py`, `test_render_update_cleanup.py`, `test_version_strip.py` | 3 файла прошли | [production-python-tests-unrestricted.log](production-python-tests-unrestricted.log) |
| `test_clip_contract.py`, `test_render_error_redaction.py` | 2 файла прошли после устранения ограничения памяти | [production-python-tests-retry.log](production-python-tests-retry.log) |
| `test_subtitles_post_render.py` | Прошёл после подключения установленного FFmpeg | [production-python-media-retry.log](production-python-media-retry.log) |
| `npm run build` | exit 0, с предупреждениями | [production-build.log](production-build.log) |

Число Python-файлов не является числом отдельных assertions. Изначально sandbox блокировал запись временных файлов; затем при заполненном диске возникла ошибка памяти OpenBLAS. Повтор выполнялся с `OPENBLAS_NUM_THREADS=1`, `OMP_NUM_THREADS=1`. Последний оставшийся сбой был `WinError 2` при отсутствии FFmpeg в PATH. После подключения существующих ffmpeg/ffprobe медиатест прошёл. Ранние ошибки окружения сохранены в логах, но не классифицированы как дефекты приложения.

Медиатест создаёт настоящие горизонтальный и вертикальный MP4 через FFmpeg, вызывает серверный `rerender.burn`, проверяет включение/выключение субтитров, заголовок, метаданные и возврат версий. Это **не полный прогон реального VOD через HTTP, GPU-очередь и production-хранилище**. Такой прогон остаётся обязательным перед переключением нового редактора.

Postgres/S3-наборы (`test_invited_pilot_flow.py`, `test_storage.py`, `test_clip_version_access.py`) в этот запуск не входят: отдельная тестовая инфраструктура не была доступна; `PEAKCLIP_DATABASE_URL` не задавался. Docker CLI при проверке образов завис и был прерван. Рабочая БД и хранилище не использовались вместо тестовых. Владение файлами, retention и полный серверный сценарий остаются **не подтверждены этим запуском**. Текущий GitHub CI не проверялся.

## Размер сборки

Vite 8.3.0: основной JS **828,13 kB / 240,52 kB gzip**, CSS **259,51 / 48,53 kB**. Предупреждение о чанке больше 500 kB подтверждено. JASSUB уже присутствует отдельным JS-чанком **12,99 kB / 5,10 kB gzip**; worker WASM — **2111,75 и 2181,90 kB**. По наличию чанка нельзя заключить, когда браузер его загрузит.

Приёмка переноса: отдельно измерить начальную загрузку страницы без открытия редактора и сетевые запросы при первом открытии. Выделение редактора должно уменьшать основной чанк; worker/WASM не должны загружаться до востребования. Простой подъём порога предупреждения не считается улучшением. Сборка также сообщает о девяти путях шрифтов, разрешаемых во время исполнения: доступность этих шрифтов на сервере сборкой не доказана.

## Повтор запуска

Изолированный checkout оставлен прикреплённым к задаче:

`C:\Users\legue\.codex\worktrees\production-compat-verification\PeakClip`

Среда: Windows, Node 25.6.1, npm 11.9.0, Python 3.14.4; Chromium из `C:\Users\legue\AppData\Local\ms-playwright`. Зависимости frontend установлены строго из lockfile P командой `npm ci --ignore-scripts --no-audit --no-fund`. Python использован из существующей `.worktrees\production-pilot\.venv`, FFmpeg — из `.worktrees\kick-vod\app\bin`; эти каталоги только читались. Это локальная проверка, не гарантия идентичной среды CI.

PowerShell, из отдельного checkout на указанном SHA:

```powershell
# Сначала убедиться, что HEAD равен e3a9fa28fc5f9ca4fe7dc796a611eb2997a8d703.
git rev-parse HEAD
node --test --test-concurrency=1 app/tests/test_job_request_retry.cjs app/tests/test_render_request_retry.cjs app/tests/test_render_polling.cjs app/tests/test_account_loader.cjs app/tests/test_invite_link.cjs app/tests/test_retry_run.cjs app/tests/test_subtitle_cache.cjs app/tests/test_subtitle_composite_ui.cjs app/tests/test_subtitle_fallback_ui.cjs frontend/tests/auth-mutation-order.test.js frontend/tests/download.test.js frontend/tests/expired-media-refresh.test.js frontend/tests/render-retry.test.js frontend/tests/render-session-expiry.test.js

$env:PEAKCLIP_BROWSER_SMOKE_REQUIRED='1'
$env:PEAKCLIP_PLAYWRIGHT_PATH=Join-Path (Get-Location).Path 'frontend/node_modules/playwright'
$env:PLAYWRIGHT_BROWSERS_PATH='C:\Users\legue\AppData\Local\ms-playwright'
node --test --test-concurrency=1 app/tests/test_invited_pilot_browser.cjs app/tests/test_auth_response_order.cjs

$env:PYTHONDONTWRITEBYTECODE='1'
$env:PYTHONIOENCODING='utf-8'
$env:MPLBACKEND='Agg'
$env:OPENBLAS_NUM_THREADS='1'
$env:OMP_NUM_THREADS='1'
$env:PATH='C:\projects\PeakClip\.worktrees\kick-vod\app\bin;'+$env:PATH
& 'C:\projects\PeakClip\.worktrees\production-pilot\.venv\Scripts\python.exe' -B app/tests/run_all.py clip_version_crash_recovery render_update_cleanup subtitles_post_render version_strip clip_contract render_error_redaction

npm.cmd --prefix frontend run build

$env:PEAKCLIP_VERIFY_ROOT=(Get-Location).Path
# На P ожидается exit 1: пять воспроизведённых нарушений, четыре зелёных контроля.
node --test --test-concurrency=1 'C:\projects\PeakClip\docs\audits\2026-10-19-production-react-compatibility\production-regressions.test.mjs'
```

Пути Python, браузера и FFmpeg заменить на установленные аналоги при запуске на другой машине. Выбранные тесты создают временные данные; запускать в отдельном checkout. Полный Python-набор с исправленным окружением одной командой здесь приведён для повторения; фактически шесть файлов завершены успешно в нескольких запусках, перечисленных выше.

Финальная проверка Git: HEAD соответствует P; `git status --short` изолированной копии пустой. В основном рабочем каталоге добавлен только `docs/audits/`. Исходники, lockfile, CI и соседние ветки не редактировались. Коммит/merge/push не выполнялись.

## Отдельно: очистка старых клипов

По просьбе пользователя удалены 1197 MP4 из 32 каталогов прогонов в `C:\projects\PeakClip\app\output`. Отбирались UUID-каталоги, в которых нет файлов новее `2026-10-18T00:00:00Z`, нет журнала активного render-update и нет reparse points. Перед удалением проверялись границы пути, неизменность файла и отсутствие открытого дескриптора с несовместимым доступом. Свежие клипы 18–19 октября и метаданные сохранены.

Сумма логических размеров удалённых файлов — **21,20 GiB**. Свободное место сразу после удаления — **11,24 GiB**; это не одно и то же измерение. Записи истории не удалялись, поэтому старые записи могут ссылаться на уже удалённые локальные файлы. [Список отбора](clip-cleanup-manifest.json), [фактический результат](clip-cleanup-result.json).
