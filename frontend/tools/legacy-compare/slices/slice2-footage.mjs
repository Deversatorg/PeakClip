/* Срез 2: геометрия, часы и ключи вставки под клипом.

   Что сверяется: 13 функций. Чистые пришли из модулей как есть
   (shared/media/footage, shared/storage/footageStore,
   features/clip-editor/footageLayout), а footageSummary, footageForBurn и
   restoreFootageState остались в legacy.js обёртками, которые читают перевод,
   карточку клипа и localStorage. footageState и footagePositionLabel остаются
   в legacy.js до этапа 4: они есть в обеих сторонах.

   С 5.6.3 сводку вставки на кнопке вкладки собирает tabSummaryOf
   (features/clip-editor/tabSummary, кнопки — ConnectedClipTabs), а обёртки
   footageSummary и footagePositionLabel из legacy.js ушли. Случай footageSummary
   зовёт pageFootageSummary: на старой стороне — прежнюю обёртку со словарём
   страницы, на новой — сводку вкладки «Вставка» с переводом из того же словаря.

   Входы без допущений о разметке: числа с NaN, ±Infinity, -0 и огромными
   значениями; строки, null, undefined, Symbol, BigInt, объекты с бросающими
   valueOf и toString; выборы без полей и с мусором; карточки без dataset,
   classList, contains, с бросающими геттерами; localStorage отсутствующий,
   бросающий, без getItem, отдающий не строку; записи не-JSON, массивы,
   примитивы, ключи __proto__.

   Сравнивается результат, исключение, состояние footageStates после вызова,
   аргументы после вызова и журнал обращений (чтения карточки, getItem). */

import vm from 'node:vm'

/** @typedef {import('../lib/observe.mjs').Rng} Rng */
/** @typedef {import('../lib/engine.mjs').Env} Env */

const SPECIAL_NUMBERS = [0, -0, 1, -1, 0.5, 0.45, 0.3, 0.6, 2, 12, 12.5, 59.9, 60, 0.1, 0.04, -0.04, 0.039999,
  1e9, -1e9, 1e-9, 1e300, -1e300, NaN, Infinity, -Infinity, Number.MAX_SAFE_INTEGER, Number.MIN_VALUE, 1.4, 0.6,
  0.001, 1.001, 0.999, 0.8, 1.5, 0.05, 1920, 1080, 864, 1056, 0.52, 0.25]

/** @param {Rng} r */
function num(r) {
  const k = r.f()
  if (k < 0.35) return r.pick(SPECIAL_NUMBERS)
  if (k < 0.6) return Math.round((r.f() * 4 - 1) * 100) / 100
  if (k < 0.8) return Math.round(r.f() * 2000) / 10
  if (k < 0.9) return r.f() * 5000
  return (r.f() - 0.5) * 1e6
}

const STRINGS = ['', ' ', '0', '1', '12', '0.5', '-3', '1e3', 'abc', '10px', 'NaN', 'Infinity', '0x10', '  7  ',
  'top', 'bottom', 'TOP', 'Top', '/files/a.mp4', 'null', 'undefined', 'true', '[object Object]', 'я', 'Ё', '😀',
  '0.45', '.5', '5.', '-0', '1,5']

/** @param {Rng} r */
function randomString(r) {
  const alphabet = 'ab/.?#:_-mp4cleanfilesFILESMP 0123456789ЯЁ'
  let s = ''
  const n = r.int(18)
  for (let i = 0; i < n; i++) s += alphabet[r.int(alphabet.length)]
  return s
}

/** @param {Rng} r */
function str(r) {
  return r.chance(0.7) ? r.pick(STRINGS) : randomString(r)
}

/**
 * @param {Rng} r
 * @param {Env} env
 */
function exotic(r, env) {
  switch (r.int(14)) {
    case 0: return Symbol('s')
    case 1: return 10n
    case 2: return () => 1
    case 3: return new Date(0)
    case 4: return { valueOf() { env.log.push('valueOf'); return 7 } }
    case 5: return { valueOf() { throw new Error('valueOf boom') } }
    case 6: return { toString() { env.log.push('toString'); return '/files/x.mp4' } }
    case 7: return { toString() { throw new RangeError('toString boom') } }
    case 8: return []
    case 9: return [5]
    case 10: return [[1]]
    case 11: return {}
    case 12: return { valueOf: () => ({}), toString: () => ({}) } // не приводится к примитиву
    default: return Object.create(null)
  }
}

