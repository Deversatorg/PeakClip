// Запуск: node --test app/tests/test_subtitle_composite_ui.cjs
// Проверяем переход между готовым файлом и составным предпросмотром вставки.
const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const src = fs.readFileSync(path.join(__dirname, '../../frontend/src/legacy.js'), 'utf8');
function extractFunction(name) {
  const declaration = src.indexOf('function ' + name + '(');
  const start = src.slice(declaration - 6, declaration) === 'async ' ? declaration - 6 : declaration;
  if (start < 0) throw new Error(name + ' не найдена');
  let depth = 0;
  for (let index = src.indexOf('{', start); index < src.length; index++) {
    if (src[index] === '{') depth++;
    else if (src[index] === '}' && --depth === 0) return src.slice(start, index + 1);
  }
  throw new Error(name + ' не разобрана');
}
const functionSource = ['syncLiveBase', 'applySubtitlePreview'].map(extractFunction).join('\n');

function fixture({ footage = false, enabled = true, style = 'tiktok_classic', result = 'shown', fallbackResult = 'shown' } = {}) {
  const calls = { shown: [], fallback: [], hidden: 0, restored: 0, inserted: [] };
  const title = {};
  const box = {
    isConnected: true,
    classList: { contains: name => name === 'has-footage' && footage },
    querySelector: name => name === '.clip__title-overlay' ? title : null,
    insertBefore: (canvas, anchor) => calls.inserted.push({ canvas, anchor }),
  };
  const player = { dataset: {} };
  const input = { dataset: { clipId: 'clip-1', url: '/api/jobs/run/clips/clip.mp4' } };
  const note = { textContent: '', hidden: true };
  const classes = new Set(['clip--v']);
  const card = {
    dataset: { clipKey: 'stage', words: '1' },
    classList: {
      contains: name => classes.has(name),
      toggle: (name, on) => on ? classes.add(name) : classes.delete(name),
    },
    querySelector: name => ({
      '.clip__player': player, '.clip__title-input': input,
      '.clip__subs-note': note, '.clip__preview-box': box,
    })[name] || null,
  };
  const sandbox = {
    STAGE_KEY: 'stage', subtitleStates: new Map([['clip-1', { enabled, style, position: 'bottom' }]]),
    clipVersions: new Map([['clip-1', { versions: [] }]]),
    burnedSubtitles: () => ({ style: 'tiktok_classic', position: 'bottom' }),
    normalizeSubState: () => ({}), currentTr: () => ({}), t: (_tr, _key, fallback) => fallback,
    hideSubtitles: () => { calls.hidden++; },
    NO_DECOR: {}, bakedDecor: new Map([['clip-1', 'baked']]),
    unbakedDecor: () => footage || !enabled || style !== 'tiktok_classic' ? { changed: true } : null,
    applyColorPreview: () => {},
    swapFootageBase: (video, clean) => {
      if (clean) video.dataset.footBase = 'baked.mp4';
      else { delete video.dataset.footBase; calls.restored++; }
    },
    subtitlesOn: () => false,
    showSubtitles: async (video, params, createCanvas) => {
      calls.shown.push({ video, params, createCanvas });
      if (createCanvas) createCanvas();
      return result;
    },
    showSubtitleFallback: async (video, params, container, onError) => {
      calls.fallback.push({ video, params, container });
      onError(fallbackResult === 'failed');
      return fallbackResult;
    },
    document: {
      createElement: () => ({ className: '', setAttribute() {} }),
    },
  };
  const apply = vm.runInNewContext(`${functionSource}\napplySubtitlePreview`, sandbox);
  return { apply: () => apply(card), calls, note, player, title };
}

test('вставка показывает даже уже прожжённый стиль поверх чистого составного кадра', async () => {
  const { apply, calls, note, player, title } = fixture({ footage: true });
  await apply();
  assert.equal(calls.shown.length, 1);
  assert.equal(calls.shown[0].video, player);
  assert.equal(calls.shown[0].params.target, 'vertical');
  assert.equal(calls.inserted.length, 1);
  assert.equal(calls.inserted[0].canvas.className, 'clip__subtitle-composite');
  assert.equal(calls.inserted[0].anchor, title);
  assert.equal(calls.hidden, 0);
  assert.equal(calls.restored, 0);
  assert.equal(note.hidden, true);
});

test('без вставки совпадающий прожжённый стиль не накладывается второй раз', async () => {
  const { apply, calls } = fixture();
  await apply();
  assert.equal(calls.shown.length, 0);
  assert.equal(calls.hidden, 1);
  assert.equal(calls.restored, 0);
});

test('выключенные субтитры со вставкой не показываются; сбой JASSUB даёт кадр', async () => {
  const off = fixture({ footage: true, enabled: false });
  await off.apply();
  assert.equal(off.calls.shown.length, 0);
  assert.equal(off.calls.hidden, 1);

  const failed = fixture({ footage: true, style: 'marker_box', result: 'failed' });
  await failed.apply();
  assert.equal(failed.calls.shown.length, 1);
  assert.equal(failed.calls.fallback.length, 1);
  assert.equal(failed.calls.fallback[0].params.style, 'marker_box');
  assert.match(failed.note.textContent, /Статичный предпросмотр/);
  assert.equal(failed.note.hidden, false);

  const unavailable = fixture({ footage: true, style: 'marker_box', result: 'failed', fallbackResult: 'failed' });
  await unavailable.apply();
  assert.match(unavailable.note.textContent, /не загрузился/);
});
