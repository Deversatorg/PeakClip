/* Мок-данные аккаунта: профиль, история клипов, пресеты, хранилище.

   Почему моки. Аккаунтов в проекте нет: ни таблицы пользователей в SQLite, ни
   /api/auth, ни эндпоинта «список прогонов». Настоящая авторизация — отдельная
   подсистема (хеширование, сессии, привязка прогонов, ужесточение CORS), и
   смешивать её с дизайном экранов означало бы делать обе работы хуже.
   Решение записано в docs/superpowers/specs/2026-09-12-account-screens-design.md.

   Значения полей повторяют настоящий контракт из app/app.py (JobRequest) и
   pipeline.run_pipeline: `status`, `reranker`, `vertical`, `subtitle_style`,
   `resolution`. Это не украшение — когда появится GET /api/runs, подключение
   станет заменой источника, а не переделкой экранов. Расхождение с контрактом
   ловит app/tests/test_account_ui.cjs: списки допустимых значений он держит у
   себя, поэтому молча разойтись не получится.

   Параметры пресетов названы так же, как поля API (snake_case) — такой пресет
   позже уйдёт в POST /api/jobs без переименований.

   Превью взяты из уже лежащих в репозитории кадров демо-роликов первого экрана:
   ни одного нового файла ради моков. */

export const DEMO_ERROR_PASSWORD = 'demo-error';

const TWITCH_THUMB = '/demo/hero-twitch.jpg';
const YOUTUBE_THUMB = '/demo/hero-youtube.jpg';

export const ACCOUNT = {
  name: 'Алексей Гаркавый',
  email: 'alex@peakclip.local',
  createdAt: '2026-07-14T09:20:00Z',
  fresh: false,
};

export const RUNS = [
  {
    runId: '2861625404-7f31a0c94e12',
    vodId: '2861625404',
    platform: 'twitch',
    title: 'Последний день лета',
    startedAt: '2026-09-08T19:12:04Z',
    vodDurationSec: 22809,
    status: 'ok',
    reranker: 'local_ml',
    elapsedSec: 611,
    clips: [
      {
        candidateId: '2861625404-c04',
        atSec: 7480,
        durationSec: 42,
        title: 'Когда чат заметил раньше меня',
        vertical: 'asd',
        subtitleStyle: 'tiktok_classic',
        resolution: '1080p',
        burnSubs: true,
        thumb: TWITCH_THUMB,
      },
      {
        candidateId: '2861625404-c11',
        atSec: 13260,
        durationSec: 38,
        title: 'Три попытки и одна удачная',
        vertical: 'asd',
        subtitleStyle: 'tiktok_classic',
        resolution: '1080p',
        burnSubs: true,
        thumb: TWITCH_THUMB,
      },
      {
        candidateId: '2861625404-c17',
        atSec: 19890,
        durationSec: 45,
        title: 'Прощание с летом вышло громким',
        vertical: 'off',
        subtitleStyle: 'tiktok_classic',
        resolution: '1080p',
        burnSubs: false,
        thumb: TWITCH_THUMB,
      },
    ],
  },
  {
    runId: 'kQ1n2Hs7pLQ-3ac8814bf902',
    vodId: 'kQ1n2Hs7pLQ',
    platform: 'youtube',
    title: 'Разбор патча: что сломали за неделю',
    startedAt: '2026-09-06T11:48:31Z',
    vodDurationSec: 5412,
    status: 'ok',
    reranker: 'off',
    elapsedSec: 227,
    clips: [
      {
        candidateId: 'kQ1n2Hs7pLQ-youtube-0',
        atSec: 1180,
        durationSec: 40,
        title: 'Место, которое пересматривали чаще всего',
        vertical: 'auto',
        subtitleStyle: 'neon_drop',
        resolution: '1080p',
        burnSubs: true,
        thumb: YOUTUBE_THUMB,
      },
      {
        candidateId: 'kQ1n2Hs7pLQ-youtube-3',
        atSec: 3905,
        durationSec: 36,
        title: 'Второй пик перемоток',
        vertical: 'auto',
        subtitleStyle: 'neon_drop',
        resolution: '1080p',
        burnSubs: true,
        thumb: YOUTUBE_THUMB,
      },
    ],
  },
  {
    runId: '2847839882-51d0c7a93b64',
    vodId: '2847839882',
    platform: 'twitch',
    title: 'Турнир по пинг-понгу',
    startedAt: '2026-08-29T16:03:12Z',
    vodDurationSec: 19648,
    // Ollama была недоступна, порядок остался базовым — прогон честно помечен
    // как degraded, и в истории это видно, а не спрятано.
    status: 'degraded',
    reranker: 'ollama',
    elapsedSec: 744,
    clips: [
      {
        candidateId: '2847839882-c02',
        atSec: 2610,
        durationSec: 44,
        title: 'Финальная подача',
        vertical: 'smart',
        subtitleStyle: 'minimal_pop',
        resolution: '720p',
        burnSubs: true,
        thumb: TWITCH_THUMB,
      },
      {
        candidateId: '2847839882-c09',
        atSec: 11450,
        durationSec: 41,
        title: 'Судья не выдержал',
        vertical: 'smart',
        subtitleStyle: 'minimal_pop',
        resolution: '720p',
        burnSubs: true,
        thumb: TWITCH_THUMB,
      },
    ],
  },
  {
    runId: '2838081978-9e4417ca0d38',
    vodId: '2838081978',
    platform: 'twitch',
    title: 'ИРЛ с гостем',
    startedAt: '2026-08-21T20:41:57Z',
    vodDurationSec: 7909,
    // Часть клипов не дорендерилась: статус partial существует в пайплайне, и
    // истории он нужен ровно для такого случая.
    status: 'partial',
    reranker: 'local_ml_only',
    elapsedSec: 398,
    clips: [
      {
        candidateId: '2838081978-c06',
        atSec: 4480,
        durationSec: 39,
        title: 'Гость рассказал лишнего',
        vertical: 'static',
        subtitleStyle: 'tiktok_classic',
        resolution: '1080p',
        burnSubs: false,
        thumb: TWITCH_THUMB,
      },
    ],
  },
];

