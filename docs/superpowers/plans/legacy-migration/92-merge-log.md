# Production integration: portion 1

Base: `fa6aedd` (M). Production tip: `1a66b8c` (P plus W01). The CI source adjustment `fcf23cf` was merged first. This portion joins histories and schemas; later portions adapt production behavior to the React form and editor. The original conflict set contained 44 paths.

## Conflict decisions

| # | Path | Resolution and reason |
|---:|---|---|
| 1 | `.github/workflows/ci.yml` | Keep M TypeScript, Vitest and required form browser gate; add P Node frontend test gate. Both suites protect different code. |
| 2 | `app/api/routers/account.py` | Combine M clip ratings/events and named download with P owner-scoped open route, expiring links and account exports. |
| 3 | `app/api/routers/auth.py` | P remember preference is persisted with the session; M form still supplies the same boolean. |
| 4 | `app/api/routers/public.py` | Combine P durable job/render admission, source preview limits and storage checks with M clip mode, model status and Twitch preview. Keep P generic public errors and hide ownerless laboratory SQLite routes from every service account. |
| 5 | `app/api/schemas_auth.py` | Keep M explanatory comment; schema shape is shared. |
| 6 | `app/auth/sessions.py` | P session cookie and renewal rules implement the remember preference. |
| 7 | `app/jobs/clip_manage.py` | M records clip deletion event before P durable deletion task is scheduled. |
| 8 | `app/jobs/clip_versions.py` | M RQ render-touch guard plus P durable begin/commit/abort render update. |
| 9 | `app/jobs/extend.py` | P locked extension request prevents duplicate extension on retry. |
| 10 | `app/jobs/history.py` | Keep M ratings on clips and P feedback/subtitle status in history responses. |
| 11 | `app/jobs/links.py` | P refuses links after clip expiry and caps signature lifetime; M named attachment remains available. |
| 12 | `app/jobs/rerender.py` | P redacted failure details replace raw exception text. |
| 13 | `app/jobs/rerender_framing.py` | P preserves previous render details for recovery. |
| 14 | `app/jobs/runner.py` | Keep M source normalization (including Twitch Clip) and P remote blob mode. |
| 15 | `app/jobs/service.py` | P row locking on cancellation; M signing and ratings on output clips. |
| 16 | `app/models/__init__.py` | Export both M feedback models and all P durable-operation models. |
| 17 | `app/settings.py` | Keep M music gate comment; P settings and defaults auto-merge outside conflict. |
| 18 | `app/src/asd.py` | Keep M cancellation comment; executable code is shared. |
| 19 | `app/src/pipeline.py` | Keep M cancellation note and P guarded finish-run publication. |
| 20 | `app/src/speech.py` | P cancellation checkpoint with M explanation. |
| 21 | `app/tests/test_auth.py` | P broader remember/cookie race and reset-token concurrency tests; M reset-link email-verification assertion retained. |
| 22 | `app/tests/test_clip_manage_ui.cjs` | Deleted in M; P DOM-source assertions must become behavior tests in portion 5. |
| 23 | `app/tests/test_footage_ui.cjs` | Deleted in M after Vitest replacement; P additions move to browser/Vitest coverage in portion 5. |
| 24 | `app/tests/test_migrations.py` | Keep P migration column checks; update expected count to 20 application tables plus `alembic_version`, and add the two-head merge revision. |
| 25 | `app/tests/test_music_pilot_gate.py` | M version includes P disabled-catalog checks and an enabled-catalog guard. |
| 26 | `app/tests/test_prefetch.py` | P wording and order-independent timing assertion; same threshold as M. |
| 27 | `app/tests/test_queue.py` | P durable admission, outage and race tests; retain queue-size baseline for the M batch assertion. M duplicate render test is covered by P keyed render retry checks. |
| 28 | `frontend/package-lock.json` | M lock keeps TypeScript/Vitest dependencies; P introduced no additional package dependency. |
| 29 | `frontend/package.json` | M commands remain, P Node frontend tests gain `test:legacy-node`. |
| 30 | `frontend/public/i18n.js` | Union keys per locale, preferring M text on duplicate keys; preserve P-only auth, limits, storage and render messages. |
| 31 | `frontend/src/components/auth/LoginPane.jsx` | M in-place password reset remains functional; P alternate recovery layout deferred to portion 2. |
| 32 | `frontend/src/components/auth/messages.js` | Union P invite error with M response-code mappings. |
| 33 | `frontend/src/download.js` | M transport is the base; P source-file retry/expiry behavior goes to portion 5. |
| 34 | `frontend/src/jobRequests.js` | M TypeScript bridge is the base; P retry contract goes to portion 4. |
| 35 | `frontend/src/legacy.js` | Exact M `fa6aedd` bytes: P DOM changes belong in the new React modules or are obsolete when the old form is removed. |
| 36 | `frontend/src/pages/LandingPage.jsx` | M lazy legacy editor/form boot remains for this merge; React default switch occurs in portion 4. |
| 37 | `frontend/src/pages/ProfilePage.jsx` | P per-request ordering and account refresh on 401 with M shared cancel-job transport. |
| 38 | `frontend/src/pages/ResetPasswordPage.jsx` | M single-main markup and error mapping; P token removal via completion-route navigation after successful reset. |
| 39 | `frontend/src/pages/profile/ClipHistoryTab.jsx` | M rating/editor lifecycle plus P owner-scoped media routes and pilot feedback. |
| 40 | `frontend/src/pages/profile/SettingsTab.jsx` | M working history link and retention copy; P placeholder cache/output buttons omitted, since history already deletes clips. |
| 41 | `frontend/src/quotaForm.js` | Exact M version. P's old-form response-order guard is deferred to portion 4 for React; the automatic merge also discarded every successful quota response and broke compare slice 6b. |
| 42 | `frontend/src/subtitleOverlay.js` | M overlay adapter remains; P subtitle fallback moves to portion 5. |
| 43 | `frontend/src/useAccount.js` | P account loader, auth mutation queue and session synchronization; M error-code parser and password-reset API retained. |
| 44 | `frontend/src/useRunActive.js` | M TypeScript bridge remains; P active-run recovery moves to portion 4. |

## Deferred production client behavior

| Portion | P commit(s) | Target and obligation |
|---:|---|---|
| 2 | `976d025`, `451057b`, `52235c8`, `6c5fca6`, `205d5cb`, `25dbace`, `df80f68`, `892d02b`, `8316c03`, `8d18bdc` | Finish account/session isolation in React and editor. Port old-form auth/profile expectations to behavior tests. |
| 2 | `5573855`, `dfb4c62`, `bb128ca`, `53c895e`, `8a532c7`, `f5bb802`, `bc38c5a`, `d2fc1cf`, `5c0c1b4` | Reconcile login reset, invite and legal messages/forms with P15/P16. |
| 3 | `fcdbce7`, `5cbdf3e`, `f700f85`, `65ca18b`, `9bc7dbb`, `bbb7a65`, `d90dcd7`, `a25cfdc`, `e45a07b`, `5947092`, `bfcecb3`, `7a8ce33`, `815003f`, `d488226`, `5373747` | P06/P07: keyed render retry, lost-result recovery, polling refusals and timeout in shared API/editor modules; remove P `renderPolling.js`. |
| 4 | `444bb24`, `815f495`, `309272a`, `2e51e0d`, `2226e9f`, `d287925`, `feaa8bb`, `dc9e16c`, `f52b3c1`, `ccb026e`, `22ed99d`, `9e1e06a`, `8c9fe95`, `68e62f2`, `6f23843`, `efba0a3`, `b11930e`, `09461f8` | P02/P04/P05: React launch, recovery, retry and cancellation; add W01 `publishing`, then make React the default form. |
| 4 | `e929ede`, `ade7c18`, `542d7c5`, `058f3c1`, `b0fdca5`, `bf038c2`, `381503e`, `b732e9c`, `bbb5a6a`, `386975c`, `a06f9d8` | P01/P05: health pause, source preview and limits in React form. No old-form port. |
| 5 | `b757ea1`, `37301d4`, `fc22d09`, `cf3d94a`, `8dad416`, `fee811e`, `20e58ec`, `6478259`, `61dc0bf` | P08 version reconciliation and restore-title in editor. |
| 5 | `286ea85`, `086a6c8`, `9d3f9e4`, `af5f2b5`, `2ef04bf` | P09/P10 subtitle live/composite/frame fallback into React media adapter. |
| 5 | `e736932`, `b82a1f3`, `b4c442b`, `5e1a19d`, `f7d4842`, `83c7006` | P11 footage retry/capacity in `FootageUpload.jsx` and `shared/api/footageRequests.ts`. |
| 5 | `b82a5d3`, `1fa66e6`, `3ef4da0`, `12f8a22`, `55ecc73` | P12 owner-scoped media links and download fallback in export/history adapters. |
| 5 | `f59b7ee`, `aaa21bc` | Replace P tests that inspect removed legacy DOM/source with browser and Vitest behavior tests. |
| 6 | `a0d81c7`, `0ca01de`, `b862d77`, `63bbe84`, `2812f49`, `efe62f7`, `0618ff1`, `68de93d`, `23442be` | Final text and translation review across React UI. |

## Validation boundary

The merge commit does not claim P01–P12 client behavior is complete. The React form remains opt-in in this portion. W01 server publication is present, but the default form does not understand `publishing` (stage order, progress 98–99%, status text and active-state guard); its client state is portion 4. P `451057b` also protected the old form through `legacy.js` accountEpoch; the merged `legacy.js` is M and lacks that protection. Only the React form is isolated through `runStore`, so the default form can retain a previous account's run until portion 4 makes React the default. Do not deploy this branch even to staging before portion 4. After that, staging with a copy of M data is required before moving the integration branch to main.

**Update after portion 4 (`integrate/portion4-claude`, 2026-10-30):** the React form is the default and understands `publishing`; the old form opens only with `?runForm=legacy`, so the `accountEpoch` gap above applies only to that explicit opt-in. Portion 4 no longer blocks a staging deployment. Before `main`: portion 5 (P08–P12 editor and media; two P browser scenarios carry a `skip` naming it), portion 6 (texts, including the now unused `js_start_queue_full`/`js_start_queue_unavailable`), staging on a copy of M data.

Additional decisions from the cross-check:

- The 50 P commits that touched `frontend/src/legacy.js` are individually classified in the commit ledger below. In particular, `f4d7a76` is already implemented by M `a154548` in `frontend/src/legacy.js`; the merged production Dockerfile/Compose set both music flags to false. `b414d15`'s one-shot media refresh retry is not yet in the M download adapter and belongs to portion 5.
- `00bfa5f` adds `quota_storage_empty` in `frontend/src/quota.js`, `d46975b` has the `disk_space_low` mapping in `frontend/src/features/run/startFailure.ts`, and `26a8e73` supplies `canRetryPlatform` in `frontend/src/retryRun.js`. Portion 4 still verifies the corresponding React-form flows, so these are not marked complete solely because the symbols exist.
- For ownerless laboratory SQLite version paths the merged service returns 404 even to an admin. This is the safer P access rule (rather than M `require_admin` from `dc069db`); `app/tests/test_clip_version_access.py` was updated to assert it.
- The P `hist_failure_*` keys were missing from Russian already in P; six Russian messages were added here so the history does not fall back to English. Portion 6 still reviews wording across all locales. The duplicate Polish `auth_err_invalid_input` override was removed so M text wins as specified.
- `ActiveJobNotice` polls compact `GET /api/account/active-job`, while `useRunActive` polls `GET /api/jobs/active`. The browser harness now gives the first endpoint an explicit synthetic `{job:null}`; portion 4 must remove the duplicate polling or define one shared owner of the active-job state.

## Полная сверка коммитов P

Источник: `git log --first-parent --no-merges 73e1a64..1a66b8c`. Все 238 собственных коммитов P, включая W01, перечислены один раз. «В слиянии» означает, что изменение присутствует в итоговом дереве/истории; строки с порцией помечают ещё не перенесённое в React поведение. Это не эквивалентность клиентского поведения без приёмки.

