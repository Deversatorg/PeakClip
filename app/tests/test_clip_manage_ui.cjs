// Запуск: node --test app/tests/test_clip_manage_ui.cjs
//
// Удаление клипа на странице (frontend/src/legacy.js, план управления
// клипами, этап 2). Обещание человеку здесь одно: «Отменить» в течение
// DELETE_DELAY ничего не удаляет. Сервер удаляет навсегда, поэтому всё, что
// отделяет случайный клик от потери клипа, — это то, что запрос не ушёл.
// Проверяется именно это: когда уходит запрос, куда, и что видит человек,
// если сервер отказал.

const { test, beforeEach } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const src = fs.readFileSync(path.join(__dirname, '../../frontend/src/legacy.js'), 'utf8');

function matchFn(name) {
  const start = src.search(new RegExp('(async )?function ' + name + '\\('));
  if (start === -1) throw new Error('Function not found in legacy.js: ' + name);
  let depth = 0;
  for (let i = src.indexOf('{', src.indexOf(')', start)); i < src.length; i++) {
    if (src[i] === '{') depth++;
    else if (src[i] === '}') {
      depth--;
      if (depth === 0) return src.slice(start, i + 1);
    }
  }
  throw new Error('Could not parse function body: ' + name);
}

let sandbox;
let timers;
let fetches;
let renders;
let toasts;
let fetchAnswer;
let intervals;
let sessionValues;
let generatedKeys;

function freshSandbox({ preserveSession = false } = {}) {
  if (!preserveSession) sessionValues = new Map();
  if (!preserveSession) generatedKeys = 0;
  timers = [];
  intervals = [];
  fetches = [];
  renders = [];
  toasts = [];
  fetchAnswer = { status: 204, json: async () => ({}) };
  const removable = text => {
    const toast = { text, removed: false, remove() { this.removed = true; } };
    toasts.push(toast);
    return toast;
  };
  sandbox = {
    DELETE_DELAY: 5000,
    SERVICE_MODE: true,
    RUN_SETTLED: true,
    RUN_COMPARISON: false,
    CURRENT_JOB: 'job-1',
    STAGE_KEY: null,
    STAGE_KEYS: [],
    LAST_CLIPS: [
      { uid: 'u1', clip: 'clip_1.mp4' },
      { clip: 'clip_2_старый.mp4' },
    ],
    LAST_PARTIAL: false,
    PENDING_DELETES: new Map(),
    GONE_CLIPS: new Set(),
    RANK_SRC: { chat: 'Чат', ml: 'ML' },
    $: id => (id === 'clipDeck' ? { classList: { toggle() {} } } : null),
    currentTr: () => ({}),
    t: (tr, key, fallback) => fallback,
    stageCard: () => null,
    stopStagePlayer: () => {},
    openStage: () => {},
    closeStage: () => {},
    neighbourTile: () => null,
    tileOf: key => ({ serverKey: key }),
    focusTile: tile => { sandbox.focused = tile; },
    askToSignIn: () => { sandbox.askedToSignIn = true; },
    renderClips: (clips, partial) => {
      renders.push(clips.filter(c => !sandbox.clipHidden(c)).map(c => sandbox.clipServerKey(c)));
    },
    showClipToast: (text, opts = {}) => {
      const toast = removable(text);
      toast.undoKey = opts.undoKey || '';
      toast.error = !!opts.error;
      return toast;
    },
    setTimeout: (fn, ms) => { timers.push({ fn, ms, cleared: false }); return timers.length - 1; },
    clearTimeout: id => { if (timers[id]) timers[id].cleared = true; },
    fetch: async (url, init) => { fetches.push({ url, init }); return fetchAnswer; },
    encodeURIComponent,
    console,
    // Дорезка и замена (этап 6)
    RUN_SEQUENTIAL: false,
    RUN_UNION: false,
    EXTENSION: null,
    OP_STATES: new Map(),
    LOCAL_OP_HOLD: 15000,
    EXT_POLL_MS: 2000,
    EXT_POLLER: null,
    EXT_POLL_BUSY: false,
    EXT_SEEN: '',
    MOMENTS_LIST: null,
    LOG_AT: 0,
    localStorage: { getItem: () => null },
    sessionStorage: {
      getItem: key => sessionValues.get(key) ?? null,
      setItem: (key, value) => sessionValues.set(key, String(value)),
      removeItem: key => sessionValues.delete(key),
    },
    crypto: { randomUUID: () => `clip-op-key-${++generatedKeys}` },
    window: { crypto: { randomUUID: () => `clip-op-key-${++generatedKeys}` } },
    tk: (key, fallback) => fallback,
    devHeaders: () => ({}),
    errorText: () => '',
    quotaRefusal: () => 'тариф',
    isNativeVertical: () => false,
    clipSignature: c => c.title || '',
    loadMoments: () => {},
    setInterval: (fn, ms) => { intervals.push({ fn, ms, cleared: false }); return intervals.length; },
    clearInterval: id => { if (intervals[id - 1]) intervals[id - 1].cleared = true; },
  };
  for (const name of ['clipServerKey', 'clipHidden', 'manageAllowed', 'deleteRefusalText',
                      'requestClipDelete', 'commitClipDelete', 'undoClipDelete',
                      'esc', 'clipDomKey', 'extendAllowed', 'replaceAllowed', 'extensionActive',
                      'openOps', 'extensionBusy', 'replacingTargets', 'adoptExtension',
                      'announceOps', 'pendingTiles', 'clipOpsRefusal', 'requestClipOps',
                      'clipOpsAttemptKey', 'requestClipReplace', 'watchExtension', 'stopExtensionWatch',
                      'pollExtension', 'applyRunUpdate']) {
    vm.runInNewContext(matchFn(name), sandbox);
  }
}