/**
 * @param {Rng} r
 * @param {Env} env
 */
function any(r, env) {
  const k = r.f()
  if (k < 0.5) return num(r)
  if (k < 0.7) return str(r)
  if (k < 0.8) return r.pick([null, undefined, true, false])
  if (k < 0.95) return exotic(r, env)
  return r.chance(0.5) ? { a: num(r) } : [num(r), str(r)]
}

/** Аргумент-число: чаще разумное число, но и мусор. */
function numArg(/** @type {Rng} */ r, /** @type {Env} */ env) {
  return r.chance(0.8) ? num(r) : any(r, env)
}

/** Чаще все аргументы; иногда меньше — недостающие станут undefined. */
function arity(/** @type {Rng} */ r, /** @type {unknown[]} */ args, /** @type {number} */ min) {
  if (r.chance(0.85)) return args
  return args.slice(0, min + r.int(args.length - min + 1))
}

/**
 * @param {Rng} r
 * @param {Env} env
 */
function genPick(r, env) {
  const k = r.f()
  if (k < 0.04) return null
  if (k < 0.07) return undefined
  if (k < 0.12) return r.pick([0, '', 'abc', 5, true, false, NaN, [], 'x'.repeat(3)])
  /** @type {Record<string, unknown>} */
  const pick = {}
  const typical = r.chance(0.6)
  const field = (/** @type {string} */ name, /** @type {() => unknown} */ typicalValue, p = 0.75) => {
    if (!r.chance(p)) return
    pick[name] = typical ? typicalValue() : any(r, env)
  }
  field('id', () => r.pick(['p_gta5', 'u_abc', 'x', 'p_soap']), 0.9)
  field('title', () => r.pick(['GTA 5', 'Моё', 'Фото', '']), 0.8)
  field('position', () => r.pick(['top', 'bottom', 'top', 'bottom', 'left']), 0.85)
  field('share', () => r.pick([0.3, 0.45, 0.5, 0.6, 0.333, 0.456]))
  field('focus', () => r.pick([0, 0.5, 1, 0.25, 0.123]))
  field('start', () => r.pick([0, 12, 12.5, 59, 0.05, 3.14159]))
  field('volume', () => r.pick([0, 0.2, 1, 0.55, 0.005]))
  field('scale', () => r.pick([1, 1.5, 0.5, 2, 1.0004, 1.001, 0.9996, 0]))
  field('media_type', () => r.pick(['video', 'image']), 0.4)
  field('duration', () => r.pick([5, 60, 120]), 0.4)
  field('ready', () => r.pick([true, false]), 0.3)
  field('hasAudio', () => r.pick([true, false]), 0.2)
  field('kind', () => r.pick(['own', 'preset']), 0.2)
  return pick
}

/**
 * @param {Rng} r
 * @param {Env} env
 */
function genUrl(r, env) {
  const k = r.f()
  if (k < 0.15) return any(r, env)
  if (k < 0.25) return r.pick(['', null, undefined, '/files/', '/files/.mp4', '/files/a.mp4', '.mp4', '/files/a.clean.mp4'])
  return [
    r.pick(['', '/files/', '/files/run/', '/files/run/sub/', 'https://storage.example/b/runs/1/v2/', '/FILES/', 'files/', '//files/', '/files//']),
    r.pick(['clip_1_vertical', 'clip', 'a.b', 'clip_Ё', '.clean', 'x.clean', '']),
    r.pick(['.mp4', '.MP4', '.Mp4', '.clean.mp4', '.CLEAN.MP4', '.mp4x', '.mov', '', '.mp4.mp4', '.clean.clean.mp4']),
    r.pick(['', '?t=17', '?', '??', '?a=b#c', '#t=0.1', '#', '#?x', '?X-Amz-Signature=1', '?x=.mp4']),
  ].join('')
}

