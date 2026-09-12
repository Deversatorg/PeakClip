// Запуск: node --test tests/test_account_ui.cjs
//
// Экраны аккаунта живут в ../frontend/src как ES-модули и загружаются через
// import() — так же, как в test_training_preview.cjs.
//
// Проверяется две вещи: правила форм (чистые функции, без DOM) и то, что
// мок-данные не разошлись с настоящим контрактом API. Списки допустимых
// значений лежат ЗДЕСЬ, а не берутся из мока: иначе тест проверял бы мок им же
// самим и прошёл бы при любой опечатке. Источник списков — JobRequest в
// app/app.py и статусы прогона в src/storage.py.
const { test, before } = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');
const { pathToFileURL } = require('node:url');

const SRC = path.join(__dirname, '../../frontend/src');
const load = (name) => import(pathToFileURL(path.join(SRC, name)).href);

const RUN_STATUS = ['ok', 'degraded', 'partial', 'empty', 'error'];
const RERANKER = ['off', 'heuristic', 'ollama', 'local_ml', 'local_ml_only'];
const VERTICAL = ['off', 'blur', 'crop', 'static', 'smart', 'speakers', 'asd', 'auto'];
const SUBTITLE_STYLE = ['tiktok_classic', 'minimal_pop', 'neon_drop'];
const RESOLUTION = ['1080p', '720p', '480p'];
const AUDIO_FILTER = ['raw', 'clean', 'clean+denoise'];
const ASR_MODEL = ['large-v3-turbo', 'medium', 'small', 'base'];
const PLATFORM = ['twitch', 'youtube'];
// Поля JobRequest, которые пресет вправе задавать. url сюда не входит: ссылку
// даёт человек в форме, а не сохранённый набор настроек.
const JOB_FIELDS = [
  'top', 'candidate_count', 'reranker', 'comparison_mode', 'max_duration',
  'ignore_start', 'ignore_end', 'delay_compensation', 'burn_subs', 'use_asr',
  'refine', 'vertical', 'resolution', 'subtitle_style', 'audio_filter', 'asr_model',
  'language', 'platform', 'mode', 'seq_start', 'dynamic_duration', 'signal_mode',
];

let validation;
let mocks;
let format;
before(async () => {
  validation = await load('components/auth/validation.js');
  mocks = await load('mocks/account.js');
  format = await load('pages/profile/format.js');
});

test('адрес: грубая проверка пропускает живые адреса и ловит настоящие опечатки', () => {
  const { validateEmail } = validation;
  assert.equal(validateEmail('alex@peakclip.local'), null);
  assert.equal(validateEmail('a.b+tag@sub.example.co.uk'), null);
  assert.equal(validateEmail('  alex@peakclip.local  '), null, 'пробелы по краям не ошибка');
  assert.equal(validateEmail(''), 'email_required');
  assert.equal(validateEmail('   '), 'email_required');
  assert.equal(validateEmail('alex'), 'email_malformed');
  assert.equal(validateEmail('alex@local'), 'email_malformed', 'домен без точки');
  assert.equal(validateEmail('alex @peakclip.local'), 'email_malformed');
  assert.equal(validateEmail(undefined), 'email_required');
});

test('пароль: три ступени, и они те же, что у качества нарезки', () => {
  const { passwordStrength, STRENGTH_NONE, STRENGTH_FAST, STRENGTH_REC, STRENGTH_PRO } = validation;
  assert.equal(passwordStrength('korotk'), STRENGTH_NONE, 'меньше восьми — не ступень, а ошибка');
  assert.equal(passwordStrength('vosemsim'), STRENGTH_FAST);
  assert.equal(passwordStrength('streamerzz'), STRENGTH_FAST, 'десять, но один класс символов');
  assert.equal(passwordStrength('streamer26'), STRENGTH_REC, 'цифры — это второй класс, не украшение');
  assert.equal(passwordStrength('Streamer26'), STRENGTH_REC, 'десять и три класса, но не длиннее');
  assert.equal(passwordStrength('Streamer26!'), STRENGTH_REC, 'три класса, но короче четырнадцати');
  assert.equal(passwordStrength('Streamer2026!!'), STRENGTH_PRO);
  // Классы считаются и по кириллице: иначе правило придиралось бы к языку ввода.
  assert.equal(passwordStrength('Стример2026'), STRENGTH_REC);
  assert.equal(passwordStrength(''), STRENGTH_NONE);
  assert.equal(passwordStrength(null), STRENGTH_NONE);
});