| P SHA | Группа | Суть | Статус | Действие |
|---|---|---|---|---|
| `dc348c8` | G01 | Clarify pilot CI verification gate | в слиянии | сохранить |
| `fcdbce7` | G10 | Serialize pilot GPU queues and show render wait | сервер в слиянии; клиент порция 3 | сверить поведение P с React и тестами в порции 3 |
| `c6befa8` | G06 | Track unsettled quotas and clean deleted user footage | в слиянии | сохранить |
| `22ed99d` | G11 | Handle partial storage upload failures in pilot jobs | сервер в слиянии; клиент порция 4 | сверить поведение P с React и тестами в порции 4 |
| `9e1e06a` | G11 | Report empty pilot jobs as errors | в слиянии | сохранить |
| `76e678e` | G01 | Draft university GPU pilot resource request | в слиянии | сохранить |
| `3855fe6` | G02 | Verify five invited accounts against pilot queue capacity | в слиянии | сохранить |
| `017b3d7` | G06 | Fail closed when pilot quota cannot be reserved | в слиянии | сохранить |
| `b757ea1` | G14 | Hide legacy clip versions in multi-user service | в слиянии | сохранить |
| `b0fdca5` | G13 | Bound VOD metadata previews for pilot accounts | в слиянии | сохранить |
| `bf038c2` | G13 | Cap concurrent source previews and allow retry | сервер в слиянии; клиент порция 4 | сверить поведение P с React и тестами в порции 4 |
| `dc9e16c` | G11 | Restore active pilot jobs after tab return | сервер в слиянии; клиент порция 4 | сверить поведение P с React и тестами в порции 4 |
| `5573855` | G19 | Harden pilot account deletion and verify invite workflow | React-файлы объединены; порция 2 | проверить переходы аккаунта и тексты |
| `55ecc73` | G07 | Bound pilot footage retention and clean abandoned uploads | сервер в слиянии; клиент порция 5 | сверить поведение P с React и тестами в порции 5 |
| `37301d4` | G14 | Restore clip rollback control after reopening a job | сервер в слиянии; клиент порция 5 | сверить поведение P с React и тестами в порции 5 |
| `310aff0` | G01 | Document clip restore verification for pilot | в слиянии | сохранить |
| `5928b51` | G04 | Reject unsafe public pilot configuration | в слиянии | сохранить |
| `d059676` | G04 | Fail closed on unsafe public pilot switches | в слиянии | сохранить |
| `e442333` | G03 | Fix MinIO image and readiness gate in CI | CI объединён; старые Node-гейты отложены | включить после порций 2–5 |
| `1842f71` | G02 | Isolate invited pilot rate limit test from suite | в слиянии | сохранить |
| `adf3b29` | G02 | Assert prefetch overlap without thread start order | в слиянии | сохранить |
| `52f3111` | G01 | Record green pilot CI and remaining gates | в слиянии | сохранить |
| `6ae68bb` | G07 | Harden pilot backups and account deletion privacy | в слиянии | сохранить |
| `17216b4` | G20 | Add private feedback for invited pilot runs | в слиянии | сохранить |
| `234034b` | G02 | Update migration contract for pilot feedback table | в слиянии | сохранить |
| `dfb4c62` | G19 | Require versioned pilot terms before public signup | React-файлы объединены; порция 2 | проверить переходы аккаунта и тексты |
| `613a6e4` | G01 | Clarify NVENC requirements for university GPU request | в слиянии | сохранить |
| `4bfad40` | G01 | Document pilot storage and mail provider options | в слиянии | сохранить |
| `a0d81c7` | G21 | Translate framing rerender status messages | клиент порция 6 | сверить поведение P с React и тестами в порции 6 |
| `23442be` | G21 | Show source credit in clip history | тексты в слиянии; порция 6 | вычитать переводы с React-разметкой |
| `b107455` | G01 | Record isolated pilot browser rehearsal | в слиянии | сохранить |
| `0ca01de` | G21 | Fix clip count grammar in pilot history | тексты в слиянии; порция 6 | вычитать переводы с React-разметкой |
| `409e6a9` | G01 | Document pilot storage budget scenarios | в слиянии | сохранить |
| `e84b6f5` | G01 | Track storage budget gate for pilot | в слиянии | сохранить |
| `e929ede` | G12 | Add operator pause for pilot workloads | сервер в слиянии; клиент порция 4 | сверить поведение P с React и тестами в порции 4 |
| `e736932` | G09 | Bound pilot footage uploads and preparation | сервер в слиянии; клиент порция 5 | сверить поведение P с React и тестами в порции 5 |
| `444695d` | G02 | Update footage proxy gate for pilot limits | в слиянии | сохранить |
| `a73353f` | G03 | Mount pilot environment template in CI tests | CI объединён; старые Node-гейты отложены | включить после порций 2–5 |
| `53c895e` | G19 | Limit password reset mail per address across IPs | в слиянии | сохранить |
| `1bff76b` | G04 | Hide API schema routes in account-backed service | в слиянии | сохранить |
| `bb128ca` | G19 | Complete password recovery UI for invited users | React-файлы объединены; порция 2 | проверить переходы аккаунта и тексты |
| `5183182` | G01 | Document pilot security review and remaining deployment gates | в слиянии | сохранить |
| `6f23843` | G11 | Harden pilot cancellation, quota recovery, and egress rules | в слиянии | сохранить |
| `68de93d` | G21 | Verify invited pilot journey and clarify queue timing | тексты в слиянии; порция 6 | вычитать переводы с React-разметкой |
| `ed2664a` | G07 | Clean up expired runs without uploaded clips | в слиянии | сохранить |
| `60dcff2` | G01 | Document pilot disk and candidate cache monitoring | в слиянии | сохранить |
| `2226e9f` | G11 | Recover stale jobs without a new request | в слиянии | сохранить |
| `8c33c14` | G01 | Clarify pilot audit status and backup cadence | в слиянии | сохранить |
| `53f32d1` | G07 | Bound pilot candidate media cache safely | в слиянии | сохранить |
| `d46975b` | G08 | Stop new pilot media work when disk reserve is low | сервер/сообщение в слиянии; React порция 4 | проверить `quota_storage_empty`, `disk_space_low`, retry платформы |
| `eab73d2` | G08 | Include disk admission module in production image | в слиянии | сохранить |
| `9791787` | G04 | Require TLS for pilot SMTP and document mail options | в слиянии | сохранить |
| `bc38c5a` | G19 | Prune expired pilot auth records and old invitations | в слиянии | сохранить |
| `62bf0bd` | G05 | Alert on unreadable backup storage and avoid OAuth body logs | в слиянии | сохранить |
| `ba02c6d` | G08 | Report disk admission state in readiness | в слиянии | сохранить |
| `7a8ce33` | G10 | Reconcile queue state after Redis enqueue failure | в слиянии | сохранить |
| `5b529f2` | G06 | Honor idempotent retries before pilot rate limits | в слиянии | сохранить |
| `444bb24` | G11 | Recover launch UI after lost HTTP reply | клиент порция 4 | сверить поведение P с React и тестами в порции 4 |
| `22e9699` | G01 | Record browser check for disconnected pilot API | в слиянии | сохранить |
| `5e5b922` | G01 | Record accepted-job reply-loss browser rehearsal | в слиянии | сохранить |
| `815f495` | G11 | Bound pilot job launch requests and polling | клиент порция 4 | сверить поведение P с React и тестами в порции 4 |
| `309272a` | G11 | Keep launch timeout active through JSON reads | клиент порция 4 | сверить поведение P с React и тестами в порции 4 |
| `7a95f46` | G07 | Expire pilot candidate cache after 14 days | в слиянии | сохранить |
| `02e6984` | G07 | Retain pilot job history for 90 days | в слиянии | сохранить |
| `266825a` | G07 | Expire pilot security audit records after 90 days | в слиянии | сохранить |
| `0e6e5f4` | G07 | Expire closed usage and deleted account markers | в слиянии | сохранить |
| `cfb389b` | G03 | Prepare 30-day host log retention for pilot | в слиянии | сохранить |
| `f4d7a76` | G16 | Disable Deezer music catalog in public pilot | клиент уже в M `a154548`; сервер и конфиг в слиянии | P13: проверить prod-флаги в staging |
| `de3645e` | G01 | Update pilot readiness with current release gates | в слиянии | сохранить |
| `b82a5d3` | G17 | Keep pilot clip links usable after signatures expire | сервер в слиянии; клиент порция 5 | сверить поведение P с React и тестами в порции 5 |
| `5cbdf3e` | G10 | Bound pilot render queue and explain busy state | сервер в слиянии; клиент порция 3 | сверить поведение P с React и тестами в порции 3 |
| `f700f85` | G10 | Preserve render allowance when queue rejects work | в слиянии | сохранить |
| `65ca18b` | G10 | Reserve render queue space for each pilot user | сервер в слиянии; клиент порция 3 | сверить поведение P с React и тестами в порции 3 |
| `9bc7dbb` | G10 | Fail closed on Redis outage and recover connections | сервер в слиянии; клиент порция 3 | сверить поведение P с React и тестами в порции 3 |
| `bbb7a65` | G10 | Keep render polling resilient to Redis outages | сервер в слиянии; клиент порция 3 | сверить поведение P с React и тестами в порции 3 |
| `b541ca5` | G03 | Pin pilot infrastructure images by digest | CI объединён; старые Node-гейты отложены | включить после порций 2–5 |
| `d90dcd7` | G10 | Persist Redis queue and release lost queued jobs | сервер в слиянии; клиент порция 3 | сверить поведение P с React и тестами в порции 3 |
| `a25cfdc` | G10 | Explain missing accepted render results in pilot UI | клиент порция 3 | сверить поведение P с React и тестами в порции 3 |
| `2064194` | G07 | Block account deletion during queued clip edits | в слиянии | сохранить |
| `a52052f` | G02 | Test render admission against account deletion race | в слиянии | сохранить |
| `7fa3d99` | G06 | Count dual render outputs against pilot clip quota | в слиянии | сохранить |
| `e45a07b` | G10 | Bound queued title render batches by plan | в слиянии | сохранить |
| `5947092` | G10 | Bound title renders and document merged pilot gates | сервер в слиянии; клиент порция 3 | сверить поведение P с React и тестами в порции 3 |
| `fc22d09` | G14 | Preserve restore availability in clip version responses | в слиянии | сохранить |
| `6877fde` | G02 | Cover queue admission and lost Redis replies for clip extensions | в слиянии | сохранить |
| `2ba6878` | G07 | Retry explicit clip and run file deletion durably | в слиянии | сохранить |
| `028574f` | G07 | Serialize clip deletion with render admission and confine file paths | в слиянии | сохранить |
| `2413cef` | G07 | Coordinate direct version edits with deletion and render admission | в слиянии | сохранить |
| `906c3ef` | G13 | Choose complete fallback titles from long ASR segments | в слиянии | сохранить |
| `31d7bb5` | G03 | Include frontend checks in local test runner | CI объединён; старые Node-гейты отложены | включить после порций 2–5 |
| `90c6b64` | G03 | Validate production Compose in CI | CI объединён; старые Node-гейты отложены | включить после порций 2–5 |
| `431c347` | G01 | Tailor university GPU request for WSB Merito Wroclaw | в слиянии | сохранить |
| `1d4315c` | G01 | Document current invited-user browser rehearsal | в слиянии | сохранить |
| `3643ec5` | G01 | Refresh pilot readiness status after CI and browser check | в слиянии | сохранить |
| `6165b41` | G06 | Refund rejected clip edit attempts in pilot rate limit | в слиянии | сохранить |
| `4ef6bad` | G01 | Record current-schema backup restore rehearsal | в слиянии | сохранить |
| `b862d77` | G21 | Fix clip count grammar in history filter | тексты в слиянии; порция 6 | вычитать переводы с React-разметкой |
| `47f79ce` | G07 | Add read-only pilot storage reconciliation | в слиянии | сохранить |
| `a3deae1` | G01 | Clarify storage audit during active uploads | в слиянии | сохранить |
| `7fdbfe9` | G07 | Require public clip storage for pilot | в слиянии | сохранить |
| `0609cbb` | G07 | Reject internal storage links on public pilot | в слиянии | сохранить |
| `00bfa5f` | G06 | feat(pilot): enforce per-account output storage budget | сервер/сообщение в слиянии; React порция 4 | проверить `quota_storage_empty`, `disk_space_low`, retry платформы |
| `a8ebb58` | G01 | docs(pilot): prepare university server specifications | в слиянии | сохранить |
| `63bbe84` | G21 | fix(i18n): complete Polish pilot messages | тексты в слиянии; порция 6 | вычитать переводы с React-разметкой |
| `811a616` | G01 | docs(pilot): reflect Polish account translation coverage | в слиянии | сохранить |
| `cf3d94a` | G14 | fix(pilot): restore active runs and original clip version | в слиянии | сохранить |
| `2812f49` | G21 | fix(i18n): preserve pilot terms in resolved translations | тексты в слиянии; порция 6 | вычитать переводы с React-разметкой |
| `8a532c7` | G19 | fix(auth): lock one-time email tokens during consumption | в слиянии | сохранить |
| `efe62f7` | G21 | fix(pilot): remove unsupported license and local-processing claims | тексты в слиянии; порция 6 | вычитать переводы с React-разметкой |
| `286ea85` | G15 | fix(pilot): serve clean clip masters for live preview | сервер в слиянии; клиент порция 5 | сверить поведение P с React и тестами в порции 5 |
| `5f3308f` | G03 | fix(security): restrict pilot container egress by service | в слиянии | сохранить |
| `381503e` | G13 | fix(sources): reject malformed URL ports cleanly | в слиянии | сохранить |
| `086a6c8` | G15 | fix(ui): preview subtitles over footage composite | клиент порция 5 | сверить поведение P с React и тестами в порции 5 |
| `9d3f9e4` | G15 | feat(subtitles): add bounded static preview fallback | сервер в слиянии; клиент порция 5 | сверить поведение P с React и тестами в порции 5 |
| `6755f77` | G01 | docs(pilot): record JASSUB source and WASM provenance evidence | в слиянии | сохранить |
| `0618ff1` | G21 | Add JASSUB third-party notices for pilot | тексты в слиянии; порция 6 | вычитать переводы с React-разметкой |
| `b82a1f3` | G09 | Serialize footage operations per pilot account | в слиянии | сохранить |
| `b4c442b` | G09 | Prevent footage writes after account deletion | в слиянии | сохранить |
| `49c3eef` | G02 | Test account deletion during active footage upload | в слиянии | сохранить |
| `cb0ac5b` | G13 | Propagate cancellation during candidate media enrichment | в слиянии | сохранить |
| `e13a01b` | G13 | Preserve cancellation through ASR and background transcription | в слиянии | сохранить |
| `fa23504` | G01 | Document exact JASSUB attribution gate | в слиянии | сохранить |
| `af620bf` | G07 | Count only database dumps in backup alert | в слиянии | сохранить |
| `f5bb802` | G19 | Harden verification resend and remote backup checks | в слиянии | сохранить |
| `efba0a3` | G11 | Protect active jobs through database heartbeat outages | в слиянии | сохранить |
| `b11930e` | G11 | Keep stale job recovery in Redis-free local mode | в слиянии | сохранить |
| `d2fc1cf` | G19 | Harden pilot signup cancellation and Redis maintenance | в слиянии | сохранить |
| `68e62f2` | G11 | Handle unavailable cancellation in pilot UI and API | сервер в слиянии; клиент порция 4 | сверить поведение P с React и тестами в порции 4 |
| `f52b3c1` | G11 | Restore failed pilot runs from history | сервер в слиянии; клиент порция 4 | сверить поведение P с React и тестами в порции 4 |
| `2e51e0d` | G11 | Persist pilot launch idempotency with jobs | в слиянии | сохранить |
| `2ca329a` | G06 | Guard pilot quota and cleanup against worker races | в слиянии | сохранить |
| `12f8a22` | G07 | Fence run retention against active clip edits | сервер в слиянии; клиент порция 5 | сверить поведение P с React и тестами в порции 5 |
| `bfcecb3` | G10 | Make clip render requests recoverable and idempotent | сервер в слиянии; клиент порция 3 | сверить поведение P с React и тестами в порции 3 |
| `61dc0bf` | G14 | Harden pilot media errors and clip version recovery | в слиянии | сохранить |
| `8dad416` | G14 | Publish clip versions and run results atomically | в слиянии | сохранить |
| `d287925` | G11 | Recover pilot jobs from output and polling failures | сервер в слиянии; клиент порция 4 | сверить поведение P с React и тестами в порции 4 |
| `feaa8bb` | G11 | Preserve pilot results and sessions through transient outages | сервер в слиянии; клиент порция 4 | сверить поведение P с React и тестами в порции 4 |
| `df80f68` | G18 | Renew pilot session cookies with database expiry | в слиянии | сохранить |
| `6c5fca6` | G18 | Recover profile history after session and network errors | React-файлы объединены; порция 2 | проверить переходы аккаунта и тексты |
| `af6456b` | G13 | Bound pilot photo preparation and refresh migration checklist | в слиянии | сохранить |
| `52235c8` | G18 | Isolate pilot profile state and verify storage writes in readiness | React-файлы объединены; порция 2 | проверить переходы аккаунта и тексты |
| `451057b` | G18 | Isolate pilot run UI across account changes | клиент порция 2 | сверить поведение P с React и тестами в порции 2 |
| `976d025` | G18 | Protect pilot sessions and account transitions | сервер в слиянии; клиент порция 2 | сверить поведение P с React и тестами в порции 2 |
| `25dbace` | G18 | Harden pilot recovery and storage retention checks | React-файлы объединены; порция 2 | проверить переходы аккаунта и тексты |
| `815003f` | G10 | fix(pilot): make retries durable and preserve storage policy | сервер в слиянии; клиент дорезки порция 3; сброс пароля порция 5 | клиентскую часть сброса пароля проверить в порции 5 |
| `09461f8` | G11 | fix(db): align extension receipt migration with model | в слиянии | сохранить |
| `9d9b932` | G01 | docs(pilot): mark completed predeploy code work | в слиянии | сохранить |
| `f59b7ee` | G02 | test: follow current invited clip rerender UI | в слиянии | сохранить |
| `65d0e90` | G01 | docs(pilot): check off latest main integration | в слиянии | сохранить |
| `e830d82` | G05 | fix(pilot): keep subtitle burn diagnostics private | в слиянии | сохранить |
| `fb2183b` | G07 | fix(pilot): deny expired clip files before cleanup | в слиянии | сохранить |
| `af5f2b5` | G15 | fix(pilot): clear subtitle cache on account change | клиент порция 5 | сверить поведение P с React и тестами в порции 5 |
| `9493568` | G07 | fix(pilot): cap signed URL lifetime at clip retention | в слиянии | сохранить |
| `fc37073` | G02 | test(pilot): publish retained clip in render queue fixture | в слиянии | сохранить |
| `f12757c` | G01 | docs(pilot): record verified retention and subtitle fixes | в слиянии | сохранить |
| `362bd73` | G05 | fix(pilot): redact private paths from user job logs | в слиянии | сохранить |
| `78c41d4` | G05 | fix(pilot): redact signed media URLs from user diagnostics | в слиянии | сохранить |
| `d4119cf` | G01 | docs(pilot): clarify CI checklist status | в слиянии | сохранить |
| `db76964` | G05 | fix(pilot): redact stored diagnostics at account read boundaries | в слиянии | сохранить |
| `6cba66e` | G03 | build(pilot): prepare gated GPU image release from production | CI объединён; старые Node-гейты отложены | включить после порций 2–5 |
| `47a4c61` | G07 | fix(pilot): retain deletion markers and gate teaser work | в слиянии | сохранить |
| `2ef04bf` | G15 | fix(pilot): require verification for subtitle frame rendering | в слиянии | сохранить |
| `0e1f126` | G05 | fix(pilot): redact render failures across status paths | в слиянии | сохранить |
| `c287407` | G05 | fix(pilot): redact account exports and retain queue failure clocks | в слиянии | сохранить |
| `94af857` | G02 | docs(pilot): clarify checklist progress and verify translations | в слиянии | сохранить |
| `3c97ab3` | G05 | fix(pilot): redact legacy extension errors at read boundaries | в слиянии | сохранить |
| `1d3ce53` | G05 | fix(pilot): redact historical subtitle diagnostics on reads | в слиянии | сохранить |
| `1fa66e6` | G17 | fix(pilot): guard media access and invited retries | сервер в слиянии; клиент порция 5 | сверить поведение P с React и тестами в порции 5 |
| `b732e9c` | G13 | fix(pilot): guard source previews and cancel process trees | сервер в слиянии; клиент порция 4 | сверить поведение P с React и тестами в порции 4 |
| `205d5cb` | G18 | fix(pilot): ignore stale same-account history responses | React-файлы объединены; порция 2 | проверить переходы аккаунта и тексты |
| `5ff73a6` | G02 | test(kick): use writable temp dirs in container | в слиянии | сохранить |
| `5b85c97` | G07 | fix(pilot): reconcile interrupted storage uploads | в слиянии | сохранить |
| `c5ce01a` | G07 | fix(pilot): prune discarded clip versions safely | в слиянии | сохранить |
| `34d0d38` | G01 | docs(pilot): track signed clip URL revocation check | в слиянии | сохранить |
| `1889485` | G13 | fix(pilot): bound teaser encoding and isolate auth test limits | в слиянии | сохранить |
| `35586d5` | G03 | docs(pilot): align production Compose project name | в слиянии | сохранить |
| `5a15168` | G13 | fix(pilot): merge concurrent Twitch chat cache checkpoints | в слиянии | сохранить |
| `1f5b1a5` | G01 | docs(pilot): record full local backend verification | в слиянии | сохранить |
| `5e1a19d` | G09 | fix(pilot): fence footage deletion and storage recovery | сервер в слиянии; клиент порция 5 | сверить поведение P с React и тестами в порции 5 |
| `3000902` | G07 | fix(pilot): protect retained clips and account proof | в слиянии | сохранить |
| `0f4cc41` | G01 | docs(pilot): make checklist completion split explicit | в слиянии | сохранить |
| `d3f484c` | G01 | docs(pilot): record verified suite and network stage risk | в слиянии | сохранить |
| `3ef4da0` | G13 | fix(pilot): bound media stages and recover download flow | сервер в слиянии; клиент порция 5 | сверить поведение P с React и тестами в порции 5 |
| `26a8e73` | G13 | fix(pilot): bound Twitch chat and verify recovery paths | сервер/сообщение в слиянии; React порция 4 | проверить `quota_storage_empty`, `disk_space_low`, retry платформы |
| `af0e831` | G01 | docs(pilot): record verified CI for recovery fixes | в слиянии | сохранить |
| `034aae3` | G07 | fix(pilot): fence storage cleanup and paused clip work | в слиянии | сохранить |
| `d71056f` | G01 | docs(pilot): link latest passing predeploy CI | в слиянии | сохранить |
| `058f3c1` | G12 | fix(pilot): prevent stale session refresh and recover paused flows | сервер в слиянии; клиент порция 4 | сверить поведение P с React и тестами в порции 4 |
| `1853e31` | G01 | docs(pilot): record passing session and chat CI | в слиянии | сохранить |
| `ade7c18` | G12 | fix(pilot): resume start after health recovery | клиент порция 4 | сверить поведение P с React и тестами в порции 4 |
| `542d7c5` | G12 | fix(pilot): keep launch blocked through health outages | клиент порция 4 | сверить поведение P с React и тестами в порции 4 |
| `898858a` | G01 | docs(pilot): record passing health recovery CI | в слиянии | сохранить |
| `d0dd622` | G13 | fix(pilot): reject overlong generated clip titles | в слиянии | сохранить |
| `f5a3484` | G01 | docs(pilot): record passing title CI | в слиянии | сохранить |
| `b414d15` | G13 | fix(pilot): release vertical jobs and retry media links | клиент порция 5 | вернуть право повторного refresh media URL |
| `029fa37` | G13 | Bound media subprocesses and protect profile refreshes | сервер в слиянии; клиент порция 4 | сверить поведение P с React и тестами в порции 4 |
| `386975c` | G13 | Bound Light-ASD media reads and preserve cancellation | в слиянии | сохранить |
| `a06f9d8` | G13 | Bound title probe encoding and preserve cancellation | в слиянии | сохранить |
| `0b9006f` | G01 | Record passing pilot CI and current checklist | в слиянии | сохранить |
| `bbb5a6a` | G13 | Bound YouTube metadata and caption downloads | в слиянии | сохранить |
| `a267ac4` | G03 | Protect invite signup limits and pin monitoring images | в слиянии | сохранить |
| `83c7006` | G09 | fix(pilot): recover own uploads and expired editor sessions | сервер в слиянии; клиент порция 5 | сверить поведение P с React и тестами в порции 5 |
| `5871272` | G01 | docs(pilot): record verified upload and editor CI | в слиянии | сохранить |
| `513c9ea` | G04 | fix(pilot): reject sample production secrets and bound subtitle previews | в слиянии | сохранить |
| `db20c4a` | G01 | docs(pilot): record passing secret and subtitle CI | в слиянии | сохранить |
| `96ffad0` | G07 | fix(pilot): cancel abandoned uploads and retry Redis purges | в слиянии | сохранить |
| `a32b3ff` | G02 | test(pilot): honor tombstone retention in Redis purge scenario | в слиянии | сохранить |
| `43c207f` | G02 | test(pilot): verify Redis purge under retention policy | в слиянии | сохранить |
| `5c0c1b4` | G19 | fix(pilot): bind email verification UI and rerender links to owners and expiry | React-файлы объединены; порция 2 | проверить переходы аккаунта и тексты |
| `4608280` | G01 | docs(pilot): track link footage cancellation before enabling | в слиянии | сохранить |
| `f7d4842` | G09 | fix(pilot): keep cancelled workers alive and isolate footage cache | в слиянии | сохранить |
| `892d02b` | G18 | fix(pilot): serialize account session changes across auth forms | React-файлы объединены; порция 2 | проверить переходы аккаунта и тексты |
| `8316c03` | G18 | fix(pilot): sync browser sessions across tabs and clarify checklist | React-файлы объединены; порция 2 | проверить переходы аккаунта и тексты |
| `c706654` | G04 | fix(pilot): bound public health probes and hide readiness | в слиянии | сохранить |
| `8d18bdc` | G18 | fix(pilot): keep expired clips and cross-tab sessions consistent | React-файлы объединены; порция 2 | проверить переходы аккаунта и тексты |
| `9e02a43` | G01 | docs(pilot): record startup guard verification and latest CI failure | в слиянии | сохранить |
| `1e177e1` | G01 | docs(pilot): make checklist progress easier to find | в слиянии | сохранить |
| `ccb026e` | G11 | fix(pilot): translate queue refusal on job launch | сервер в слиянии; клиент порция 4 | сверить поведение P с React и тестами в порции 4 |
| `163fca2` | G04 | fix(security): redact missing model paths from public errors | в слиянии | сохранить |
| `d488226` | G10 | fix(pilot): recover failed queued renders on replay | в слиянии | сохранить |
| `84f40ad` | G01 | docs(pilot): record render recovery CI runner failure | в слиянии | сохранить |
| `5373747` | G10 | fix(pilot): settle terminal render claims on polling | в слиянии | сохранить |
| `182118f` | G04 | fix(security): redact Ollama request failures in candidate data | в слиянии | сохранить |
| `5681ff6` | G01 | docs(pilot): clarify recent checklist progress | в слиянии | сохранить |
| `8c9fe95` | G11 | fix(pilot): serialize cancellation with worker pickup | в слиянии | сохранить |
| `fee811e` | G14 | fix(pilot): bound clip version changes and clarify progress | сервер в слиянии; клиент порция 5 | сверить поведение P с React и тестами в порции 5 |
| `b7896bf` | G01 | docs(pilot): record latest CI runner failure | в слиянии | сохранить |
| `d366add` | G06 | fix(pilot): settle recovered unmetered runs once | в слиянии | сохранить |
| `bcc76f5` | G01 | docs(pilot): record quota fix CI result | в слиянии | сохранить |
| `d156743` | G01 | docs(pilot): record VOD retry evidence and CI annotations | в слиянии | сохранить |
| `59b0298` | G02 | test(pilot): verify concurrent invited queue admission | в слиянии | сохранить |
| `aaa21bc` | G02 | test(pilot): cover retention edit and partial upload cleanup | в слиянии | сохранить |
| `20e58ec` | G14 | fix(pilot): reconcile clip versions after lost responses | клиент порция 5 | сверить поведение P с React и тестами в порции 5 |
| `28f9cf5` | G01 | docs(pilot): record latest runner failure | в слиянии | сохранить |
| `6478259` | G14 | fix(pilot): handle expired session during clip reconciliation | клиент порция 5 | сверить поведение P с React и тестами в порции 5 |
| `bc10e07` | G07 | fix(pilot): prevent failed storage cleanup from starving new tasks | в слиянии | сохранить |
| `e3a9fa2` | G01 | docs(pilot): gate launch on durable clip publication | в слиянии | сохранить |
| `1a66b8c` | W01 | feat(pilot): publish clips durably outside the GPU worker | сервер в слиянии; клиент порция 4 | Перенести `publishing` в React-форму, затем проверить миграцию и публикацию на staging. |

