# Ответы API: каталог маршрутов M, расхождения с P, задание на эталоны (на a4610e3 и e3a9fa2)

Дата: 2026-10-19. Часть этапа 1 плана (`00-plan.md`): «ответы API с эталонами». У маршрутов нет схем ответов (замеры в `00-plan.md`), поэтому типы ответов на границе API пишутся вручную; этот документ — их источник. Бэкенд не менялся. Скрипт `app/tools/capture_api_fixtures.py` и эталоны `frontend/test/fixtures/api/` в документ не входят: они снимаются по разделу 5, срезами; что уже снято, написано в 5.7.

## 0. Исходные данные

| Что | Значение |
|---|---|
| M | `main` на `a4610e3` (так в аудите и в `00-plan.md`). Код читался из worktree `.worktrees/userflow-bugs` (HEAD 2482e85). Сверка: `git diff --stat a4610e3 main -- app/api` и `git diff --stat a4610e3 HEAD -- app/api` пусты, то есть `app/api` одинаков на a4610e3, на вершине main (4f67ed3) и в этом worktree. |
| P | `production-v1.0` на `e3a9fa2`. Читался только через `git show e3a9fa2:<путь>` и `git grep -n <шаблон> e3a9fa2`. |
| W01 | Незакоммиченная публикация клипа в `.worktrees/production-pilot` (аудит, раздел 4). В коде M и P её нет. Здесь учтена одним правилом: `publishing` — активный статус (1.7); эталоны с ним снимаются после коммита автора. |
| Аудит | `C:\projects\PeakClip\docs\audits\2026-10-19-production-react-compatibility\README.md`. Не правился и целиком не читался: смотрелись таблица обозначений и строки про маршруты, ключи идемпотентности и W01. `HANDOFF.md` и `VERIFICATION.md` не открывались. ID требований (P01, M01 и другие) приведены в разделе 2. |
| Серия | Соседние документы: `00-plan.md`, карты 10–13, `20-bridges.md`, `30-source-tests.md`, `50-tooling.md`. |
| Читатель | Исполнитель, который по этому документу напишет `app/tools/capture_api_fixtures.py` и снимет эталоны в `frontend/test/fixtures/api/`. |
| Чего не было на диске | 2026-10-19 `app/tools/capture_api_fixtures.py` и `frontend/test/fixtures/api/` не существовали ни в одном worktree проекта (поиск по `C:\projects\PeakClip` до глубины 8). С 2026-10-20 они есть в `.worktrees/legacy-migration` (ветка `feat/legacy-stage2`): скрипт и первые эталоны, см. 5.7. Этот документ их не создаёт. |
| Сверка маршрутов клипов (2026-10-20) | Строки `DELETE /api/jobs/{job_id}/clips/{key}`, `POST /api/jobs/{job_id}/clips` и `POST /api/jobs/{job_id}/clips/{key}/replace` сверены с `app/api/routers/public.py`, `jobs/clip_manage.py`, `jobs/extend.py`, `jobs/quota.py` и сняты настоящими ответами (5.7). `app/api` с a4610e3 не менялся; в `app/jobs` между a4610e3 и main (4f67ed3) правились `clip_feedback.py` (снимок момента и паспорт файла для оценок и сигналов беты) и `clip_versions.py` (`made_by`, `contents`), добавлен `clip_passport.py`. На ответы трёх маршрутов это не влияет: единственное касание, `clip_feedback.note_event` внутри удаления, пишет сигнал `delete` с версией клипа и ничего не роняет. Расхождения были в полноте строк (не хватало кодов и формы `ops`), а не в поведении: исправлено в 1.3, 3.3 и 4.12. |
| Сверка маршрутов запуска и сопровождения задания (2026-10-21) | Строки `POST /api/jobs`, `GET /api/jobs/{job_id}`, `POST /api/jobs/{job_id}/cancel`, `GET /api/jobs/active`, `GET /api/runs/active` и `GET /api/health` сверены с `app/api/routers/public.py`, `account.py`, `jobs/service.py`, `jobs/history.py`, `jobs/quota.py`, `src/progress.py` и сняты настоящими ответами (5.7). `app/api` с a4610e3 не менялся; относительно 4f67ed3 в `app/` отличается только комментарий в `jobs/rerender.py`. Расхождения: каталог не знал большей части отказов `POST /api/jobs` (401, 403 `email_not_verified`, 422, 429, коды 402, четыре разных 503), ответ отмены стоял с `(?)`, `GET /api/health` приписывал расширенный состав «режиму разработчика» (его видят администратор и локальный режим без аккаунтов, заголовок `X-Peakclip-Dev` на health не влияет), `ClipResult` и `progress` были описаны по догадке (у клипа есть ещё `clip_version` и `version_manifest`, они уходят клиенту), `GET /api/runs/active` не говорил, что дорезку он не показывает, а M не сравнивает тело при повторе с тем же ключом. Исправлено в 1.5, 3.2, 3.3, 3.6, 4.2, 4.4, 4.5, 4.9, 4.12 и 6.2. Фронтенд: `jobRequests.jobError` знает коды P (`active_job`, `queue_full`, `rate_limited`, `clip_limit_exceeded`), а M отвечает фразами и кодами тарифа (см. п. 4 раздела 2); файла `ActiveJobNotice.jsx` в рабочей папке нет, активное задание опрашивает `useRunActive.js`, а `GET /api/runs/active` — `ProfilePage.jsx`. |

Как читать пометки:

- Колонка «В P» в каталоге: `=` значит, что `return` и `raise` самого маршрута у P и M совпадают (внутренности хелперов сравнивались только для истории, сервиса задач и хранилища задач); иначе написано, чем P отличается; `нет` значит, что в P маршрута нет; `только P` значит, что маршрута нет в M.
- `(?)` значит, что форма выведена из вызываемого хелпера или докстринга, а не из литерала в маршруте. Подтверждать эталоном.
- Сравнение с `git show` делайте через `diff --strip-trailing-cr`: файлы worktree могут быть с CRLF.

## 1. Общие правила API

### 1.1 Роутеры

| Роутер (файл в `app/api/routers/`) | Префикс | Доступ на весь роутер |
|---|---|---|
| `account.py` | `/api` | `current_user` |
| `auth.py` | `/api/auth` | по маршруту |
| `public.py` | полные пути: `/api/...`, `/files/...`, `/fonts/...` | по маршруту |
| `lab.py` | полные пути: `/api/training`, `/api/model-comparison`, `/api/graded-v3`, `/api/data`, `/api/lore` | `require_admin`; при выключенной лаборатории (`health.lab` равно false) маршрутов нет и ответ 404 (?) |
| `metrics.py` | `/metrics` | Если задан `settings.metrics_token`, нужен заголовок `Authorization: Bearer <токен>`; без токена маршрут открыт только при отсутствии базы. Иначе 404 `Not found`. Скрыт из OpenAPI. |
| `spa.py` | `/{path:path}`, подключается последним | нет; в OpenAPI не входит |

Состав: 93 маршрута (account 16, auth 13, public 45, lab 18, metrics 1). Без скрытого из схемы `/metrics` их 92, как в замерах `00-plan.md`. Общих с P по методу и пути 89, только M 4, только P 6.

`lab.py`, `metrics.py`, `errors.py` и `state.py` у M и P идентичны (без учёта CR). `spa.py` и `schemas_auth.py` отличаются мелочами (раздел 2).

### 1.2 Доступ (колонка «Доступ»)

- `guest` — без сессии.
- `user` — `current_user`: в сервисном режиме без cookie отвечает 401 `Нужно войти`.
- `verified` — `verified_user`: то же и 403 `email_not_verified`, пока почта не подтверждена.
- `admin` — `require_admin`: 401, 403 `Только для администратора`.

### 1.3 Формат ошибок

- Строка: `HTTPException(status, "<строка>")` отдаёт `{"detail": "<строка>"}`. Строка бывает кодом (`email_taken`, `idempotency_key_required`, `pilot_paused`) или русской фразой (`Нужно войти`, `Задача не найдена`). Тексты кодов подбирает интерфейс (`frontend/src/components/auth/messages.js`), поэтому код нельзя заменять фразой.
- Объект: `{"detail": {"code": "...", "message": "..."}}` или `{"detail": {...}}`. Так отвечают `ClipManageError.payload()` (коды `not_found`, `clip_not_found`, `run_active`, `comparison`, `union`, `single_clip`, `sequential_replace`, `clip_busy`, `render_pending`, `moment_unavailable`, `busy`, `queue`, `local_mode`; список дополнен 2026-10-20 по эталонам клипов, все коды кроме `local_mode` сняты), `QuotaError.payload()` (402; у дорезки `{code: "plan_clips" или "plan_clip_ops", requested, allowed, plan}`), `no_source`, `no_words`, а в P ещё `storage_exhausted` с полями `usedBytes` и `limitBytes`.
- Ошибки рендера (`RerenderError`): `{"detail": "<текст>"}` со статусом из исключения. В M текст берётся из `exc.message`, в P — человекочитаемый из `failures.describe`.
- 422 от pydantic: стандартное FastAPI `{"detail": [{"type", "loc", "msg", "input"}]}`. Своих обработчиков исключений в приложении нет.
- 429: `{"detail": "Слишком часто. Подождите немного и повторите."}`. В P добавлен заголовок `Retry-After` (секунд окна).
- Несуществующий маршрут любым методом под `/api/` — 404 `{"detail": "Not Found"}` (`spa.py`). Это важно для совместимости: POST или PUT на путь, где есть только GET, тоже даёт 404, а не 405.
- Файловые ответы, редиректы 307 и картинки JSON не содержат.

### 1.4 Сессия и режимы

- Сессия — cookie `peakclip_session`. Её ставят `signup`, `login` и `google/callback`, снимают `logout` и смена или сброс пароля. CSRF-токенов нет.
- Сервисный режим — когда задана база (`health.auth` равно true). Эталоны снимать только в нём: без аккаунтов `current_user` возвращает пустое значение, лимитов и идемпотентности нет.
- Режим разработчика: заголовок `DEV_HEADER` (`jobs/quota.py`) со значением `1`, действует только для администратора или при `PEAKCLIP_DEV_UNLIMITED`; тогда `quota.unlimited` равно true.

### 1.5 Идемпотентность

Заголовки `Idempotency-Key` и `X-Idempotency-Key` равнозначны, максимум 128 символов.