beforeEach(freshSandbox);

test('ключ клипа: uid, а у прогонов до него — имя файла', () => {
  assert.equal(sandbox.clipServerKey({ uid: 'u1', clip: 'a.mp4' }), 'u1');
  assert.equal(sandbox.clipServerKey({ clip: 'a.mp4' }), 'a.mp4');
  assert.equal(sandbox.clipServerKey({}), '');
  assert.equal(sandbox.clipServerKey(null), '');
});

test('удалять можно только у сервиса, после конца прогона и не в слепом сравнении', () => {
  assert.equal(sandbox.manageAllowed(), true);
  for (const [flag, value] of [['SERVICE_MODE', false], ['RUN_SETTLED', false],
                               ['RUN_COMPARISON', true], ['CURRENT_JOB', null]]) {
    freshSandbox();
    sandbox[flag] = value;
    assert.equal(sandbox.manageAllowed(), false, flag);
  }
  freshSandbox();
  sandbox.$ = () => null;   // окно из истории: колоды нет
  assert.equal(sandbox.manageAllowed(), false, 'без колоды');
});

test('клип исчезает сразу, а запрос уходит только через DELETE_DELAY', async () => {
  sandbox.requestClipDelete('u1', true);
  assert.deepEqual(renders.at(-1), ['clip_2_старый.mp4'], 'плитка убрана сразу');
  assert.equal(fetches.length, 0, 'до срока на сервер ничего не ушло');
  assert.equal(timers.length, 1);
  assert.equal(timers[0].ms, 5000);
  assert.equal(toasts[0].undoKey, 'job-1:u1', 'у сообщения есть «Отменить»');

  await timers[0].fn();
  assert.equal(fetches.length, 1);
  assert.equal(fetches[0].init.method, 'DELETE');
  assert.equal(fetches[0].url, '/api/jobs/job-1/clips/u1');
  assert.ok(sandbox.GONE_CLIPS.has('job-1:u1'));
  assert.equal(sandbox.PENDING_DELETES.size, 0);
  assert.ok(toasts[0].removed, 'сообщение с «Отменить» убрано');
  assert.deepEqual(sandbox.LAST_CLIPS.map(c => sandbox.clipServerKey(c)), ['clip_2_старый.mp4']);
});

