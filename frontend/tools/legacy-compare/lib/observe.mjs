/* Наблюдение за вызовом и случайные входы.

   canon превращает любое значение в дерево из массивов, которое сравнивается
   через JSON.stringify и в котором различимы NaN, -0, undefined, бесконечности,
   дыры в массивах, Map, Set, символы, BigInt, функции и аксессоры. Объекты из
   разных vm-контекстов сравниваются по виду, а не по прототипам. decode читает
   такое дерево обратно в текст для отчёта.

   Случайность — только через makeRng(сид): один и тот же сид даёт одни и те же
   входы на любой машине и любой версии Node. */

/**
 * Генератор псевдослучайных чисел mulberry32: число в [0, 1).
 * @param {number} seed
 * @returns {() => number}
 */
export function mulberry32(seed) {
  let a = seed | 0
  return function next() {
    a = (a + 0x6d2b79f5) | 0
    let t = Math.imul(a ^ (a >>> 15), 1 | a)
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296
  }
}

/**
 * @typedef {object} Rng
 * @property {() => number} f              число в [0, 1)
 * @property {(n: number) => number} int   целое в [0, n)
 * @property {<T>(list: readonly T[]) => T} pick     случайный элемент
 * @property {(p: number) => boolean} chance         true с вероятностью p
 * @property {<T>(entries: readonly (readonly [T, number])[]) => T} weighted   значение по весам [значение, вес]
 */

/**
 * @param {number} seed
 * @returns {Rng}
 */
export function makeRng(seed) {
  const next = mulberry32(seed)
  return {
    f: next,
    int: (n) => Math.floor(next() * n),
    pick: (list) => /** @type {any} */ (list)[Math.floor(next() * list.length)],
    chance: (p) => next() < p,
    weighted(entries) {
      const total = entries.reduce((sum, entry) => sum + entry[1], 0)
      let x = next() * total
      for (const [value, weight] of entries) if ((x -= weight) < 0) return value
      return /** @type {any} */ (entries[entries.length - 1])[0]
    },
  }
}

function hashText(text) {
  let h = 2166136261
  for (let i = 0; i < text.length; i++) h = Math.imul(h ^ text.charCodeAt(i), 16777619)
  return h >>> 0
}

/**
 * Сид одного случая: от сида прогона, метки функции и номера случая. Так
 * расхождение воспроизводится одним случаем, а не всем прогоном.
 * @param {number} seed
 * @param {string} label
 * @param {number} index
 */
export function caseSeed(seed, label, index) {
  return (hashText(label) + Math.imul(seed, 31) + Math.imul(index, 2654435761)) >>> 0
}

/**
 * @param {unknown} v
 * @param {Set<unknown>} [seen]
 * @returns {any[]}
 */
export function canon(v, seen = new Set()) {
  switch (typeof v) {
    case 'undefined': return ['undef']
    case 'number':
      if (Number.isNaN(v)) return ['nan']
      if (Object.is(v, -0)) return ['-0']
      if (v === Infinity) return ['+inf']
      if (v === -Infinity) return ['-inf']
      return ['n', v]
    case 'string': return ['s', v]
    case 'boolean': return ['b', v]
    case 'bigint': return ['big', String(v)]
    case 'symbol': return ['sym', v.description]
    case 'function': return ['fn', v.name]
    default: break
  }
  if (v === null) return ['null']
  if (seen.has(v)) return ['cycle']
  seen.add(v)
  const tag = Object.prototype.toString.call(v)
  let out
  if (Array.isArray(v)) {
    out = ['arr', Array.from({ length: v.length }, (_, i) => (i in v ? canon(v[i], seen) : ['hole']))]
  } else if (tag === '[object Map]') {
    out = ['map', Array.from(/** @type {Map<unknown, unknown>} */ (v).entries(), ([k, x]) => [canon(k, seen), canon(x, seen)])]
  } else if (tag === '[object Set]') {
    out = ['set', Array.from(/** @type {Set<unknown>} */ (v).values(), (x) => canon(x, seen))]
  } else if (tag === '[object Date]') {
    out = ['date', canon(/** @type {Date} */ (v).getTime())]
  } else if (tag === '[object Error]') {
    const e = /** @type {Error} */ (v)
    out = ['error', String(e.name), String(e.message)]
  } else {
    const entries = []
    for (const key of Reflect.ownKeys(v)) {
      const d = /** @type {PropertyDescriptor} */ (Object.getOwnPropertyDescriptor(v, key))
      const name = typeof key === 'symbol' ? `sym:${key.description}` : key
      if (d.get || d.set) entries.push([name, ['accessor']])
      else entries.push([name, canon(d.value, seen), d.enumerable ? 'e' : 'ne'])
    }
    out = ['obj', tag, entries]
  }
  seen.delete(v)
  return out
}

/**
 * Брошенное: настоящая ошибка — тип и текст, всё остальное — значением.
 * @param {unknown} e
 */
export function canonErr(e) {
  if (e !== null && typeof e === 'object' && Object.prototype.toString.call(e) === '[object Error]') {
    return ['err', String(/** @type {Error} */ (e).name), String(/** @type {Error} */ (e).message)]
  }
  return ['thrown', canon(e)]
}

const LIMIT = 12

/**
 * Дерево canon обратно в читаемый текст; длинные списки обрезаются.
 * @param {any[]} c
 * @returns {string}
 */
export function decode(c) {
  const list = (/** @type {any[][]} */ items, /** @type {(x: any) => string} */ show) =>
    [...items.slice(0, LIMIT).map(show), ...(items.length > LIMIT ? [`…ещё ${items.length - LIMIT}`] : [])].join(', ')
  switch (c[0]) {
    case 'undef': return 'undefined'
    case 'nan': return 'NaN'
    case '-0': return '-0'
    case '+inf': return 'Infinity'
    case '-inf': return '-Infinity'
    case 'n': return String(c[1])
    case 's': return JSON.stringify(c[1])
    case 'b': return String(c[1])
    case 'big': return `${c[1]}n`
    case 'sym': return `Symbol(${c[1] ?? ''})`
    case 'fn': return `[Function ${c[1]}]`
    case 'null': return 'null'
    case 'cycle': return '[цикл]'
    case 'hole': return '<дыра>'
    case 'accessor': return '<аксессор>'
    case 'date': return `Date(${decode(c[1])})`
    case 'error': return `${c[1]}: ${JSON.stringify(c[2])}`
    case 'arr': return `[${list(c[1], decode)}]`
    case 'set': return `Set{${list(c[1], decode)}}`
    case 'map': return `Map{${list(c[1], ([k, v]) => `${decode(k)} => ${decode(v)}`)}}`
    case 'obj': return `{${list(c[2], ([k, v]) => `${k}: ${decode(v)}`)}}`
    case 'err': return `${c[1]}: ${JSON.stringify(c[2])}`
    case 'thrown': return `брошено ${decode(c[1])}`
    default: return JSON.stringify(c)
  }
}

/**
 * Результат «что-то вернули»: не undefined, не null, не false и не пустая строка.
 * @param {any[] | null} c
 */
export function isMeaningful(c) {
  if (!c) return false
  if (c[0] === 'undef' || c[0] === 'null') return false
  if (c[0] === 'b' && c[1] === false) return false
  if (c[0] === 's' && c[1] === '') return false
  return true
}

/**
 * Строки журнала, которые заглушки записали текстом.
 * @param {{ log: any[] }} obs
 * @returns {string[]}
 */
export function logLines(obs) {
  return obs.log[1].map((/** @type {any[]} */ e) => (e[0] === 's' ? e[1] : ''))
}