| Операция | M | в P |
|---|---|---|
| `POST /api/jobs` | Необязателен. Работает только при включённых аккаунтах. Ключ длиннее 128 молча игнорируется. Повтор отдаёт тот же `job_id` из Redis, окно 60 секунд. Тело не сравнивается: тот же ключ с другим телом отдаёт тот же `job_id`, а не 409 (снято 2026-10-21, `idempotent_other_body`). Повтор узнаётся после проверок площадки, режима, локальной ML и инструментов, но до проверки адреса, тарифа и счётчиков частоты. Ключ длиннее 128 игнорируется, и повтор идёт как новый запуск (`idempotency_key_ignored`: 409, пока первое задание активно). | Необязателен. Длиннее 128: 400 `invalid_idempotency_key`. Окно 24 часа в базе. Повтор: 202 `{job_id}` прежнего задания до проверок паузы, лимитов и квоты. Тот же ключ с другим телом: 409 `idempotency_conflict`. Задание, упавшее с `QueueUnavailable`, повтором не считается. |
| `POST /api/clips/rerender-title`, `rerender-title-batch`, `rerender-framing` | Ключ не нужен и не учитывается. | В сервисном режиме обязателен. Нет ключа: 400 `idempotency_key_required`. Длиннее 128: 400 `invalid_idempotency_key`. Повтор с тем же ключом и телом: 202 `{render_id}` прежнего рендера. Другое тело: 409 `idempotency_conflict`. Хеш запроса включает вид (`title`, `title-batch`, `framing`). В локальном режиме ключ не требуется. |
| `POST /api/jobs/{id}/clips`, `.../clips/{key}/replace` | Не учитывается. | Необязателен. Повтор отдаёт прежний исход; другое тело: 409 `idempotency_conflict`. |
| `POST /api/clips/switch-version`, `POST /api/clips/restore-title` | Нет. | Ключ не требуется. Защита другая: раздел 1.6. |

### 1.6 Допуск новой работы в P (в M нет)

Проверки выполняются до постановки работы и дают отказы, которых у M нет:

- `pilot_paused`: 503 с телом `{"detail": "pilot_paused"}`, пока `settings.pilot_paused` включён. История, скачивание и отмена остаются доступными.
- Нехватка места на диске: 503 с кодом из `DiskCapacityError` и `Retry-After: 300`.
- Лимит хранилища аккаунта: 402 `{"detail": {"code": "storage_exhausted", "usedBytes": n, "limitBytes": n}}`.
- Лимиты частоты `spend(...)`: 429 есть и в M, но в P они расставлены шире (рендеры, версии, источники, кадр субтитров, отзыв о прогоне, подготовка вставок), и ответ несёт `Retry-After`.

Где применяется `_require_pilot_open` в P: запуск задания (`POST /api/jobs`, внутри допуска), дорезка и замена клипов, `footage/{id}/prepare`, `footage/upload` и `footage/link` (последние два по строкам вызова, (?)), три рендера, `restore-title`, `switch-version`.

### 1.7 Статусы задания

- В базе (`app/models/job.py`, одинаково у M и P): `queued`, `running`, `done`, `error`, `cancelled`. Активные: `queued`, `running`. Завершённые: `done`, `error`, `cancelled`.
- В `GET /api/runs` поле `status` строки истории: `error`, `cancelled` или значение из `KNOWN_RUN_STATUSES` (`ok`, `degraded`, `partial`, `empty`), иначе `ok`.
- Резерв под W01: `publishing` — активный статус рядом с `queued` и `running`, не терминальный и не успех. Ни M, ни P его пока не отдают (в коде строки `publishing` нет). Интерфейс обязан: считать его активным (блокировка нового запуска, восстановление после перезагрузки, опрос, отмена по ответу сервера), не показывать 100% до прихода `done` (в W01 прогресс удерживается на 98–99%). Место под статус в типах резервируется сразу.
- Эталоны со статусом `publishing` не придумываются: по `00-plan.md` они снимаются с настоящих ответов после коммита автора W01. До тех пор в манифесте (5.5) для них заведены записи `kind: "pending"` без файла.

## 2. Расхождения P и M (сводка)

По составу маршрутов: общих 89, только M 4 (`POST /api/clips/{id}/download`, `PUT` и `DELETE /api/runs/{run_id}/clips/{key}/rating`, `GET /api/twitch/clip-info`), только P 6 (`GET /api/clips/{id}/open`, `GET /api/account/active-job`, `PUT /api/runs/{run_id}/pilot-feedback`, `GET /api/auth/legal`, `GET /api/clips/subtitles/frame`, `GET` и `HEAD /api/jobs/{job_id}/clean/{filename}`).

В колонке «Область» в скобках ID требований аудита. Последний столбец — что произойдёт, если клиент одной ветки попадёт на сервер другой.

| № | Область | M | в P | Последствие |
|---|---|---|---|---|
| 1 | Скачивание клипа (M01) | `GET /api/clips/{id}/download` — 307 на подписанную ссылку (attachment) и запись сигнала `via=link`. `POST /api/clips/{id}/download` — 200 `{url}` и сигнал `via=button`. | `GET .../download` — 307 с `Cache-Control: no-store`, сигнала нет. POST нет. Есть новый `GET /api/clips/{id}/open` — 307 с `no-store`. | Клиент M на P: POST даёт 404 `Not Found`. Клиент P на M: `/open` даёт 404. Решения плана (`00-plan.md`, «Требования production»): не делать POST ради сигнала и затем GET ради файла (два события на одно действие); открытие плеера и миниатюры — не скачивание. По M01 сигнал скачивания остаётся и на GET-редиректе объединённого сервера. |
| 2 | Рендер: `rerender-title`, `rerender-title-batch`, `rerender-framing` (P06) | Ключ идемпотентности не нужен. | В сервисном режиме обязателен `Idempotency-Key`; без него 400 `idempotency_key_required`. Повтор: 202 прежнего `render_id`. Новые 503: `render_already_queued`, `render_queue_full` (Retry-After 120), `render_queue_unavailable` (30; при блокировке ключа 10). Плюс допуск из 1.6. | Клиент M на P без адаптера получает 400. Клиент P на M: лишний заголовок игнорируется. |
| 3 | `switch-version` и `restore-title` (P08) | Допуска и лимитов нет. | Ключ не требуется. Допуск из 1.6 и лимиты `clip-version` 12 в минуту и 120 в час (429). Ответ 402 `storage_exhausted`. Маршрут `restore-title` есть и в M, и в P; вызывает его только фронтенд P (`frontend/src/legacy.js`), во `frontend/src` M вызова нет. | Клиент M обычно не вызывает `restore-title`. Новые коды 402, 429 и 503 нужно обрабатывать в обоих маршрутах. |
| 4 | Запуск задания, `submitJob` в P (P02) | Ключ необязателен, окно 60 с, Redis. | Ключ необязателен, окно 24 ч, база, 400 и 409, раздел 1.5. 503 `queue_unavailable` и `queue_full` кодами (в M русские фразы). | Клиент должен отправлять один и тот же ключ и тело при повторе. |
| 5 | Активное задание (P04) | `GET /api/jobs/active` и `GET /api/runs/active`. | Те же и `GET /api/account/active-job` (только P). Форма `{job: Describe}` одинакова у `/api/jobs/active` и `/api/account/active-job`; `/api/runs/active` отдаёт `{run: Run}`. | Клиент P на M: 404 на `active-job`. |
| 6 | Отзыв о прогоне (P15) | Нет. | `PUT /api/runs/{run_id}/pilot-feedback`; оценка 1–5 и заметка; в истории у run появляется `feedback`. | Не путать с оценкой клипа 0–3 из M (п. 12). Сохранить оба контракта. |
| 7 | `GET /api/health` (P01) | Нет поля `pilotPaused`. | Есть `pilotPaused` (bool). `local_ml.reason` фильтруется `_public_model_reason`. | Отсутствие поля у M означает «не на паузе». При неизвестном health форму запуска не разблокировать (аудит P01). |
| 8 | Пауза пилота (P01) | Нет. | 503 `pilot_paused` на новой работе (1.6). | |
| 9 | Кадр субтитров (P10) | Нет. | `GET /api/clips/subtitles/frame` — только P (PNG). | Клиент P на M: 404. |
| 10 | Чистый мастер | Нет. | `GET` и `HEAD /api/jobs/{job_id}/clean/{filename}` — только P (mp4). | Клиент P на M: 404. |
| 11 | Юридические ссылки | Нет. | `GET /api/auth/legal` — только P. | Клиент P на M: 404. |
| 12 | Оценка клипа 0–3 и Twitch Clip (M01, M02) | `PUT` и `DELETE /api/runs/{run_id}/clips/{key}/rating`; `rating` у клипа в истории; `clip_ratings` и `clip_events` в экспорте. `GET /api/twitch/clip-info`; `mode: "clip"` и `model_track` в `JobRequest`. | Нет ни одного. В `JobRequest` режим только `highlights` или `sequential`. | Клиент M на P: rating и `clip-info` дают 404; `mode: "clip"` даёт 422. |
| 13 | Форма истории (`GET /api/runs`, `/api/runs/{id}`) | У клипа `rating`. | У run `feedback`, `sourceCredit`, `errorMessage`, `errorKind`; у клипа нет `rating`; статусы субтитров берутся у активной версии. | Поля, которых нет у ветки, читать как отсутствующие. |
| 14 | `GET /api/account/storage` | `outputBytes`, `cacheBytes`, `freeBytes`, `retentionDays`. | Дополнительно `outputChargedBytes`, `outputLimitBytes`. | |
| 15 | `GET /api/jobs/{id}` | Есть `single_clip`. | Нет `single_clip`; есть `error_code` (`queue_lost` или null); в `job` у завершённых run есть `retry_params`. | |
| 16 | `youtube/info`, `twitch/info`, `kick/info` | Открыты всем; 502 с подробным текстом. | Нужен `verified`; лимиты `source-info`; 502 с общим текстом; у Kick свой 502. | Гость на P получает 401, неподтверждённый 403. |
| 17 | Auth | `email/verify` — 204 без тела. `signup` без версии условий. | `email/verify` — 200 `{"email": ...}`. `signup` принимает `terms_version` и отвечает 400 `terms_outdated`; `rate_limited` в трёх местах. `forgot_password` с ранними выходами, `delete_account` через `_delete_account_locked`; набор кодов `change_password` и `delete_account` в P сверять эталоном. | |
| 18 | Запросы | Стилей субтитров девять. `new_title` без предела. Пакет без предела. | Десятый стиль `hype_bounce`. `new_title` не длиннее 200. Пакет не больше 20. | Клиент P на M с `hype_bounce` получает 422. |
| 19 | Вставки (`footage`) | `teaser` доступен `user`. `DELETE` не проверяет активные рендеры. | `teaser` требует `verified`. `GET /api/footage` дополнен `own_retention_days`. `prepare` под `pilot_paused` и лимитом `footage-prepare` (120 в час); `upload` и `link` под `pilot_paused`. `upload` — 408 при слишком долгой загрузке. `DELETE /api/footage/{id}` — 401, если аккаунт удалён, и 409 `footage_render_busy`, пока у аккаунта есть рендер в статусах `pending`, `queued`, `running`. Кэш-заголовки через `_footage_cache_headers`. | |
| 20 | Ошибки клипов | `clips/source` и `clips/subtitles` отвечают текстом `exc.message`. | Через `_render_http_error`: человекочитаемый текст из `failures.describe`. `clips/source`: `inline` и `private, no-store`. | |
| 21 | `GET /api/renders/{id}` | 404 `Перерисовка не найдена`. | Дополнительно 503 `render_queue_unavailable` (Retry-After 30). | |
| 22 | Экспорт `GET /api/account/export` | `account`, `runs`, `usage`, `clip_ratings`, `clip_events`. | Нет `clip_ratings` и `clip_events`. Добавлены `accepted_terms_version`, `runs[].feedback`, `runs[].renders`, `presets`, `sessions`, `audit`, `invitations`; `params` и `error` очищены. | |
| 23 | Служебные | `ready` без `diagnostics`; `model/status` отдаёт ответ целиком. | `ready` с `diagnostics`; `model/status` без админа: только `available` и `reason`. | |
| 24 | `spa.py` | Документация FastAPI доступна. | В сервисном режиме `openapi.json`, `docs`, `redoc` дают 404. | Эти адреса не снимать. |
| 25 | Версии и оценки версий (`/api/runs/{run_id}/candidates/{candidate_id}/versions...`) | Проверки доступа нет. | Вызывается `_check_version_access`. | Фронтенд M эти маршруты не вызывает. |