const TRS = [
  () => ({}),
  () => null,
  () => undefined,
  () => ({ js_foot_top: 'ВВЕРХУ', js_foot_bottom: 'Внизу' }),
  () => ({ js_foot_top: 'Top', js_foot_bottom: 'Bottom' }),
  () => ({ js_foot_top: 5, js_foot_bottom: 5 }),
  () => ({ js_foot_top: '', js_foot_bottom: '' }),
  () => ({ js_foot_top: null, js_foot_bottom: null }),
  () => ({ js_foot_top: {}, js_foot_bottom: {} }),
  () => ({ js_foot_top: 'İstanbul ẞ', js_foot_bottom: 'ЁЖ' }),
  () => 'строка',
  () => 7,
  () => [],
]
const genTr = (/** @type {Rng} */ r) => r.pick(TRS)()

/** Запись состояния вставки: выбор, отметка «вшито», иногда мусор. */
function genStateValue(/** @type {Rng} */ r, /** @type {Env} */ env) {
  const k = r.f()
  if (k < 0.55) return { pick: genPick(r, env), burned: r.chance(0.5) ? null : any(r, env) }
  if (k < 0.7) return { pick: genPick(r, env) }
  return r.pick([null, undefined, 0, '', 'str', 5, [], {}, true])
}

/**
 * Карточка клипа для footageForBurn: класс вертикальности читается через
 * classList.contains, и в журнале видно, читали ли его вообще.
 * @param {Rng} r
 * @param {Env} env
 */
function cardCase(r, env) {
  const log = env.log
  const states = env.world.footageStates
  const key = r.chance(0.7) ? r.pick(['a', 'k1', 'empty', 'wide', 'photo_clip', '']) : any(r, env)
  // Четверть случаев — «обычный» клип: выбор есть, карточка вертикальная.
  const usual = r.chance(0.3)
  const flag = usual ? true : r.pick([true, false, true, false, 1, 0, 'x', '', null, undefined, NaN, {}])
  const vertical = usual ? true : r.chance(0.6)
  if (usual) states.set(key, { pick: genPick(r, env) || { id: 'x', position: 'top' }, burned: null })
  else if (r.chance(0.6)) states.set(key, genStateValue(r, env))
  const kind = usual ? r.f() * 0.55 : r.f()
  const contains = (/** @type {string} */ name) => {
    log.push(['contains', name])
    return vertical ? flag : false
  }
  /** @returns {unknown[]} */
  const card = () => {
    if (kind < 0.35) return [{ dataset: { clipKey: key }, classList: { contains } }]
    if (kind < 0.55) {
      return [{
        get dataset() {
          log.push(['get dataset'])
          return { get clipKey() { log.push(['get clipKey']); return key } }
        },
        get classList() { log.push(['get classList']); return { contains } },
      }]
    }
    if (kind < 0.62) return [{ classList: { contains } }] // нет dataset
    if (kind < 0.67) return [{ dataset: null, classList: { contains } }]
    if (kind < 0.72) return [{ dataset: {}, classList: { contains } }] // нет clipKey
    if (kind < 0.78) return [{ dataset: { clipKey: key } }] // нет classList
    if (kind < 0.82) return [{ dataset: { clipKey: key }, classList: null }]
    if (kind < 0.86) return [{ dataset: { clipKey: key }, classList: {} }] // нет contains
    if (kind < 0.90) {
      return [{ dataset: { clipKey: key }, classList: { contains() { log.push(['contains boom']); throw new Error('contains boom') } } }]
    }
    if (kind < 0.94) return [r.pick([null, undefined, 5, 'str', true, [], NaN])]
    if (kind < 0.97) return []
    return [{ dataset: { clipKey: key }, classList: { contains } }, 'лишний аргумент']
  }
  const args = card()
  return { args, input: { args, flag, vertical, footageStates: new Map(states) } }
}