test('«Отменить» возвращает клип и не отправляет запрос вовсе', async () => {
  sandbox.requestClipDelete('u1', true);
  sandbox.undoClipDelete('job-1:u1');
  assert.ok(timers[0].cleared, 'таймер снят');
  assert.deepEqual(renders.at(-1), ['u1', 'clip_2_старый.mp4'], 'клип на месте');
  assert.deepEqual(sandbox.focused, { serverKey: 'u1' }, 'фокус вернулся к клипу');
  // Даже если снятый таймер всё-таки сработает — удаления не будет.
  await timers[0].fn();
  assert.equal(fetches.length, 0);
  assert.equal(sandbox.GONE_CLIPS.size, 0);
});

test('имя файла старого прогона уходит в адрес закодированным', async () => {
  sandbox.requestClipDelete('clip_2_старый.mp4', true);
  await timers[0].fn();
  assert.equal(fetches[0].url, '/api/jobs/job-1/clips/' + encodeURIComponent('clip_2_старый.mp4'));
});

test('отказ сервера возвращает клип и объясняет причину', async () => {
  fetchAnswer = { status: 409, json: async () => ({ detail: { code: 'render_pending' } }) };
  sandbox.requestClipDelete('u1', true);
  await timers[0].fn();
  assert.deepEqual(renders.at(-1), ['u1', 'clip_2_старый.mp4'], 'клип вернулся');
  assert.equal(sandbox.GONE_CLIPS.size, 0);
  const error = toasts.find(toast => toast.error);
  assert.ok(error, 'есть сообщение об ошибке');
  assert.match(error.text, /перерисовывается/);
});

test('404 — клипа на сервере уже нет: это успех, а не ошибка', async () => {
  fetchAnswer = { status: 404, json: async () => ({ detail: { code: 'clip_not_found' } }) };
  sandbox.requestClipDelete('u1', true);
  await timers[0].fn();
  assert.ok(sandbox.GONE_CLIPS.has('job-1:u1'));
  assert.equal(toasts.filter(toast => toast.error).length, 0);
});

test('сессия кончилась — клип возвращается, человеку предлагают войти', async () => {
  fetchAnswer = { status: 401, json: async () => ({}) };
  sandbox.requestClipDelete('u1', true);
  await timers[0].fn();
  assert.equal(sandbox.askedToSignIn, true);
  assert.deepEqual(renders.at(-1), ['u1', 'clip_2_старый.mp4']);
});

test('новый прогон во время задержки: удаление уходит в старый, новый не перерисовывается', async () => {
  sandbox.requestClipDelete('u1', true);
  const before = renders.length;
  sandbox.CURRENT_JOB = 'job-2';
  sandbox.LAST_CLIPS = [{ uid: 'n1', clip: 'clip_1.mp4' }];
  await timers[0].fn();
  assert.equal(fetches[0].url, '/api/jobs/job-1/clips/u1', 'адрес — прогона, где нажали');
  assert.equal(renders.length, before, 'список нового прогона не тронут');
  assert.ok(sandbox.GONE_CLIPS.has('job-1:u1'));
  assert.equal(sandbox.clipHidden({ uid: 'u1' }), false, 'ключ старого прогона новый не прячет');
});

test('нельзя удалять — ничего не происходит', () => {
  sandbox.RUN_SETTLED = false;
  sandbox.requestClipDelete('u1', true);
  assert.equal(timers.length, 0);
  assert.equal(renders.length, 0);
  assert.equal(toasts.length, 0);
});

test('фокус уходит на соседнюю плитку, найденную уже после перерисовки', () => {
  // У соседа меняется место, и перерисовка заменяет его плитку новой: узел,
  // запомненный до неё, к этому моменту уже не на странице.
  const stale = { dataset: { serverKey: 'clip_2_старый.mp4' }, stale: true };
  sandbox.neighbourTile = () => stale;
  sandbox.requestClipDelete('u1', true);
  assert.deepEqual(sandbox.focused, { serverKey: 'clip_2_старый.mp4' });
});

test('повторное нажатие на уже удаляемый клип не ставит второй запрос', () => {
  sandbox.requestClipDelete('u1', true);
  sandbox.requestClipDelete('u1', true);
  assert.equal(timers.length, 1);
});