## Реестр тестов P

Источник: `git diff --name-status cc3618d 1a66b8c -- app/tests frontend/tests`. Здесь перечислены все изменённые и добавленные тесты P. Python-прогон выполнен в Docker на отдельной базе `peakclip_integration` и Redis DB 15; после устранения единственного падения auth повторён адресно. Node-гейты с несовместимыми старыми контрактами явно приостановлены в CI, не считаются пройденными.

| Тест | P изменение | Итог | Причина/замена |
|---|---|---|---|
| `app/tests/run_all.py` | M | в слиянии | Python runner; полный прогон 135/136, затем auth fix 1/1 |
| `app/tests/test_account_loader.cjs` | A | зелёный | Совместимый Node-контракт, остаётся в CI; новая проверка React в порции 2. |
| `app/tests/test_account_ui.cjs` | M | 34/36, 2 skip до порции 2 | Зелёные сценарии остаются в CI; вход/remember и польские тексты ждут React-переноса. |
| `app/tests/test_asd_process_lifecycle.py` | A | зелёный после исправления auth | Python: 135/136 в полном наборе; единственный auth-тест затем 1/1 |
| `app/tests/test_asr_cancellation.py` | A | зелёный после исправления auth | Python: 135/136 в полном наборе; единственный auth-тест затем 1/1 |
| `app/tests/test_auth.py` | M | зелёный после исправления auth | Python: 135/136 в полном наборе; единственный auth-тест затем 1/1 |
| `app/tests/test_auth_artifact_cleanup.py` | A | зелёный после исправления auth | Python: 135/136 в полном наборе; единственный auth-тест затем 1/1 |
| `app/tests/test_auth_response_order.cjs` | A | зелёный | После ограничения Playwright-перехвата путями `/api/`: настоящий React, 1/1; снова обязателен в CI. |
| `app/tests/test_backup_copy.py` | A | зелёный после исправления auth | Python: 135/136 в полном наборе; единственный auth-тест затем 1/1 |
| `app/tests/test_branch_integration.py` | M | зелёный после исправления auth | Python: 135/136 в полном наборе; единственный auth-тест затем 1/1 |
| `app/tests/test_burn_subs_pipeline.py` | M | зелёный после исправления auth | Python: 135/136 в полном наборе; единственный auth-тест затем 1/1 |
| `app/tests/test_cancel_encoding.py` | A | зелёный после исправления auth | Python: 135/136 в полном наборе; единственный auth-тест затем 1/1 |
| `app/tests/test_candidate_cache_prune.py` | A | зелёный после исправления auth | Python: 135/136 в полном наборе; единственный auth-тест затем 1/1 |
| `app/tests/test_chat_cache_concurrency.py` | A | зелёный после исправления auth | Python: 135/136 в полном наборе; единственный auth-тест затем 1/1 |
| `app/tests/test_chat_transport.py` | A | зелёный после исправления auth | Python: 135/136 в полном наборе; единственный auth-тест затем 1/1 |
| `app/tests/test_cleanup_no_clips.py` | A | зелёный после исправления auth | Python: 135/136 в полном наборе; единственный auth-тест затем 1/1 |
| `app/tests/test_cleanup_retry_fairness.py` | A | зелёный после исправления auth | Python: 135/136 в полном наборе; единственный auth-тест затем 1/1 |
| `app/tests/test_clip_delete.py` | M | зелёный после исправления auth | Python: 135/136 в полном наборе; единственный auth-тест затем 1/1 |
| `app/tests/test_clip_manage_ui.cjs` | M | удалён в M | замена: `app/tests/test_clip_editor_browser.cjs` и Vitest редактора; P-добавки порция 5 |
| `app/tests/test_clip_version_crash_recovery.py` | A | зелёный после исправления auth | Python: 135/136 в полном наборе; единственный auth-тест затем 1/1 |
| `app/tests/test_context_reranker.py` | M | зелёный после исправления auth | Python: 135/136 в полном наборе; единственный auth-тест затем 1/1 |
| `app/tests/test_deletion_storage_target.py` | A | зелёный после исправления auth | Python: 135/136 в полном наборе; единственный auth-тест затем 1/1 |
| `app/tests/test_disk_capacity.py` | A | зелёный после исправления auth | Python: 135/136 в полном наборе; единственный auth-тест затем 1/1 |
| `app/tests/test_durable_publication.py` | A | зелёный после исправления auth | Python: 135/136 в полном наборе; единственный auth-тест затем 1/1 |
| `app/tests/test_exact_media_deadline.py` | A | зелёный после исправления auth | Python: 135/136 в полном наборе; единственный auth-тест затем 1/1 |
| `app/tests/test_extend.py` | M | зелёный после исправления auth | Python: 135/136 в полном наборе; единственный auth-тест затем 1/1 |
| `app/tests/test_footage.py` | M | зелёный после исправления auth | Python: 135/136 в полном наборе; единственный auth-тест затем 1/1 |
| `app/tests/test_footage_slots.py` | A | зелёный после исправления auth | Python: 135/136 в полном наборе; единственный auth-тест затем 1/1 |
| `app/tests/test_footage_teaser_capacity.py` | A | зелёный после исправления auth | Python: 135/136 в полном наборе; единственный auth-тест затем 1/1 |
| `app/tests/test_footage_ui.cjs` | M | удалён в M | замена: `frontend/src/features/clip-editor/footage*.test.ts`, `app/tests/test_music_footage_browser.cjs`; P-добавки порция 5 |
| `app/tests/test_footage_upload_retry.py` | A | зелёный после исправления auth | Python: 135/136 в полном наборе; единственный auth-тест затем 1/1 |
| `app/tests/test_frame_sample_cancellation.py` | A | зелёный после исправления auth | Python: 135/136 в полном наборе; единственный auth-тест затем 1/1 |
| `app/tests/test_framing_sequential_queue_flow.py` | M | зелёный после исправления auth | Python: 135/136 в полном наборе; единственный auth-тест затем 1/1 |
| `app/tests/test_google_auth.py` | M | зелёный после исправления auth | Python: 135/136 в полном наборе; единственный auth-тест затем 1/1 |
| `app/tests/test_history_actions.py` | M | зелёный после исправления auth | Python: 135/136 в полном наборе; единственный auth-тест затем 1/1 |
| `app/tests/test_history_contract.py` | M | зелёный после исправления auth | Python: 135/136 в полном наборе; единственный auth-тест затем 1/1 |
| `app/tests/test_invite_link.cjs` | A | зелёный | Совместимый Node-контракт, остаётся в CI. |
| `app/tests/test_invited_pilot_browser.cjs` | A | skip до порции 2 | старый прямой Node/DOM-контракт; перенос в React/Vitest и повторное включение |
| `app/tests/test_invited_pilot_flow.py` | A | зелёный после исправления auth | Python: 135/136 в полном наборе; единственный auth-тест затем 1/1 |
| `app/tests/test_job_request_retry.cjs` | A | skip до порции 4 | старый прямой Node/DOM-контракт; перенос в React/Vitest и повторное включение |
| `app/tests/test_kick_limits.py` | A | зелёный после исправления auth | Python: 135/136 в полном наборе; единственный auth-тест затем 1/1 |
| `app/tests/test_kick_source.py` | M | зелёный после исправления auth | Python: 135/136 в полном наборе; единственный auth-тест затем 1/1 |
| `app/tests/test_lazy_silences.py` | M | зелёный после исправления auth | Python: 135/136 в полном наборе; единственный auth-тест затем 1/1 |
| `app/tests/test_local_ml_output.py` | M | зелёный после исправления auth | Python: 135/136 в полном наборе; единственный auth-тест затем 1/1 |
| `app/tests/test_media_timing.py` | M | зелёный после исправления auth | Python: 135/136 в полном наборе; единственный auth-тест затем 1/1 |
| `app/tests/test_migrations.py` | M | зелёный после исправления auth | Python: 135/136 в полном наборе; единственный auth-тест затем 1/1 |
| `app/tests/test_music_pilot_gate.py` | A | зелёный после исправления auth | Python: 135/136 в полном наборе; единственный auth-тест затем 1/1 |
| `app/tests/test_observability.py` | M | зелёный после исправления auth | Python: 135/136 в полном наборе; единственный auth-тест затем 1/1 |
| `app/tests/test_ollama_health_cache.py` | A | зелёный после исправления auth | Python: 135/136 в полном наборе; единственный auth-тест затем 1/1 |
| `app/tests/test_pilot_feedback.py` | A | зелёный после исправления auth | Python: 135/136 в полном наборе; единственный auth-тест затем 1/1 |
| `app/tests/test_pilot_settings.py` | A | зелёный после исправления auth | Python: 135/136 в полном наборе; единственный auth-тест затем 1/1 |
| `app/tests/test_prefetch.py` | M | зелёный после исправления auth | Python: 135/136 в полном наборе; единственный auth-тест затем 1/1 |
| `app/tests/test_prod_secrets.py` | A | зелёный после исправления auth | Python: 135/136 в полном наборе; единственный auth-тест затем 1/1 |
| `app/tests/test_publication_postgres.py` | A | зелёный после исправления auth | Python: 135/136 в полном наборе; единственный auth-тест затем 1/1 |
| `app/tests/test_queue.py` | M | зелёный после исправления auth | Python: 135/136 в полном наборе; единственный auth-тест затем 1/1 |
| `app/tests/test_quota.py` | M | зелёный после исправления auth | Python: 135/136 в полном наборе; единственный auth-тест затем 1/1 |
| `app/tests/test_redis_aof_compaction.py` | A | зелёный после исправления auth | Python: 135/136 в полном наборе; единственный auth-тест затем 1/1 |
| `app/tests/test_redis_recovery.py` | A | зелёный после исправления auth | Python: 135/136 в полном наборе; единственный auth-тест затем 1/1 |
| `app/tests/test_render_error_redaction.py` | A | зелёный после исправления auth | Python: 135/136 в полном наборе; единственный auth-тест затем 1/1 |
| `app/tests/test_render_polling.cjs` | A | заменён в порции 3 | Шесть P-сценариев перенесены в `shared/api/renderPolling.test.ts`; старый тест и `frontend/src/renderPolling.js` удалены. |
| `app/tests/test_render_request_retry.cjs` | A | skip до порции 3 | старый прямой Node/DOM-контракт; перенос в React/Vitest и повторное включение |
| `app/tests/test_render_update_cleanup.py` | A | зелёный после исправления auth | Python: 135/136 в полном наборе; единственный auth-тест затем 1/1 |
| `app/tests/test_rerender_framing_api.py` | M | зелёный после исправления auth | Python: 135/136 в полном наборе; единственный auth-тест затем 1/1 |
| `app/tests/test_rerender_timeout.py` | A | зелёный после исправления auth | Python: 135/136 в полном наборе; единственный auth-тест затем 1/1 |
| `app/tests/test_rerender_title_api.py` | M | зелёный после исправления auth | Python: 135/136 в полном наборе; единственный auth-тест затем 1/1 |
| `app/tests/test_restore_check.py` | A | зелёный после исправления auth | Python: 135/136 в полном наборе; единственный auth-тест затем 1/1 |
| `app/tests/test_retry_run.cjs` | A | зелёный | Совместимый Node-контракт, остаётся в CI; React-сценарий в порции 4. |
| `app/tests/test_scan_concurrency.py` | M | зелёный после исправления auth | Python: 135/136 в полном наборе; единственный auth-тест затем 1/1 |
| `app/tests/test_security.py` | M | зелёный после исправления auth | Python: 135/136 в полном наборе; единственный auth-тест затем 1/1 |
| `app/tests/test_source_preview.py` | A | зелёный после исправления auth | Python: 135/136 в полном наборе; единственный auth-тест затем 1/1 |
| `app/tests/test_storage.py` | M | зелёный после исправления auth | Python: 135/136 в полном наборе; единственный auth-тест затем 1/1 |
| `app/tests/test_storage_lifecycle.py` | A | зелёный после исправления auth | Python: 135/136 в полном наборе; единственный auth-тест затем 1/1 |
| `app/tests/test_storage_readiness.py` | A | зелёный после исправления auth | Python: 135/136 в полном наборе; единственный auth-тест затем 1/1 |
| `app/tests/test_subtitle_cache.cjs` | A | зелёный | Совместимый Node-контракт, остаётся в CI; адаптер субтитров в порции 5. |
| `app/tests/test_subtitle_composite_ui.cjs` | A | skip до порции 5 | старый прямой Node/DOM-контракт; перенос в React/Vitest и повторное включение |
| `app/tests/test_subtitle_fallback_ui.cjs` | A | skip до порции 5 | старый прямой Node/DOM-контракт; перенос в React/Vitest и повторное включение |
| `app/tests/test_subtitles.py` | M | зелёный после исправления auth | Python: 135/136 в полном наборе; единственный auth-тест затем 1/1 |
| `app/tests/test_subtitles_post_render.py` | M | зелёный после исправления auth | Python: 135/136 в полном наборе; единственный auth-тест затем 1/1 |
| `app/tests/test_title_engine.py` | M | зелёный после исправления auth | Python: 135/136 в полном наборе; единственный auth-тест затем 1/1 |
| `app/tests/test_title_probe_lifecycle.py` | A | зелёный после исправления auth | Python: 135/136 в полном наборе; единственный auth-тест затем 1/1 |
| `app/tests/test_twitch_cancellation.py` | A | зелёный после исправления auth | Python: 135/136 в полном наборе; единственный auth-тест затем 1/1 |
| `app/tests/test_upload_failure.py` | A | зелёный после исправления auth | Python: 135/136 в полном наборе; единственный auth-тест затем 1/1 |
| `app/tests/test_user_job_log.py` | A | зелёный после исправления auth | Python: 135/136 в полном наборе; единственный auth-тест затем 1/1 |
| `app/tests/test_version_strip.py` | M | зелёный после исправления auth | Python: 135/136 в полном наборе; единственный auth-тест затем 1/1 |
| `app/tests/test_vertical_cancellation.py` | A | зелёный после исправления auth | Python: 135/136 в полном наборе; единственный auth-тест затем 1/1 |
| `app/tests/test_worker_cancel_lease.py` | A | зелёный после исправления auth | Python: 135/136 в полном наборе; единственный auth-тест затем 1/1 |
| `app/tests/test_youtube_analyzer.py` | M | зелёный после исправления auth | Python: 135/136 в полном наборе; единственный auth-тест затем 1/1 |
| `app/tests/test_youtube_subprocess_cancellation.py` | A | зелёный после исправления auth | Python: 135/136 в полном наборе; единственный auth-тест затем 1/1 |
| `frontend/tests/auth-mutation-order.test.js` | A | зелёный | 4/4 общих Node-проверки, остаются в CI |
| `frontend/tests/download.test.js` | A | skip до порции 5 | старый прямой Node/DOM-контракт; перенос в React/Vitest и повторное включение |
| `frontend/tests/expired-media-refresh.test.js` | A | skip до порции 5 | старый прямой Node/DOM-контракт; перенос в React/Vitest и повторное включение |
| `frontend/tests/render-retry.test.js` | A | skip до порции 3 | старый прямой Node/DOM-контракт; перенос в React/Vitest и повторное включение |
| `frontend/tests/render-session-expiry.test.js` | A | зелёный | 4/4 общих Node-проверки, остаются в CI |

