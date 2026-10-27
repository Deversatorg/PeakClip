/* Срез 1: музыкальная лента (shared/media/musicLane.ts).

   Что сверяется: 15 функций ленты. Семь чистых (clampTo, clockFine, laneAt,
   slipTo, trimTo, findDrop, loudnessAt) пришли из модуля как есть, восемь
   читают карточку клипа и остались в legacy.js обёртками (musicLane,
   trackDuration, clipDuration, clipPeak, musicFragment, slipBase,
   dropUnderPeak, seatFragment) над чистым ядром модуля.

   Входы: карточки без ленты, без блока .clip__music, с мусором в атрибутах;
   выборы с NaN, строками, null; формы звука с дырами и мусором в пиках. */

/** @typedef {import('../lib/observe.mjs').Rng} Rng */

const rnd = (/** @type {Rng} */ r, /** @type {number} */ a, /** @type {number} */ b) => a + r.f() * (b - a)
const weird = (/** @type {Rng} */ r) =>
  r.pick([undefined, null, NaN, Infinity, -Infinity, 0, -0, -5, 'abc', '12', '', true, {}, []])

/** @param {Rng} r */
function num(r) {
  const x = r.f()
  if (x < 0.5) return Math.round(rnd(r, 0, 300) * 10) / 10
  if (x < 0.65) return rnd(r, 0, 300)
  if (x < 0.8) return r.pick([0, 0.04, 0.05, 0.06, 1, 3, 22, 29.95, 30, 60, 200])
  return weird(r)
}

/**
 * @param {Rng} r
 * @param {number} n
 * @param {number} kind
 */
function peaksOf(r, n, kind) {
  const out = []
  const drop = rnd(r, 0, n || 1)
  for (let i = 0; i < n; i++) {
    if (kind === 0) out.push(Math.max(0.06, r.f()))
    else if (kind === 1) out.push(i < drop ? 0.1 : 0.9)
    else out.push(r.pick([0.06, 0.5, 1, NaN, undefined, '0.3', null]))
  }
  return out
}

/** @param {Rng} r */
function shapeOf(r) {
  const x = r.f()
  if (x < 0.12) return null
  if (x < 0.16) return undefined
  const duration = r.pick([30, 200, 12.5, 60, 1, 0, NaN, rnd(r, 1, 300), rnd(r, 1, 300)])
  const n = r.pick([0, 1, 2, 5, 12, 30, 60, 180, 360, 1200, 6 * (Number.isFinite(duration) ? Math.round(duration) : 30)])
  return {
    kind: 'full',
    id: r.pick(['1', '1', '2', undefined]),
    duration,
    peaks: peaksOf(r, n, r.pick([0, 1, 1, 1, 2])),
    title: 'x',
    source: 'y',
  }
}

/**
 * Карточка клипа: лента с формой звука и блок .clip__music с длиной и пиком;
 * лента бывает без блока, а блок — без ленты.
 * @param {Rng} r
 */
function cardOf(r) {
  const lane = r.f() < 0.08 ? null : { dataset: {}, shape: shapeOf(r) }
  const box =
    r.f() < 0.25
      ? null
      : {
          dataset: {
            duration: r.pick(['22', '60', '30', '300', '0', '', undefined, 'abc', '5.5', '0.2', 22, '1e3', '-4', null, String(rnd(r, 1, 120))]),
            peak: r.pick(['', '', '6', '0', '40', '25.3', '-1', 'abc', undefined, '100', String(rnd(r, 0, 60)), null]),
          },
        }
  return { lane, box, querySelector: (/** @type {string} */ sel) => (sel === '.clip__music-lane' ? lane : sel === '.clip__music' ? box : null) }
}

/** Лента есть, блока .clip__music нет: форма — нет / есть. */
function cardWithoutBox(/** @type {Rng} */ r) {
  const lane = { dataset: {}, shape: r.pick([null, undefined, shapeOf(r), shapeOf(r)]) }
  return { lane, querySelector: (/** @type {string} */ sel) => (sel === '.clip__music-lane' ? lane : null) }
}

/** @param {Rng} r */
function pickOf(r) {
  /** @type {Record<string, unknown>} */
  const p = {}
  if (r.f() < 0.9) p.id = r.pick(['1', '1', '2'])
  for (const k of ['start', 'length', 'offset', 'duration']) if (r.f() < 0.8) p[k] = num(r)
  if (r.f() < 0.3) p.extra = 'keep'
  return p
}

/**
 * Карточка и выбор «на пороге приклейки»: край области лежит в 0,055 с от края
 * трека или клипа, и порог 0,05 решает иначе, чем 0,06. Случайный вход почти
 * никогда сюда не попадает: начало и место округляются до десятых секунды, а
 * край должен совпасть с краем трека или клипа с точностью до сотых.
 * @param {Rng} r
 */
function thresholdCase(r) {
  const tenth = (/** @type {number} */ x) => Math.round(x * 10) / 10
  const length = r.pick([3, 4, 5, 8, 10])
  const trackEnd = tenth(rnd(r, length, 60)) // start + length
  const clipEnd = tenth(rnd(r, length, 60)) // offset + length
  const atTrack = r.chance(0.5) // порог у конца трека, иначе у конца клипа
  const lane = {
    dataset: {},
    shape: { kind: 'full', id: '1', duration: atTrack ? trackEnd + 0.055 : trackEnd, peaks: peaksOf(r, 40, 0), title: 'x', source: 'y' },
  }
  const box = { dataset: { duration: String(atTrack ? clipEnd + 6 : clipEnd + 0.055), peak: r.pick(['', '6', '12']) } }
  const card = { lane, box, querySelector: (/** @type {string} */ sel) => (sel === '.clip__music-lane' ? lane : sel === '.clip__music' ? box : null) }
  return [card, { id: '1', start: tenth(trackEnd - length), offset: tenth(clipEnd - length), length }]
}