test('вход: пароль проверяется только на непустой', () => {
  const { validateLogin, isValid } = validation;
  assert.equal(isValid(validateLogin({ email: 'alex@peakclip.local', password: 'stari' })), true,
    'короткий существующий пароль должен доходить до сервера, а не упираться в форму');
  assert.deepEqual(validateLogin({ email: 'alex@peakclip.local', password: '' }),
    { password: 'password_required' });
  assert.deepEqual(validateLogin({ email: 'nope', password: 'x' }), { email: 'email_malformed' });
  assert.deepEqual(validateLogin({}), { email: 'email_required', password: 'password_required' });
});

test('регистрация: имя, адрес, длина пароля и обязательное согласие', () => {
  const { validateSignup, isValid, NAME_MAX } = validation;
  const good = { name: 'Алексей', email: 'alex@peakclip.local', password: 'vosemsim', terms: true };
  assert.equal(isValid(validateSignup(good)), true);
  assert.deepEqual(validateSignup({ ...good, terms: false }), { terms: 'terms_required' });
  assert.deepEqual(validateSignup({ ...good, name: 'A' }), { name: 'name_short' });
  assert.deepEqual(validateSignup({ ...good, name: 'я'.repeat(NAME_MAX + 1) }), { name: 'name_long' });
  assert.deepEqual(validateSignup({ ...good, password: 'korotk' }), { password: 'password_short' });
  assert.deepEqual(validateSignup({ ...good, password: '' }), { password: 'password_required' });
  // Ошибки собираются все сразу, а не по одной: человек должен видеть весь
  // список, а не чинить форму по кругу.
  assert.deepEqual(validateSignup({}), {
    name: 'name_short',
    email: 'email_required',
    password: 'password_required',
    terms: 'terms_required',
  });
});

test('мок истории не разошёлся с контрактом API', () => {
  const { RUNS } = mocks;
  assert.ok(RUNS.length > 0);
  for (const run of RUNS) {
    assert.ok(PLATFORM.includes(run.platform), `платформа: ${run.platform}`);
    assert.ok(RUN_STATUS.includes(run.status), `статус прогона: ${run.status}`);
    assert.ok(RERANKER.includes(run.reranker), `метод отбора: ${run.reranker}`);
    assert.ok(run.vodDurationSec > 0);
    assert.ok(run.clips.length > 0, 'прогон без клипов рисовать нечем');
    for (const clip of run.clips) {
      assert.ok(VERTICAL.includes(clip.vertical), `вертикаль: ${clip.vertical}`);
      assert.ok(SUBTITLE_STYLE.includes(clip.subtitleStyle), `стиль субтитров: ${clip.subtitleStyle}`);
      assert.ok(RESOLUTION.includes(clip.resolution), `разрешение: ${clip.resolution}`);
      assert.equal(typeof clip.burnSubs, 'boolean');
      // Отрезок положения рисуется от atSec на длину записи: клип за её
      // пределами дал бы полосу, уезжающую за край.
      assert.ok(clip.atSec >= 0 && clip.atSec + clip.durationSec <= run.vodDurationSec,
        `клип ${clip.candidateId} не помещается в запись`);
    }
  }
});

test('мок пресетов задаёт только существующие поля запуска', () => {
  const { PRESETS } = mocks;
  assert.equal(PRESETS.filter((preset) => preset.isDefault).length, 1,
    'пресет по умолчанию должен быть ровно один');
  for (const preset of PRESETS) {
    for (const [key, value] of Object.entries(preset.params)) {
      assert.ok(JOB_FIELDS.includes(key), `поля ${key} нет в JobRequest`);
      if (key === 'vertical') assert.ok(VERTICAL.includes(value));
      if (key === 'subtitle_style') assert.ok(SUBTITLE_STYLE.includes(value));
      if (key === 'resolution') assert.ok(RESOLUTION.includes(value));
      if (key === 'audio_filter') assert.ok(AUDIO_FILTER.includes(value));
      if (key === 'asr_model') assert.ok(ASR_MODEL.includes(value));
      if (key === 'reranker') assert.ok(RERANKER.includes(value));
    }
    // Пул кандидатов меньше числа клипов пайплайн отвергает — пресет с таким
    // набором сломался бы на первом запуске, уже после подключения к API.
    assert.ok(preset.params.candidate_count >= preset.params.top,
      `${preset.id}: пул меньше числа клипов`);
  }
});