/** Сохранённая запись: JSON-текст всех мастей. */
function genSavedText(/** @type {Rng} */ r) {
  const k = r.f()
  if (k < 0.12) return null
  if (k < 0.16) return ''
  if (k < 0.18) return 'null'
  if (k < 0.28) return r.pick(['{не json', '{', '[', 'undefined', "{'a':1}", '{"pick":', '{"pick":{"id":"x"}', 'NaN', '01', '"', '\u0000'])
  if (k < 0.33) {
    return r.pick([
      '{"pick":{"id":"x","__proto__":{"polluted":1}},"burned":"a"}',
      '{"__proto__":{"pick":{"id":"z"}},"burned":"b"}',
      '{"pick":{"id":"x","constructor":{"prototype":{"polluted":2}}}}',
      '{"pick":{"id":"y","__proto__":null}}',
      '{"pick":{"id":1e999}}',
    ])
  }
  if (k < 0.40) return JSON.stringify(r.pick([42, 'str', true, false, 0, '', [], [1, 2], [{ pick: { id: 'x' } }], {}, { burned: 'a' }, { pick: null }]))
  const pickPart = () => {
    const kk = r.f()
    if (kk < 0.15) return undefined
    if (kk < 0.25) return null
    if (kk < 0.33) return r.pick(['', 'abc', 0, 5, true, false, [], {}, { title: 'без id' }, { id: '' }, { id: 0 }, { id: null }, { id: false }])
    if (kk < 0.45) return { id: r.pick(['u_abc', 'x', 5, true, {}, [1]]) }
    /** @type {Record<string, unknown>} */
    const o = { id: r.pick(['u_abc', 'p_gta5', 'x']) }
    if (r.chance(0.6)) o.title = r.pick(['Моё', '', 5, null])
    if (r.chance(0.6)) o.position = r.pick(['top', 'bottom', 'left', null, 5])
    if (r.chance(0.6)) o.share = r.pick([0.3, 0.5, '0.5', null, 'abc', 2])
    if (r.chance(0.5)) o.focus = r.pick([0, 0.5, 1, null])
    if (r.chance(0.5)) o.start = r.pick([0, 12, '12', null, -3])
    if (r.chance(0.5)) o.volume = r.pick([0, 0.2, null])
    if (r.chance(0.5)) o.scale = r.pick([1, 1.5, 0, null, '2'])
    if (r.chance(0.5)) o.media_type = r.pick(['image', 'video', null, 5])
    if (r.chance(0.3)) o.duration = r.pick([5, 60, null])
    if (r.chance(0.2)) o.ready = true
    if (r.chance(0.2)) o.extra = { deep: [1, { x: null }] }
    return o
  }
  const burnedPart = () => {
    const kk = r.f()
    if (kk < 0.25) return undefined
    if (kk < 0.4) return null
    if (kk < 0.5) return r.pick([42, 0, true, false, [], {}, ['a']])
    return r.pick(['u_abc|bottom|0.50|0.50|0.0|0.00', '', 'x', 'p_gta5|top|0.30|0.50|12.0|0.00|1.50'])
  }
  /** @type {Record<string, unknown>} */
  const saved = {}
  const p = pickPart()
  const b = burnedPart()
  if (r.chance(0.5)) {
    if (p !== undefined) saved.pick = p
    if (b !== undefined) saved.burned = b
  } else {
    if (b !== undefined) saved.burned = b
    if (p !== undefined) saved.pick = p
  }
  if (r.chance(0.1)) saved.other = 1
  return JSON.stringify(saved)
}

/**
 * restoreFootageState: память браузера в разных состояниях и запись в ней.
 * @param {Rng} r
 * @param {Env} env
 */
function restoreCase(r, env) {
  const sb = env.world
  const log = env.log
  const domKey = r.chance(0.7) ? r.pick(['k1', 'k2', 'a', '', 'card-7']) : any(r, env)
  const runId = r.chance(0.5) ? r.pick(['run1', '', null, undefined, 'r/2', 7, 0]) : any(r, env)
  const candidate = r.chance(0.5) ? r.pick(['cand1', '', null, undefined, 'c', 0, 12]) : any(r, env)
  const preset = r.chance(0.2)
  if (preset) sb.footageStates.set(domKey, genStateValue(r, env))
  const stored = genSavedText(r)
  const returnsFor = r.chance(0.85) // иногда запись лежит под другим ключом
  const mode = r.f()
  const getItem = (/** @type {unknown} */ key) => {
    log.push(['getItem', typeof key === 'string' ? key : String(key)])
    return returnsFor ? stored : null
  }
  const weirdValue = r.pick([42, {}, true, undefined, ['null'], { toString: () => '{"pick":{"id":"w"}}' }, NaN, 0])
  let memory
  if (mode < 0.7) {
    sb.localStorage = { getItem }
    memory = 'localStorage'
  } else if (mode < 0.75) {
    delete sb.localStorage
    memory = 'нет localStorage'
  } else if (mode < 0.8) {
    Object.defineProperty(sb, 'localStorage', {
      configurable: true,
      enumerable: true,
      get() { log.push(['get localStorage boom']); throw new Error('SecurityError') },
    })
    memory = 'геттер localStorage бросает'
  } else if (mode < 0.85) {
    sb.localStorage = { getItem() { log.push(['getItem boom']); throw new Error('boom') } }
    memory = 'getItem бросает'
  } else if (mode < 0.88) {
    sb.localStorage = {}
    memory = 'нет getItem'
  } else if (mode < 0.9) {
    sb.localStorage = null
    memory = 'localStorage === null'
  } else {
    sb.localStorage = { getItem(/** @type {unknown} */ key) { log.push(['getItem weird', key]); return weirdValue } }
    memory = 'getItem отдаёт не строку'
  }
  const args = arity(r, [domKey, runId, candidate], 0)
  return { args, input: { args, memory, stored, recordUnderOtherKey: !returnsFor, stateBefore: preset } }
}