## 3. Каталог маршрутов M

Столбцы: маршрут, доступ, запрос, успех, ошибки, в P. Формы объектов (`Account`, `Run`, `Describe` и другие) описаны в разделе 4. Модели запросов лежат в `app/api/schemas.py` и `app/api/schemas_auth.py`.

### 3.1 Вход и аккаунт (`/api/auth`)

| Маршрут | Доступ | Запрос | Успех | Ошибки | В P |
|---|---|---|---|---|---|
| `POST /api/auth/signup` | guest | `SignupRequest`: `name` (до 40), `email`, `password`, `terms`, `invite_token` | 201 `Account`, cookie | 400 `terms_required`, `invite_required`, `invite_invalid`, `invite_used`, `invite_expired`, `invite_mismatch`; 409 `email_taken`; 429 `rate_limited` | Запрос с `terms_version` (до 64); добавлен 400 `terms_outdated` |
| `POST /api/auth/login` | guest | `LoginRequest`: `email`, `password`, `remember` (по умолчанию true) | 200 `Account`, cookie | 401 `credentials_invalid`; 429 `rate_limited` | = |
| `POST /api/auth/logout` | guest | нет | 204, cookie снята | нет | = |
| `POST /api/auth/logout-all` | user | нет | 204 | 401 | = |
| `GET /api/auth/me` | user | нет | 200 `Account` | 401 `Нужно войти` | = |
| `POST /api/auth/email/verify` | guest | `{token}` | 204 | 400 `token_expired` | 200 `{email}` |
| `POST /api/auth/email/resend` | user | нет | 200 `{delivery: "none", alreadyVerified: true}` или `{delivery}` | 429 `rate_limited`; 502 с кодом почты | = |
| `POST /api/auth/password/forgot` | guest | `{email}` | 204 | 429 `rate_limited` | Ранние выходы (204), форма та же |
| `POST /api/auth/password/reset` | guest | `{token, password}` | 204; все сессии отозваны, cookie снята, новая сессия не создаётся | 400 `token_expired` | = |
| `POST /api/auth/password/change` | user | `{current_password, new_password}` | 204 | 401 `credentials_invalid` | Набор исключений в теле отличается, сверить эталоном |
| `GET /api/auth/google/start` | guest | `next` | редирект на Google, ставит короткоживущую cookie состояния | при выключенном входе редирект обратно с `google_off` | = |
| `GET /api/auth/google/callback` | guest | `code`, `state`, `error` | редирект, cookie сессии | редирект обратно с кодом ошибки: `google_off`, `google_denied`, `google_state`, `rate_limited`, `google_failed` и другие | = |
| `POST /api/auth/account/delete` | user | `{password}` | 204 | 401 `confirm_mismatch`, `credentials_invalid` | Тело вынесено в `_delete_account_locked`, сверить эталоном |

### 3.2 История, клипы в истории, аккаунт (`/api`, доступ `user`)

| Маршрут | Запрос | Успех | Ошибки | В P |
|---|---|---|---|---|
| `GET /api/runs` | нет | 200 `{runs: [Run], total, active: Run или null}`; в списке завершённые, свежие сверху, до 50, закреплённые приходят всегда | 401 | Форма `Run` другая (раздел 2, п. 13) |
| `GET /api/runs/active` | нет | 200 `{run: Run или null}`; у Run есть `status` (`queued` или `running`), `live`, `expiresAt`. Только прогоны `kind=run`: пока идёт одна дорезка готового прогона, ответ `{run: null}`, а `GET /api/jobs/active` отдаёт дорезку. Сняты 2026-10-21 | 401 `Нужно войти` | = |
| `GET /api/runs/{run_id}` | нет | 200 `Run` | 404 `Прогон не найден` | Форма `Run` другая |
| `POST /api/runs/clear` | нет | 200 `{deleted, skipped}` | 401 | = |
| `DELETE /api/runs/{run_id}` | нет | 204 | `{code, message}` с кодом `not_found` (404) и другими из `ClipManageError` | = |
| `PUT /api/runs/{run_id}/pin` | `{pinned: bool}` | 200 `{pinned: bool, ...}` (?) | как у `DELETE` | = |
| `PUT /api/runs/{run_id}/clips/{key}/favorite` | `{favorite: bool}` | 200 `{favorite: bool}` | как у `DELETE` | = |
| `PUT /api/runs/{run_id}/clips/{key}/rating` | `ClipRatingRequest`: `grade` 0–3 (строго число), `reasons` (до 9 значений из: `no_audio`, `bad_video`, `desync`, `wrong_moment`, `cut_start`, `cut_end`, `bad_frame`, `subtitles`, `title`), `note` до 1000 | 200 `{rating: ...}` (?) | как у `DELETE`; 422 | нет |
| `DELETE /api/runs/{run_id}/clips/{key}/rating` | нет | 204 | как у `DELETE` | нет |
| `GET /api/clips/{clip_id}/url` | нет | 200 `{url}` | 404 `Файл не найден` | = |
| `GET /api/clips/{clip_id}/download` | нет | 307 на подписанную ссылку; пишет сигнал `via=link` | 404 `Файл не найден` | 307 с `Cache-Control: no-store`; сигнала нет |
| `POST /api/clips/{clip_id}/download` | нет | 200 `{url}`; пишет сигнал `via=button` | 404 `Файл не найден` | нет (404 `Not Found`) |
| `GET /api/renders/{render_id}` | нет | 200 `RenderState` | 404 `Перерисовка не найдена` | Добавлен 503 `render_queue_unavailable` |
| `GET /api/account/storage` | нет | 200 `Storage` | 401 | Добавлены `outputChargedBytes`, `outputLimitBytes` |
| `GET /api/account/export` | нет | 200 JSON-выгрузка (раздел 2, п. 22) | 401 | Другой состав |
| `GET /api/account/quota` | нет | 200 `Quota` | 401 | = |

### 3.3 Источники и запуск (`public.py`)

| Маршрут | Доступ | Запрос | Успех | Ошибки | В P |
|---|---|---|---|---|---|
| `GET /api/youtube/info` | guest | `url` | 200 `{id, title, duration, heatmap, audio_tracks: []}` | 400 текст; 502 текст | `verified`, лимиты, 502 общим текстом |
| `GET /api/twitch/info` | guest | `url` | 200 `{title, duration}` | 400; 502 | `verified`, лимиты, 502 общим текстом |
| `GET /api/twitch/clip-info` | guest | `url` | 200 `{title, duration, channel}` | 400; 502 | нет |
| `GET /api/kick/info` | guest | `url` | 200 `{title, duration}` | 400; 502 | `verified`, лимиты, свой 502 |
| `POST /api/jobs` | verified | `JobRequest` (`url`, `top`, `candidate_count`, `reranker`, `model_track`, `mode`, `platform`, `vertical`, `resolution`, `subtitle_style` и другие, значения по умолчанию в `schemas.py`) | 202 `{job_id}` (повтор с тем же ключом — тоже 202 и тот же `job_id`); заголовок `X-Peakclip-Dev: 1` снимает лимиты тарифа у администратора | Сняты 2026-10-21; `detail` строкой, кроме 402 и 422. 401 `Нужно войти`; 403 `email_not_verified`; 403 `Экспериментальная модель умного отбора доступна только в режиме разработчика` (`model_track: staged_v3` без заголовка); 400: адрес не с площадки (текст `sources.normalize`, у Twitch `Ссылка не похожа на Twitch VOD (...)`), `Kick поддерживает только завершённые записи...` (Kick и режим не `highlights`), `Готовый клип поддерживается только для Twitch`, `Локальная ML: только Twitch/Kick highlights, не слепое A/B`, `Пул кандидатов для локальной ML должен быть от N до M (2–10× числа клипов)`, `candidate_count must be at least top`; 402 `QuotaError.payload()`: `plan_clips` и `plan_resolution` (`requested`, `allowed`, `plan`, `resetsAt`), `quota_exhausted` (`remainingMinutes`, `monthlyMinutes`, `plan`, `resetsAt`); 409 `Уже выполняется другой запуск. Дождитесь его завершения.` (уникальный индекс «одно активное задание на человека»; в локальном режиме текст «Дождись»); 422 pydantic; 429 `Слишком часто. Подождите немного и повторите.` (без `Retry-After`; пять запусков в минуту и двадцать в час); 503: `Не хватает инструментов: <список>. Пересоберите образ: docker compose up --build`, `Очередь недоступна: не настроен PEAKCLIP_REDIS_URL или Redis не отвечает`, `Очередь недоступна: задача не поставлена` (задача помечена ошибкой, `error_kind` `QueueUnavailable`), `Очередь заполнена. Попробуйте позже.` с `Retry-After: 30`; 503 от `ready_model` (модель умного отбора не готова) не снят | Разделы 1.5 и 1.6; нет `model_track` и `mode: "clip"`; новые 400 `ollama_requires_lab`, `invalid_idempotency_key`; 409 `idempotency_conflict`; 503 `pilot_paused`, `queue_unavailable`, `queue_full`; 429 |
| `GET /api/jobs/active` | guest | нет | 200 `{job: Describe или null}`; гость получает `{job: null}`; может вернуть дорезку (`kind: "extend"`, `parent_id`, `params: {}`); перед поиском сборщик закрывает зависшие прогоны (`jobs/sweeper`). Сняты 2026-10-21 | нет | = по форме; внутри `resume_active_for` |
| `GET /api/jobs/{job_id}` | user | `log_from` (целое, по умолчанию 0) | 200 `JobStatus` (4.5); сняты 2026-10-21 `queued`, `running`, `done`, `error`, `cancelled` | 401 `Нужно войти` (проверка внутри маршрута, а не зависимость); 404 `Задача не найдена` (чужая, неизвестная и с непригодным id — один ответ) | `error_code` и `job.retry_params` добавлены, `single_clip` убран |
| `POST /api/jobs/{job_id}/cancel` | user | нет | 200 `{ok: true, status: "cancelled"}`: задача из очереди закрыта сразу, у идущего прогона строка остаётся `running`, в Redis ставится флаг отмены, закроет воркер; 200 `{ok: false, status: <текущий статус>}`, если задача уже не активна (`done`, `error`, `cancelled`, повторная отмена). Сняты 2026-10-21 | 401 `Нужно войти`; 404 `Задача не найдена` (чужая и неизвестная — одинаково) | = |
| `POST /api/jobs/{job_id}/feedback` | user | `FeedbackRequest` (слепое A/B: `overall_choice`, `ratings`) | 200 `{ok: true, comparison}` | 401, 404, 409, 400 с текстами | = |
| `GET /api/jobs/{job_id}/moments` | user | нет | 200 `{mode, moments: [...]}` (`store.moments_for`; снято 2026-10-26, 5.7) | 401; `{code, message}` из `ClipManageError` (404 `not_found`, 409 `comparison`) | = |
| `POST /api/jobs/{job_id}/clips` | verified | `ClipAddRequest`: `count` 1–20 (по умолчанию 1), `candidate_id` (до 128 символов); лишние поля запрещены | 202 `{extension_id, ops: [ClipOp]}` (4.12). Все операции одного нажатия попадают в одну задачу дорезки; нажатие во время работы дописывает операции в идущую | 401 `Нужно войти`; 403 `email_not_verified` (строки); 400 строкой `Выбранный момент — это один клип` (`candidate_id` при `count` не равном 1); 402 `{code: "plan_clips" или "plan_clip_ops", requested, allowed, plan}`; 404 `not_found`; 409 `run_active`, `comparison`, `union`, `single_clip`, `busy` (у человека идёт другой прогон), `moment_unavailable` (момент уже в наборе или занят); 422 pydantic; 429 строкой; 503 `queue` (очередь недоступна, дорезка помечена ошибкой); 501 `local_mode` (только без базы, не снят). Сняты 2026-10-20 | Необязательный `Idempotency-Key`; допуск из 1.6 |
| `POST /api/jobs/{job_id}/clips/{key}/replace` | verified | `ClipReplaceRequest`: `candidate_id` (необязателен, пустое тело `{}` значит «следующий по силе момент»); лишние поля запрещены | 202 `{extension_id, ops: [ClipOp]}` с одной операцией `replace` (`target` — ключ клипа) | Те же 401, 403, 402 (`plan_clip_ops`), 404 `not_found`, 409 `run_active`, `comparison`, `union`, `single_clip`, `busy`, `moment_unavailable`, 422, 429, 503 `queue`, 501 `local_mode`; кроме того 404 `clip_not_found` (ключа нет в наборе), 409 `clip_busy` (клип уже заменяется), 409 `sequential_replace` («подряд»: части не заменяются). 400 про выбранный момент нет. Сняты 2026-10-20 | как выше |
| `DELETE /api/jobs/{job_id}/clips/{key}` | user | нет | 204, тела нет | 401 `Нужно войти` (`detail` строкой); `detail` объектом `{code, message}`: 404 `not_found` (прогон чужой, неизвестный, с непригодным id или это не прогон), 404 `clip_not_found`, 409 `run_active`, `comparison`, `clip_busy` (клип стоит в дорезке на замену), `render_pending` (клип перерисовывается). Сняты 2026-10-20 | = |
| `GET /api/model/status` | guest | `track`: `active` или `staged_v3` | 200 статус ранкера | нет | Без админа только `{available, reason}` |
| `GET /api/title-style` | guest | нет | 200 `TitleStyleDefaults` | нет | = |

