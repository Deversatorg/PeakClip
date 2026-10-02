// Запуск: node --test app/tests/test_footage_ui.cjs
//
// Вкладка «Вставка» (frontend/src/legacy.js): то, что считается без браузера.
// Раскладка, которая уходит в прожиг; где должен быть ролик вставки на каждой
// секунде клипа; когда предпросмотр выключен, потому что вставка уже в файле.

const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const src = fs.readFileSync(path.join(__dirname, '../../frontend/src/legacy.js'), 'utf8');

function matchFn(name) {
  const start = src.indexOf('function ' + name + '(');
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

const stored = new Map();
const sandbox = {
  footageStates: new Map(),
  FOOTAGE_DEFAULTS: { position: 'bottom', share: 0.45, focus: 0.5, start: 0, volume: 0 },
  t: (tr, key, fallback) => (tr && tr[key]) || fallback,
  localStorage: { getItem: key => (stored.has(key) ? stored.get(key) : null) },
};
['footageStoreKey', 'footageState', 'restoreFootageState', 'footageLayoutKey', 'footageClock',
 'footageCleanUrl', 'footagePositionLabel', 'footageSummary', 'footageForBurn']
  .forEach(name => vm.runInNewContext(matchFn(name), sandbox));

function card(key, vertical = true) {
  return { dataset: { clipKey: key }, classList: { contains: name => vertical && name === 'clip--v' } };
}

const pick = { id: 'p_gta5_mega_ramp', title: 'GTA 5', position: 'bottom', share: 0.45, focus: 0.5,
               start: 12, volume: 0 };

test('в прожиг уходит ролик и раскладка, без лишних полей', () => {
  sandbox.footageState('a').pick = { ...pick, ready: true, duration: 60, kind: 'preset' };
  assert.deepEqual({ ...sandbox.footageForBurn(card('a')) },
                   { id: 'p_gta5_mega_ramp', position: 'bottom', share: 0.45, focus: 0.5, start: 12, volume: 0 });
});

test('без выбора и без вертикали вставки нет', () => {
  assert.equal(sandbox.footageForBurn(card('empty')), null);
  sandbox.footageState('wide').pick = { ...pick };
  assert.equal(sandbox.footageForBurn(card('wide', false)), null, 'горизонтальный клип');
});

test('ролик вставки идёт по кругу с выбранной секунды', () => {
  assert.equal(sandbox.footageClock(12, 5, 60), 17);
  assert.equal(sandbox.footageClock(12, 50, 60), 2, 'второй круг');
  assert.equal(sandbox.footageClock(0, 130, 60), 10);
  assert.equal(sandbox.footageClock(5, 1), 6, 'длина ещё не известна — минута');
});

test('раскладка в одну строку различает всё, что меняет файл', () => {
  const key = sandbox.footageLayoutKey(pick);
  assert.equal(key, 'p_gta5_mega_ramp|bottom|0.45|0.50|12.0|0.00');
  for (const change of [{ id: 'p_soap' }, { position: 'top' }, { share: 0.5 }, { focus: 0.4 },
                        { start: 12.5 }, { volume: 0.2 }]) {
    assert.notEqual(sandbox.footageLayoutKey({ ...pick, ...change }), key, JSON.stringify(change));
  }
  assert.equal(sandbox.footageLayoutKey({ ...pick, title: 'Другое имя', ready: true }), key,
               'название и готовность файл не меняют');
});

test('чистый мастер вертикали — сосед файла клипа', () => {
  assert.equal(sandbox.footageCleanUrl('/files/run/clip_1_vertical.mp4?t=17#t=0.1'),
               '/files/run/clip_1_vertical.clean.mp4');
  assert.equal(sandbox.footageCleanUrl('/files/run/clip_1_vertical.clean.mp4'), '', 'уже чистый');
  assert.equal(sandbox.footageCleanUrl('https://storage.example/b/runs/1/v2/clip.mp4?X-Amz-Signature=1'), '',
               'подписанную ссылку хранилища не переделать');
  assert.equal(sandbox.footageCleanUrl(''), '');
});

test('сводка на кнопке вкладки', () => {
  assert.equal(sandbox.footageSummary(null, {}), 'без вставки');
  assert.equal(sandbox.footageSummary(pick, {}), 'GTA 5 · снизу 45%');
  assert.equal(sandbox.footageSummary({ ...pick, position: 'top', share: 0.3 }, {}), 'GTA 5 · сверху 30%');
});

test('выбор и отметка «вшито» возвращаются после перезагрузки', () => {
  stored.set('peakclip:footage:run1:cand1',
             JSON.stringify({ pick: { id: 'u_abc', title: 'Моё', share: 0.5 }, burned: 'u_abc|bottom|0.50|0.50|0.0|0.00' }));
  sandbox.restoreFootageState('k1', 'run1', 'cand1');
  const state = sandbox.footageState('k1');
  assert.equal(state.pick.id, 'u_abc');
  assert.equal(state.pick.position, 'bottom', 'недостающее — из умолчаний');
  assert.equal(state.burned, sandbox.footageLayoutKey(state.pick), 'та же раскладка уже в файле');
});

test('мусор в памяти браузера не ломает вкладку', () => {
  stored.set('peakclip:footage:run1:bad', '{не json');
  sandbox.restoreFootageState('k2', 'run1', 'bad');
  assert.deepEqual({ ...sandbox.footageState('k2') }, { pick: null, burned: null });
  stored.set('peakclip:footage:run1:odd', JSON.stringify({ pick: { title: 'без id' }, burned: 42 }));
  sandbox.restoreFootageState('k3', 'run1', 'odd');
  assert.deepEqual({ ...sandbox.footageState('k3') }, { pick: null, burned: null });
});