test('удаление открытого на сцене клипа открывает следующий', () => {
  const cards = { a: { dataset: { serverKey: 'u1' } }, b: { dataset: { serverKey: 'clip_2_старый.mp4' } } };
  sandbox.STAGE_KEYS = ['a', 'b'];
  sandbox.STAGE_KEY = 'a';
  sandbox.stageCard = key => cards[key] || null;
  sandbox.$ = id => (id === 'clipStage' ? { open: true }
    : id === 'clipDeck' ? { classList: { toggle() {} } } : null);
  let opened = null;
  sandbox.openStage = key => { opened = key; };
  sandbox.requestClipDelete('u1', false);
  assert.equal(opened, 'b');
});

test('причины отказа по кодам сервера', () => {
  assert.match(sandbox.deleteRefusalText('run_active'), /нарезки/);
  assert.match(sandbox.deleteRefusalText('comparison'), /слепом/);
  assert.match(sandbox.deleteRefusalText('что-то новое'), /Попробуйте ещё раз/);
});

// --- Дорезка и замена (этап 6) ---------------------------------------------

const accepted = (ops, id = 'e1') => ({
  status: 202, json: async () => ({ extension_id: id, ops }),
});
const op = (id, kind, state, extra = {}) => Object.assign({ id, op: kind, state, target: null }, extra);
const tileKeys = () => Array.from(sandbox.pendingTiles({}, sandbox.LAST_CLIPS), entry => entry.key);
const activePollers = () => intervals.filter(i => !i.cleared).length;

test('«+ Ещё клип»: запрос, заготовки в конце и опрос дорезки', async () => {
  fetchAnswer = accepted([op('a', 'add', 'pending'), op('b', 'add', 'pending')]);
  const data = await sandbox.requestClipOps('/clips', { count: 2 });
  assert.ok(data);
  assert.equal(fetches[0].url, '/api/jobs/job-1/clips');
  assert.equal(fetches[0].init.method, 'POST');
  assert.match(fetches[0].init.headers['Idempotency-Key'], /^clip-op-key-/);
  assert.deepEqual(JSON.parse(fetches[0].init.body), { count: 2 });
  assert.deepEqual(tileKeys(), ['op-a', 'op-b'], 'две заготовки');
  assert.equal(renders.length, 1, 'колода перерисована сразу, не дожидаясь опроса');
  assert.equal(activePollers(), 1, 'опрос дорезки запущен');
  assert.equal(intervals[0].ms, 2000);
});

test('неопределённый ответ: ключ и тело переживают перезагрузку для повтора', async () => {
  sandbox.fetch = async (url, init) => {
    fetches.push({ url, init });
    throw new Error('reply lost after server commit');
  };
  await sandbox.requestClipOps('/clips', { count: 2 });
  const first = fetches[0];
  assert.ok(sessionValues.size > 0, 'неподтверждённый запрос сохранён в sessionStorage');

  freshSandbox({ preserveSession: true });
  fetchAnswer = accepted([op('a', 'add', 'pending'), op('b', 'add', 'pending')]);
  await sandbox.requestClipOps('/clips', { count: 2 });
  const replay = fetches[0];
  assert.equal(replay.init.headers['Idempotency-Key'], first.init.headers['Idempotency-Key']);
  assert.equal(replay.init.body, first.init.body);
  assert.equal(sessionValues.size, 0, 'принятый запрос удалён из sessionStorage');

  await sandbox.requestClipOps('/clips', { count: 2 });
  assert.notEqual(fetches[1].init.headers['Idempotency-Key'], first.init.headers['Idempotency-Key'],
    'новое нажатие после подтверждения получает новый ключ');
});

test('повтор уже увиденных ops не дублирует заготовки', async () => {
  sandbox.fetch = async (url, init) => {
    fetches.push({ url, init });
    throw new Error('reply lost after server commit');
  };
  await sandbox.requestClipOps('/clips', { count: 2 });
  const ops = [op('a', 'add', 'done'), op('b', 'add', 'working')];
  sandbox.EXTENSION = { id: 'e1', status: 'running', ops };
  sandbox.OP_STATES.set('a', 'done');
  fetchAnswer = accepted(ops, 'e1');
  await sandbox.requestClipOps('/clips', { count: 2 });
  assert.equal(sandbox.EXTENSION.ops.length, 2);
  assert.deepEqual(sandbox.EXTENSION.ops.map(item => item.id), ['a', 'b']);
  assert.equal(sandbox.OP_STATES.get('a'), 'done', 'replay не откатывает известное состояние');
});