### 3.4 Клипы и редактор (`public.py`)

Рендер-маршруты в P защищены `dependencies=[Depends(verified_user)]`; у M декоратор в этом сравнении не различался, доступ принят тем же (?).

| Маршрут | Доступ | Запрос | Успех | Ошибки | В P |
|---|---|---|---|---|---|
| `GET /api/clips/source` | user | `clip`, `target`: `horizontal` или `vertical` | 200 mp4 (вложение) | 401 `Нужно войти`; 404 `{code: "no_source", message}`; `RerenderError` (`detail` — строка) | Отдаётся inline с `private, no-store`; тексты ошибок человекочитаемые |
| `GET /api/clips/subtitles` | user | `clip`, `style`, `target`, `position`: `auto`, `bottom`, `middle`, `top` | 200 JSON слов с `ETag`, `Cache-Control: private, no-cache`; 304 по `If-None-Match` | 401; 422 `Неизвестный стиль субтитров`; 404 `{code: "no_words", message}` | Тексты ошибок человекочитаемые |
| `POST /api/clips/rerender-title` | verified | `RerenderTitleRequest`: `clip_url`, `vertical_url`, `subtitle_url`, `new_title`, `subtitle_style`, `title_style`, `color_grade`, `music`, `footage`, `subtitles`, `title_profile` | Сервис: 202 `{render_id}`, дальше опрос `GET /api/renders/{id}`. Локально: 200 результат `rerender.burn` | `RerenderError` (`detail` — строка со статусом исключения); 401 | Разделы 1.5, 1.6 и п. 2 сводки; `new_title` до 200 |
| `POST /api/clips/rerender-title-batch` | verified | `{items: [RerenderTitleRequest]}` | Сервис: 202 `{render_id}`. Локально: 200 `{ok: true, results: [...]}` | 402 квота (в P проверка числа клипов) | Ключ обязателен; элементов не больше 20 |
| `POST /api/clips/rerender-framing` | verified | `RerenderFramingRequest`: `clip_url`, `vertical_url`, `subtitle_url`, `version_id`, `mode`, `manual_crop`, `color_grade` | Сервис: 202 `{render_id}`. Локально: 200 результат `render_framing` | `RerenderError` (`detail` — строка) | Ключ обязателен |
| `POST /api/clips/restore-title` | verified | `RestoreTitleRequest`: `clip_url`, `vertical_url` | 200 `VersionResult` | `RerenderError` (`detail` — строка) | Ключ не нужен; допуск 1.6; 402 `storage_exhausted` |
| `POST /api/clips/switch-version` | verified | словарь без схемы (`payload: dict`) | 200 `VersionResult` | `RerenderError` (`detail` — строка) | Ключ не нужен; допуск 1.6; 402 `storage_exhausted` |
| `GET /api/runs/{run_id}/candidates/{candidate_id}/versions` | guest | нет | 200 `{versions: [...]}` | нет | `_check_version_access` |
| `POST /api/runs/{run_id}/candidates/{candidate_id}/versions/{version_id}/ratings` | guest | `VersionRatingRequest` | 200 `{rating_id, version_id}` | 400 текст | `_check_version_access` |
| `GET /api/runs/{run_id}/candidates/{candidate_id}/versions/{version_id}/ratings` | guest | нет | 200 `{ratings: [...]}` | нет | `_check_version_access` |

### 3.5 Музыка, вставки, шрифты, файлы (`public.py`)

| Маршрут | Доступ | Успех | Ошибки | В P |
|---|---|---|---|---|
| `GET /api/music/trends` | guest | 200 `{...trends, burn, full}` | 503 текст | = |
| `GET /api/music/search?q=` | guest | 200 результаты поиска | 400; 503 | = |
| `GET /api/music/peaks/{track_id}` | guest | 200 пики превью | 404; 503 | = |
| `GET /api/music/full/{track_id}` | guest | 200 `{id, duration, peaks, source, title}` | 404 (в том числе `Полный трек на этом сервере выключен`); 503 | = |
| `GET /api/music/audio/{track_id}` | guest | 200 аудио `audio/mp4`, `private, max-age=3600` | 404 `Трек не загружен` | = |
| `GET /api/music/track/{track_id}` | guest | 200 свежая ссылка на превью | 404; 503 | = |
| `GET /api/footage` | user | 200 `{items, presets, links, upload_mb, own_limit}` | 401 | + `own_retention_days` |
| `GET /api/footage/{id}/thumb` | user | 200 jpeg, `private, max-age=3600` | 404 `Обложки нет` | Заголовки через `_footage_cache_headers` |
| `GET /api/footage/{id}/preview` | user | 200 mp4, `private, max-age=3600` | 404 `Ролик не подготовлен` | Заголовки через `_footage_cache_headers` |
| `GET /api/footage/{id}/teaser` | user | 200 mp4, `private, max-age=86400` | отказ вставок (`_footage_refusal`, (?)) | `verified` |
| `POST /api/footage/{id}/prepare` | verified | 200 `{id, title, duration, has_audio}` | отказ вставок | 503 `pilot_paused`; лимит `footage-prepare` |
| `POST /api/footage/upload` | verified | 200 элемент вставки (?) | 400 `Файл пустой`; слишком большой файл; отказ вставок | 408 при медленной загрузке; 503 `pilot_paused` (?) |
| `POST /api/footage/link` | verified | 200 элемент вставки (?) | 404 `Вставка по ссылке на этом сервере выключена`; 400 | 503 `pilot_paused` (?) |
| `DELETE /api/footage/{id}` | user | 200 `{ok: true}` | отказ вставок | 401; 409 `footage_render_busy` |
| `GET /fonts/subtitle.ttf` | guest | 200 `font/ttf`, immutable | 404 | = |
| `GET /fonts/subtitle/{face}.ttf` | guest | 200 `font/ttf`, immutable | 404 | = |
| `GET` и `HEAD /files/{path}` | user | 200 файл | 404 `Файл не найден` | = |

### 3.6 Служебные

| Маршрут | Доступ | Успех | Ошибки | В P |
|---|---|---|---|---|
| `GET /api/live` | guest | 200 `{ok: true}` | нет | = |
| `GET /api/ready` | guest | 200 `{ok, checks}`; при `ok` равном false статус ответа 503 | нет | + `diagnostics` |
| `GET /api/health` | guest | 200 `Health` (расширенный состав видят администратор и локальный режим без аккаунтов; режим разработчика, заголовок `X-Peakclip-Dev`, на него не влияет; сняты 2026-10-21) | нет | + `pilotPaused` |
| `GET /metrics` | токен или режим без базы | 200 `text/plain` (Prometheus) | 404 `Not found` (раздел 1.1) | = |
| `GET /api/<что угодно>` | guest | нет | 404 `{"detail": "Not Found"}` | = |
| `POST`, `PUT`, `PATCH`, `DELETE` на неизвестный путь | guest | нет | 404 `{"detail": "Not Found"}` | = |
| `GET` и `HEAD` не под `/api` | guest | файлы из `frontend/dist`; незнакомый путь — `index.html`; если интерфейс не собран — 503 HTML | нет | В сервисном режиме `docs`, `openapi.json`, `redoc` — 404 |

### 3.7 Лаборатория (`lab.py`, доступ `admin`, у M и P идентична)

| Маршрут | Успех | Ошибки |
|---|---|---|
| `POST /api/training/jobs` | 200 `{job_id}` | 400, 409, 503 |
| `GET /api/training/jobs/{job_id}` | 200 `{status, error, log, current_index, total, progress, vods, dataset}` | 404 |
| `POST /api/training/runs/{run_id}/labels` | 200 `{ok: true, ..., dataset}` | 400, 404 |
| `GET /api/training/stats` | 200 статистика разметки | нет |
| `POST /api/training/runs/{run_id}/annotations` | 200 `{ok: true, ..., dataset}` | 400, 404 |
| `GET /api/graded-v3/validation` | 200 публичная сводка | нет |
| `POST /api/graded-v3/validation/{comparison_id}/feedback` | 200 `{ok, submitted_comparison_id, gate, result}` | 404, 409 |
| `POST /api/model-comparison/jobs` | 200 `{job_id}` | 400, 409, 503 |
| `GET /api/model-comparison/jobs/{job_id}` | 200 `{status, error, log, progress, result}` | 404 |
| `GET /api/model-comparison/runs/{run_id}` | 200 публичная форма запуска разметки | 404 |
| `POST /api/model-comparison/runs/{run_id}/resume` | 200 `{job_id, already_running}` | 404, 409 |
| `PUT /api/model-comparison/runs/{run_id}/draft` | 200 `{ok: true, ...}` | 400, 404 |
| `POST /api/model-comparison/runs/{run_id}/submit` | 200 `{ok: true, result}` | 400, 404, 409 |
| `POST /api/model-comparison/runs/{run_id}/missed-moments` | 200 `{ok: true, moment}` | 400, 404 |
| `GET /api/data/status` | 200 `{cache_dir, database_path, model_registry_path, active_experiment_id, stats, alternate_cache, warning}` | нет |
| `GET /api/model-comparison/validation-report` | 200 сводка | нет |
| `GET /api/lore/status` | 200 статус | нет |
| `POST /api/lore/refresh` | 200 результат обновления | нет |

