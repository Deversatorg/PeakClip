// Запуск: node --test tests/test_account_ui.cjs
//
// Экраны аккаунта живут в ../frontend/src как ES-модули и загружаются через
// import() — так же, как в test_training_preview.cjs.
//
// Проверяются правила форм и форматирование профиля (чистые функции, без DOM)
// и стык кодов ошибок сервера с текстами интерфейса. Совпадение ответа истории
// с тем, что показывает профиль, проверяет tests/test_history_contract.py: мок
// профиля удалён на этапе 4, и сверять надо сам ответ сервера.
const { test, before } = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');
const { pathToFileURL } = require('node:url');

const SRC = path.join(__dirname, '../../frontend/src');
const load = (name) => import(pathToFileURL(path.join(SRC, name)).href);

test('пилот: итоговые переводы входа и хранения не перекрыты старыми строками', () => {
  const fs = require('node:fs');
  const vm = require('node:vm');
  const window = { translations: {} };
  vm.runInNewContext(fs.readFileSync(path.join(SRC, '../public/i18n.js'), 'utf8'), {
    window,
    document: { addEventListener() {} },
  });
  const { ru, pl, en } = window.translations;
  assert.match(pl.gate_note, /zaproszenie/i);
  assert.match(pl.auth_login_lede, /na koncie/i);
  assert.match(pl.auth_terms, /serwerze Peakclip/i);
  // M's settings show set_storage_lede_days / _service; the P key set_storage_lede
  // is no longer used and was removed in portion 6 of the merge.
  assert.match(pl.set_storage_lede_days, /przechowywane na serwerze/i);
  assert.equal(pl.set_storage_lede, undefined);
  assert.match(pl.auth_invite_ph, /wymagany/i);
  assert.match(en.auth_invite_ph, /required/i);
  assert.match(ru.auth_err_invite_invalid, /код приглашения/i);
  assert.match(ru.auth_err_invite_expired, /приглашени/i);
  for (const locale of [ru, en, pl]) assert.ok(locale.auth_err_password_work_busy);
});

// Remember и повтор выхода проверяются через настоящий React UI и ответы API
// в test_auth_response_order.cjs. Проверка текста исходников больше не нужна.

// Все значения, которые сервер может прислать в истории. Подпись для каждого
// обязана быть словом, а не кодом. cancelled — задача, отменённая человеком
// (этап 3): история показывает её честно, а не сбоем.
const RUN_STATUS = ['ok', 'degraded', 'partial', 'empty', 'error', 'cancelled'];
const RERANKER = ['off', 'heuristic', 'ollama', 'local_ml', 'local_ml_only'];
const VERTICAL = ['off', 'blur', 'crop', 'static', 'smart', 'speakers', 'asd', 'auto'];

// Две записи в форме ответа GET /api/runs — ровно столько, сколько нужно
// сводке: разные даты и разное число клипов.
const RUNS = [
  { runId: 'a', startedAt: '2026-09-06T11:48:31Z', vodDurationSec: 7200,
    clips: [{ candidateId: 'c1' }] },
  { runId: 'b', startedAt: '2026-09-08T19:12:04Z', vodDurationSec: 3600,
    clips: [{ candidateId: 'c2' }, { candidateId: 'c3' }] },
];