/** Состояние страницы, которое функции вставки могут изменить. */
function after(/** @type {Env} */ env) {
  return { footageStates: env.world.footageStates }
}

/**
 * Начало случая: пустое состояние страницы, настоящий t, безопасный localStorage.
 * @param {(r: Rng, env: Env) => import('../lib/engine.mjs').Made} make
 */
function fresh(make) {
  return (/** @type {Rng} */ r, /** @type {Env} */ env) => {
    const sb = env.world
    sb.footageStates = new Map()
    sb.t = sb.realT
    Object.defineProperty(sb, 'localStorage', {
      value: { getItem() { env.log.push(['unexpected getItem']); return null } },
      writable: true,
      configurable: true,
      enumerable: true,
    })
    const made = make(r, env)
    return { ...made, after: () => after(env) }
  }
}

/** Случай над числами и строками: только аргументы. */
const plain = (/** @type {(r: Rng, env: Env) => unknown[]} */ args) => fresh((r, env) => ({ args: arity(r, args(r, env), 0) }))

/** @type {import('../lib/engine.mjs').Slice} */
export default {
  id: 2,
  title: 'геометрия, часы и ключи вставки (shared/media/footage, shared/storage/footageStore, features/clip-editor/footageLayout)',
  base: '7a62234',
  // С 5.6.1 подпись положения — в tabSummary.ts (общая с кнопкой вкладки), а
  // legacy.js отдаёт ей перевод через sayIn.
  modules: ['shared/storage/footageStore.ts', 'features/clip-editor/footageLayout.ts'],
  // С 6.5б-2 legacy.js не импортирует shared/media/footage (чистый мастер и
  // подготовка — footageFileActions), с 6.6г-а4 — tabSummary (подписи
  // субтитров собирает editorPageCards): их функции сверяются напрямую.
  directModules: ['shared/media/footage.ts', 'features/clip-editor/tabSummary.ts'],
  functions: ['footageStoreKey', 'footageState', 'restoreFootageState', 'footageLayoutKey', 'footageClock', 'footageCleanUrl',
    'footageSummary', 'footageForBurn', 'footageGeometry', 'footageBand', 'footageCover',
    'footagePlacement', 'footageDrift', 'footageCatchUp'],
  oldHelpers: ['footagePositionLabel'],
  oldConsts: ['FOOTAGE_DEFAULTS'],
  sameConsts: ['FOOTAGE_DEFAULTS'],
  stubs(tools) {
    const realT = tools.realFunction('t')
    const world = {
      footageStates: new Map(),
      t: realT,
      realT,
      stubT: (/** @type {any} */ tr, /** @type {string} */ key, /** @type {unknown} */ fallback) => (tr && tr[key]) || fallback,
    }
    // The React panel now owns footage state. Keep the comparison world's
    // adapter backed by the same per-case Map used by the old implementation.
    world.footageSelectionStore = {
      has: (key) => world.footageStates.has(key),
      ensure: (key) => {
        if (!world.footageStates.has(key)) world.footageStates.set(key, { pick: null, burned: null })
        return world.footageStates.get(key)
      },
      setState: (key, state) => {
        world.footageStates.set(key, state)
        return state
      },
    }
    // Как страница переводит сводку вставки: старая обёртка со словарём, новая —
    // сводка вкладки с переводом через функцию (тот же t этой стороны).
    world.pageFootageSummary = (/** @type {unknown[]} */ ...args) => {
      if (tools.kind === 'old') return world.footageSummary(...args)
      const [pick, tr] = args
      const none = { title: { values: null, off: false }, subs: undefined, color: undefined, music: undefined, frame: undefined }
      return tools.exported('tabSummaryOf')('footage', { ...none, footage: pick },
        (/** @type {string} */ key, /** @type {string} */ fallback) => world.t(tr, key, fallback)).value
    }
    return world
  },
  cases: {
    footageStoreKey: plain((r, env) => [any(r, env), any(r, env), any(r, env)]),
    footageLayoutKey: plain((r, env) => [genPick(r, env)]),
    footageClock: plain((r, env) => [numArg(r, env), numArg(r, env), numArg(r, env)]),
    footageCleanUrl: plain((r, env) => [genUrl(r, env)]),
    footageGeometry: plain((r, env) => [numArg(r, env), numArg(r, env), genPick(r, env)]),
    footageBand: plain((r, env) => [numArg(r, env), numArg(r, env), numArg(r, env), numArg(r, env), numArg(r, env)]),
    footageCover: plain((r, env) => [numArg(r, env), numArg(r, env), numArg(r, env), numArg(r, env)]),
    footagePlacement: plain((r, env) => [numArg(r, env), numArg(r, env), numArg(r, env), numArg(r, env), numArg(r, env)]),
    footageDrift: plain((r, env) => [numArg(r, env), numArg(r, env), numArg(r, env)]),
    footageCatchUp: plain((r, env) => [numArg(r, env)]),
    // Перевод страницы: то настоящий t из legacy.js, то заглушка.
    footageSummary: fresh((r, env) => {
      env.world.t = r.chance(0.5) ? env.world.realT : env.world.stubT
      return { fn: 'pageFootageSummary', args: arity(r, [genPick(r, env), genTr(r)], 0) }
    }),
    footageForBurn: fresh((r, env) => cardCase(r, env)),
    restoreFootageState: fresh((r, env) => restoreCase(r, env)),
  },
  tags(label, obs) {
    if (label !== 'restoreFootageState') return []
    return obs.log[1].some((/** @type {any[]} */ e) => e[0] === 'arr' && e[1][0]?.[1] === 'getItem') ? ['память прочитана'] : []
  },
  // Прототипы не засорены записью с ключами __proto__ ни в одной из сторон.
  check({ oldSide, newSide }) {
    const problems = []
    for (const side of [oldSide, newSide]) {
      if (vm.runInContext('({}).polluted', side.sandbox) !== undefined) problems.push(`прототип засорён (${side.kind})`)
    }
    if (/** @type {any} */ ({}).polluted !== undefined) problems.push('прототип основного мира засорён')
    return problems
  },
  mutations: [
    // --- модули
    { id: 'M01-clock-nullish', file: 'shared/media/footage.ts', from: 'Math.max(0.1, Number(duration) || 60)', to: 'Math.max(0.1, Number(duration) ?? 60)' },
    {
      id: 'M02-clean-url-guard',
      file: 'shared/media/footage.ts',
      from: String.raw` || /\.clean\.mp4$/i.test(path)) return ''`,
      to: ") return ''",
    },
    { id: 'M03-geometry-nullish', file: 'shared/media/footage.ts', from: 'Number(pick.share) || 0.45', to: 'Number(pick.share) ?? 0.45' },
    { id: 'M04-drift-third', file: 'shared/media/footage.ts', from: 'if (drift > length / 2) drift -= length', to: 'if (drift > length / 3) drift -= length' },
    { id: 'M05-catchup-boundary', file: 'shared/media/footage.ts', from: 'Math.abs(drift) < 0.04', to: 'Math.abs(drift) <= 0.04' },
    { id: 'M06-band-focus-default', file: 'shared/media/footage.ts', from: 'Math.max(0, Number(focus) || 0)', to: 'Math.max(0, Number(focus) || 0.5)' },
    { id: 'M07-cover-center', file: 'shared/media/footage.ts', from: 'sx: (w - sw) / 2,', to: 'sx: (w - sw) / 3,' },
    { id: 'M08-placement-fill', file: 'shared/media/footage.ts', from: 'fill: dw < width - 0.5 || dh < height - 0.5', to: 'fill: dw < width - 0.4 || dh < height - 0.5' },
    { id: 'M09-store-key-nullish', file: 'shared/storage/footageStore.ts', from: '${candidate || domKey}', to: '${candidate ?? domKey}' },
    { id: 'M10-read-pick-without-id', file: 'shared/storage/footageStore.ts', from: 'pick: pick && pick.id ?', to: 'pick: pick ?' },
    {
      id: 'M11-read-burned-any',
      file: 'shared/storage/footageStore.ts',
      from: "burned: typeof burned === 'string' ? burned : null",
      to: 'burned: burned ?? null',
    },
    { id: 'M12-defaults-focus', file: 'shared/media/footage.ts', from: '  focus: 0.5,\n  start: 0,', to: '  focus: 0.4,\n  start: 0,' },
    { id: 'M13-layout-key-start', file: 'features/clip-editor/footageLayout.ts', from: 'Number(pick.start).toFixed(1)', to: 'Number(pick.start).toFixed(2)' },
    {
      id: 'M14-burn-eager-vertical',
      file: 'features/clip-editor/footageLayout.ts',
      from: 'if (!pick || !isVertical()) return null',
      to: 'const v = isVertical()\n  if (!pick || !v) return null',
    },
    {
      id: 'M15-summary-eager-label',
      file: 'features/clip-editor/footageLayout.ts',
      from: "if (!pick) return ''",
      to: "label('top')\n  if (!pick) return ''",
    },
    { id: 'M16-burn-volume', file: 'features/clip-editor/footageLayout.ts', from: 'volume: Number(pick.volume) || 0,', to: 'volume: Number(pick.volume),' },
    // --- обёртки и импорты в legacy.js
    {
      id: 'L01-wrapper-wrong-class',
      file: 'legacy.js',
      from: "() => card.classList.contains('clip--v'));",
      to: "() => card.classList.contains('clip--h'));",
    },
    {
      id: 'L02-wrapper-eager-class',
      file: 'legacy.js',
      from: "() => card.classList.contains('clip--v'));",
      to: "(card.classList.contains('clip--v') ? () => true : () => false));",
    },
    {
      id: 'L03-restore-sets-empty',
      file: 'legacy.js',
      from: 'if (saved) footageSelectionStore.setState(domKey, saved);',
      to: 'footageSelectionStore.setState(domKey, saved || { pick: null, burned: null });',
    },
    {
      id: 'L04-restore-no-early-return',
      file: 'legacy.js',
      from: '  if (footageSelectionStore.has(domKey)) return;\n  try {\n    const saved = readFootageState',
      to: '  try {\n    const saved = readFootageState',
    },
    {
      id: 'L05-restore-key-args',
      file: 'legacy.js',
      from: 'readFootageState(localStorage, runId, candidate, domKey);',
      to: 'readFootageState(localStorage, runId, candidate);',
    },
    {
      id: 'L06-summary-eager-label',
      file: 'features/clip-editor/tabSummary.ts',
      from: "    return { value: footageSummary(pick, position => footagePositionLabel(say, position)), style: '', on: !!pick }",
      to: "    footagePositionLabel(say, pick?.position as FootagePosition)\n    return { value: footageSummary(pick, position => footagePositionLabel(say, position)), style: '', on: !!pick }",
    },
    {
      id: 'L07-summary-wrong-tr',
      file: 'features/clip-editor/tabSummary.ts',
      from: 'position => footagePositionLabel(say, position)),',
      to: 'position => footagePositionLabel((_key: string, fallback: string) => fallback, position)),',
    },
    {
      id: 'L08-import-alias-typo',
      file: 'legacy.js',
      from: 'footageForBurn as footageForBurnOf,',
      to: 'footageForBurn as footageForBurnOff,',
    },
    {
      id: 'L09-restore-swallow-nothing',
      file: 'legacy.js',
      from: '  } catch { /* приватный режим — просто без памяти */ }\n}\n\nfunction storeFootage',
      to: '  } catch (e) { if (!(e instanceof SyntaxError)) throw e; }\n}\n\nfunction storeFootage',
    },
  ],
}