Лаборатория нужна интерфейсу только на страницах `/training` и `/compare`. Для эталонов достаточно по одному успешному ответу на маршрут и одного отказа (401 или 403 для не администратора, 404 при выключенной лаборатории).

### 3.8 Только P (в M маршрута нет)

| Маршрут | Доступ | Запрос | Успех | Ошибки |
|---|---|---|---|---|
| `GET /api/clips/{clip_id}/open` | user | нет | 307 на свежую подписанную ссылку, `Cache-Control: no-store` | 404 `Файл не найден` |
| `GET /api/account/active-job` | user | нет | 200 `{job: Describe или null}` | 401 |
| `PUT /api/runs/{run_id}/pilot-feedback` | verified | `{rating: 1–5 или null (строго число), note: строка, обрезается}`, лишние поля запрещены | 200 `{feedback: {rating, note, updatedAt}}`; создаёт или обновляет отзыв владельца для завершённого run | 404 `Прогон не найден` (чужой, неизвестный или не завершённый: допустимы `done`, `error`, `cancelled`); 429 |
| `GET /api/auth/legal` | guest | нет | 200 `{published: false, termsVersion: null, termsUrl: null, privacyUrl: null}` или `{published: true, termsVersion, termsUrl, privacyUrl}` | нет |
| `GET /api/clips/subtitles/frame` | verified | `clip`, `t` (секунда), `style`, `target`, `position` | 200 `image/png`, `Cache-Control: private, no-store`, `X-Content-Type-Options: nosniff` | 422 `Неизвестный стиль субтитров`; 404 `{code: "no_words", message}`; 429 (лимиты `subtitle-frame` 12 в минуту и 120 в час) |
| `GET` и `HEAD /api/jobs/{job_id}/clean/{filename}` | user | нет | 200 mp4, `private, no-store` | 404 `Файл не найден` на любую причину отказа |

## 4. Формы ответов

Поля даны по коду M; различия P отмечены. Типы условные.

### 4.1 `Account` (`signup`, `login`, `me`)

`{name, email, createdAt, fresh, role, plan, emailVerified, hasPassword, providers: [строка]}`. `fresh` равно true, пока почта не подтверждена. Формы у P и M одинаковы.

### 4.2 `Run` (история)

M: `{runId, vodId, platform, title, sourceUrl, startedAt, vodDurationSec, status, reranker, elapsedSec, expiresAt, pinned, pinnedAt, clips: [RunClip]}`.

В P дополнительно: `sourceCredit` (строка), `errorMessage` и `errorKind` (непустые только при `status` равном `error`), `feedback` (`{rating, note, updatedAt}` или null; в списке, для одного run (?), в `active_run` нет).

Для идущего прогона (`/api/runs/active`) добавлены `status` (`queued` или `running`), `live` и `expiresAt`:

`live`: `{stage, percent, cutting: {current, total} или null, queued, stale, expected, moments}`. `stage` — `queued` либо стадия прогона (по умолчанию `resolving`); `expected` — сколько клипов заказано (`params.top`), `moments` — число найденных моментов, `queued` и `stale` — булевы. Сняты 2026-10-21.

`status` строки истории: `error`, `cancelled`, а для остальных `ok`, `degraded`, `partial`, `empty` (раздел 1.7).

### 4.3 `RunClip` (клип в истории)

M: `{key, favorite, rating, candidateId, atSec, durationSec, title, vertical, subtitleStyle, resolution, burnSubs, subtitleWarning, subtitleError, words, bare, subtitlesBurned, thumb, url, verticalUrl, mainUrl, downloadUrl, clipIds}`.

`rating` — оценка человека по клипу (число 0–3 с причинами, форма (?)); `words`, `bare`, `subtitlesBurned` — что вшито в клип. Ссылки `url`, `verticalUrl`, `mainUrl`, `downloadUrl`, `thumb` подписаны и временные.

В P: нет `rating`; `subtitleWarning` и `subtitleError` берутся у активной версии клипа и очищены от путей.

### 4.4 `Describe` (идущее задание)

`/api/jobs/active`, `/api/account/active-job`: `{job: Describe или null}`.

`Describe`: `{job_id, kind, parent_id, status, title, queued_at, started_at, finished_at, params}`. В локальном режиме `kind` всегда `run`, `parent_id` null. `params` — только публичные поля запуска (`url`, `platform`, `mode`, `top`, `burn_subs`, `vertical`; `jobs/store.PUBLIC_PARAMS`); у дорезки (`kind: "extend"`) `params` пуст `{}`, а `parent_id` — прогон. `started_at` равно null, пока задача в очереди. Снято 2026-10-21. У P в `job` ответа `GET /api/jobs/{id}` у завершённых run есть ещё `retry_params`: `{url, platform, mode, top, candidate_count, reranker, max_duration, ignore_start, ignore_end, delay_compensation, refine, vertical, resolution, seq_start, dynamic_duration, source_credit, audio_language}` (только те, что были в параметрах).

### 4.5 `JobStatus` (`GET /api/jobs/{id}`)

```
{
  status,                    // раздел 1.7
  run_id,                    // строка или null
  progress,                  // {} пока задача в очереди; иначе снимок src/progress.py: stage, label, percent, scan {done, total, messages, phase}, coverage, moments [{index, time, z, span, chapter_title, mode, at, percentile, reactors, from, to}], signal {duration, values}, cutting {current, total, label, step}, vod {title, duration}; у идущего прогона из Redis, у законченного из базы
  log_lines, log_total,      // строки журнала с позиции log_from; клиент возвращает log_total как log_from; журнал живёт в Redis сутки, потом log_lines пуст, а log_total равно 0
  clips: [ClipResult],       // запись клипа результата + версии (clip_versions.attach)
  plot_url,
  error,
  run_status,                // статус результата пайплайна
  degradation_reason,        // строка, по умолчанию ""
  comparison, ranking_groups,
  candidates: { <candidate_id>: {candidate_id, time, event_seconds, clip_start, clip_end,
                                  rank_score, rank_percentile, coverage, reaction_share} },
                             // после отправки отзыва добавляются rerank, lore, acoustic
  feedback_submitted,        // bool
  extension,                 // дорезка: активная или последняя {id, status, error, ops: [ClipOp]} (4.12), иначе null
  sequential,                // bool
  single_clip,               // bool; только M
  job,                       // Describe; у P ещё retry_params у завершённых
  error_code                 // только P: "queue_lost" или null
}
```

`ClipResult` — запись клипа результата. Снято 2026-10-21 без хранилища: `uid`, `clip`, `candidate_id`, `title`, `event_time`, `duration_s`, `language`, `words`, `subtitles` `{burned, style, position}`, `subtitle_lines`, `subtitle_style`, `title_profile`, `subtitle_warning`, `subtitle_error`, `audio_filter`, `boundary_source`, `vertical_file`, `vertical_mode`, `vertical_confidence`, `vertical_template`, `vertical_reason`, `description`, `url`, `subtitle_url` (и `vertical_url`, если есть вертикаль; адреса `/files/<job>/<файл>` ставит `api.helpers._attach_urls`), `rating` (оценка беты или null, добавляет `service.view`), а также внутренние `clip_version` `{moment, requested_window, render_window, boundary_source, settings, version_id, verification, measured_duration, parent_version_id, schema_version}` и `version_manifest`: они уходят клиенту как есть. С хранилищем `links.sign` заменяет `url`, `vertical_url`, `subtitle_url` подписанными ссылками и добавляет `thumb_url`, `*_download` и `files`; такие ответы не снимались. `versions` и `active_version` приходят только у клипа с историей версий (после перерисовки или переключения); эталоном не снимались.

### 4.6 `VersionResult` (`restore-title`, `switch-version`)

`{ok: true, version_id, active_version, versions, title, title_style, color_grade, restored, music, footage, url, vertical_url, subtitle_url}`. `restore-title` дополнительно возвращает `restorable: false`. `files` есть только когда включено облачное хранилище (в снятых ответах M его нет; пути `/files/<job>/<name>?t=<время>`). Состав `versions[]`: `id`, `version_id`, `n`, `kind`, `active`, `created_at`, `title`, `mode`, `music`, `footage`, `title_off`, `subtitles`. Форма снята настоящим `jobs/clip_versions.py` M; для P подтвердить отдельно.

### 4.7 `RenderState` (`GET /api/renders/{id}`)

- `{status: "queued", position}`
- `{status: "running"}`
- `{status: "done", ...результат}`; если внутренний код не `done`, добавляется `http_status`.
- `{status: "error", error: "Перерисовка не завершилась. Попробуйте ещё раз."}`

### 4.8 `Quota`, `Storage`

`Quota`: `{unlimited, plan: {id, title, monthlyMinutes, maxVodMinutes, maxClips, maxHeight, retentionDays}, period, usedMinutes, reservedMinutes, remainingMinutes, resetsAt}`.

`Storage`: M `{outputBytes, cacheBytes, freeBytes, retentionDays}`; P добавляет `outputChargedBytes`, `outputLimitBytes`.

### 4.9 `Health`

Для всех: `{ok, asr, lab, auth, google, faces, asd, local_ml: {available, reason}, reranker: {reachable, model_available}}`. P добавляет `pilotPaused`. Администратор (и локальный режим без аккаунтов) дополнительно получает `missing_tools`, `faces_status`, `asd_status`, `asd_problems`, полный `reranker`, полный `local_ml`, `context: {asr_available, twitch_clips, model_modes}`. Режим разработчика (`X-Peakclip-Dev`) состав не меняет. Снято 2026-10-21: полный `reranker` — `{provider, reachable, model, embedding_model, model_available, embedding_model_available}`; полный `local_ml` — `available`, `reason`, `signal_mode`, `requested_signal_mode`, `feature_set`, `experiment_id`, `created_at`, `dataset_sha256`, `binary_labels`, `graded_labels`, `weak_labels`, `vod_count`, `trained_vod_ids`, `evaluation_vod_ids`, `validation_vod_ids`, `test_vod_ids`, `deployment_eligible`, `eligible_for_test`, `status`, `numeric_gate_passed`, `blind_validation`, `model_track`, `modes`; `faces_status` — `{opencv, model}`; `asd_status` — `{model, onnxruntime, mfcc}`; `asd_problems` — словарь (пустой, пока всё на месте).

### 4.10 `TitleStyleDefaults` (`GET /api/title-style`)