/**
 * Основа подрезки: чаще настоящая (её отдаёт старая slipBase), иначе случайная.
 * @param {Rng} r
 * @param {import('../lib/engine.mjs').Env} env
 * @param {unknown} card
 * @param {Record<string, unknown>} pick
 */
function baseOf(r, env, card, pick) {
  if (r.f() < 0.6) {
    try {
      return JSON.parse(JSON.stringify(env.old.slipBase(card, { ...pick })))
    } catch {
      /* настоящая основа не вышла — ниже случайная */
    }
  }
  return { a: num(r), b: num(r), p: num(r), trackLen: num(r), clipLen: num(r), minLen: num(r), glueL: r.f() < 0.5, glueR: r.f() < 0.5 }
}

/** @param {Rng} r */
function range(r) {
  const from = r.pick([num(r), num(r), 0, rnd(r, 0, 100)])
  const to = r.pick([num(r), num(r), 200, rnd(r, 0, 300)])
  return [from, to]
}

/** @type {import('../lib/engine.mjs').Slice} */
export default {
  id: 1,
  title: 'музыкальная лента (shared/media/musicLane)',
  base: '4ca9a2a',
  modules: ['shared/media/musicLane.ts'],
  functions: ['clampTo', 'musicLane', 'clockFine', 'trackDuration', 'clipDuration', 'clipPeak', 'laneAt', 'musicFragment',
    'slipBase', 'slipTo', 'trimTo', 'findDrop', 'dropUnderPeak', 'seatFragment', 'loudnessAt'],
  helpers: ['dropTarget'],
  oldConsts: ['MIN_FRAGMENT', 'PREVIEW_SECONDS', 'LANE_MARGIN'],
  sameConsts: ['PREVIEW_SECONDS', 'LANE_MARGIN'],
  cases: {
    musicLane: (r) => ({ args: [cardOf(r)] }),
    trackDuration: (r) => ({ args: [cardOf(r), pickOf(r)] }),
    'trackDuration/без выбора': (r) => ({ fn: 'trackDuration', args: [cardOf(r), null] }),
    clipDuration: (r) => ({ args: [cardOf(r)] }),
    clipPeak: (r) => ({ args: [cardOf(r)] }),
    musicFragment: (r) => ({ args: [cardOf(r), pickOf(r)] }),
    slipBase: (r) => ({ args: [cardOf(r), pickOf(r)] }),
    // Пишут в выбор: вместе с результатом сравнивается и выбор после вызова (и после исключения).
    dropUnderPeak: (r) => ({ args: [cardOf(r), pickOf(r)] }),
    seatFragment: (r) => ({ args: [cardOf(r), pickOf(r)] }),
    'slipBase/у порога': (r) => ({ fn: 'slipBase', args: thresholdCase(r) }),
    'dropUnderPeak/у порога': (r) => ({ fn: 'dropUnderPeak', args: thresholdCase(r) }),
    'dropUnderPeak/нет блока': (r) => ({ fn: 'dropUnderPeak', args: [cardWithoutBox(r), pickOf(r)] }),
    'seatFragment/нет блока': (r) => ({ fn: 'seatFragment', args: [cardWithoutBox(r), pickOf(r)] }),
    clampTo: (r) => ({ args: [num(r), num(r), num(r)] }),
    clockFine: (r) => ({ args: [num(r)] }),
    laneAt: (r) => ({ args: [num(r), num(r)] }),
    slipTo: (r, env) => {
      const card = cardOf(r)
      const pick = pickOf(r)
      const base = baseOf(r, env, card, pick)
      return { args: [pick, base, num(r)] }
    },
    trimTo: (r, env) => {
      const card = cardOf(r)
      const pick = pickOf(r)
      const base = baseOf(r, env, card, pick)
      const at = num(r)
      return { args: [pick, base, r.pick(['a', 'b', 'a', 'b', 'x', undefined]), at] }
    },
    findDrop: (r) => ({ args: [shapeOf(r), ...range(r)] }),
    loudnessAt: (r) => ({ args: [shapeOf(r), ...range(r)] }),
  },
  // Поломки модуля. Чувствительность сверки: каждая обязана дать расхождение.
  mutations: [
    { id: 'cell-nullish', file: 'shared/media/musicLane.ts', from: 'return v === undefined ? NaN : v', to: 'return v ?? NaN' },
    // Пик читается до проверки формы звука: у карточки без ленты и без блока это падение.
    {
      id: 'eager-peak',
      file: 'shared/media/musicLane.ts',
      from: '  const { shape } = target\n  if (!shape) return',
      to: '  const { shape } = target\n  void target.peak\n  if (!shape) return',
    },
    { id: 'glue-near', file: 'shared/media/musicLane.ts', from: 'const near = 0.05', to: 'const near = 0.06' },
    { id: 'min-length', file: 'shared/media/musicLane.ts', from: 'Math.max(0.5, Math.min(trackLen, clipLen))', to: 'Math.max(0.6, Math.min(trackLen, clipLen))' },
    { id: 'seat-length', file: 'shared/media/musicLane.ts', from: 'pick.length = undefined', to: 'pick.length = 5' },
    {
      id: 'trim-edge',
      file: 'shared/media/musicLane.ts',
      from: "if (edge === 'a') a = clampTo(at, Math.max(0, base.p), base.b - base.minLen)",
      to: "if (edge === 'a') a = clampTo(at, Math.max(0, base.p), base.b - base.minLen - 0.1)",
    },
  ],
}