test('«Заменить»: пометка на клипе, повторное нажатие не шлёт второй запрос', async () => {
  fetchAnswer = accepted([op('r', 'replace', 'pending', { target: 'u1' })]);
  await sandbox.requestClipReplace('u1');
  assert.equal(fetches[0].url, '/api/jobs/job-1/clips/u1/replace');
  assert.deepEqual(JSON.parse(fetches[0].init.body), {});
  assert.ok(sandbox.replacingTargets().has('u1'));
  assert.deepEqual(tileKeys(), [], 'замена не добавляет заготовку');
  await sandbox.requestClipReplace('u1');
  assert.equal(fetches.length, 1, 'клип уже заменяется');
});

test('ручной выбор: момент уходит в теле запроса замены', async () => {
  fetchAnswer = accepted([op('r', 'replace', 'pending', { target: 'u1', candidate_id: 'm7' })]);
  await sandbox.requestClipReplace('u1', 'm7');
  assert.deepEqual(JSON.parse(fetches[0].init.body), { candidate_id: 'm7' });
});

test('опрос: готовая операция — заготовку сменяет клип, сообщение «готов»', async () => {
  fetchAnswer = accepted([op('a', 'add', 'pending'), op('b', 'add', 'pending')]);
  await sandbox.requestClipOps('/clips', { count: 2 });
  sandbox.applyRunUpdate({
    clips: [{ uid: 'u1' }, { clip: 'clip_2_старый.mp4' }, { uid: 'n1' }],
    extension: { id: 'e1', status: 'running',
                 ops: [op('a', 'add', 'done', { result_uid: 'n1' }), op('b', 'add', 'working')] },
  });
  assert.deepEqual(renders.at(-1), ['u1', 'clip_2_старый.mp4', 'n1'], 'новый клип в наборе');
  assert.deepEqual(tileKeys(), ['op-b'], 'осталась одна заготовка');
  assert.ok(toasts.some(toast => /готов/.test(toast.text) && !toast.error));
  assert.equal(activePollers(), 1, 'дорезка ещё идёт — опрос продолжается');
});

test('опрос: упавшая операция — заготовка уходит, причина в сообщении, опрос стоп', async () => {
  fetchAnswer = accepted([op('a', 'add', 'pending')]);
  await sandbox.requestClipOps('/clips', { count: 1 });
  sandbox.applyRunUpdate({
    clips: [{ uid: 'u1' }, { clip: 'clip_2_старый.mp4' }],
    extension: { id: 'e1', status: 'error',
                 ops: [op('a', 'add', 'failed', { error: 'Свободных моментов не осталось' })] },
  });
  assert.deepEqual(tileKeys(), []);
  const error = toasts.find(toast => toast.error);
  assert.ok(error, 'есть сообщение об ошибке');
  assert.match(error.text, /не получился/);
  assert.match(error.text, /Свободных моментов не осталось/, 'причина сервера');
  assert.equal(activePollers(), 0, 'опрос остановлен');
});

test('опрос, ушедший до приёма операции, не стирает её заготовку', async () => {
  fetchAnswer = accepted([op('a', 'add', 'pending')], 'e2');
  await sandbox.requestClipOps('/clips', { count: 1 });
  // Ответ без новой операции: в нём ещё прошлая, законченная дорезка.
  sandbox.applyRunUpdate({
    clips: [{ uid: 'u1' }],
    extension: { id: 'e1', status: 'done', ops: [op('old', 'add', 'done')] },
  });
  assert.deepEqual(tileKeys(), ['op-a'], 'заготовка на месте');
  assert.equal(activePollers(), 1, 'опрос не остановлен');
  assert.equal(toasts.length, 0, 'старый исход — не новость');
});

test('первое знакомство с прогоном: прошлые исходы без сообщений, идущая дорезка видна', () => {
  sandbox.adoptExtension({ id: 'e1', status: 'running',
                           ops: [op('x', 'add', 'failed', { error: 'сбой' }), op('y', 'add', 'working')] }, false);
  assert.deepEqual(tileKeys(), ['op-y']);
  assert.equal(toasts.length, 0);
  assert.ok(sandbox.extensionBusy());
});