`{profiles, bounds, positions, base_size, canvas: {width, height}, margin_v, margin_h, em_scale, em_scales, plate_pad: {x, y}, color_grade: {defaults, bounds}}`.

### 4.11 Экспорт аккаунта

M: `{account: {email, name, plan, created_at, email_verified_at, accepted_terms_at}, runs: [...], usage: [...], clip_ratings: [...], clip_events: [...]}`. Состав P: раздел 2, п. 22.

### 4.12 `ClipOp` (операция дорезки)

Элемент `ops` ответов `POST /api/jobs/{job_id}/clips` и `.../replace` (подтверждено эталонами 2026-10-20, снято с M):

```
{ id, op, target, candidate_id, chosen, state, error, result_uid }
```

- `id` — случайные 12 hex-символов; в эталонах `<op-id:N>`.
- `op` — `"add"` или `"replace"`; `target` — ключ заменяемого клипа у `replace`, иначе `null`.
- `candidate_id` — момент: назван человеком (тогда `chosen: true`) или `null`; момент из пула воркер назначит позже, и `chosen` останется `false`.
- При приёме `state` равно `"pending"`, `error` — пустая строка, `result_uid` — `null`; дальше воркер переводит операцию в `working`, `done` или `failed` (остальные значения этим эталоном не снимались).
- `extension_id` ответа — uuid задачи дорезки (`kind="extend"`). Элемент `JobStatus.extension.ops` (`GET /api/jobs/{id}`) снят 2026-10-21 (`done_extending`): те же восемь полей, а сама `extension` — `{id, status, error, ops}`.

## 5. Задание исполнителю: скрипт и эталоны

Контракт, по которому это делается. Сделано срезами; что снято, команда запуска и сколько осталось — в 5.7.

### 5.1 Что создать

- `app/tools/capture_api_fixtures.py` — снимает ответы и пишет эталоны.
- `frontend/test/fixtures/api/` — эталоны и `index.json` (манифест).
- Тест, который сверяет каталог маршрутов из этого документа с манифестом: у каждого маршрута есть хотя бы один эталон или явная запись в списке исключений. Сделан (2026-10-20): `frontend/src/test/apiFixtures.test.ts`, запись «ещё не снято» (`pending`) тоже считается, см. 5.7.

### 5.2 Откуда снимать

- M: приложение из `main` на `a4610e3` (или с вершины main: `app/api` одинаков).
- P: чистое дерево коммита `e3a9fa2`. Готовый detached worktree на этом коммите есть (`C:\Users\legue\.codex\worktrees\production-compat-verification\PeakClip`, по `git worktree list`); его безопаснее только читать. Для запуска завести собственный `git worktree` на `e3a9fa2`. Рабочую папку `.worktrees/production-pilot` не использовать: там лежит незакоммиченная W01.
- По `00-plan.md` эталоны снимаются с настоящих ответов. `synthetic` допускается только для того, что без внешнего сервиса не воспроизвести (музыка, площадки `youtube`, `twitch`, `kick`), и помечается в `meta`.
- Подменённый API не доказывает совместимость с сервером P (`00-plan.md`): эталоны P нужны именно для сверки, а не для замены проверки на объединённом сервере.
- Только сервисный режим (база, Redis, хранилище). Бэкенд не менять.

### 5.3 Безопасность окружения (из правил проекта)

- Никогда не направлять снятие на Redis DB 0 живого стека: `test_queue.py` заканчивается `flushdb()`, 2026-10-18 это уже стёрло регистрации воркеров. Для снятия брать Redis DB 15 (`PEAKCLIP_REDIS_URL=redis://redis:6379/15`).
- Postgres: собственная база, которую скрипт создаёт и удаляет сам, как это делают тесты.
- Почтовый бэкенд `PEAKCLIP_MAIL_BACKEND=log`, `PEAKCLIP_CORS_ORIGINS` задан, иначе приложение в тестовом режиме не стартует.
- Запускать в образе `peakclip-app:dev` в сети `app_default` по той же схеме, что и тесты (см. память проекта `tests-in-docker`). Не менять основную папку `C:\projects\PeakClip\app`: её монтирует живой стек.

### 5.4 Сценарии и данные

Роли: гость, пользователь с неподтверждённой почтой, пользователь с подтверждённой почтой, администратор (лаборатория включена).

Состояния данных: пустая история; история с завершёнными прогонами (закреплённый, с ошибкой, отменённый, частичный); идущий прогон `queued`; идущий прогон `running`; завершённый прогон с клипами и версиями; вставки в каталоге; режим разработчика (`quota.unlimited` равно true).

Правило набора: на каждый маршрут из раздела 3 один эталон успеха (`ok`) и по эталону на каждый код ошибки из его строки, который воспроизводится без внешних сервисов.

Обязательные сценарии, которые правилом выше легко пропустить:

- `auth`: `signup` (`ok`, `terms_required`, `email_taken`, `rate_limited`), `login` (`ok`, `credentials_invalid`), `me` (`ok`, 401), `email/verify` (`ok`, `token_expired`).
- Идемпотентность: в P `rerender-title`, `rerender-title-batch`, `rerender-framing` без ключа (400 `idempotency_key_required`), с ключом (202), повтор (202 тот же `render_id`), тот же ключ с другим телом (409 `idempotency_conflict`); `POST /api/jobs` с ключом, повтором и конфликтом; `switch-version` и `restore-title` без ключа (успех).
- Допуск P: `pilot_paused` (503), `storage_exhausted` (402), `render_queue_full` (503), 429 с `Retry-After`.
- Задание: `GET /api/jobs/{id}` в состояниях `queued`, `running` (с `log_from` больше нуля), `done` с клипами, `error`, `cancelled`, 401, 404; в P ещё `error_code: "queue_lost"`.
- Скачивание: M — `GET .../download` (307) и `POST .../download` (`{url}`); P — `GET .../download` (307 с `no-store`), `GET .../open` (307), `POST .../download` (404 `Not Found`).
- Клиентские пары (раздел 2, п. 1, 3, 9–12): запрос клиента одной ветки к серверу другой (404 `Not Found`).
- `health`: гость, администратор (расширенный состав), в P с `pilotPaused` true и false.
- `publishing` (раздел 1.7): `GET /api/jobs/{id}`, `GET /api/jobs/active`, `GET /api/account/active-job`, `GET /api/runs/active`. Сейчас только записи `pending` в манифесте; файлы снимаются после коммита автора W01.

### 5.5 Формат эталона

Имя файла: `<метод в нижнем регистре>__<путь без /api/, "/" заменён на ".", скобки убраны>__<сценарий>.json`, например `put__runs.run_id.pin__ok.json`. Каталог: `frontend/test/fixtures/api/<m|p|synthetic>/<область>/`, где область — `auth`, `runs`, `jobs`, `clips`, `account`, `footage`, `music`, `lab`, `system`.

```
{
  "meta":     {"id", "source": "m|p|synthetic", "sha", "route": "GET /api/runs", "scenario", "capturedAt", "notes"},
  "request":  {"method", "path", "query", "headers", "body"},
  "response": {"status", "headers", "body"}
}
```

- В заголовки попадают только: `content-type`, `cache-control`, `location`, `retry-after`, `etag`, `content-disposition`, `x-content-type-options`; `set-cookie` записывается только именем.
- Тела бинарных и потоковых ответов (mp4, jpeg, png, шрифты, аудио) не пишутся: только заголовки, размер и sha256.
- Нормализация, чтобы эталоны были стабильными: UUID заменять на `<uuid:1>`, `<uuid:2>` по порядку появления; время — на `<ts>`; подписанные ссылки — на `<signed-url>`; значение cookie, токены, e-mail и пароли — на `<redacted>`. Таблица замен сохраняется в `index.json`.
- `index.json`: список записей `{id, file, method, path, scenario, status, source, kind: "json|binary|redirect|empty|pending", notes}`. Запись `pending` не имеет файла и нужна, чтобы тест из 5.1 видел ожидаемые эталоны (`publishing`).

### 5.6 Приёмка

- Каждый маршрут раздела 3 имеет эталон или записан в исключения с причиной.
- Каждая строка раздела 2 подтверждена парой эталонов (M и P) либо помечена `synthetic` с причиной.
- Все места с пометкой `(?)` в разделах 3 и 4 подтверждены или исправлены по снятым ответам; исправления вносятся обратно в этот документ.

### 5.7 Состояние: что снято, как запускать, сколько осталось (2026-10-21)

Сторона M, срез 5 этапа 2 (`60-stage2.md`). Сняты три маршрута, которые уходят из `legacy.js` в `shared/api` первыми: `commitClipDelete` (удаление), `requestClipOps` («+ Ещё клип», выбор момента) и `requestClipReplace` («Заменить»). Бэкенд — `app/` рабочей папки `legacy-migration`: он равен `main` на 4f67ed3, отличаются комментарий в `app/jobs/rerender.py` и копирование `tsconfig.json` в `app/Dockerfile`. Срез этапа 3 (2026-10-21): запуск и сопровождение задания, шесть маршрутов; `--sha` остаётся 4f67ed3, потому что `git diff 4f67ed3 HEAD -- app` показывает тот же комментарий в `jobs/rerender.py`.

| Маршрут | Эталонов | Сценарии (`frontend/test/fixtures/api/m/clips/`, `jobs/`, `system/`) |
|---|---|---|
| `DELETE /api/jobs/{job_id}/clips/{key}` | 8 | `ok` (204), `unauthorized` (401), `not_found`, `clip_not_found` (404), `run_active`, `comparison`, `clip_busy`, `render_pending` (409) |
| `POST /api/jobs/{job_id}/clips` | 17 | `ok`, `ok_candidate` (202), `unauthorized` (401), `email_not_verified` (403), `not_found` (404), `run_active`, `comparison`, `union`, `single_clip`, `busy`, `moment_unavailable` (409), `candidate_needs_one_clip` (400), `plan_clips`, `plan_clip_ops` (402), `invalid_body` (422), `rate_limited` (429), `queue_unavailable` (503) |
| `POST /api/jobs/{job_id}/clips/{key}/replace` | 18 | `ok`, `ok_candidate` (202), `unauthorized` (401), `email_not_verified` (403), `not_found`, `clip_not_found` (404), `run_active`, `comparison`, `union`, `single_clip`, `sequential_replace`, `clip_busy`, `busy`, `moment_unavailable` (409), `plan_clip_ops` (402), `invalid_body` (422), `rate_limited` (429), `queue_unavailable` (503) |
| `POST /api/jobs` | 24 | `jobs/`: `ok`, `ok_dev_unlimited`, `idempotent_repeat`, `idempotent_other_body` (202), `idempotency_key_ignored`, `already_running` (409), `unauthorized` (401), `email_not_verified`, `staged_model_dev_only` (403), `plan_clips`, `plan_resolution`, `quota_exhausted` (402), `invalid_body` (422), `rate_limited` (429), `bad_url`, `candidate_count_below_top`, `kick_needs_highlights`, `clip_mode_twitch_only`, `local_ml_scope`, `local_ml_pool` (400), `tools_missing`, `queue_not_configured`, `queue_unavailable`, `queue_full` (503) |
| `GET /api/jobs/{job_id}` | 9 | `jobs/`: `queued`, `running_scanning`, `running` (`log_from=3`), `done`, `done_extending`, `error`, `cancelled` (200), `unauthorized` (401), `not_found` (404) |
| `POST /api/jobs/{job_id}/cancel` | 6 | `jobs/`: `ok_queued`, `ok_running`, `already_done`, `already_cancelled` (200), `unauthorized` (401), `not_found` (404) |
| `GET /api/jobs/active` | 5 | `jobs/`: `running`, `queued`, `none`, `guest`, `extend` (200) |
| `GET /api/runs/active` | 5 | `jobs/`: `running`, `queued`, `none`, `during_extension` (200), `unauthorized` (401) |
| `GET /api/health` | 3 | `system/`: `guest`, `admin`, `user_dev_header` (200) |