### Старые Node-контракты и путь замены

| P test | Причина на интеграционной ветке | Порция и поведенческая замена |
|---|---|---|
| `frontend/tests/render-retry.test.js` | Прямой Node-импорт JS-моста `jobRequests.js` не загружает TypeScript-модуль. | 3: `frontend/src/shared/api/renderRequest.test.ts`, `frontend/src/shared/api/jobs.test.ts` и браузерная проверка повторного рендера. |
| `frontend/tests/download.test.js` | Старое событие `peakclip:need-account` не является контрактом нового экспортного адаптера. | 5: `frontend/src/download.test.ts`, `app/tests/test_export_browser.cjs`; добавить 401 и отказ подписанной ссылки. |
| `frontend/tests/expired-media-refresh.test.js` | P тестирует старую однократную защиту обновления URL, которой нет в M. | 5: `frontend/src/shared/api/clipUrls.test.ts` и браузерное обновление истёкшей ссылки после временного отказа. |
| `app/tests/test_account_ui.cjs` | 34 сценария проходят; два P-сценария старого входа/польских текстов помечены `skip` прямо в файле. | 2: вернуть оба после проверки React-формы и `AccountChip`; остальные продолжают работать в CI. |
| `app/tests/test_job_request_retry.cjs` | Прямой Node-импорт старого моста и старое место логики запуска. | 4: `frontend/src/shared/api/jobs.test.ts`, `frontend/src/features/run/startRun.test.ts`, браузерный запуск после потерянного ответа. |
| `app/tests/test_render_request_retry.cjs` | Старый модульный контракт рендера. | 3: `frontend/src/shared/api/renderRequest.test.ts` и браузерное повторение после 202/потерянного ответа. |
| `app/tests/test_render_polling.cjs` | Проверял P `frontend/src/renderPolling.js`, тогда как React использует TypeScript-модуль. | 3: перенесён в `frontend/src/shared/api/renderPolling.test.ts`; старый Node-тест и JS-дубль удалены, `test_clip_editor_browser.cjs` проверяет переход queued → running → done. |
| `app/tests/test_subtitle_composite_ui.cjs` | Извлекает функции из старого `legacy.js`. | 5: `frontend/src/features/clip-editor/subtitlePreview.test.ts`, `app/tests/test_clip_editor_browser.cjs`; добавить составной кадр и fallback. |
| `app/tests/test_subtitle_fallback_ui.cjs` | Зовёт удалённый `showSubtitleFallback` из старого `legacy.js`. | 5: `frontend/src/features/clip-editor/subtitlePreview.test.ts` и браузерные случаи pause/seek/play с fallback. |