test('окно открыто на заменённом клипе — переходит на замену', async () => {
  const cards = { old: { dataset: { serverKey: 'u1' } } };
  sandbox.STAGE_KEY = 'old';
  sandbox.stageCard = key => cards[key] || null;
  sandbox.$ = id => (id === 'clipStage' ? { open: true }
    : id === 'clipDeck' ? { classList: { toggle() {} } } : null);
  let opened = null;
  sandbox.openStage = key => { opened = key; };
  fetchAnswer = accepted([op('r', 'replace', 'pending', { target: 'u1' })]);
  await sandbox.requestClipReplace('u1');
  const fresh = { uid: 'n1', candidate_id: 'm9' };
  sandbox.applyRunUpdate({
    clips: [fresh, { clip: 'clip_2_старый.mp4' }],
    extension: { id: 'e1', status: 'done',
                 ops: [op('r', 'replace', 'done', { target: 'u1', result_uid: 'n1' })] },
  });
  assert.equal(opened, sandbox.clipDomKey(fresh, 0));
  assert.ok(toasts.some(toast => /заменён/.test(toast.text)));
});

test('где что можно: «подряд» — без замены, два топа — только удаление', () => {
  assert.equal(sandbox.extendAllowed(), true);
  assert.equal(sandbox.replaceAllowed(), true);
  sandbox.RUN_SEQUENTIAL = true;
  assert.equal(sandbox.extendAllowed(), true);
  assert.equal(sandbox.replaceAllowed(), false);
  sandbox.RUN_SEQUENTIAL = false;
  sandbox.RUN_UNION = true;
  assert.equal(sandbox.extendAllowed(), false);
  assert.equal(sandbox.manageAllowed(), true, 'удалять по-прежнему можно');
});

test('нельзя дорезать — запрос не уходит', async () => {
  sandbox.RUN_UNION = true;
  assert.equal(await sandbox.requestClipOps('/clips', { count: 1 }), null);
  sandbox.RUN_UNION = false;
  sandbox.RUN_SEQUENTIAL = true;
  assert.equal(await sandbox.requestClipReplace('u1'), null);
  assert.equal(fetches.length, 0);
});

test('отказы сервера — словами, лимиты тарифа с числом', async () => {
  fetchAnswer = { status: 402, json: async () => ({ detail: { code: 'plan_clips', allowed: 5, requested: 6 } }) };
  assert.equal(await sandbox.requestClipOps('/clips', { count: 1 }), null);
  assert.match(toasts.at(-1).text, /до 5 клипов/);
  assert.ok(toasts.at(-1).error);
  assert.deepEqual(tileKeys(), [], 'отказ не оставляет заготовок');
  assert.equal(activePollers(), 0);
  assert.match(sandbox.clipOpsRefusal(402, { code: 'plan_clip_ops', allowed: 3 }), /до 3 замен/);
  assert.match(sandbox.clipOpsRefusal(409, { code: 'moment_unavailable' }), /занят/);
  assert.match(sandbox.clipOpsRefusal(429, 'Слишком часто'), /несколько минут/);
  assert.match(sandbox.clipOpsRefusal(500, null), /попробуйте ещё раз/);
});

test('сессия кончилась — предложение войти, без сообщения об ошибке', async () => {
  fetchAnswer = { status: 401, json: async () => ({}) };
  assert.equal(await sandbox.requestClipOps('/clips', { count: 1 }), null);
  assert.equal(sandbox.askedToSignIn, true);
  assert.equal(toasts.length, 0);
  assert.equal(sessionValues.size, 0, 'неподтверждённый ключ очищен после 401');
});

test('новый прогон — опрос старой дорезки останавливается сам', async () => {
  fetchAnswer = accepted([op('a', 'add', 'pending')]);
  await sandbox.requestClipOps('/clips', { count: 1 });
  sandbox.CURRENT_JOB = 'job-2';
  await intervals[0].fn();
  assert.equal(activePollers(), 0);
  assert.equal(fetches.length, 1, 'опрос в чужой прогон не ушёл');
});