let validation;
let format;
before(async () => {
  validation = await load('components/auth/validation.js');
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

/* Проверка исхода входа была здесь, пока вход был моком. Теперь вход делает
   сервер, и его проверяет app/tests/test_auth.py: настоящая регистрация,
   настоящий argon2, настоящие сессии. Оставлять рядом вторую, выдуманную
   версию того же поведения — значит однажды чинить не ту.

   Вместо неё — проверка стыка: сервер отвечает кодами, интерфейс превращает
   их в текст, и разъехаться они могут молча. Человек увидит пустую полосу
   ошибки вместо объяснения, а тест на любой из двух сторон останется
   зелёным — каждая сторона по отдельности права. */

test('каждый код ошибки сервера интерфейс умеет показать словами', async () => {
  const fs = require('node:fs');
  // Коды рождаются в двух файлах: маршруты входа и проверки доступа. Оба
  // зовут один помощник `fail("код", ...)` из api/errors.py — ради этой
  // проверки он и сведён к одному способу.
  // Вход через Google отвечает не ответом API, а возвратом на окно входа с
  // кодом в адресе (_back_with_error) — коды оттуда и из auth/google.py
  // (GoogleError) показываются той же таблицей и сверяются здесь же.
  const sources = ['../api/routers/auth.py', '../api/deps.py', '../auth/google.py']
    .map((name) => fs.readFileSync(path.join(__dirname, name), 'utf8'))
    .join('\n');

  const served = new Set(
    [...sources.matchAll(/\b(?:fail|_back_with_error|GoogleError)\(\s*"([a-z_]+)"/g)]
      .map((m) => m[1]));
  assert.ok(served.size >= 6,
    `нашлось всего ${served.size} кодов ошибок — регулярка отстала от кода`);
  assert.ok(served.has('email_not_verified'),
    'код email_not_verified приходит из api/deps.py — он обязан попадать в проверку');

  const { errorText } = await load('components/auth/messages.js');
  // t() здесь — заглушка: нужен не перевод, а факт, что для кода есть строка.
  const t = (_key, fallback) => fallback;
  for (const code of served) {
    assert.ok(errorText(t, code),
      `сервер отвечает кодом ${code}, а интерфейсу нечего показать: ` +
      `добавьте его в frontend/src/components/auth/messages.js`);
  }
});

test('валидация форм и таблица текстов знают одни и те же коды', async () => {
  const [{ validate }, { errorText }] = await Promise.all([
    load('components/auth/validation.js'),
    load('components/auth/messages.js'),
  ]);
  const t = (_key, fallback) => fallback;

  // Пустые формы дают все коды проверок разом — их тоже надо уметь показать.
  for (const mode of ['login', 'signup']) {
    const codes = Object.values(validate(mode, {}));
    assert.ok(codes.length > 0, `${mode}: пустая форма обязана давать ошибки`);
    for (const code of codes) {
      assert.ok(errorText(t, code),
        `${mode}: код ${code} проверка возвращает, а текста для него нет`);
    }
  }
});
test('статистика профиля считается по истории, а не задана числом', () => {
  const { accountStats, initialOf } = format;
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

test('счётчик клипов в истории склоняется по выбранному языку', () => {
  const { clipCountLabel } = format;
  const russian = {
    prof_count_clips_one: 'клип', prof_count_clips_few: 'клипа',
    prof_count_clips_many: 'клипов', prof_count_clips_other: 'клипов',
  };
  const polish = {
    prof_count_clips_one: 'klip', prof_count_clips_few: 'klipy',
    prof_count_clips_many: 'klipów', prof_count_clips_other: 'klipu',
  };
  const translate = (words) => (key, fallback) => words[key] ?? fallback;
  for (const [count, expected] of [[1, '1 клип'], [2, '2 клипа'], [5, '5 клипов'],
                                    [11, '11 клипов'], [21, '21 клип']]) {
    assert.equal(clipCountLabel(count, translate(russian), 'ru'), expected);
  }
  assert.equal(clipCountLabel(2, translate(polish), 'pl'), '2 klipy');
  assert.equal(clipCountLabel(5, translate(polish), 'pl'), '5 klipów');
  const dict = require('node:fs').readFileSync(
    path.join(SRC, '../public/i18n.js'), 'utf8');
  for (const form of ['one', 'few', 'many', 'other']) {
    const key = `prof_count_clips_${form}`;
    assert.equal(dict.split(`"${key}":`).length - 1, 3,
      `${key} должен быть в русском, английском и польском словарях`);
  }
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
  // Исходный массив не переставляется: историю держит страница профиля, и
  // молча менять её порядок значило бы ломать чужие данные.
  assert.deepEqual(runs.map((run) => run.runId), ['a', 'b', 'c']);
  assert.deepEqual(groupByDay([]), []);
});

/* Квоты (этап 5). Форма обещает цену записи до запуска, воркер списывает по
   своему счёту. Разойдутся — человек увидит одно, а потеряет другое, поэтому
   случаи ниже те же, что в tests/test_quota.py для billable_minutes. */
test('форма считает минуты записи так же, как воркер', async () => {
  const { billableMinutes } = await load('quota.js');
  assert.equal(billableMinutes(3600), 60, 'час записи — 60 минут');
  assert.equal(billableMinutes(3600, 600), 50, 'пропущенное начало не списывается');
  assert.equal(billableMinutes(3600, 300, 300), 50, 'пропущенный конец не списывается');
  assert.equal(billableMinutes(61), 2, 'доли минуты — вверх');
  assert.equal(billableMinutes(10, 600), 1, 'меньше минуты не бывает');
});

test('остаток и цена записи читаются словами и числами', async () => {
  const { humanMinutes, quotaHint } = await load('quota.js');
  assert.equal(humanMinutes(250), '4 ч 10 мин');
  assert.equal(humanMinutes(180), '3 ч');
  assert.equal(humanMinutes(45), '45 мин');
  assert.equal(humanMinutes(-5), '0 мин', 'отрицательный остаток — ноль, а не минус');

  const quota = {
    remainingMinutes: 130, resetsAt: '2026-10-01T00:00:00+00:00',
    plan: { monthlyMinutes: 300, maxVodMinutes: 180 },
  };
  const idle = quotaHint(quota, null);
  assert.equal(idle.level, 'ok');
  assert.match(idle.text, /2 ч 10 мин.*5 ч.*1 октября/);

  const fits = quotaHint(quota, 3600);
  assert.equal(fits.level, 'ok');
  assert.match(fits.text, /1 ч.*2 ч 10 мин/);

  const tight = quotaHint(quota, 120 * 60);
  assert.equal(tight.level, 'warn', 'почти весь остаток на одну запись — предупреждение');

  const short = quotaHint(quota, 150 * 60);
  assert.equal(short.level, 'block', 'запись больше остатка запускать незачем');
  assert.match(short.text, /2 ч 30 мин.*2 ч 10 мин/);

  const long = quotaHint(quota, 4 * 3600);
  assert.equal(long.level, 'block');
  assert.match(long.text, /4 ч.*3 ч/, 'запись длиннее потолка тарифа');

  assert.equal(quotaHint({ ...quota, remainingMinutes: 0 }, null).level, 'block');
  assert.equal(quotaHint(null, 3600), null, 'гостю строки нет');

  // Режим разработчика: сервер снял лимиты — не запрещается ничего, даже
  // запись длиннее потолка при нулевом остатке.
  const dev = quotaHint({ ...quota, remainingMinutes: 0, unlimited: true }, 6 * 3600);
  assert.equal(dev.level, 'ok');
  assert.match(dev.text, /разработчика/);
});

test('каждый отказ тарифа сервера интерфейс умеет показать словами', async () => {
  const fs = require('node:fs');
  const source = fs.readFileSync(path.join(__dirname, '../jobs/quota.py'), 'utf8');
  const served = new Set([...source.matchAll(/QuotaError\(\s*"([a-z_]+)"/g)].map((m) => m[1]));
  assert.ok(served.size >= 3, `нашлось ${served.size} кодов отказа — регулярка отстала от кода`);

  const { quotaErrorText } = await load('quota.js');
  const generic = quotaErrorText({ code: 'brand_new' });
  for (const code of served) {
    const text = quotaErrorText({ code, allowed: 5, requested: 6,
                                  resetsAt: '2026-10-01T00:00:00+00:00' });
    assert.ok(text && text !== generic,
      `сервер отказывает кодом ${code}, а интерфейс показывает общий текст: ` +
      `добавьте его в frontend/src/quota.js`);
  }
});

test('тексты квот переведены на русский и английский', async () => {
  const fs = require('node:fs');
  const code = fs.readFileSync(path.join(SRC, 'quota.js'), 'utf8')
    + fs.readFileSync(path.join(SRC, 'quotaForm.js'), 'utf8');
  const dict = fs.readFileSync(path.join(SRC, '../public/i18n.js'), 'utf8');
  const keys = new Set([...code.matchAll(/t\('(quota_[a-z_]+)'/g)].map((m) => m[1]));
  assert.ok(keys.size >= 8, `ключей квот нашлось ${keys.size}`);
  for (const key of keys) {
    const count = dict.split(`"${key}":`).length - 1;
    assert.ok(count >= 2, `ключа ${key} нет в словаре (ru и en): найдено ${count}`);
  }
});

test('повторное письмо: кнопка ходит в существующий маршрут, тексты переведены', async () => {
  const fs = require('node:fs');
  const read = (rel) => fs.readFileSync(path.join(SRC, rel), 'utf8');
  const button = read('components/auth/ResendVerification.jsx');
  const notice = read('components/auth/VerifyEmailNotice.jsx');
  const page = read('pages/VerifyEmailPage.jsx');
  const shared = read('resendMail.js');
  const runActions = read('features/run/RunActions.tsx');
  const runForm = read('features/run/RunForm.tsx');
  const dict = read('../public/i18n.js');

  // Кнопка без маршрута на сервере — это кнопка, которая ничего не делает и
  // молчит об этом. Сверяем путь в общем модуле с тем, что объявлен в auth.py.
  const routes = fs.readFileSync(path.join(__dirname, '..', 'api', 'routers', 'auth.py'), 'utf8');
  assert.match(shared, /\/api\/auth\/email\/resend/, 'общий модуль не зовёт повторную отправку');
  assert.match(routes, /@router\.post\("\/email\/resend"/, 'на сервере нет маршрута повторной отправки');
  assert.match(button, /requestResend\(\)/, 'кнопка в React не отправляет письмо');

  // Кнопка не имеет права говорить «отправили», когда письмо ушло в журнал
  // сервера: ровно так и было — человек ждал письма, которого не существовало.
  assert.match(routes, /"delivery": mail\.delivery\(\)/, 'сервер не говорит, куда ушло письмо');
  assert.match(shared, /delivery === 'log'/, 'интерфейс не отличает журнал от настоящей почты');

  // Три места, где человек упирается в неподтверждённый адрес: общая плашка,
  // страница с устаревшей ссылкой и отказ у кнопки «Нарезать». Везде кнопка.
  assert.match(notice, /<ResendVerification/, 'в плашке нет кнопки');
  assert.match(page, /<ResendVerification/, 'на странице с устаревшей ссылкой нет кнопки');
  // Выбор resend по ответу сервера проверяет startFailure.test.ts; этот тест
  // оставляет проверку, что у формы запуска кнопка та же, что отправляет
  // письмо. Старая форма в legacy.js звала requestResend() сама; её удалили
  // в этапе 5 (порция 5.3), форма — React (RunForm → RunActions).
  assert.match(runActions, /<ResendVerification/, 'у формы запуска нет кнопки повторного письма');
  assert.match(runForm, /resend=\{controller\.resend\}/, 'форма запуска не передаёт кнопке решение сервера');
  // Плашка показывается только неподтверждённому: подтверждённому она
  // висела бы вечным упрёком.
  assert.match(notice, /emailVerified === false/, 'плашка не смотрит на emailVerified');

  const keys = new Set([...(button + notice + page + shared)
    .matchAll(/t\('(auth_(?:resend|verify)_[a-z_]+)'/g)].map((m) => m[1]));
  assert.ok(keys.size >= 6, `ключей нашлось ${keys.size}`);
  for (const key of keys) {
    const count = dict.split(`"${key}":`).length - 1;
    assert.ok(count >= 2, `ключа ${key} нет в словаре (ru и en): найдено ${count}`);
  }
});

test('подписи методов и статусов не оставляют кодов на экране', () => {
  const { methodLabel, statusLabel, verticalLabel } = format;
  for (const value of RERANKER) {
    assert.notEqual(methodLabel(value), value, `метод ${value} остался кодом`);
  }
  for (const value of RUN_STATUS) {
    assert.notEqual(statusLabel(value), value, `статус ${value} остался кодом`);
  }
  for (const value of VERTICAL) {
    assert.notEqual(verticalLabel(value), value, `формат ${value} остался кодом`);
  }
  // Незнакомое значение возвращается как есть, а не превращается в пустоту:
  // новый метод в API должен быть виден в истории, пусть и кодом.
  assert.equal(methodLabel('brand_new'), 'brand_new');
});

/* История: закрепление, избранное, удаление (план 2026-10-05).
   Раскладка — чистые функции pages/profile/historyView.js. */
const HIST = [
  { runId: 'old', platform: 'twitch', reranker: 'off', startedAt: '2026-09-01T10:00:00Z',
    pinned: true, pinnedAt: '2026-10-05T09:00:00Z', vodDurationSec: 60,
    clips: [{ key: 'a', favorite: true }, { key: 'b', favorite: false }] },
  { runId: 'mid', platform: 'youtube', reranker: 'local_ml', startedAt: '2026-10-04T10:00:00Z',
    pinned: false, pinnedAt: null, vodDurationSec: 60, clips: [{ key: 'c', favorite: false }] },
  { runId: 'new', platform: 'twitch', reranker: 'off', startedAt: '2026-10-05T08:00:00Z',
    pinned: true, pinnedAt: '2026-10-05T10:00:00Z', vodDurationSec: 60,
    clips: [{ key: 'a', favorite: false }] },
];

test('история: закреплённые наверху в порядке закрепления, остальные по дням', async () => {
  const { arrangeHistory } = await load('pages/profile/historyView.js');
  const view = arrangeHistory(HIST);
  assert.deepEqual(view.pinned.map((run) => run.runId), ['new', 'old'],
    'последней закреплённая — первой, а не по дате нарезки');
  assert.deepEqual(view.days.map((day) => day.runs.map((run) => run.runId)), [['mid']],
    'закреплённая не повторяется в своём дне');
  assert.equal(view.runs, 3);
  assert.equal(view.clips, 4);
  const twitch = arrangeHistory(HIST, { platform: 'twitch' });
  assert.deepEqual(twitch.days, [], 'фильтр площадки работает и по закреплённым');
  assert.equal(twitch.runs, 2);
});

test('история: удаляемое остаётся в разметке, но не в счёте', async () => {
  const { arrangeHistory, clipRef } = await load('pages/profile/historyView.js');
  const view = arrangeHistory(HIST, { goneRuns: new Set(['mid']),
                                      goneClips: new Set([clipRef('old', 'b')]) });
  const mid = view.days[0].runs[0];
  assert.equal(mid.gone, true, 'карточка схлопывается, а не исчезает скачком');
  assert.equal(view.days[0].gone, true, 'день без живых нарезок схлопывается с заголовком');
  assert.equal(view.runs, 2);
  assert.equal(view.clips, 2, 'удаляемый клип и клипы удаляемой нарезки не считаются');
  assert.equal(view.pinned.find((run) => run.runId === 'old').clips.length, 2,
    'удаляемый клип стоит на месте до конца «Отменить»');
  const all = arrangeHistory(HIST, { goneRuns: new Set(['old', 'new']) });
  assert.equal(all.pinnedGone, true, 'блок закреплённых схлопывается целиком');
});

test('история: фильтр «Избранное» и звезда, снятая в нём', async () => {
  const { arrangeHistory, countFavorites, clipRef } = await load('pages/profile/historyView.js');
  const view = arrangeHistory(HIST, { favoritesOnly: true });
  assert.deepEqual(view.pinned.map((run) => run.runId), ['old'], 'нарезки без звёзд скрыты');
  assert.deepEqual(view.pinned[0].clips.map((clip) => clip.key), ['a'], 'только клипы со звездой');
  assert.deepEqual(view.days, []);
  const unstarred = HIST.map((run) => (run.runId === 'old'
    ? { ...run, clips: run.clips.map((clip) => ({ ...clip, favorite: false })) } : run));
  const kept = arrangeHistory(unstarred, { favoritesOnly: true,
                                           keepClips: new Set([clipRef('old', 'a')]) });
  assert.deepEqual(kept.pinned[0].clips.map((clip) => clip.key), ['a'],
    'снятая в «Избранном» звезда не уносит клип, пока фильтр не переключат');
  const goneFav = arrangeHistory(HIST, { favoritesOnly: true,
                                         goneClips: new Set([clipRef('old', 'a')]) });
  assert.equal(goneFav.pinned[0].gone, true, 'нарезка без оставшихся избранных схлопывается');
  assert.equal(countFavorites(HIST), 1);
  assert.equal(countFavorites(HIST, new Set(['old'])), 0, 'звёзды удаляемой нарезки не считаются');
});

test('история: отметки страницы поверх ответа сервера и их уборка', async () => {
  const { applyMarks, settledMarks, clipRef } = await load('pages/profile/historyView.js');
  assert.equal(applyMarks(HIST), HIST, 'без отметок — тот же массив, без копий');
  const pins = new Map([['mid', { pinned: true, pinnedAt: '2026-10-05T11:00:00Z' }]]);
  const favs = new Map([[clipRef('new', 'a'), true]]);
  const marked = applyMarks(HIST, pins, favs);
  assert.equal(marked[1].pinned, true);
  assert.equal(marked[2].clips[0].favorite, true);
  assert.equal(marked[0].clips[0].favorite, true, 'ключ «a» другой нарезки не задет');
  const settled = settledMarks(marked, pins, favs);
  assert.equal(settled.pins.size + settled.favs.size, 0, 'сервер подтвердил — отметки убраны');
  const pending = settledMarks(HIST, pins, favs);
  assert.equal(pending.pins.size + pending.favs.size, 2, 'пока сервер не ответил — отметки живут');
});

test('история: пустота трёх видов', async () => {
  const { emptyKind } = await load('pages/profile/historyView.js');
  assert.equal(emptyKind({ runs: 0, live: 0, favoritesOnly: false, favorites: 0, emptied: false }),
    'fresh');
  assert.equal(emptyKind({ runs: 0, live: 0, favoritesOnly: false, favorites: 0, emptied: true }),
    'emptied');
  assert.equal(emptyKind({ runs: 2, live: 0, favoritesOnly: false, favorites: 0, emptied: false }),
    'emptied', 'всё удаляется — пусто уже сейчас, а не через пять секунд');
  assert.equal(emptyKind({ runs: 2, live: 2, shown: 0, favoritesOnly: true, favorites: 0,
                          emptied: false }), 'favorites');
  assert.equal(emptyKind({ runs: 2, live: 2, shown: 1, favoritesOnly: true, favorites: 0,
                          emptied: false }), null,
    'звезду сняли в «Избранном», клип ещё на экране — «пусто» было бы неправдой');
  assert.equal(emptyKind({ runs: 2, live: 2, favoritesOnly: false, favorites: 0, emptied: false }),
    null);
});

test('история: формы слов, объём и ключи браузера удалённого', async () => {
  const { pluralForm, storedKeysFor } = await load('pages/profile/historyView.js');
  assert.deepEqual([1, 2, 5, 21, 11].map((n) => pluralForm(n, 'ru')),
    ['one', 'few', 'many', 'one', 'many']);
  assert.deepEqual([1, 2].map((n) => pluralForm(n, 'en')), ['one', 'other']);
  assert.deepEqual([1, 2, 5, 22].map((n) => pluralForm(n, 'pl')), ['one', 'few', 'many', 'few']);
  assert.equal(format.humanBytes(340e6), '340 МБ');
  assert.equal(format.humanBytes(3.24e9), '3,2 ГБ');
  assert.equal(format.humanBytes(0), '0 КБ');
  assert.equal(format.humanBytes(12.4e9, 'en'), '12 GB');
  assert.equal(format.humanBytes(12.4e9, 'pl'), '12 GB');
  const keys = ['peakclip:music:r1:c1', 'peakclip:footage:r1:c2', 'peakclip:music:r10:c1',
                'peakclip:music:r1:c10', 'ui_lang'];
  assert.deepEqual(storedKeysFor(keys, 'r1'),
    ['peakclip:music:r1:c1', 'peakclip:footage:r1:c2', 'peakclip:music:r1:c10'],
    'нарезка — все её клипы, но не чужой прогон r10');
  assert.deepEqual(storedKeysFor(keys, 'r1', 'c1'), ['peakclip:music:r1:c1'],
    'клип — только он, не c10');
});

test('история: у каждого текста действий есть ru и en', () => {
  const fs = require('node:fs');
  const read = (rel) => fs.readFileSync(path.join(SRC, rel), 'utf8');
  const code = ['ClipHistoryTab.jsx', 'HistoryRun.jsx', 'HistoryEmpty.jsx', 'ClearHistoryDialog.jsx',
                'HistoryToasts.jsx', 'useHistoryActions.js']
    .map((name) => read('pages/profile/' + name)).join('\n');
  const dict = fs.readFileSync(path.join(SRC, '../public/i18n.js'), 'utf8');
  const keys = new Set([...code.matchAll(/(?:t\(|\[)'((?:prof|js)_[a-z_]+)'/g)].map((m) => m[1]));
  assert.ok(keys.size >= 40, `ключей нашлось ${keys.size}`);
  for (const key of keys) {
    const count = dict.split(`"${key}":`).length - 1;
    assert.ok(count >= 2, `ключа ${key} нет в словаре (ru и en): найдено ${count}`);
  }
  // Формы чисел собираются из основы (countText): у русского их три, у английского две.
  for (const base of ['prof_n_runs', 'prof_n_clips']) {
    for (const form of ['one', 'few', 'many']) assert.ok(dict.includes(`"${base}_${form}":`), base + form);
    assert.ok(dict.split(`"${base}_other":`).length - 1 >= 2, `${base}_other в словаре`);
  }
});

// --- идущий прогон в истории (план 2026-10-07) ------------------------------

const LIVE = {
  runId: 'live', platform: 'twitch', startedAt: '2026-10-07T10:00:00Z', vodDurationSec: 5400,
  reranker: 'off', status: 'running', clips: [{ key: 'a1' }, { key: 'a2' }],
  live: { stage: 'cutting', percent: 71, cutting: { current: 3, total: 5 }, queued: false,
          stale: false, expected: 6, moments: 5 },
};

test('история: идущий прогон стоит первым в своём дне, даже если сосед «новее»', async () => {
  const { arrangeHistory, withActive } = await load('pages/profile/historyView.js');
  const done = { runId: 'done', platform: 'twitch', reranker: 'off', status: 'ok',
                 startedAt: '2026-10-07T10:05:00Z', vodDurationSec: 60, clips: [] };
  const view = arrangeHistory(withActive([done], LIVE));
  assert.equal(view.days.length, 1);
  assert.deepEqual(view.days[0].runs.map((run) => run.runId), ['live', 'done'],
    'часы сервера и браузера могли разойтись — идущий всё равно первый');
});

test('история: законченный вариант прогона важнее идущего на стыке опросов', async () => {
  const { withActive } = await load('pages/profile/historyView.js');
  const finished = { ...LIVE, live: undefined, status: 'ok' };
  assert.deepEqual(withActive([finished], LIVE), [finished]);
  assert.deepEqual(withActive([finished], null), [finished]);
});

test('история: ход идущего прогона — этап, «клип N из M» и заготовки', async () => {
  const { liveStage, liveTotal, liveCounter, livePlaceholders } = await load('pages/profile/historyView.js');
  assert.deepEqual(liveStage(LIVE), ['step_cut', 'Нарезка']);
  assert.equal(liveTotal(LIVE), 5, 'на нарезке — сколько моментов реально режется, а не заказано');
  assert.deepEqual(liveCounter(LIVE), { current: 3, total: 5 });
  assert.equal(livePlaceholders(LIVE), 3, 'пять минус два готовых');

  const scanning = { ...LIVE, platform: 'youtube', clips: [],
                     live: { ...LIVE.live, stage: 'scanning', cutting: null } };
  assert.deepEqual(liveStage(scanning), ['step_scan_youtube', 'Анализ видео'],
    'у YouTube скан — не чат');
  assert.equal(liveCounter(scanning), null, 'до нарезки считать клипы нечего');
  assert.equal(liveTotal(scanning), 6, 'до нарезки известно только, сколько заказали');

  const queued = { ...LIVE, clips: [], live: { ...LIVE.live, queued: true, stage: 'queued' } };
  assert.deepEqual(liveStage(queued), ['status_queued', 'В очереди…']);

  const stale = { ...LIVE, live: { ...LIVE.live, stale: true } };
  assert.deepEqual(liveStage(stale), ['hist_live_stale', 'Похоже, нарезка прервалась']);
  assert.equal(livePlaceholders(stale), 0, 'прервавшийся прогон никто не дорежет');
  assert.equal(livePlaceholders({ ...LIVE, clips: new Array(7).fill({}) }), 0, 'не меньше нуля');
});

test('идущий прогон: тексты главной, истории и шапки есть на ru и en', () => {
  const fs = require('node:fs');
  const read = (rel) => fs.readFileSync(path.join(SRC, rel), 'utf8');
  const code = ['features/run/StatusPanel.tsx', 'pages/profile/HistoryRun.jsx',
                'pages/profile/historyView.js', 'components/header/TopNav.jsx', 'components/auth/AccountChip.jsx']
    .map(read).join('\n');
  const dict = fs.readFileSync(path.join(SRC, '../public/i18n.js'), 'utf8');
  const keys = new Set([...code.matchAll(/'((?:run_note|hist_live|nav_run)_[a-z_]+|status_queued)'/g)]
    .map((m) => m[1]));
  // Строку под полосой прогона рисует React StatusPanel (с 5.3; старый
  // setRunNote в legacy.js удалён в 6.6в): ключ собирается шаблоном
  // run_note_${note}, виды строки — ключи записи noteFallback.
  const panel = read('features/run/StatusPanel.tsx');
  const notes = panel.match(/noteFallback[^{]*\{([\s\S]*?)\n {2}\}/);
  assert.ok(notes && panel.includes('`run_note_${note}`'), 'StatusPanel собирает ключ строки под полосой из run_note_${note}');
  for (const m of notes[1].matchAll(/^\s+([a-z]+):/gm)) keys.add(`run_note_${m[1]}`);
  assert.ok(keys.size >= 15, `ключей нашлось ${keys.size}`);
  for (const key of keys) {
    const count = dict.split(`"${key}":`).length - 1;
    assert.ok(count >= 2, `ключа ${key} нет в словаре (ru и en): найдено ${count}`);
  }
});

test('«Забыли пароль?» шлёт письмо сброса, а не показывает заглушку', () => {
  const fs = require('node:fs');
  const read = (rel) => fs.readFileSync(path.join(SRC, rel), 'utf8');
  const pane = read('components/auth/LoginPane.jsx');
  const account = read('useAccount.js');
  const routes = fs.readFileSync(path.join(__dirname, '..', 'api', 'routers', 'auth.py'), 'utf8');
  const dict = read('../public/i18n.js');

  // Маршрут есть на сервере, и интерфейс в него ходит. Раньше кнопка обещала
  // «восстановление появится вместе с сервером» при уже работающем сервере.
  assert.match(routes, /@router\.post\("\/password\/forgot"/, 'на сервере нет маршрута сброса');
  assert.match(account, /\/api\/auth\/password\/forgot/, 'интерфейс не зовёт маршрут сброса');
  assert.match(pane, /requestPasswordReset\(/, 'кнопка «Забыли пароль?» не отправляет письмо');
  assert.doesNotMatch(pane, /auth_forgot_note/, 'в окне входа осталась заглушка');

  for (const key of ['auth_forgot_sent', 'auth_forgot_need_email', 'auth_forgot_sending']) {
    const count = dict.split(`"${key}":`).length - 1;
    assert.ok(count >= 2, `ключа ${key} нет в словаре (ru и en): найдено ${count}`);
  }
});

test('ответ сервера без кода ошибки всё равно читается словами', async () => {
  const { responseErrorCode, errorText } = await load('components/auth/messages.js');
  const t = (_key, fallback) => fallback;
  // Проверка адреса в браузере грубая, «ivan..petrov@gmail.com» отклоняет
  // только сервер — это опечатка в адресе, а не «сервер не ответил».
  const field = (name, type = 'value_error') => ({ detail: [{ loc: ['body', name], type }] });
  assert.equal(responseErrorCode(422, field('email')), 'email_malformed');
  assert.equal(responseErrorCode(422, field('password', 'string_too_long')), 'password_long');
  assert.equal(responseErrorCode(422, field('new_password', 'string_too_short')), 'password_short');
  assert.equal(responseErrorCode(422, field('token', 'string_too_short')), 'token_expired');
  assert.equal(responseErrorCode(422, field('whatever')), 'invalid_input');
  // Код сервера проходит как есть, фраза вместо кода — по статусу.
  assert.equal(responseErrorCode(401, { detail: 'credentials_invalid' }), 'credentials_invalid');
  assert.equal(responseErrorCode(401, { detail: 'Нужно войти' }), 'session_expired');
  assert.equal(responseErrorCode(429, { detail: 'Слишком часто' }), 'rate_limited');
  const busy = responseErrorCode(503, { detail: 'password_work_busy' });
  assert.equal(busy, 'password_work_busy');
  assert.match(errorText(t, busy), /сервер сейчас занят/i);
  assert.equal(responseErrorCode(500, null), 'server_unreachable');
  for (const code of ['email_malformed', 'password_long', 'invalid_input', 'session_expired']) {
    assert.ok(errorText(t, code), `для ${code} нет текста`);
  }
});

test('у каждого английского текста есть русский: иначе русский экран говорит по-английски', () => {
  // useI18n ищет ключ в выбранном языке, затем в английском — ключ, которого
  // нет в ru, показывается русскому читателю английским. Так в форме
  // регистрации стояло «If you have an invite», а отказы приглашений и
  // ссылка «Войти» после сброса пароля были на английском.
  const vm = require('node:vm');
  const fs = require('node:fs');
  const sandbox = { window: {}, document: { querySelectorAll: () => [], addEventListener() {},
                                            documentElement: {} },
                    localStorage: { getItem: () => null, setItem() {} } };
  vm.runInNewContext(fs.readFileSync(path.join(SRC, '../public/i18n.js'), 'utf8'), sandbox);
  const { ru, en } = sandbox.window.translations;
  const missing = Object.keys(en).filter((key) => !(key in ru));
  assert.deepEqual(missing, [], `нет в русском словаре: ${missing.join(', ')}`);
});

/* Оценка клипа в бете: общий модуль frontend/src/clipRating.js, строка
   клипа в истории (ClipVote.jsx) и окно клипа (features/clip-editor/ClipVoteController.ts). */
function dictionaries() {
  const vm = require('node:vm');
  const fs = require('node:fs');
  const sandbox = { window: {}, document: { querySelectorAll: () => [], addEventListener() {},
                                            documentElement: {} },
                    localStorage: { getItem: () => null, setItem() {} } };
  vm.runInNewContext(fs.readFileSync(path.join(SRC, '../public/i18n.js'), 'utf8'), sandbox);
  return sandbox.window.translations;
}

test('оценка беты: каждая подпись есть на всех семи языках', async () => {
  const { GRADES, BROKEN_REASONS, WEAK_REASONS, TEXT } = await load('clipRating.js');
  const labeled = [...GRADES, ...BROKEN_REASONS, ...WEAK_REASONS];
  const keys = labeled.map(([, , key]) => key).concat(Object.values(TEXT).map(([key]) => key));
  assert.equal(new Set(keys).size, keys.length, 'ключ подписи повторяется');
  const dicts = dictionaries();
  for (const lang of ['ru', 'en', 'pl', 'uk', 'de', 'es', 'fr']) {
    const missing = keys.filter((key) => !String((dicts[lang] || {})[key] || '').trim());
    assert.deepEqual(missing, [], `нет в словаре ${lang}: ${missing.join(', ')}`);
  }
  // Запасной текст в коде — русский, как у соседних подписей, и он совпадает
  // со словарём: иначе экран до загрузки словаря говорил бы другими словами.
  for (const [, label, key] of labeled) assert.equal(dicts.ru[key], label);
  // Прежних слов в словаре не осталось: забытая строка «Беру» — это кнопка,
  // которой уже нет.
  for (const old of ['js_clip_rate_take', 'js_clip_rate_meh', 'js_clip_rate_miss']) {
    assert.equal(old in dicts.ru, false, `в словаре осталось ${old}`);
  }
});

test('оценка беты: шкала 0–3, у 0 и 1 свои причины, у 2 и 3 — никаких', async () => {
  const { GRADES, BROKEN_REASONS, WEAK_REASONS, asksWhy, gradeLabel, reasonsFor } =
    await load('clipRating.js');
  assert.deepEqual(GRADES.map(([value]) => value), [0, 1, 2, 3]);
  assert.deepEqual(reasonsFor(0).reasons, BROKEN_REASONS);
  assert.deepEqual(reasonsFor(1).reasons, WEAK_REASONS);
  assert.deepEqual([asksWhy(0), asksWhy(1), asksWhy(2), asksWhy(3), asksWhy(null)],
    [true, true, false, false, false], 'ноль спрашивает «что сломано», а не молчит');
  assert.equal(gradeLabel(0, 'Сломан'), '0 · Сломан');
});

test('оценка беты: PUT несёт оценку целиком, снятие — DELETE, отказы — кодом', async () => {
  const { sendRating, downloadUrl } = await load('clipRating.js');
  const calls = [];
  let reply = { status: 200, body: { rating: { grade: 1, reasons: ['title'], note: 'x' } } };
  const original = globalThis.fetch;
  globalThis.fetch = async (url, init = {}) => {
    calls.push({ url, method: init.method || 'GET', body: init.body ? JSON.parse(init.body) : null });
    if (reply === 'network') throw new TypeError('Failed to fetch');
    return { ok: reply.status < 400, status: reply.status, json: async () => reply.body };
  };
  try {
    const key = 'clip_1 Момент.mp4';   // у старых прогонов ключ — имя файла
    const ok = await sendRating('run-1', key, { grade: 1, reasons: ['title'], note: 'x' });
    assert.deepEqual(ok, { ok: true, rating: reply.body.rating, problem: '' });
    assert.equal(calls[0].url, `/api/runs/run-1/clips/${encodeURIComponent(key)}/rating`);
    assert.equal(calls[0].method, 'PUT');
    assert.deepEqual(calls[0].body, { grade: 1, reasons: ['title'], note: 'x' });

    await sendRating('run-1', 'k', { grade: 3, reasons: ['title'], note: '' });
    assert.deepEqual(calls[1].body.reasons, [], 'у 3 причин нет — сервер их не получает');
    await sendRating('run-1', 'k', { grade: 0, reasons: ['no_audio', 'title'], note: '' });
    assert.deepEqual(calls[2].body, { grade: 0, reasons: ['no_audio'], note: '' },
      'ноль уходит нулём, а причины — только «что сломано»');
    await sendRating('run-1', 'k', { grade: 1, reasons: [], note: 'я'.repeat(1200) });
    assert.equal(calls[3].body.note.length, 1000, 'заметка обрезана до того, что примет сервер');

    reply = { status: 204, body: null };
    assert.deepEqual(await sendRating('run-1', 'k', null), { ok: true, rating: null, problem: '' });
    assert.equal(calls[4].method, 'DELETE');

    for (const [status, problem] of [[401, 'signin'], [404, 'gone'], [429, 'failed'], [500, 'failed']]) {
      reply = { status, body: {} };
      assert.equal((await sendRating('run-1', 'k', { grade: 2 })).problem, problem, `HTTP ${status}`);
    }
    reply = 'network';
    assert.equal((await sendRating('run-1', 'k', { grade: 2 })).problem, 'failed');

    // Скачивание: та же свежая ссылка, но POST — сервер отмечает, что клип взяли.
    calls.length = 0;
    reply = { status: 200, body: { url: 'https://storage/clip.mp4?sig=1' } };
    assert.equal(await downloadUrl('f-1'), 'https://storage/clip.mp4?sig=1');
    assert.deepEqual([calls[0].url, calls[0].method], ['/api/clips/f-1/download', 'POST']);
    assert.equal(await downloadUrl('f-1', 'Мой клип.mp4'), 'https://storage/clip.mp4?sig=1');
    assert.deepEqual(calls[1].body, { filename: 'Мой клип.mp4' }, 'имя уходит серверу для Content-Disposition');
    reply = { status: 404, body: {} };
    assert.equal(await downloadUrl('f-1'), null, 'нет ссылки — вызывающий качает тем, что есть');
    assert.equal(await downloadUrl(''), null);
    assert.equal(calls.length, 3, 'без id файла запроса нет');
  } finally {
    globalThis.fetch = original;
  }
});

test('история: подтверждённая оценка лежит поверх ответа, пока он говорит старое', async () => {
  const { applyMarks, settledMarks, clipRef } = await load('pages/profile/historyView.js');
  const take = { grade: 2, reasons: [], note: '', updatedAt: '2026-10-16T10:00:00+00:00' };
  const meh = { grade: 1, reasons: ['title'], note: '', updatedAt: '2026-10-16T10:05:00+00:00' };
  const server = (rating) => [{ runId: 'r', clips: [{ key: 'a', rating }, { key: 'b', rating: null }] }];
  const rates = new Map([[clipRef('r', 'a'), { rating: take, over: null }]]);

  const marked = applyMarks(server(null), new Map(), new Map(), rates);
  assert.deepEqual(marked[0].clips.map((clip) => clip.rating), [take, null],
    'свёрнутая и снова раскрытая нарезка показывает новую оценку, а не прошлый ответ');
  assert.equal(settledMarks(server(null), new Map(), new Map(), rates).rates.size, 1,
    'ответ истории всё ещё старый — оценка нужна');
  assert.equal(settledMarks(server({ ...take }), new Map(), new Map(), rates).rates.size, 0,
    'сервер подтвердил — отметка убрана');
  // Оценку поменяли в окне клипа: ответ истории новее отметки, и прав он.
  assert.equal(settledMarks(server(meh), new Map(), new Map(), rates).rates.size, 0);
  assert.deepEqual(applyMarks(server(meh), new Map(), new Map(), rates)[0].clips[0].rating, meh);
  // Снятая оценка — тоже отметка: null поверх старого ответа.
  const cleared = new Map([[clipRef('r', 'a'), { rating: null, over: take }]]);
  assert.equal(applyMarks(server(take), new Map(), new Map(), cleared)[0].clips[0].rating, null);
});
