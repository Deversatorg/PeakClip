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
  let start = src.indexOf('function ' + name + '(');
  if (start === -1) throw new Error('Function not found in legacy.js: ' + name);
  if (src.slice(start - 6, start) === 'async ') start -= 6;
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
  FOOTAGE_DEFAULTS: { position: 'bottom', share: 0.45, focus: 0.5, start: 0, volume: 0, scale: 1, media_type: 'video' },
  t: (tr, key, fallback) => (tr && tr[key]) || fallback,
  localStorage: { getItem: key => (stored.has(key) ? stored.get(key) : null) },
  isValidClipUrl: value => typeof value === 'string' && value.startsWith('https://'),
  clipVersions: new Map(),
  URLSearchParams,
};
['footageStoreKey', 'footageState', 'restoreFootageState', 'footageLayoutKey', 'footageClock',
 'footageCleanUrl', 'cleanSourceUrl', 'cleanUrlFor', 'footagePositionLabel', 'footageSummary', 'footageForBurn',
 'footageGeometry', 'footageBand', 'footageCover', 'footagePlacement', 'footageDrift', 'footageCatchUp']
  .forEach(name => vm.runInNewContext(matchFn(name), sandbox));

function card(key, vertical = true) {
  return { dataset: { clipKey: key }, classList: { contains: name => vertical && name === 'clip--v' } };
}

const pick = { id: 'p_gta5_mega_ramp', title: 'GTA 5', position: 'bottom', share: 0.45, focus: 0.5,
               start: 12, volume: 0 };