Итого 95 файлов (43 по клипам и 52 по запуску и сопровождению задания) и `index.json`. Не снято в маршрутах задания (записи `skipped` манифеста): статус `publishing` у трёх маршрутов (его нет в коде, 1.7), прогон слепого сравнения (`comparison`), `local_mode` у `POST /api/jobs`, 503 от `ready_model`; нет ответов с хранилищем (подписанные ссылки, `files`, `thumb_url`) и клипов с `versions`. Не снято в маршрутах клипов: 501 `local_mode` — он отдаётся только без базы, а эталоны снимаются в сервисном режиме (1.4); запись есть в `skipped` манифеста.

Подменено в сценариях (остальное — настоящие база и код; каждая подмена названа в `meta.notes` эталона): `queue.enqueue` во всех сценариях (воркера нет, дорезка остаётся `queued`); `queue.render_touches` только в `render_pending` (настоящая очередь перерисовок не заполнялась); счётчик `clip-ops` в `rate_limited` заполнен вызовами `ratelimit.hit` на тот же ключ. Хранилища (S3) в снятии нет, поэтому подписанных ссылок в этих ответах нет.

Подменено в сценариях запуска и сопровождения (каждая подмена названа в `meta.notes`): `queue.enqueue`, как выше; `queue.available` только в `queue_not_configured`; `settings.queue_max_waiting` равное нулю только в `queue_full`; `public.missing_tools` только в `tools_missing`; `public._ollama_status` в трёх эталонах health (Ollama не опрашивается); строка тарифа free с `max_height` 720 только в `plan_resolution`; запись расхода в `usage_events` только в `quota_exhausted`; счётчик `jobs:minute` заполнен вызовами `ratelimit.hit` в `rate_limited`, а между остальными сценариями счётчики запусков обнуляются. Состояния `queued`, `running` и `done` заведены данными: строка `jobs`, снимок прогресса и журнал в Redis DB 15 (снимки пишет настоящий `src/progress.py`, версию клипа — `clip_contract.clip_version`, адреса — `_attach_urls`); `error` и `cancelled` получены настоящим кодом (сборщик зависших `jobs/sweeper` и `POST .../cancel`). Придуманы текст журнала, название записи и содержимое файлов клипов. Площадки не трогались: адрес Twitch только проходит `sources.normalize`. Значения health (`asr`, `faces`, `asd`, `local_ml`, `missing_tools`) настоящие, из образа `peakclip-app:dev` и файлов модели: на другом образе `--check` покажет расхождение.

**Осталось после б2 (2026-10-21).** В каталоге M (3.1–3.7) 100 маршрутов, если считать по методам: `HEAD /files/{path}` и запасная страница `/{path:path}` (шесть методов) идут отдельно. Снято 16, в манифесте записей `pending` 84. Ещё 8 записей `exceptions`: страницы документации FastAPI (`/openapi.json`, `/docs`, `/docs/oauth2-redirect`, `/redoc`, каждая GET и HEAD), их в каталоге нет. Сторона P, пары M/P, `synthetic` и записи `publishing` не начаты (5.2, 5.6).

Дополнение б2: `app/tools/api_fixtures/form.py` добавляет 45 файлов к прежним 95 (всего 140): `/api/auth/me` — 3, `/api/account/quota` — 5, `/api/model/status` — 13, четыре маршрута метаданных источника — по 6. Аккаунт: гость, подтверждённый и неподтверждённый пользователь; квота также администратор и пользователь с DEV. Модель: обе дорожки, наличие/отсутствие, три роли и неверная дорожка (422). Источники: успех, гость (401), неподтверждённый пользователь (на M разрешён), неверный URL (400), отсутствие URL (422), ошибка площадки (502).

Дополнение этапа 4 (2026-10-26): `GET /api/jobs/{job_id}/moments` — 6 файлов в
`m/clips/` (всего 149): `ok` и `ok_busy` (момент c4 занят дорезкой с
`candidate_id` — в списке его нет) (200), `single_clip` (`{mode: "clip",
moments: []}`, 200), `unauthorized` (401 — маршрут требует входа, хотя у
зависимости нет проверки почты), `not_found` (чужой прогон, 404),
`comparison` (409); `local_mode` — в `skipped`. Подмена — только
`queue.enqueue` в `ok_busy`. Ответ: `{mode: "highlights" | "sequential" |
"clip", moments: [{candidate_id, time, event_seconds, clip_start, clip_end,
strength, z, replay_percentile, part_number, chapter_title, chat, widened}]}`.
`--sha` прежний (4f67ed3): `app/` с тех пор отличается только комментарием в
`jobs/rerender.py`, и 143 прежних файла при снятии совпали байт в байт.
После эталонов моментов оставалось снять 83 маршрута из 100 (`REMAINING` в `apiFixtures.test.ts`).

Дополнение кадра (2026-10-27): сняты 25 ответов двух маршрутов стороны M в
`m/renders/`: `POST /api/clips/rerender-framing` — 15 сценариев (202, 401,
403, 429, 422, 400, 404 и 409); `GET /api/renders/{render_id}` — 10
сценариев (200 `queued`, `running`, `done` с успехом, `done` с отказом,
`error`; 401 и четыре варианта 404). Теперь осталось 81 из 100 маршрутов.
Схема Pydantic отклоняет неправильную форму рамки, координаты вне [0,1] и
размер меньше 0.05 с 422 до проверки `locate_and_validate`; рамка, у которой
`x + width > 1`, даёт 400. Реальный отказ воркера после удаления чистого
мастера возвращает `error_type: "error"`, хотя состояние задачи `done`.

Для `queued` и 409 использована настоящая очередь RQ в Redis DB 15, без
воркера. Для успеха, отказа и ошибки после ответа 202 короткий клип 1280×720
создан через `ffmpeg` (lavfi color и anullsrc, 1 с), `.ass` удалён;
`rq.SimpleWorker` выполнил ровно одну задачу. Для отказа после постановки в
очередь удалён `.clean.mp4`; для ошибки он испорчен. Только `running` задан
через `job.set_status(STARTED)`; 404 при недоступном Redis получен временной
подменой `bus.raw_client` в пределах одного GET. Сценарии удаляют свои задачи,
результаты и ключи воркера. `asd_unavailable` записан в `skipped`: его ответ
зависит от моделей в образе. `--sha 4f67ed3` сохранён: код API с него не
менялся, различия в `app/` — Dockerfile, историческая документация и комментарий
в `jobs/rerender.py`.

Дополнение вставки и музыки (2026-10-28, шаг 6 этапа 4): 32 ответа восьми
маршрутов стороны M, `m/footage/` и `m/music/`. Теперь осталось 73 из 100.
- `GET /api/footage` — 3: `empty`, `own`, 401.
- `POST /api/footage/upload` — 8: `ok`, 401, 403, `empty` (400),
  `not_media` (400), `too_big` (413), `own_limit` (409), `rate_limited` (429).
- `POST /api/footage/{item_id}/prepare` — 5: `own_ready`, `not_found` (чужой
  ролик), `preset_disabled` (оба 404), 401, 403.
- `DELETE /api/footage/{item_id}` — 4: `ok`, `not_found` (повторное удаление),
  `foreign` (оба 404), 401.
- `GET /api/music/trends` — 3: `ok`, `stale` (Deezer не ответил, показан
  прошлый чарт), `unavailable` (503).
- `GET /api/music/search` — 4: `ok`, `bad_query` (400), `invalid_body` (422),
  `unavailable` (503).
- `GET /api/music/track/{track_id}` — 3: `ok`, `not_found` (404),
  `unavailable` (503).
- `GET /api/music/peaks/{track_id}` — 2: `not_found` (404), `no_preview` (503).

Вставка снята настоящим кодом: загрузка, ffprobe и ffmpeg подготовки на
секундном файле, библиотека во временном кэше снятия. Подменены три вещи:
`footage.uuid` (идентификатор ролика иначе случаен и попадает в путь запроса),
`footage.warm_teasers` (фоновый ffmpeg каталога) и в отдельных сценариях
`settings.footage_upload_mb = 1` и `footage.OWN_LIMIT = 0`. Музыка: Deezer не
вызывается, подменён один `music_trends._get_json`, он отдаёт ответ в форме
Deezer. Разбор, фильтр ссылок (чужой адрес в чарте — пустое поле `link`),
проверки запроса и номера трека, кэш и тексты отказов — настоящие. Часы
`music_trends.time` стоят на 1800000000: `updatedAt` — целое unix-время,
нормализация меняет только строки. В `skipped` вынесены три сценария, их без
внешнего сервиса не снять без выдумки:
- успешная форма звука — ffmpeg читает превью прямо с CDN Deezer;
- подготовка пресета — файлы пресетов зависят от образа;
- 502 сбоя ffmpeg.
Счётчики частоты, которые сценарии заполняют настоящими запросами, стираются
после каждого сценария. `World.reset` теперь стирает и `clip-ops` людей: раньше
эти счётчики от сценариев дорезки оставались в Redis DB 15 до часа. Повторное
`--check`: 206 файлов, 0 расхождений, 0 лишних; Redis DB 15 после снятия тот
же, что до.

Дополнение версий (2026-10-28, шаг 7б этапа 4): 21 ответ двух маршрутов стороны
M в `m/versions/`: `POST /api/clips/switch-version` — 12 сценариев (200
переключение на v2, возврат на v1 и повторный выбор; 400, 401, 403, 404,
409 и 422), `POST /api/clips/restore-title` — 9 сценариев (200 возврат на
v1; 400, 401, 403, 404, 409 и 422). Теперь осталось 71 из 100 маршрутов.
История v1/v2 создана настоящими `clip_versions.ensure/add` на файлах
одноразового прогона; содержимое MP4 — заглушки мира, потому что оба маршрута
меняют активную версию без ffmpeg. Сценарий `render_pending` подменяет только
`queue.render_touches` на `True`, что указано в `meta.notes`. Ответ 200 у
`restore-title` включает `restorable: false`; он не снимался ранее, хотя
маршрут есть и в M. База эталонов `4f67ed3`: правки `app/` после неё не меняли
эти два маршрута и `clip_versions.py`.

