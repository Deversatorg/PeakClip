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
  const legacy = read('legacy.js');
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
  assert.match(legacy, /resend: detail === 'email_not_verified'/,
    'в отказе запуска нет кнопки нового письма');
  assert.match(legacy, /requestResend\(\)/, 'кнопка у формы запуска не отправляет письмо');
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