Несовместимые Node-гейты CI сознательно отключены и не считаются пройденными. После переноса опроса рендера восемь совместимых P/M `.cjs` остаются обязательными (62/62, без skip); его шесть контрактов теперь в Vitest. Полный M браузерный набор обязателен через `npm run test:browser`. Остальные P-тесты остаются в дереве, общий app Node-гейт включается по файлам после проверки в порциях 2–5. Серверные Python-тесты остаются обязательными.

## Проверки этой порции

| Проверка | Результат | Уточнение |
|---|---:|---|
| Alembic `upgrade head` | 1 голова, 21 таблица | Отдельная БД `peakclip_integration`; общая `peakclip` не менялась. |
| Python `tests/run_all.py --python-only` | 135/136 | Docker, Redis DB 15; единственный сбой — повторно использованный email в возвращённом M тесте сброса пароля. После уникального email тест `test_auth.py` повторён 1/1; полный набор после этой правки не запускался. |
| Typecheck / lint / build | 0 ошибок / 0 ошибок / успешно | У lint остались предупреждения; сборка сообщает о чанке >500 КБ. |
| Vitest | 863/863 | 121 файл. |
| compare:legacy `--slice all --mutations` | 162013/0, 95/95 | После возврата `quotaForm.js` к M. |
| M `npm run test:browser` | 93/93 | API харнес явно отвечает `{job:null}` для нового баннера. |
| P frontend `npm run test:legacy-node` | 4/7 | Три несовместимых контракта названы выше; четыре совместимых проверки включены в CI отдельно. |
| P app `node --test tests/test_*.cjs` | 159/193; 16 fail; 18 skip | До шести русских переводов: соответствующий тест затем прошёл 1/1. Оставшиеся 15 падений относятся к старому account/job/render/subtitle коду. Явный CI-набор девяти файлов после двух адресных skip — 67 pass, 2 skip. |
| Production Compose `config --quiet` | успешно | Временная `.env.prod` скопирована из примера и удалена после проверки. |

Неразрешённые клиентские сценарии остаются задачами порций 2–6; эта merge-ревизия не является релизной. Перед `main` требуется staging с копией реальных данных M и проверка W01 публикации, переключения формы и доступа к файлам.

## Порция 2: аккаунт и сессии (P03/P14)

Здесь клиентские изменения P сверяются с уже объединённым React-кодом. Старую форму `legacy.js` не изменяем; её уход запланирован на порцию 4. Первые два контракта ниже подтверждены браузерным сценарием P после исправления его перехвата Vite-модулей.

| P SHA | Поведение P | Где в M/React | Проверка |
|---|---|---|---|
| `976d025` | Запоминание входа задаёт срок cookie; неуспешный выход сохраняет сессию и даёт повтор. | `app/auth/sessions.py:40-49,106-111`, `app/api/routers/auth.py:227-234`; React: `frontend/src/useAccount.js:205-218`, `frontend/src/components/auth/AccountChip.jsx:183-199`. Старый обработчик `legacy.js` не переносим в уходящую форму. | `app/tests/test_auth.py:375-445`; `app/tests/test_auth_response_order.cjs` проверяет оба значения remember и повтор выхода после 503. |
| `451057b` | Ответы старого задания после смены аккаунта не остаются в форме и шапке. | `frontend/src/features/run/runStore.ts:131-154,174-182` повышает общий epoch; `frontend/src/features/run/useRunController.ts` проверяет epoch при восстановлении и запуске. Защита P в старом `legacy.js` не вошла в слияние; форма по умолчанию остаётся уязвимой до переключения на React в порции 4 (Validation boundary). | `frontend/src/features/run/runStore.test.ts:174-239`; `app/tests/test_run_form_browser.cjs:320-358,639-691` проверяют React. |
| `52235c8` | Профиль снимает состояние прежнего аккаунта; readiness проверяет запись в хранилище. | `frontend/src/pages/ProfilePage.jsx:33-38,68-70`; `app/blobs/__init__.py:177,272-346`; `app/tests/test_storage_readiness.py:64-220`. | Браузерный сценарий истории другого аккаунта в `test_invited_pilot_browser.cjs`; серверный `test_storage_readiness.py` из P сохранён. |
| `6c5fca6` | Сбой сети не выдаёт историю за пустую; 401 обновляет аккаунт; повтор загружает историю. | `frontend/src/pages/ProfilePage.jsx:71-90,359-374`; переводы `frontend/public/i18n.js`. | Браузерный сценарий `profile history shows retry on load failure and signs out after a 401` в CI. |
| `205d5cb` | Поздний ответ той же сессии не затирает свежие историю, объём и квоту. | `frontend/src/pages/ProfilePage.jsx:68-70,72-98,118-125`. | Браузерный сценарий `profile ignores an older same-account history response` в CI; после очистки сверяет число в текущей React-разметке. |
| `25dbace` | Восстановление аккаунта и история не принимают устаревший ответ; проверка сохранности данных в хранилище усилена. | `frontend/src/accountLoader.js:20-67,98`; `frontend/src/pages/ProfilePage.jsx:72-98`; `app/blobs/__init__.py:272-346`. | `app/tests/test_account_loader.cjs` 4/4; `app/tests/test_backup_copy.py`, `app/tests/test_storage_readiness.py` сохранены. |
| `df80f68` | Активная сессия продлевается в БД без перевыдачи cookie поверх новой сессии. | `app/auth/sessions.py:68-79`, `app/api/deps.py`; клиентских изменений нет. | `app/tests/test_auth.py:397-445` сохранён после слияния. |
| `892d02b` | Изменения сессии из двух форм выполняются последовательно; старый ответ не выигрывает. | `frontend/src/authMutationQueue.js:1`, `frontend/src/useAccount.js:175-198` | `frontend/tests/auth-mutation-order.test.js` 2/2; `app/tests/test_auth_response_order.cjs` 1/1. |
| `8316c03` | Вкладки замечают смену cookie через `storage` и повторную проверку при фокусе. | `frontend/src/useAccount.js:23-67` | `app/tests/test_auth_response_order.cjs` 1/1, в CI. |
| `8d18bdc` | Истёкший файл не получает кнопку из одного clip ID; входы из разных вкладок сериализуются. | `frontend/src/pages/profile/ClipHistoryTab.jsx:17-19,119-130`; `frontend/src/authMutationQueue.js`; `frontend/src/useAccount.js:45-67`. | Браузерные `profile history shows retry...` и `test_auth_response_order.cjs` в CI. |

Три профильных P-сценария включены выборочно: остальная часть `test_invited_pilot_browser.cjs` ещё ожидает старую форму запуска и относится к порции 4. Две прежние пометки `skip` в `test_account_ui.cjs` сняты: локализация выполняется как проверка переводов, а `remember` и повтор выхода проверяются через настоящий React UI и ответы API в `test_auth_response_order.cjs`.

Проверка чувствительности: если убрать `runsRequestRef`-guard у успешного ответа `loadRuns`, сценарий `profile ignores an older same-account history response` падает на появлении старой записи. Если насильно отправлять `remember: true`, `test_auth_response_order.cjs` падает на ожидаемом `false`. Обе временные поломки удалены, исходники восстановлены.

| Проверка порции 2 | Результат |
|---|---:|
| Typecheck, lint, build | 0 ошибок, 0 ошибок, успешно |
| Vitest | 863/863 |
| compare:legacy `--slice all --mutations` | 162013/0, 95/95 |
| M `npm run test:browser` | 93/93 |
| P `test_auth_response_order.cjs` | 1/1 |
| P профильные сценарии `test_invited_pilot_browser.cjs` | 3/3 |
| Явный app Node-набор CI | 68/68, 0 skip |
| Явный frontend Node-набор CI | 4/4 |

Серверный код в порции 2 не менялся: серверные тесты `test_auth.py`, `test_storage_readiness.py` и `test_backup_copy.py` уже включены в Python-набор порции 1. Эта порция усилила клиентский CI и журнал, не создавая параллельного механизма к `accountEpoch` и `editTicket`.

## Порция 3: рендер (P06/P07/M04)