test('в прожиг уходит ролик и раскладка, без лишних полей', () => {
  sandbox.footageState('a').pick = { ...pick, ready: true, duration: 60, kind: 'preset' };
  assert.deepEqual({ ...sandbox.footageForBurn(card('a')) },
                   { id: 'p_gta5_mega_ramp', position: 'bottom', share: 0.45, focus: 0.5, start: 12, volume: 0,
                     scale: 1 });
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

test('сервисный плеер берёт явную ссылку на чистый мастер', () => {
  const player = {
    dataset: { cleanUrl: '/api/jobs/run/clean/clip_vertical.mp4' },
    getAttribute: () => 'https://storage.example/clip.mp4?X-Amz-Signature=1',
    closest: () => null,
  };
  assert.equal(sandbox.cleanUrlFor(player), player.dataset.cleanUrl);
  delete player.dataset.cleanUrl;
  player.getAttribute = () => '/files/run/clip_vertical.mp4';
  assert.equal(sandbox.cleanUrlFor(player), '/files/run/clip_vertical.clean.mp4');

  const input = { dataset: {
    url: 'https://storage.example/clip.mp4?X-Amz-Signature=1',
    vurl: 'https://storage.example/clip_vertical.mp4?X-Amz-Signature=2',
    clipId: 'clip-1',
  } };
  const serviceCard = {
    querySelector: () => input,
    classList: { contains: name => name === 'clip--v' },
  };
  sandbox.clipVersions.set('clip-1', { active: 'v2' });
  player.closest = () => serviceCard;
  player.getAttribute = () => 'https://storage.example/clip_vertical.mp4?X-Amz-Signature=2';
  const source = sandbox.cleanUrlFor(player);
  assert.ok(source.startsWith('/api/clips/source?'));
  const query = new URL(source, 'https://peakclip.test').searchParams;
  assert.equal(query.get('clip'), input.dataset.vurl);
  assert.equal(query.get('target'), 'vertical');
  assert.equal(query.get('v'), 'v2');
});

test('сводка на кнопке вкладки', () => {
  // Без вставки кнопка вкладки чистая — ни «без вставки», ни других надписей.
  assert.equal(sandbox.footageSummary(null, {}), '');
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

// Холст предпросмотра обязан резать кадр так же, как ffmpeg при прожиге
// (jobs/rerender.py: split_heights, footage_graph), иначе предпросмотр врёт.
const close = (got, want, what) => assert.ok(Math.abs(got - want) < 0.51, `${what}: ${got} ≈ ${want}`);

test('холст: вставка снизу и сверху делят кадр так же, как прожиг', () => {
  const bottom = sandbox.footageGeometry(1080, 1920, { share: 0.45, position: 'bottom' });
  close(bottom.clipH, 1056, 'полоса клипа'); close(bottom.footH, 864, 'вставка');
  assert.equal(bottom.clipY, 0); close(bottom.footY, 1056, 'вставка под клипом');
  const top = sandbox.footageGeometry(1080, 1920, { share: 0.45, position: 'top' });
  close(top.clipY, 864, 'клип под вставкой'); assert.equal(top.footY, 0);
});

test('холст: полоса клипа — как crop в ffmpeg', () => {
  // Прожиг: crop=1080:1056:0:(1920-1056)*focus на кадре 1080x1920.
  for (const focus of [0, 0.3, 0.5, 1]) {
    const band = sandbox.footageBand(1080, 1920, 1080, 1056, focus);
    assert.deepEqual([band.sx, band.sw], [0, 1080]);
    close(band.sh, 1056, 'высота полосы');
    close(band.sy, (1920 - 1056) * focus, `сдвиг при focus=${focus}`);
  }
  // Холст в окне меньше кадра — та же доля кадра, другой масштаб.
  const small = sandbox.footageBand(720, 1280, 281, 281 * 16 / 9 * 0.55, 0.5);
  close(small.sh, 1280 * 0.55, 'на маленьком холсте полоса — та же доля кадра');
});

test('холст: ролик заполняет свою часть с обрезкой по центру', () => {
  // 4K 16:9 в полосу 1080x864: по высоте целиком, бока срезаны поровну.
  const wide = sandbox.footageCover(3840, 2160, 1080, 864);
  close(wide.sh, 2160, 'высота'); close(wide.sw, 2700, 'ширина'); close(wide.sx, 570, 'срез слева');
  assert.equal(wide.sy, 0);
  // Вертикальный ролик в ту же полосу: по ширине целиком, срез сверху и снизу.
  const tall = sandbox.footageCover(1080, 1920, 1080, 864);
  assert.equal(tall.sx, 0); close(tall.sh, 864, 'высота'); close(tall.sy, 528, 'срез сверху');
});

test('масштаб вставки: по центру, как в прожиге (footage_placement)', () => {
  // Те же случаи, что в test_footage.py: ролик 1920x1080 в полосе 1080x864.
  const full = sandbox.footagePlacement(1920, 1080, 1080, 864, 1);
  close(full.dw, 1536, '100%: ширина'); close(full.dh, 864, '100%: высота');
  close(full.dx, -228, '100%: поровну за края'); assert.equal(full.fill, false);
  const big = sandbox.footagePlacement(1920, 1080, 1080, 864, 1.5);
  close(big.dw, 2304, '150%'); close(big.dy, -216, '150%: и сверху, и снизу'); assert.equal(big.fill, false);
  const small = sandbox.footagePlacement(1920, 1080, 1080, 864, 0.5);
  close(small.dw, 768, '50%'); close(small.dx, 156, '50%: по центру'); close(small.dy, 216, '50%: по центру');
  assert.equal(small.fill, true, 'по краям — размытая подложка');
  assert.equal(sandbox.footagePlacement(1920, 1080, 1080, 864, undefined).fill, false, 'без масштаба — 100%');
});

test('ролик догоняет клип скоростью, а не перемоткой', () => {
  close(sandbox.footageDrift(10.3, 10, 60), 0.3, 'отстаёт');
  close(sandbox.footageDrift(0.1, 59.9, 60), 0.2, 'стык круга — это рядом, а не минута');
  close(sandbox.footageDrift(59.9, 0.1, 60), -0.2, 'и в обратную сторону');
  assert.equal(sandbox.footageCatchUp(0.01), 1, 'в пределах кадра — как есть');
  assert.ok(sandbox.footageCatchUp(0.3) > 1 && sandbox.footageCatchUp(-0.3) < 1);
  assert.equal(sandbox.footageCatchUp(5), 1.4, 'не быстрее +40%');
  assert.equal(sandbox.footageCatchUp(-5), 0.6, 'не медленнее −40%');
});

test('отметка «вшито» без масштаба не меняется, с масштабом — различается', () => {
  assert.equal(sandbox.footageLayoutKey({ ...pick, scale: 1 }), sandbox.footageLayoutKey(pick));
  assert.notEqual(sandbox.footageLayoutKey({ ...pick, scale: 1.5 }), sandbox.footageLayoutKey(pick));
  assert.equal(sandbox.footageForBurn(card('a')).scale, 1);
});

test('мусор в памяти браузера не ломает вкладку', () => {
  stored.set('peakclip:footage:run1:bad', '{не json');
  sandbox.restoreFootageState('k2', 'run1', 'bad');
  assert.deepEqual({ ...sandbox.footageState('k2') }, { pick: null, burned: null });
  stored.set('peakclip:footage:run1:odd', JSON.stringify({ pick: { title: 'без id' }, burned: 42 }));
  sandbox.restoreFootageState('k3', 'run1', 'odd');
  assert.deepEqual({ ...sandbox.footageState('k3') }, { pick: null, burned: null });
});

test('статичное фото во вставке сохраняет media_type в состоянии и уходит в прожиг', () => {
  sandbox.footageState('photo_clip').pick = {
    ...pick,
    media_type: 'image',
    has_audio: false,
    duration: 5,
  };
  const forBurn = sandbox.footageForBurn(card('photo_clip'));
  assert.equal(forBurn.id, pick.id);
  assert.equal(forBurn.position, 'bottom');
  assert.equal(forBurn.share, 0.45);
  // Восстановление из памяти сохраняет media_type
  stored.set('peakclip:footage:run1:photo',
             JSON.stringify({ pick: { id: 'u_photo', title: 'Фото', share: 0.5, media_type: 'image' } }));
  sandbox.restoreFootageState('k_photo', 'run1', 'photo');
  assert.equal(sandbox.footageState('k_photo').pick.media_type, 'image');
});

test('отказ удаления вставки виден человеку и оставляет кнопку доступной', async () => {
  const shown = [];
  const tr = { js_footage_render_busy: 'File is being used by a render' };
  const context = {
    currentTr: () => tr,
    t: (dict, key, fallback) => dict[key] || fallback,
    fetch: async () => ({ ok: false, json: async () => ({ detail: 'footage_render_busy' }) }),
    setFootageAddStatus: (_card, message, kind) => shown.push([message, kind]),
    encodeURIComponent,
  };
  ['footageRenderBusyMessage', 'workErrorMessage', 'deleteFootage'].forEach(name =>
    vm.runInNewContext(matchFn(name), context));
  const button = { dataset: { armed: '1', footId: 'u_sample' }, disabled: false };
  await context.deleteFootage({ dataset: { clipKey: 'clip' } }, button);
  assert.deepEqual(shown, [['File is being used by a render', 'error']]);
  assert.equal(button.disabled, false);
});