test('свежий аккаунт получает пустые вкладки, а не чужие данные', () => {
  const { authOutcome, runsForAccount, presetsForAccount, DEMO_ERROR_PASSWORD, RUNS } = mocks;

  const signup = authOutcome('signup',
    { name: ' Новый Автор ', email: ' new@peakclip.local ', password: 'vosemsim' });
  assert.equal(signup.ok, true);
  assert.equal(signup.account.name, 'Новый Автор', 'имя сохраняется без краевых пробелов');
  assert.equal(signup.account.email, 'new@peakclip.local');
  assert.equal(signup.account.fresh, true);
  assert.deepEqual(runsForAccount(signup.account), []);
  assert.deepEqual(presetsForAccount(signup.account), []);

  const login = authOutcome('login', { email: 'alex@peakclip.local', password: 'vosemsim' });
  assert.equal(login.ok, true);
  assert.equal(login.account.fresh, false);
  assert.equal(runsForAccount(login.account).length, RUNS.length);

  const failed = authOutcome('login',
    { email: 'alex@peakclip.local', password: DEMO_ERROR_PASSWORD });
  assert.equal(failed.ok, false);
  assert.equal(failed.error, 'server_unreachable');
  assert.equal(failed.account, undefined, 'неудачный вход не отдаёт аккаунт');
});

test('статистика профиля считается по истории, а не задана числом', () => {
  const { accountStats, RUNS, initialOf } = mocks;
  const stats = accountStats(RUNS);
  assert.equal(stats.runs, RUNS.length);
  assert.equal(stats.clips, RUNS.reduce((sum, run) => sum + run.clips.length, 0));
  assert.ok(stats.scannedHours > 0);
  // Последний прогон — самый свежий по дате, а не первый в списке.
  assert.equal(stats.lastRunAt,
    RUNS.map((run) => run.startedAt).sort().at(-1));

  const empty = accountStats([]);
  assert.deepEqual(empty, { clips: 0, runs: 0, scannedHours: 0, lastRunAt: '' });

  assert.equal(initialOf('алексей'), 'А');
  assert.equal(initialOf('  '), '?');
  assert.equal(initialOf(undefined), '?');
});

test('длительности пишутся одинаково во всех вкладках профиля', () => {
  const { hms, duration } = format;
  assert.equal(hms(0), '0:00');
  assert.equal(hms(42), '0:42');
  assert.equal(hms(605), '10:05');
  // С часами минуты дописываются нулём: «2:4:40» читалось бы как опечатка.
  assert.equal(hms(7480), '2:04:40');
  assert.equal(hms(22809), '6:20:09');
  assert.equal(hms(-5), '0:00', 'отрицательное время не должно ломать строку');

  assert.equal(duration(42), '42 с', 'короткий клип показывается секундами');
  assert.equal(duration(95), '1:35');
});

test('прогоны группируются по дням, свежие сверху', () => {
  const { groupByDay, dayKey } = format;
  const runs = [
    { runId: 'a', startedAt: '2026-09-06T11:48:31Z', clips: [] },
    { runId: 'b', startedAt: '2026-09-08T19:12:04Z', clips: [] },
    { runId: 'c', startedAt: '2026-09-08T08:03:00Z', clips: [] },
  ];
  const days = groupByDay(runs);
  assert.deepEqual(days.map((day) => day.key), ['2026-09-08', '2026-09-06']);
  assert.deepEqual(days[0].runs.map((run) => run.runId), ['b', 'c'],
    'внутри дня тоже сверху свежий');
  assert.equal(dayKey('2026-09-08T19:12:04Z'), '2026-09-08');
  // Исходный массив не переставляется: история приходит из моков, и молча
  // менять её порядок значило бы ломать чужие данные.
  assert.deepEqual(runs.map((run) => run.runId), ['a', 'b', 'c']);
  assert.deepEqual(groupByDay([]), []);
});

test('подписи методов и статусов не оставляют кодов на экране', () => {
  const { methodLabel, statusLabel, verticalLabel } = format;
  const { RUNS } = mocks;
  for (const run of RUNS) {
    assert.notEqual(methodLabel(run.reranker), run.reranker,
      `метод ${run.reranker} остался кодом`);
    assert.notEqual(statusLabel(run.status), run.status,
      `статус ${run.status} остался кодом`);
    for (const clip of run.clips) {
      assert.notEqual(verticalLabel(clip.vertical), clip.vertical,
        `формат ${clip.vertical} остался кодом`);
    }
  }
  // Незнакомое значение возвращается как есть, а не превращается в пустоту:
  // новый метод в API должен быть виден в истории, пусть и кодом.
  assert.equal(methodLabel('brand_new'), 'brand_new');
});