Перенос ведём небольшими срезами. Первым обновлён `shared/api/renderPolling.ts`: P-контракт переходов статуса, временной недоступности Redis и потерянного результата принятого рендера. До изменения три новых Vitest-теста падали на этих случаях; после изменения модульные проверки зелёные. Затем статусы подключены к карточке кадрирования и названию; браузерный сценарий кадра был красным до переноса и зелёным после. P `renderPolling.js` и его Node-тест удалены после переноса шести контрактов в Vitest.

| P SHA | Поведение P | Где в M/React | Проверка |
|---|---|---|---|
| `bbb7a65` | После 503 `render_queue_unavailable` опрос ждёт 30 с, не теряет принятый рендер и после пяти отказов возвращает retryable busy. | `frontend/src/shared/api/renderPolling.ts` | `renderPolling.test.ts`: backoff, переход `unavailable → done`, пять 503. Красный на прежнем модуле. |
| `a25cfdc` | 404 при опросе уже принятого рендера обозначает потерянный результат, который можно повторить тем же ключом. | `frontend/src/shared/api/renderPolling.ts` | `renderPolling.test.ts`: `render_result_unavailable`, `status=404`, `errorType=busy`, `renderTerminal=false`. Красный на прежнем модуле. |
| `fcdbce7` | Принятый рендер показывает ожидание GPU, переход в ffmpeg и не объявляет работу раньше времени. | `frontend/src/features/clip-editor/frameRender.ts`, `frontend/src/legacy.js` (тонкий адаптер статуса для названия). | `app/tests/test_clip_editor_browser.cjs`: queued → running → done, красный на прежнем UI и зелёный после переноса; `frameRender.test.ts`. |
| `5cbdf3e` | Временный отказ очереди объясняется человеку; поздний результат не подменяется общим HTTP 404. | `frontend/src/features/clip-editor/frameRender.ts`, `frontend/src/legacy.js:burnErrorText` | `frameRender.test.ts`: unavailable в текущей карточке и локализованный потерянный результат; `renderPolling.test.ts`. |
| `bfcecb3` | Рендер получает ключ повтора по телу и аккаунту; при потерянном ответе ключ живёт, а POST ограничен по времени. | Сервер `app/jobs/render_requests.py`, `app/jobs/queue.py` уже в слиянии; клиент `frontend/src/shared/storage/renderAttempt.ts`, `frontend/src/shared/api/renderRequest.ts` теперь ограничивает определение аккаунта (8 с), POST и чтение ответа (30 с). | `renderAttempt.test.ts`, `renderRequest.test.ts`: красные ожидания при зависшем POST и `/auth/me` на прежнем модуле, зелёные после; тест чтения 202 тоже сохраняет ключ. |
| `d488226` | Повтор после сбоя принятого рендера сохраняет прежний ключ, терминальная ошибка освобождает его. | Серверная обработка в `app/jobs/queue.py` уже в слиянии; клиент `frontend/src/shared/api/renderPolling.ts`, `renderRequest.ts`. | `renderPolling.test.ts` проверяет `retryable` и `renderTerminal`; `renderRequest.test.ts` проверяет очистку только после терминального результата. |
| `f700f85` | Отказ очереди возвращает часовой лимит рендера; возврат по истёкшему ключу не создаёт отрицательный счётчик. | Сервер в слиянии: `app/auth/ratelimit.py:93`, `app/api/routers/public.py:1542`. Клиентских изменений в P SHA нет. | `app/tests/test_queue.py:919`, `test_rerender_framing_api.py:205`. |
| `e45a07b` | Пакет заголовков ограничен абсолютным пределом схемы и тарифным пределом до постановки в очередь. | Сервер в слиянии: `app/api/schemas.py:231`, `app/jobs/quota.py:237`, `app/api/routers/public.py:1669`. Клиентских изменений в P SHA нет. | `app/tests/test_queue.py:478-490`: 422 и 402 `plan_clips`. |
| `7a8ce33` | После сбоя Redis при постановке задания сервер снимает его активное состояние; уже принятое воркером задание сохраняет. | Сервер в слиянии: `app/jobs/service.py:176`, `app/jobs/runner.py:372`. Клиентских изменений в P SHA нет. | `app/tests/test_queue.py:1269-1305`: сбой постановки и потерянный ответ после принятия. |
| `5373747` | Терминальные FAILED/STOPPED/CANCELED в RQ освобождают удержание файла при опросе. | Сервер в слиянии: `app/jobs/queue.py:433`, `app/jobs/render_requests.py:109`. Клиентских изменений в P SHA нет. | `app/tests/test_queue.py:663-710`: все три статуса и следующий рендер. |
| `5947092` | Название для прожига ограничено 200 символами уже в поле ввода, как в серверной схеме. | `frontend/src/features/clip-editor/ClipHeader.jsx` (`maxLength={200}`); сервер `app/api/schemas.py:209` уже в слиянии. | `ClipHeader.test.tsx`: на прежнем компоненте `maxlength` отсутствует, после переноса равно 200; сервер `test_rerender_title_api.py:24`. |
| `d90dcd7` | Потерянная в Redis задача освобождает минуты и показывает человеку понятную причину через `error_code=queue_lost`. | Сервер в слиянии: `app/jobs/sweeper.py`, `app/api/routers/public.py:917`; клиент `frontend/src/features/run/StatusPanel.tsx`. Ветка `applyJobState` в `legacy.js` уйдёт вместе со старой формой в порции 4, поэтому отдельный тест для неё не добавляем. | `app/tests/test_queue.py:1480-1507` проверяет сервер и повтор; `StatusPanel.test.tsx` был красным на `QueueLost`, после переноса показывает перевод. |
| `65ca18b` | Своя ожидающая перерисовка получает отдельный отказ `render_already_queued`, отличимый от общей заполненной очереди. | Сервер в слиянии: `app/jobs/queue.py:221`, `app/api/routers/public.py:1553`; клиент `frameRender.ts`, `legacy.js` использует уже включённый ключ `js_render_already_queued`. | `app/tests/test_queue.py:974`; `frameRender.test.ts` был красным на кодовом тексте ответа, после переноса показывает отдельный перевод; `legacy.burnErrors.test.ts` проверяет путь прожига названия. |
| `9bc7dbb` | При сбое Redis приём рендера закрыт с `render_queue_unavailable`; UI объясняет временный отказ. | Сервер в слиянии: `app/api/routers/public.py:1561`, `app/jobs/queue.py:248`; клиент `frameRender.ts`, `legacy.js` использует уже включённый ключ `js_render_queue_unavailable`. | `app/tests/test_redis_recovery.py`, `test_queue.py:879`; `frameRender.test.ts` покрывает отказ при приёме, отдельно от сбоя при опросе; `legacy.burnErrors.test.ts` проверяет путь названия. |
| `815003f` | Сервер сохраняет receipt дорезки и повторяет его по ключу; при потерянном ответе клиент повторяет ровно те же путь и тело с тем же ключом, не дублируя уже увиденные `ops`. | Сервер `app/jobs/extend.py:131-140`, `app/api/routers/public.py:629` уже в слиянии; клиент `frontend/src/shared/storage/clipOpsAttempt.ts`, `frontend/src/shared/api/clipOps.ts`, тонкий адаптер `frontend/src/legacy.js:5863`. Сброс пароля из этого же SHA — порция 5 (G19). | `app/tests/test_extend.py:450-504`; `clipOps.test.ts` был красным без ключа и проверяет replay после потери ответа, очистку после 401/4xx/202 и сохранение после 5xx; `legacy.clips.test.ts` был красным на дубле операции и откате её состояния. |

## Порция 4: форма запуска (P01/P02/P04/P05, W01)

Порцию ведёт Claude в ветке `integrate/portion4-claude` от `77af982`: недельный лимит Codex кончился, владелец 2026-10-29 поручил реализацию Claude; Codex разбирает эти коммиты после 2026-11-04. Старую форму не дорабатываем: P-поведение переносится только в React-форму, которая в конце порции становится формой по умолчанию. Каждая строка — тест, красный до переноса, и поломка, которую он ловит.

