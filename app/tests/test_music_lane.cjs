// Запуск: node --test app/tests/test_music_lane.cjs
//
// Лента под рамкой (вкладка «Музыка», frontend/src/legacy.js): арифметика
// выбора фрагмента без браузера. Лента едет под неподвижной рамкой клипа,
// края области подрезаются, дроп встаёт под пик реакции — всё это числа
// start / length / offset, и проверяются они здесь.

const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const SRC_PATH = path.join(__dirname, '../../frontend/src/legacy.js');
const src = fs.readFileSync(SRC_PATH, 'utf8');

function matchFn(name) {
  const start = src.indexOf('function ' + name + '(');
  if (start === -1) throw new Error('Function not found in legacy.js: ' + name);
  let depth = 0;
  for (let i = src.indexOf('{', start); i < src.length; i++) {
    if (src[i] === '{') depth++;
    else if (src[i] === '}') {
      depth--;
      if (depth === 0) return src.slice(start, i + 1);
    }
  }
  throw new Error('Could not parse function body: ' + name);
}

const sandbox = { MIN_FRAGMENT: 3, PREVIEW_SECONDS: 30, LANE_MARGIN: 0.1 };
['clampTo', 'musicLane', 'clockFine', 'trackDuration', 'clipDuration', 'clipPeak', 'laneAt',
 'musicFragment', 'slipBase', 'slipTo', 'trimTo', 'findDrop', 'dropUnderPeak', 'seatFragment',
 'loudnessAt'].forEach(name => vm.runInNewContext(matchFn(name), sandbox));

// Карточка клипа: длина клипа, пик реакции и (если загружена) форма звука трека.
function card({ clip, peak = null, shape = null }) {
  const lane = { shape, dataset: {} };
  const box = { dataset: { duration: String(clip), peak: peak === null ? '' : String(peak) } };
  return { querySelector: sel => (sel === '.clip__music-lane' ? lane : sel === '.clip__music' ? box : null) };
}

// Трек: тихо до секунды drop, громко после. Шесть столбиков на секунду, как у сервера.
function shape(id, seconds, drop) {
  const peaks = Array.from({ length: seconds * 6 }, (_, i) => (i / 6 < drop ? 0.1 : 0.9));
  return { kind: 'full', id, duration: seconds, peaks };
}

const near = (got, want) => assert.ok(Math.abs(got - want) < 0.051, `${got} ≈ ${want}`);

test('фрагмент приводится к границам трека и клипа', () => {
  const c = card({ clip: 22, shape: shape('1', 200, 60) });
  const f = sandbox.musicFragment(c, { id: '1', start: 95.53, length: 80, offset: 9 });
  assert.deepEqual([f.start, f.length, f.offset], [95.5, 22, 0]);
  const tail = sandbox.musicFragment(c, { id: '1', start: 500, length: 10, offset: 40 });
  assert.deepEqual([tail.start, tail.length, tail.offset], [190, 10, 12]);
});

test('пока лента не загружена, длину трека помнит сам выбор', () => {
  // Прожиг с вкладки «Заголовок»: «Музыку» не открывали, формы звука нет.
  const c = card({ clip: 22 });
  const f = sandbox.musicFragment(c, { id: '1', start: 95, length: 22, offset: 0, duration: 200 });
  assert.equal(f.start, 95);
  const old = sandbox.musicFragment(c, { id: '1', start: 95, length: 22, offset: 0 });
  assert.equal(old.start, 8, 'старый выбор без длины — это превью, 30 секунд');
});

test('длинный трек: лента едет, музыка остаётся на весь клип', () => {
  const c = card({ clip: 22, shape: shape('1', 200, 60) });
  const pick = { id: '1', start: 0, length: 22, offset: 0 };
  const base = sandbox.slipBase(c, pick);
  sandbox.slipTo(pick, base, -50);
  assert.deepEqual([pick.start, pick.length, pick.offset], [50, 22, 0]);
  sandbox.slipTo(pick, base, -500);
  assert.deepEqual([pick.start, pick.length, pick.offset], [197, 3, 0],
                   'конец трека заехал в рамку — музыка кончается вместе с ним, но не короче трёх секунд');
  sandbox.slipTo(pick, base, 10);
  assert.deepEqual([pick.start, pick.length, pick.offset], [0, 12, 10],
                   'начало трека заехало в рамку — музыка вступает позже');
});