Дополнение экспорта (2026-10-28, шаг 8б этапа 4): 39 ответов шести маршрутов
стороны M в `m/exports/`. Сняты постановка одиночного и пакетного прожига в
настоящую очередь RQ (202), повторный прожиг занятого клипа (409), отказы
400/401/403/404/422/429 и пустая пачка (200); чистый горизонтальный и
вертикальный исходник, запасной файл вертикали v1, отсутствие исходника;
выдача новой ссылки, скачивание по GET (307) и POST (200), а также отказ
гостю, чужому владельцу и по неизвестному id. Теперь осталось 65 из 100
маршрутов. Для исходников байты файлов — постоянные заглушки мира: проверяются
настоящие маршруты, заголовки и бинарный ответ, не декодирование MP4. Для
трёх маршрутов подписанных ссылок в одноразовой базе создаётся настоящая
строка `Clip`; только `blobs.signed_url` подменён на детерминированную ссылку
`fixture-storage.invalid`, чтобы не задевать бакет. Проверка владельца и
запись события скачивания исполняются сервером. Подмены указаны в `meta.notes`.
RQ-задачи сценарии удаляют после ответа; `World.reset` убирает их счётчики
`clip-download-events` из Redis DB 15. База `4f67ed3`: маршруты экспорта
после неё не менялись по существу; флаг музыкального каталога их не затрагивает.
Локальный синхронный `200` у `rerender-title` не снят: он требует настоящий
прожиг ffmpeg, тогда как в сервисном режиме контракт успешного запуска — `202`.
После серверной правки `312db5f` добавлены `POST /download` с именем файла
(`own_named`, 200) и отказ имени длиннее 180 символов (422). У этих двух
файлов `meta.sha = 312db5f`, у прежних эталонов осталась исходная база;
сценарий с именем проверяет параметр `response-content-disposition` ссылки,
поэтому подмена S3-подписи не скрывает факт передачи имени.
После `05c5fbd` добавлен сценарий `dot_name_falls_back`: `.` и `..` считаются
пустыми именами, используется имя ключа. Его `meta.sha` — `05c5fbd`.

Снятие — настоящие маршруты и отдельная временная база с Redis DB 15. Подмены внешних провайдеров и зависимостей указаны в `meta.notes`; URL, права, формирование ответа и отказы проверяет сервер. Эталоны M сохраняют базу `4f67ed3`: добавленный позднее флаг музыкального каталога по умолчанию включён и не меняет снятые ответы. Внешние площадки и GPU не использовались. Ответы P с 403/429/503 и `Retry-After` пока проверяются синтетически в `formRequests.test.ts`, не выдаются за снятые эталоны P.

**Запуск** (образ проекта, сеть живого стека, Redis только DB 15; монтировать `app` и `frontend` рабочей папки `legacy-migration`, не основной; около 35 секунд):

```
MSYS_NO_PATHCONV=1 docker run --rm --user 0 --network app_default -e HOME=/tmp -e PYTHONIOENCODING=utf-8 -e PEAKCLIP_DATABASE_URL=postgresql+psycopg://peakclip:peakclip@postgres:5432/peakclip -e PEAKCLIP_REDIS_URL=redis://redis:6379/15 -e PEAKCLIP_MAIL_BACKEND=log -e PEAKCLIP_CORS_ORIGINS=http://localhost:8420 -v "<рабочая папка>\app:/app" -v "<рабочая папка>\frontend:/frontend" -w /app --entrypoint python peakclip-app:dev tools/capture_api_fixtures.py --sha 4f67ed3
```

Скрипт сам создаёт одноразовую базу на сервере из `PEAKCLIP_DATABASE_URL` и удаляет её, накатывает миграции, пишет вывод и кэш приложения во временную папку и отказывается стартовать, если Redis не DB 15. `--check` ничего не пишет и возвращает 1, если ответы бэкенда разошлись с эталонами (так видно, что серверная функция изменилась); `--list` показывает сценарии без базы. Повторный запуск на том же бэкенде даёт те же байты: проверено `--check` в другой день (расхождений нет) и снятием в чистый каталог (`diff -r` пуст); `capturedAt` обновляется, только если изменилось что-то ещё. Нюанс (2026-10-21): сравнение идёт по разобранному JSON, поэтому замена целого на дробное (`310` на `310.0`) расхождением не считается и файл не перезаписывается; после такой правки сценария удалите каталог области (`m/jobs/`) и снимите заново.

**Как добавить маршруты.** Модуль `app/tools/api_fixtures/<область>.py` с функциями `@scenario(маршрут, имя, статус, code=..., area=...)`: сценарий делает один запрос через мир (`w.owner.client`, `w.guest`, `w.run(...)`) и возвращает ответ, образец — `clips.py`. Скрипт и движок не правятся: модуль подхватывается сам, запись `pending` для снятого маршрута исчезает сама. Потом уменьшить `REMAINING` в тесте и числа в этом разделе. Статус и код сценария проверяются при снятии: расхождение — ошибка, и тогда ничего не записывается.

**Сторона P (2026-10-23).** `production.py` снял десять ответов с бэкенда
`e3a9fa2`: health при работе и паузе пилота, отказ запуска `pilot_paused`,
полное активное задание для главной и краткое для шапки аккаунта, а также
отказы 429 с `Retry-After: 60`, полная очередь с `Retry-After: 30`, недостаток
диска и лимит хранения. Десятый ответ — `422` для `mode: clip`: схема P
допускает только `highlights` и `sequential`, хотя M поддерживает готовый
Twitch Clip. Это обязательная правка серверного стыка до включения React-формы
на production. Все десять ответов относятся к четырём
маршрута из 103 production-маршрутов; 99 пока `pending`. Исходники P взяты из
отдельного чистого worktree `production-fixtures`, а каталог `app/tools`
смонтирован из ветки миграции поверх него. Скрипт создал и удалил отдельную
базу; Redis использовал только DB 15. Повторный `--source p --sha e3a9fa2
--check` дал 0 расхождений. Для новых P-сценариев нужно сохранять `source="p"`
и выполнять их на исходниках P; ответы P нельзя снимать с текущего M-сервера.
Браузерные S6 и пять отказов запуска теперь читают эти эталоны; остальные
P-ответы по-прежнему требуют отдельных сценариев.

Три дополнительных эталона M для `POST /api/jobs` фиксируют принятые сервером
тела Twitch Clip, Kick highlights и YouTube sequential. Браузерный S1
сравнивает с ними весь JSON обеих форм; для legacy явно учитываются только
прежние значения пула и метода Kick. React Twitch Clip больше не отправляет
скрытый `local_ml_only` при выключенной карточке метода.

**Тест** `frontend/src/test/apiFixtures.test.ts` (Vitest, входит в `npm test`; читает этот документ и `index.json`): каждый маршрут раздела 3 имеет эталон, `pending` или исключение; в манифесте нет маршрутов вне каталога; причины у исключений и пропусков; имя и каталог файла по 5.5, файл совпадает с записью; нет файлов без записи; в эталонах нет UUID, времени, e-mail и значений cookie; число оставшихся равно `REMAINING`. Сверка нашла расхождения в самом каталоге, исправлены: путь строки `GET .../versions/{version_id}/ratings` записан полностью; `GET /api/music/search?q=` в тесте читается до `?`.

**Сверх контракта 5.5** (расширения, форма файла не меняется):

- В записи `index.json` добавлено поле `route`: шаблон пути из кода (`DELETE /api/jobs/{job_id}/clips/{key}`). `path` у снятых записей настоящий, с метками (`/api/jobs/<uuid:1>/clips/uid-c1`), у `pending` это шаблон. Тест сверяет по `route`.
- Верхний уровень `index.json`: `version`, `about`, `generated` (по сторонам: скрипт, `sha`, `capturedAt`, режим), `replacements` (таблица замен), `records`, `exceptions` (маршрут без эталона с причиной), `skipped` (сценарий, который не снять, с причиной). Записи по одной на строку.
- Метки: `<uuid:N>`, `<op-id:N>` (id операции дорезки, правило `volatile` в `clips.py`), `<ts>`, `<signed-url>`, `<redacted>`; номера свои у каждого файла по порядку появления. Cookie в запросе записана именем и `<redacted>`, `set-cookie` ответа списком имён.
- Добавлен `kind: "text"` для текстовых ответов (тело строкой); у `binary` в ответе поле `bodyInfo` с размером и sha256. `kind` лежит только в индексе, в самих файлах его нет.

## 6. Что проверено, чего нет, уточнения

### 6.1 Как проверялось

- Список маршрутов M и P — разбор `@router` в шести файлах `app/api/routers/` с сопоставлением по методу и пути.
- Формы M — `return` и `raise` каждого маршрута, докстринги и тела хелперов: `auth._account`, `jobs.history` (`_run`, `_live`, `_decor`, `runs_for`, `active_run`, `usage_for`), `jobs.quota.summary`, `jobs.service.describe`, `jobs.queue.render_status`, `jobs.history_manage`.
- Различия P — тела P-only функций целиком; построчное сравнение `return`, `raise` и сигнатур всех маршрутов `account.py`, `auth.py`, `public.py`; сравнение `schemas.py`, `schemas_auth.py`, `deps.py`, `jobs/history.py`, `jobs/service.py`, `jobs/store.py` без учёта CR; поиск `Idempotency`, `pilot_paused`, `publishing`, `restore-title` по P.

### 6.2 Не проверено

- Тела ответов хелперов, не вошедших в 6.1: `store.moments_for`, `rerender.burn`, `rerender_framing.render_framing`, `footage.catalog` и `footage.add_own`, JSON слов у `clips/subtitles`, `comparison` и `ranking_groups` в `JobStatus`, `/api/ready.checks`, содержимое `/api/clips/{id}/url`. (`extend.request_ops`, элемент `ops`, снят 2026-10-20: 4.12; `store.cancel` и `progress` в `JobStatus` сняты 2026-10-21: 3.3, 4.5.)
- Все ответы, зависящие от данных (`Run.clips[*].rating`, `versions`): форма взята из кода, значения не видны.
- Различия P во внутренностях `clip_versions.py`, `rerender.py`, `rerender_framing.py`, `queue.py` не сравнивались. Для P они подтверждаются эталонами.
- Локальный режим (без базы) не описан: в нём другие значения статуса (`jobs/local.py`), нет аккаунтов и лимитов.
- Дерево W01 не читалось; спецификация намерения по аудиту: `docs/superpowers/specs/2026-10-19-durable-clip-publication-design.md` в рабочей папке production.
- Состав OpenAPI не запускался: число 92 сверено со счётом из 1.1, а не с `/openapi.json`.

### 6.3 Уточнения, на которые легко ошибиться

- `POST /api/clips/restore-title` существует и в M, и в P (маршрут один и тот же). Только в P его вызывает фронтенд (`legacy.js`). «Только P» относится к клиенту, не к серверу.
- `Idempotency-Key` при запуске задания принимает и M (необязательный, окно 60 с); в P он необязательный и долговечный. Обязателен он только для трёх рендер-маршрутов (и только в сервисном режиме).
- `pilotPaused` в `/api/health` есть только в P. `GET /api/clips/subtitles/frame` есть только в P.
- Кроме перечисленного в аудите, найдены ещё различия: `GET /api/clips/{id}/open`, `GET /api/auth/legal`, `GET /api/jobs/{id}/clean/{filename}` (только P); `GET /api/twitch/clip-info`, оценки клипа 0–3, `mode: "clip"` и `model_track` (только M).
- `409 footage_render_busy` относится к `DELETE /api/footage/{id}`, а не к подготовке вставки.