| P SHA | Поведение P | Где в M/React | Проверка |
|---|---|---|---|
| `1a66b8c` (клиент) | Публикация W01: нарезка ползёт к 98%, `publishing` держит 98–99% до окончательного статуса, шаги до публикации пройдены. | `frontend/src/features/run/progress.ts` (`PUBLICATION_STAGE_SPAN`, `publicationProgress`, параметр `spans` у `stepEnd`/`barUpdate`), `StatusPanel.tsx` (`publishingStep`). Старая форма и срез 7 сверки читают прежнюю `STAGE_SPAN`. | `StatusPanel.test.tsx`: 99% при `percent: 100`, 98% у восстановленного задания без прогресса, ползание к 98%, `cutting` = done во время публикации (до переноса красные: 100%, `cutting` без done). Поломки: без `spans`, без зажима, `state.percent` вместо прогресса публикации — пойманы. `progress.test.ts`; `compare --slice 7 --mutations`: 0 расхождений, 13/13. |
| `815f495`, `309272a` | Запуск, опрос задания и поиск активного ограничены по времени (30 с запуск; 8 с GET), срок охватывает чтение тела; в полёте не больше одного опроса. | Запуск: `shared/api/jobs.ts` (`LAUNCH_TIMEOUT_MS`, `underDeadline`) и `startRun.ts` — уже в M. Добавлено: `READ_TIMEOUT_MS` в `jobs.ts`; `runStore.ts` `browserDeps` (опрос и поиск), `startRun.ts` (проверка активного после потерянного ответа). Один GET в полёте — `JobWatch.busy`, уже в M. | `runStore.test.ts`: зависший GET задания и активного кончается `timeout` через 8 с; `startRun.test.ts`: зависшая проверка после потерянного ответа даёт `uncertain` через 8 с. Поломки (срок убран у каждого из трёх вызовов) пойманы. |
| `444bb24` | Потерянный ответ на запуск: сначала найти активное задание, ключ повтора сохраняется, форма не запускает второе. | `startRun.ts` (`lost` → `recover` → `existing`/`uncertain`), `jobs.ts` (ключ живёт до ответа с `job_id`) — уже в M. | `startRun.test.ts`, `jobs.test.ts` (сценарии потерянного ответа). |
| `dc9e16c`, `feaa8bb` | Баннер идущей задачи на всех страницах: очередь/обработка, название, процент; «Задача завершилась» со ссылкой в историю; профиль перечитывает историю; 401 прячет баннер. | `frontend/src/components/ActiveJobNotice.jsx` читает `RunStore` (`useRunStore`) вместо своего опроса `GET /api/account/active-job` каждые 5 с — второй опрос рядом с шапкой убран. `runStore.ts`: `title` (из описания задания и снимка) и `ended` (конец прогона увиден: `finish()` или «идущего нет» после активного; отказ 401 концом не считается; новая эпоха аккаунта сбрасывает). Отличие от P: в простое без активного задания вкладка узнаёт о задании из другой вкладки при подписке и возвращении на неё (правило шапки M), а не каждые 5 с; процент вне главной известен, только когда его прислал опрос. `refreshAccount()` при 401 не зовётся: сессию ведёт `useAccount`. Восстановление формы после возврата на вкладку (`resumeActiveJob`) — `useRunController` + `RunStore.recover`, уже в M. | `ActiveJobNotice.test.tsx` (на P-баннере 3 из 4 красные: свой fetch, нет `publishing`, нет `ended`); `runStore.test.ts`: конец по «идущего нет», не по 401; конец наблюдаемого; сброс эпохой. Поломки (401 как конец, `finish` без `ended`, без `title`) пойманы. P-сценарий баннера в `test_invited_pilot_browser.cjs` — в конце порции вместе с остальными сценариями формы. |
| `f52b3c1` (клиент формы) | «Повторить с этими настройками» из истории: `/?retryRun=<id>` заполняет форму сохранёнными `retry_params` законченного прогона, ничего не отправляет, убирает параметр из адреса и снимает метку прогона; идущее задание важнее; 401 — вход и повтор после него; иначе — объяснение. История и ссылка (`HistoryRun.jsx`) — уже в слиянии. | `frontend/src/features/run/retryForm.ts` (чистое отображение `retry_params` → `RunFormState`: режим, числа, метод и двойная нарезка, качество, кадр, разрешение, старт, озвучка, пул в пределах метода), `useRetryRestore.ts` (порядок: `RunStore.recover` → `GET /api/jobs/{id}` со сроком 8 с; эпоха аккаунта — новая попытка, поздний ответ прошлой эпохи не применяется), `RunForm.tsx` (платформа через `usePlatform`, без сброса восстановленной озвучки; сообщение `hist_retry_ready`/`hist_retry_unavailable`). | `retryForm.test.ts` (8), `useRetryRestore.test.ts` (8). Поломки: без приоритета идущего, без снятия метки, без очистки адреса, без проверки эпохи, без запроса входа, без проверки законченного статуса, пул вне пределов, режим без правила P, `local_ml` вместо одиночного метода, без озвучки, пустые числа затирают поля — все пойманы. Связка с `RunForm`: `test_run_form_browser.cjs` «P f52b3c1: «Повторить» из истории заполняет форму по умолчанию и запускает те же настройки» — YouTube, последовательный режим, старт 01:02:03, озвучка `en`; адрес без `retryRun`, до нажатия POST нет, тело запуска совпадает с `retry_params`. Поломки «эффект платформы стирает озвучку» и «платформа страницы не следует за формой» пойманы. |
| `e929ede`, `ade7c18`, `542d7c5`, `058f3c1`, `ccb026e` | Пауза оператора и сбой здоровья: кнопка закрыта, причина видна над формой и под кнопкой; ответ без `pilotPaused` запуск не подтверждает; перепроверка каждые 30 с и при возврате на вкладку открывает запуск без перезагрузки; отказ `pilot_paused` при запуске закрывает форму; тексты отказов очереди. | Перепроверка и блокировка — `healthStore.ts`/`canStart`, уже в M. Добавлено: `healthStore.ts` — ответ без `pilotPaused` = `unconfirmed` (данные сохраняются, чтобы флаги `auth`/`lab`/`google` в `useLab.js` не пропадали); `healthNotice.ts` (пауза, недостающие инструменты, общий сбой); `useRunController.ts` — `healthNote`, отказ `pilot_paused` → `healthStore.refresh()`; `RunForm.tsx` — `#healthBanner` и причина в `#startError`. Тексты `queue_full`/`queue_unavailable` при запуске — `startFailure.ts`, уже в M. `058f3c1` (`startRequestInFlight`): кнопку во время запуска держит `sending` в `canStart`, уже в M. Тестовая обвязка: `harness.cjs` отдаёт снятому health M `pilotPaused: false`, как слитый сервер. | `healthStore.test.ts`, `healthNotice.test.ts` (6); `test_run_form_browser.cjs` «восстанавливает запуск после сбоя health» — причина в баннере и у кнопки на 503 и паузе, обе исчезают после восстановления; «production-отказы» — после `pilot_paused` health перечитан. Поломки: без строгости, строгость без флагов (6 красных в `ProfilePage.stop.test.tsx` и store), без причины у кнопки, без баннера, без перепроверки после отказа — пойманы. |
| `d287925` | Временный сбой опроса не завершает прогон: последний прогресс остаётся, видна пометка «нет связи», первый удачный ответ её снимает. | `JobWatch` (после трёх сбоев `offline`, опрос продолжается) и `StatusPanel` (`err_poll_offline`) — уже в M. | `jobWatch.test.ts`; `test_run_form_browser.cjs` «переживает сбои опроса, 401 и 404» (обе формы). |
| `22ed99d` | Ошибка хранилища после части клипов не прячет сохранённые клипы. | `resultsPort.settle` → `legacy.js` `resultSettle` рисует клипы при любом окончательном статусе, в том числе `error`; сервер в слиянии. | `test_run_form_browser.cjs` «P 22ed99d: показывает уже сохранённые клипы упавшего прогона» (новый; поломка «при error клипы не рисуются» поймана), «держит publishing активным и показывает частичный итог». |
| `68e62f2` | Отмена принята только при `{ok: true}`; иначе кнопка снова доступна и видна причина. | `cancelJob(..., { strict: true })` в `useRunController.cancel`, `err_cancel_failed` в `StatusPanel` — уже в M; профиль (`ProfilePage.jsx`, `ClipHistoryTab.jsx`) — в слиянии. | `jobs.test.ts` (strict), `test_run_form_browser.cjs` «сохраняет клип после отказа и принятой отмены», `ProfilePage.stop.test.tsx`. |
| `bf038c2`, `b732e9c` | Предпросмотр источника: отдельные тексты для 429/503/неподтверждённой почты, кнопка повтора, повтор после Retry-After. | `shared/api/sourceInfo.ts`, `useSourceInfo.ts`, `YoutubePreview.tsx` — уже в M; ограничение одновременных предпросмотров — сервер в слиянии. Отличие от P: кнопка «Повторить» доступна сразу (явный повтор), автоматический повтор ждёт Retry-After. | `useSourceInfo.test.tsx` (429 ждёт срок, явный повтор, ответ прошлого аккаунта). |
| `2e51e0d`, `2226e9f`, `9e1e06a`, `8c9fe95`, `6f23843`, `efba0a3`, `b11930e`, `09461f8`, `b0fdca5`, `381503e`, `bbb5a6a`, `386975c`, `a06f9d8` | Серверные: ключ запуска хранится с заданием; восстановление зависших заданий без запроса; пустой прогон — ошибка; отмена сериализована с приёмом воркером; отмена и квота; сердцебиение при сбое БД; режим без Redis; миграция receipt; ограничения предпросмотра VOD/YouTube/субтитров; порты URL; Light-ASD и пробник названия с отменой. Клиентских изменений нет. | Сервер в слиянии. Построчная сверка 2026-10-29: каждая строка ≥25 символов, добавленная этими SHA и живая в `1a66b8c`, есть в `integrate/portion4-claude`; не найдено ни одной. | `app/tests/test_queue.py`, `test_cleanup_no_clips.py`, `test_cancel_encoding.py`, `test_quota.py`, `test_security.py`, `test_youtube_analyzer.py`, `test_youtube_subprocess_cancellation.py`, `test_asd_process_lifecycle.py`, `test_title_probe_lifecycle.py` (Python-набор слияния). |
| — (решение владельца) | Форма запуска по умолчанию — React. | `frontend/src/features/run/formVersion.ts`: `DEFAULT_RUN_FORM = 'react'`; старая — только явным `?runForm=legacy` (выбор запоминается, `?runForm=default` его снимает) до удаления `legacy.js`. Браузерные сценарии редактора, экспорта, музыки и старой формы, открывавшие главную без флага, теперь явно открывают `?runForm=legacy` — проверяемое поведение то же. | `formVersion.test.ts`; `test_run_form_browser.cjs` «React-форма по умолчанию; старая только явным флагом» (испорченный флаг → React, legacy по флагу, default → React). Прогон на этом коммите: typecheck 0, Vitest 921/921, build, `compare --slice all --mutations` 162 013 / 0, 95/95, `npm run test:browser` 94/94, явный CI Node 62/62 и 4/4, `test_auth_response_order` 1/1, подмножество invited pilot 3/3. |

### Порция 4: сценарии production на форме по умолчанию

`app/tests/test_invited_pilot_browser.cjs` до порции 4 был выключен в CI (кроме трёх сценариев профиля). На форме по умолчанию 14 из 17 падали; почти все — потому что `page.route('**/api/**')` перехватывал и модули Vite `/src/shared/api/*.ts` и отдавал их как JSON (приложение не загружалось). Перехват ограничен путями `/api/` (`isApi`). Дальше каждый сценарий разобран: где разница в продукте — перенос с тестом и поломкой, где в разметке — замена селектора на элемент React с тем же смыслом.

| Сценарий / P SHA | Что было | Что сделано | Проверка |
|---|---|---|---|
| retry restore accepts Kick runs / `26a8e73` | Первый перенос шёл по `f52b3c1` (только Twitch/YouTube). | `retryForm.ts` берёт `canRetryPlatform` из `frontend/src/retryRun.js` (уже в слиянии и в CI). | `retryForm.test.ts` (Kick → highlights); P-сценарий зелёный. |
| an open paused pilot page recovers / `e929ede`, `ade7c18`, `542d7c5` | Текст паузы M вместо P; неподтверждённый ответ здоровья заменял подтверждённую паузу общим сбоем. | `js_pilot_paused` — тексты P на 7 языках; `healthStore.ts` `settle`: `unconfirmed` не вытесняет `paused`/`unavailable`. Тест: `#banner` → `#healthBanner` (`#banner` у старого кода результатов), выбор площадки после перезагрузки (кнопка запуска появляется с площадкой), `/api/jobs/active` отвечает полной формой задания. | `healthStore.test.ts`; поломка «settle без правила» ловится и модульным, и P-сценарием. |
| invited pilot can verify, launch… / `ccb026e`, `d287925`, `1a66b8c` | Отказ очереди при запуске говорил текстом M (`js_start_queue_*`), P — текстом очереди обработки. | `startFailure.ts`: `queue_full`/`queue_unavailable` → `js_render_queue_*`. Тест: `#stageText`/`#stagePct`/`#cancelBtn`/`is-offline` → `.stage-name`/`.stage-pct`/кнопка «Остановить»/строка «Нет связи с сервером» в `#status-section`. | Полный путь пилота зелёный: вход, отказы на польском, запуск, обрыв связи, публикация 99%, перезагрузка, перерисовка, удаление аккаунта. |
| run form keeps the latest quota after switching accounts | `useQuota` считал потолки тарифа, но форма их не применяла. | `ParamsCard.tsx` (`limits`: max клипов, качество выше тарифа заблокировано с пометкой), `RunForm.tsx` (пришедший тариф срезает клипы и меняет качество на лучшее доступное). Тест: выбор площадки до параметров. | `ParamsCard.test.tsx`; `test_run_form_browser.cjs` «держит потолки тарифа в полях»; поломки max/блокировки/среза/смены качества пойманы. |
| unverified invited user… YouTube preview / `b732e9c` | 403 `email_not_verified` → «Нужен доступ к этому видео», шкала предлагала ввести старт вручную; пустой ответ тарифа ронял страницу. | `sourceInfo.ts` (`detail` у `unverified`), `YoutubePreview.tsx` (`hint_seq_timeline_unverified`; в последовательном режиме — один раз, в шкале), `SeqTimeline.tsx` (`errorHint`); `useQuota.ts` — потолки только при полном `plan`. Тест: режим ищется вне `#studio`. | `formRequests.test.ts`, `useQuota.test.tsx` (красный на прежнем коде); поломки текста и подсказки пойманы P-сценарием. |
| expired session stops active-run polling / `feaa8bb` | React продолжал опрашивать с 401 каждые 1,2 с. | `runStore.ts` `signedOut` → `refreshAccount()` на первый 401 опроса или поиска; пустой аккаунт — новая эпоха: опрос встаёт, панель и баннер сбрасываются. Тест: `/api/jobs/active` отвечает полной формой; ожидание отсутствия `#status-section`. | `runStore.test.ts`; поломка «без перечитывания» поймана P-сценарием; M «переживает сбои опроса, 401 и 404» зелёный. |
| landing page clears completed clips when the account changes | Скрытый график оставлял картинку прошлого аккаунта. | `legacy.js` `resetResultsView` снимает `src` у `#plotImg`. Тест: готовность по `#react-run-shell`. | P-сценарий (красный до правки). |
| retry restore resumes for the new account… | Тест держал только `/api/account/active-job`. | Тест держит и `/api/jobs/active`. Продукт: `useRetryRestore` перезапускается с эпохой. | P-сценарий зелёный. |
| footage upload completion… / P11 | — | `skip: 'порция 5 — P11'`. | Порция 5. |
| restore and version switching… / P08 | — | `skip: 'порция 5 — P08'`. | Порция 5. |

CI: `node --test app/tests/test_invited_pilot_browser.cjs` включён целиком вместо подмножества из трёх сценариев; время задания frontend 45 минут. Локально: 17 сценариев — 15 зелёных, 2 пропущены, 128 с.

## Порция 5: редактор и медиа (P08–P12)

Ведёт Claude в `integrate/portion4-claude` (решение владельца 2026-10-29). Поведение берётся из последней версии P (`1a66b8c`), не из первого коммита; на каждое перенесённое — тест и поломка, которую он ловит.