test('превью короче клипа: лента двигается по клипу целиком', () => {
  const c = card({ clip: 60, shape: shape('1', 30, 10) });
  const pick = { id: '1', start: 0, length: 30, offset: 10 };
  const base = sandbox.slipBase(c, pick);
  assert.deepEqual([base.glueL, base.glueR], [true, true]);
  sandbox.slipTo(pick, base, 20);
  assert.deepEqual([pick.start, pick.length, pick.offset], [0, 30, 20]);
  sandbox.slipTo(pick, base, 45);
  assert.deepEqual([pick.start, pick.length, pick.offset], [0, 15, 45], 'хвост ушёл за конец клипа');
  sandbox.slipTo(pick, base, -10);
  assert.deepEqual([pick.start, pick.length, pick.offset], [10, 20, 0], 'начало ушло за начало клипа');
  // Обратно — и лента снова целая: приклеенные края едут вместе с ней.
  const back = sandbox.slipBase(c, pick);
  sandbox.slipTo(pick, back, 5);
  assert.deepEqual([pick.start, pick.length, pick.offset], [0, 30, 5]);
});

test('подрезка двигает край области, а лента под ним стоит', () => {
  const c = card({ clip: 22, shape: shape('1', 200, 60) });
  const pick = { id: '1', start: 50, length: 22, offset: 0 };
  const base = sandbox.slipBase(c, pick);
  sandbox.trimTo(pick, base, 'a', 5);
  assert.deepEqual([pick.start, pick.length, pick.offset], [55, 17, 5]);
  sandbox.trimTo(pick, base, 'a', 21);
  assert.deepEqual([pick.start, pick.length, pick.offset], [69, 3, 19], 'не короче трёх секунд');
  sandbox.trimTo(pick, base, 'b', 10);
  assert.deepEqual([pick.start, pick.length, pick.offset], [50, 10, 0]);
  sandbox.trimTo(pick, base, 'b', Infinity);
  assert.deepEqual([pick.start, pick.length, pick.offset], [50, 22, 0], 'не дальше конца клипа');
});

test('дроп — место, где громкость выросла и удержалась', () => {
  near(sandbox.findDrop(shape('1', 200, 60), 0, 200), 60);
  assert.equal(sandbox.findDrop(shape('1', 200, 60), 199.9, 200), null, 'в отрезке негде искать');
});

test('«Дроп под пик» ставит дроп на секунду пика', () => {
  const c = card({ clip: 22, peak: 6, shape: shape('1', 200, 60) });
  const pick = { id: '1', start: 0, length: 22, offset: 0 };
  sandbox.dropUnderPeak(c, pick);
  near(pick.offset - pick.start + 60, 6);
  assert.deepEqual([pick.length, pick.offset], [22, 0], 'музыка по-прежнему на весь клип');
});

test('дроп у самого начала трека: ищем тот, что можно довезти до пика целиком', () => {
  // До дропа на 2-й секунде не хватает четырёх секунд трека: пик на 6-й.
  const early = shape('1', 200, 2);
  for (let i = 100 * 6; i < 110 * 6; i++) early.peaks[i] = 0.05;   // провал и второй подъём на 110-й
  const c = card({ clip: 22, peak: 6, shape: early });
  const pick = { id: '1', start: 0, length: 22, offset: 0 };
  sandbox.dropUnderPeak(c, pick);
  near(pick.offset - pick.start + 110, 6);
  assert.equal(pick.length, 22);
});

test('новый выбор: музыка на весь клип, дроп под пиком', () => {
  const c = card({ clip: 22, peak: 6, shape: shape('1', 200, 60) });
  const pick = { id: '1' };
  sandbox.seatFragment(c, pick);
  assert.deepEqual([pick.start, pick.length, pick.offset], [54, 22, 0]);
});

test('новый выбор на превью короче клипа: всё превью, дроп под пиком', () => {
  const c = card({ clip: 60, peak: 40, shape: shape('1', 30, 10) });
  const pick = { id: '1' };
  sandbox.seatFragment(c, pick);
  assert.deepEqual([pick.start, pick.length, pick.offset], [0, 30, 30]);
});

test('клип без пика: дроп на первой трети клипа', () => {
  const c = card({ clip: 30, shape: shape('1', 200, 60) });
  const pick = { id: '1' };
  sandbox.seatFragment(c, pick);
  near(pick.offset - pick.start + 60, 10);
});

test('подпись времени — с десятыми, поля дорожки — по 10%', () => {
  assert.equal(sandbox.clockFine(72.44), '1:12.4');
  assert.equal(sandbox.clockFine(59.96), '1:00.0');
  assert.equal(sandbox.laneAt(0, 22), 0.1);
  near(sandbox.laneAt(22, 22), 0.9);
  near(sandbox.laneAt(11, 22), 0.5);
});

test('громкость на отрезке ленты', () => {
  const s = { duration: 1, peaks: [0.2, 0.8, 0.4, 0.4, 0.4, 0.4] };
  assert.equal(sandbox.loudnessAt(s, 0, 0.5), 0.8, 'отрезок из нескольких столбиков — самый громкий');
  near(sandbox.loudnessAt(s, 0.125, 0.2084), 0.5);   // между первым и вторым — плавно
  assert.equal(sandbox.loudnessAt(null, 0, 1), 0.18, 'формы нет — ровная полоса');
});