export const PRESETS = [
  {
    id: 'preset-stream3h',
    name: 'Эфир на три часа',
    isDefault: true,
    usedCount: 24,
    params: {
      top: 5,
      candidate_count: 20,
      max_duration: 45,
      vertical: 'auto',
      subtitle_style: 'tiktok_classic',
      audio_filter: 'clean+denoise',
      resolution: '1080p',
      ignore_start: 300,
      ignore_end: 0,
      delay_compensation: 15,
      reranker: 'local_ml',
      burn_subs: true,
      use_asr: true,
    },
  },
  {
    id: 'preset-shorts',
    name: 'Вертикальные шортсы',
    isDefault: false,
    usedCount: 11,
    params: {
      top: 8,
      candidate_count: 40,
      max_duration: 30,
      vertical: 'asd',
      subtitle_style: 'neon_drop',
      audio_filter: 'clean+denoise',
      resolution: '1080p',
      ignore_start: 300,
      ignore_end: 0,
      delay_compensation: 15,
      reranker: 'local_ml_only',
      burn_subs: true,
      use_asr: true,
    },
  },
  {
    id: 'preset-draft',
    name: 'Быстрый черновик',
    isDefault: false,
    usedCount: 6,
    params: {
      top: 3,
      candidate_count: 10,
      max_duration: 40,
      vertical: 'off',
      subtitle_style: 'minimal_pop',
      audio_filter: 'clean',
      resolution: '720p',
      ignore_start: 0,
      ignore_end: 0,
      delay_compensation: 15,
      reranker: 'off',
      burn_subs: false,
      use_asr: false,
    },
  },
];

/* Замеренные объёмы на машине разработки: output 3.6 ГБ, cache 917 МБ.
   Вкладка хранилища существует именно из-за этих чисел, а не для полноты. */
export const STORAGE = {
  outputBytes: 3_865_470_566,
  cacheBytes: 961_548_288,
  // Не квота и не лимит тарифа: столько на диске свободно. Полоса показывает
  // занятое относительно этой величины.
  freeBytes: 48_318_382_080,
};

export function initialOf(name) {
  const trimmed = String(name ?? '').trim();
  return trimmed ? trimmed[0].toLocaleUpperCase('ru') : '?';
}

// Свежий аккаунт — пустая история: так пустые состояния всех вкладок видны
// сразу после регистрации, без подмены данных руками.
export function runsForAccount(account) {
  return account && account.fresh ? [] : RUNS;
}

export function presetsForAccount(account) {
  return account && account.fresh ? [] : PRESETS;
}

export function accountStats(runs) {
  const clips = runs.reduce((sum, run) => sum + run.clips.length, 0);
  const scannedHours = runs.reduce((sum, run) => sum + run.vodDurationSec, 0) / 3600;
  const lastRunAt = runs.reduce(
    (latest, run) => (!latest || run.startedAt > latest ? run.startedAt : latest), '');
  return { clips, runs: runs.length, scannedHours, lastRunAt };
}

/* Исход «запроса» без запроса.

   Пароль DEMO_ERROR_PASSWORD возвращает ошибку сервера. Это единственный
   способ увидеть и проверить вручную полосу общей ошибки, пока сервера нет;
   когда появится настоящий /api/auth, вся эта функция уходит целиком. */
export function authOutcome(mode, values = {}) {
  if (String(values.password ?? '') === DEMO_ERROR_PASSWORD) {
    return { ok: false, error: 'server_unreachable' };
  }
  if (mode === 'signup') {
    return {
      ok: true,
      account: {
        name: String(values.name ?? '').trim(),
        email: String(values.email ?? '').trim(),
        createdAt: new Date().toISOString(),
        fresh: true,
      },
    };
  }
  return { ok: true, account: { ...ACCOUNT, email: String(values.email ?? ACCOUNT.email).trim() } };
}