| P SHA | Поведение P | Где в M/React | Проверка |
|---|---|---|---|
| `37301d4`, `20e58ec`, `6478259` (клиент), `fc22d09` | «Вернуть исходное видео»: видна у клипов с `restorable`; два клика; один POST; потерянный ответ сверяется с прогоном (успех — только активная v1); 409 прячет кнопку с причиной; 401 — вход и перечитанный аккаунт. | `shared/api/restoreTitle.ts` (новый, как `versionSwitch.ts`); `legacy.js` `handleRestoreTitle`, `syncRestore`, `disarmRestore`, `clipSignature` с `restorable`; кнопка в подвале `ClipCardShell.jsx`. Это шаг 7д этапа 4. | `restoreTitle.test.ts` (8), `legacy.restoreTitle.test.ts` (10), `ClipCardShell.test.tsx`; P «restore and version switching offer sign-in…» снова включён и зелёный. Поломки: без подтверждения, без 409-скрытия, без сверки, без проверки устаревшей карточки, без приоритета `restorable`, без 401 — пойманы. |
| `20e58ec` (переключение) | Потерянный ответ переключения, который сервер всё же выполнил, — «✓ Активна версия vN». | `switchCardVersion` (`note`), `VersionStrip.tsx` (`is-success`). Сверка — уже в M (`reconcileClipVersion`). | P-сценарий; поломка «без строки» поймана. |
| `fee811e`, `e929ede` | Прожиг, переключение и возврат объясняют 402 (хранение), 429, паузу пилота, мало места. | `legacy.js` `workRefusalText` (в `burnErrorText` и `switchCardVersion`). | `legacy.burnErrors.test.ts`, `legacy.versionSwitch.test.ts`, P-сценарий (429). |
| `83c7006` (сессия) | 401 в редакторе (прожиг, кадр, переключение, возврат, сверка) — вход и перечитанный аккаунт. | `legacy.js` `sessionExpired` → `renderSessionExpiry.js` P (уже в слиянии и в CI). | P-сценарий: «401 should refresh /api/auth/me»; поломка поймана. |
| `086a6c8` | Со вставкой субтитры рисуются на своём слое поверх составного кадра, даже совпадающий вшитый стиль. | `subtitleOverlay.js` (`createCanvas`, смена слоя), `subtitlePreview.ts` (вместо «видны после прожига»). | `subtitleOverlay.test.ts`, `subtitlePreview.test.ts`; P `test_subtitle_composite_ui.cjs` (старый контракт исходника) заменён этими тестами. |
| `9d3f9e4` | JASSUB не запустился — сервер рисует кадр с субтитрами на паузе, один запрос на паузу/перемотку. | `subtitleOverlay.js` `showSubtitleFallback`, `subtitlePreview.ts` (заметка «Статичный предпросмотр»). | P `test_subtitle_fallback_ui.cjs` — снова в CI; `subtitlePreview.test.ts`. |
| `af5f2b5`, `286ea85` | Кэш субтитров сбрасывается сменой аккаунта; плеер берёт чистый мастер из API. | Уже в M (`clearSubtitleTracks`; `cleanSourceUrl` → `GET /api/clips/source`, M `e085a8b`). | `test_subtitle_cache.cjs` (CI), браузерные сценарии кадра и вставки. |
| `e736932`, `5e1a19d` | Подготовка и удаление своего ролика объясняют паузу, занятые ролики, файл в обработке клипа. | `shared/workRefusal.ts` (новый; коды → тексты), `footageRequests.ts` отдаёт `detail`, `legacy.js` `prepareFootage`/`deleteFootage`, `FootageUpload.jsx`. | `legacy.footageErrors.test.ts` (7), `footageRequests.test.ts`, `FootageUpload.test.tsx`. |
| `83c7006` (загрузка) | Обрыв загрузки: «файл мог уже добавиться… безопасно выбрать тот же файл ещё раз». | `FootageUpload.jsx` `xhr.onerror`. | `FootageUpload.test.tsx`; P «footage upload completion…» снова включён и зелёный. |
| `55ecc73` | Подсказка загрузки: размер, предел своих файлов, срок хранения. | `FootageUpload.jsx`, `ConnectedFootageCatalog.jsx`, `footageCatalogController.ts`. Слитый текст содержал `{m}`/`{d}`, React подставлял только `{n}` — человек видел «до {m} своих файлов». | `FootageUpload.test.tsx`; поломка поймана. |
| `b414d15` | Протухшая ссылка медиа: после отказа API или негодной новой ссылки повтор снова разрешён. | `legacy.js` `refreshExpiredMedia` — версия P. | P `frontend/tests/expired-media-refresh.test.js` — снова в CI. |
| `3ef4da0` | Скачивание: 401 нашего API — окно входа; 401 хранилища — отказ. Карточка, заменённая во время загрузки каталога вставки, получает каталог. | `download.js` (401). Отличие от P по решению владельца (8в): отказ не открывает ссылку напрямую; P-тест приведён к этому. Каталог вставки в M хранится по ключу карточки (`footageCatalogController`), замена карточки его не теряет. | P `frontend/tests/download.test.js` — снова в CI; P «footage upload completion…». |
| `12f8a22` (клиент) | Операции с клипами объясняют `run_expired`. | `shared/api/clipRefusals.ts`; профиль (`useHistoryActions.js`) — уже в слиянии. | `clipRefusals.test.ts`. |
| `b82a5d3` (клиент) | Ссылки скачивания переживают истечение подписи. | Главная кнопка — экспорт M (`POST /download` даёт свежую ссылку при нажатии, шаг 8в). Дополнительные файлы в «деталях» — только режим разработчика, остаются прямыми. | Браузерные сценарии экспорта (`test_export_browser.cjs`). |
| `1fa66e6` (клиент) | Повтор восстановления после смены аккаунта во время ожидания. | Порция 4: `useRetryRestore` перезапускается с эпохой. | P «retry restore resumes for the new account…». |
| `f4d7a76` | Каталог музыки выключается при сборке. | Уже в M `a154548`; конфиги в слиянии. | `test_music_pilot_gate.py`; проверить флаги на staging. |
| `815003f` (сброс пароля) | После сброса — `/reset-password/complete`, токен уходит из адреса. | Уже в слиянии (`App.jsx`, `ResetPasswordPage.jsx`, плюс `refreshAccount` и `responseErrorCode` M). | — |
| `f59b7ee`, `aaa21bc`; P-добавки в удалённые `test_clip_manage_ui.cjs`, `test_footage_ui.cjs` | Тесты. | Ключ и дедупликация дорезки — порция 3 (`clipOps.test.ts`, `legacy.clips.test.ts`); чистый мастер — `e085a8b`; отказ удаления вставки — `legacy.footageErrors.test.ts` и `FootageCatalog.test.tsx` (кнопка снова доступна). | — |

Построчная сверка серверной части порции 5 (2026-10-30): каждая строка ≥25 символов, добавленная этими SHA и живая в `1a66b8c`, ищется в ветке. Вне тестов не найдено ничего, кроме комментария `b757ea1` в `public.py` — само правило (404 версий в сервисном режиме) в слиянии с переписанным комментарием в `_check_version_access`. Отсутствующие строки тестов: `test_footage_ui.cjs` (удалён в M, замены выше), `test_render_polling.cjs` (удалён в порции 3; 401 при опросе — `renderPolling.test.ts`), перехват `'**/api/**'` в `test_invited_pilot_browser.cjs` (заменён в порции 4), счётчик задач в `test_queue.py` (обновлён слиянием сценариев).

Независимый прогон Gemini на `0be78e3`: typecheck, lint, Vitest 969/969, compare 162 013/0 и 95/95, build — зелёные; браузер 94/96. Два сценария субтитров упали из-за запросов `GET /api/clips/subtitles/frame`, которых стенд не знал: под нагрузкой JASSUB не запустился, и сработал запасной кадр `9d3f9e4` — поведение верное. `frontend/tools/browser/harness.cjs` отвечает на этот путь синтетической картинкой 1×1. Воспроизведено у Claude блокировкой загрузки JASSUB: без ответа стенда оба сценария красные, с ответом — зелёные.

## Порция 6: тексты и переводы

Трёхсторонняя сверка словаря по итоговым значениям (`cc3618d` / P `1a66b8c` / M `488a679` / ветка): изменения P без изменений M в ветке все на месте; изменения M без изменений P потерялись у 5 ключей — M их удалил, слияние вернуло их из блоков P. Обе стороны по-разному изменили 12 ключей. Решения (проверяются `frontend/src/i18n.merge.test.ts`):

| Ключ | Решение | Почему |
|---|---|---|
| `js_pilot_paused` | P | Пилот видел этот текст; «готовые клипы и история доступны» — важное уточнение (порция 4). |
| `js_disk_space_low` | P | Точнее о причине: место кончилось на сервере, новые задачи недоступны. |
| `auth_invite_ph` | P | `invites_required = True`: «Если у вас есть инвайт» вводило в заблуждение. |
| `js_foot_delete_err` | P | Во вставке и фото: «файл», а не «ролик». |
| `auth_login_lede`, `auth_err_invite_required`, `auth_err_invite_mismatch`, `auth_err_invalid_input` | M | Смысл тот же, у `auth_err_invalid_input` подсказка полезнее. P-тест `test_account_ui.cjs` уже приведён к `auth_login_lede` M. |
| `set_storage_lede`, `set_clear_cache_note`, `set_clear_output_note`, `auth_forgot_note`, `set_storage_used`, `set_storage_cache`, `set_storage_free`, `set_clear_cache`, `set_clear_output` | удалены | M удалил вместе со старым экраном хранения; код их не читает (настройки M — `set_storage_lede_days`/`_service`). P-тест переведён на используемый ключ. |
| `js_start_queue_full`, `js_start_queue_unavailable`, `js_subs_note_footage` | удалены | Не используются после порций 4 и 5. |

Польский — язык пилота: в P не хватало 12 строк экспорта, M добавил ещё 6 строк React-формы; все 18 переведены. Украинский, немецкий, испанский и французский частичные с начала (`cc3618d`: не хватало 521/511/521/521 ключей, в ветке 607/597/607/607 — вместо них показывается запасной текст из кода); это отдельная задача перевода, тест следит, чтобы пробел не рос. Запасные тексты в коде приведены к решениям (`startFailure.ts`, `legacy.js`, `RunActions.tsx` `note_start` — текст P `68de93d`). Коммиты P `a0d81c7`, `0ca01de`, `b862d77`, `63bbe84`, `2812f49`, `efe62f7`, `0618ff1`, `68de93d`, `23442be` — в слиянии (построчно; P-строка теста `2812f49` заменена утверждением M). Массовая чистка ключей, на которые не ссылается код, отложена до удаления `legacy.js`: ключи множественного числа собираются динамически, поиск по тексту ненадёжен.

## Порция 7: staging на копии данных M (2026-10-30)

Отдельный проект compose `peakclip-staging` рядом с рабочим стеком (решение владельца: вариант 1). Тот же образ `peakclip-app:dev` — зависимости Python в ветке не менялись; код ветки подключён из рабочей папки Claude; фронтенд собран как для production (`VITE_MUSIC_TRENDS_ENABLED=false`). Общие Postgres, MinIO, Redis рабочего стека, но копии: база `peakclip_staging` (`pg_dump` рабочей `peakclip`: 3 409 клипов, 151 прогон, 5 человек), бакет `peakclip-staging` (`mc mirror`, 1 046 объектов, 9,8 ГиБ, списки совпадают), Redis DB 14, своя копия `output/`. Настройки пилота: `LAB=false`, `MUSIC_TRENDS=false`, `INVITES_REQUIRED=true`, без снятых лимитов. Порт 8421. Машина без NVIDIA — как и рабочий стек, всё на CPU.

| Шаг | Итог |
|---|---|
| Python-тесты сервера на ветке (база `peakclip_integration`, Redis DB 15) | 235 зелёных; `test_clip_feedback.py` падал: заготовка теста создавала клипы без `expires_at`, а правило P подписывает ссылку только живым клипам — исправлен тест (`84be166`). Файлы `.cjs` в образе без Node — гоняются на хосте. |
| Миграция копии | `f3c1a7e9b2d4` → `6d0c29aef41b`, одна голова; рабочая база осталась на `f3c1a7e9b2d4`. Все 151 прогон `retention_state = live`. |
| Сверка хранилища (`cli.py storage-audit`) | Нет недостающих файлов у 171 живого клипа; 2 363 отсутствующих объекта — только у клипов с истёкшим сроком (так и в рабочем бакете). |
| `/api/health`, `/api/ready` | Зелёные: база, Redis, оба воркера, хранилище, диск. |
| Регистрация по приглашению | Работает. Адрес в зоне `.test` сервер не принимает («опечатка в адресе») — тестовый адрес `@example.com`. |
| Запуск готового клипа Twitch | Первая попытка: `yt-dlp --force-ipv6` из настроек стека разработчика, в контейнере нет IPv6 — переменная убрана (в prod её нет). Вторая: очередь → обработка → публикация → готово за 3 мин; 5 объектов в `peakclip-staging`, у всех срок хранения; рабочий бакет не изменился (1 046). |
| Панель статуса, баннер | Шаги с «Публикацией» пройдены, «Готово», баннер «Задача завершилась». |
| Редактор | Перерисовка названия («Только вшить») — v2, «✓ Вшито в видео»; «Вернуть исходное видео» видна и возвращает v1 с прежним названием. |
| Скачивание | `POST /api/clips/{id}/download` — подписанная ссылка `peakclip-staging`, `attachment` с заданным именем, `video/mp4`, 206 на `Range`. |
| История и «Повторить» | Обе нарезки видны; «Повторить» у неудачной **восстанавливала режим «лучшие моменты» вместо «готовый клип»** — правило P знало только последовательный YouTube. Исправлено (`retryForm.ts`), на staging режим восстановлен верно. |

Не проверено Claude: старая история и клипы людей из копии под их аккаунтами (их пароли — у владельца). Владелец проверяет на http://localhost:8421 своим аккаунтом: cookie сессии общий для `localhost`, а таблица сессий скопирована.

## Ревью порций 4–7 (Claude вместо Codex, 2026-11-02)

Codex недоступен; владелец поручил ревью Claude. Это самопроверка автора
порций, поэтому каждое поведение сверялось с итоговым кодом production
(`1a66b8c`), а не с памятью о переносе. Диапазон `77af982..011c89b`:
29 коммитов, ~870 строк кода без тестов.

| Место | Итог |
|---|---|
| Форма запуска: стор, прогресс публикации 98–99 %, баннер задачи | Совпадает с P; 401 перечитывает аккаунт без цикла (новый опрос только у идущего прогона). |
| Пауза и сбой у кнопки, перепроверка здоровья | Как P: текст и вверху, и у кнопки; повтор раз в 30 с, на возврате во вкладку. |
| «Повторить с этими настройками» при идущем прогоне | Как P: ссылка ждёт, заметки нет. |
| Потолки тарифа, предпросмотр YouTube без подтверждённой почты | Совпадает с P (20 клипов и 1080p без тарифа). |
| Субтитры над вставкой, статичный кадр | Как P, вплоть до паузы видео при запасном кадре. |
| **Переключение версии и «Вернуть исходное видео» в паузе / при нехватке диска** | **Расхождение.** Сервер отвечает 503 `pilot_paused` / `disk_space_low`; модули запросов считали любой 5xx потерянным и выбрасывали код, поэтому после сверки с прогоном человек видел «HTTP 503» / общий текст сбоя. P называет причину. Исправлено: `lost` несёт `detail`, `legacy.js` передаёт его в `workRefusalText`/`burnErrorText`. Тест порции 5, закреплявший старое поведение, переписан под P. |
| Ключи перевода новых строк | Все 28 есть в ru/en/pl. |
| CI | Два устаревших комментария (про «пропуски до порции 5») исправлены. |

Проверки исправления: новые тесты красные без исправления (5), две мутации в
`legacy.js` пойманы; typecheck, oxlint без ошибок, Vitest 994/994,
`compare:legacy --slice all --mutations` 162 013 / 0 и 95/95.
