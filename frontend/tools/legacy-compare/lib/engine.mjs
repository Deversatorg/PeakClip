/* Сверка: одни и те же случайные входы идут в старую и в новую функцию, а
   потом сравнивается всё наблюдаемое — результат, исключение (тип и текст),
   аргументы после вызова (мутации), состояние, которое функция могла
   изменить, и журнал обращений заглушек.

   Срез (slice) описывает только своё: какие функции сравнивать, как строить
   для них входы, какие нужны заглушки и какие намеренные поломки проверяют
   чувствительность сверки. Остальное — здесь. */

import { buildSide } from './world.mjs'
import { diskReader, gitReader, withMutation } from './source.mjs'
import { canon, canonErr, caseSeed, decode, isMeaningful, makeRng } from './observe.mjs'

/**
 * Один случай: что вызвать и с чем.
 * @typedef {object} Made
 * @property {string} [fn]            вызываемая функция, если она не совпадает с меткой случая
 * @property {unknown[]} args         аргументы вызова
 * @property {unknown} [input]        что печатать как «вход» при расхождении (по умолчанию args)
 * @property {unknown} [watch]        что считать «аргументами после вызова» (по умолчанию args; null — не сравнивать)
 * @property {() => unknown} [after]  состояние, которое функция могла изменить, — читается после вызова
 */

/**
 * @typedef {object} Env
 * @property {'old' | 'new'} side
 * @property {Record<string, any>} world   песочница этой стороны
 * @property {Record<string, any>} old     песочница старой стороны (если вход строится старой функцией)
 * @property {{ log: unknown[], [key: string]: any }} cur   служебное состояние стороны
 * @property {unknown[]} log               журнал обращений текущего случая
 */

/**
 * @typedef {object} Observation
 * @property {boolean} threw
 * @property {any[] | null} error
 * @property {any[] | null} result
 * @property {any[] | null} args
 * @property {any[] | null} after
 * @property {any[]} log
 */

/**
 * @typedef {object} Slice
 * @property {number | string} id
 * @property {string[]} [sources]             исходники обёрток (по умолчанию legacy.js)
 * @property {string} title
 * @property {string} base                    коммит перед срезом: от него берётся старый legacy.js
 * @property {string[]} modules               модули новой стороны (от frontend/src), которые legacy.js импортирует
 * @property {string[]} [oldModules]          модули старой стороны, нужные старому коду (берутся на базовом коммите)
 * @property {string[]} [directModules]       модули новой стороны, которые legacy.js сам не импортирует: их функции сверяются напрямую
 * @property {boolean} [runSnapshot]          новая сторона: CURRENT_JOB, LAST_CLIPS и LAST_PARTIAL — свойства снимка провайдера (6.1б)
 * @property {boolean} [runFlags]             новая сторона: RUN_SETTLED…RUN_UNION — поля флагов прогона страницы (6.3)
 * @property {boolean} [editorSession]        новая сторона: STAGE_KEYS и STAGE_KEY — свойства сессии окна (6.2)
 * @property {string[]} functions             имена функций: в старом legacy.js это функции, в новом — импорт или обёртка
 * @property {string[]} [helpers]             ещё функции нового legacy.js, нужные обёрткам
 * @property {string[]} [oldHelpers]          ещё функции старого legacy.js, нужные старому коду
 * @property {string[]} [oldConsts]           константы старого legacy.js, нужные старому коду
 * @property {string[]} [sameConsts]          константы, которые обязаны остаться теми же (старая — вырезка, новая — импорт)
 * @property {(tools: any) => Record<string, any>} [stubs]   заглушки и состояние песочницы (на каждую сторону свои)
 * @property {Record<string, (r: import('./observe.mjs').Rng, env: Env) => Made>} cases   по метке: построить случай
 * @property {(label: string, obs: Observation) => string[]} [tags]   какие ветки прошёл случай (для отчёта)
 * @property {(label: string, data: {after: unknown, log: unknown[], result: unknown}, env: Env) => {after: unknown, log: unknown[], result: unknown}} [project]   наблюдаемые эффекты без внутренних чтений, когда срез меняет способ чтения входа
 * @property {(sides: { oldSide: import('./world.mjs').World, newSide: import('./world.mjs').World }) => string[]} [check]   дополнительные проверки; вернуть описания нарушений
 * @property {{ id: string, reason: string, accepted: string }[]} [knownDifferences]   намеренные отличия новой стороны от старой: чем отличается, почему и как сверка это принимает (печатаются в отчёте; всё остальное сверяется как раньше)
 * @property {import('./source.mjs').Mutation[]} mutations
 * @property {boolean} [async]                         функции среза асинхронные: результат дожидается (await)
 * @property {(side: import('./world.mjs').World) => (() => void) | void} [hostScope]   перед каждым случаем подменить то, что читают модули в основном контуре (fetch, console); возвращает откат
 */

const SHOWN_PER_FUNCTION = 3
const CLIP = 900

/** @param {string} text */
const clip = (text) => (text.length > CLIP ? `${text.slice(0, CLIP)}…` : text)

/**
 * Старая сторона — из git на базовом коммите, новая — из рабочей копии.
 * @param {Slice} slice
 * @param {{ base?: string }} opts
 */
export async function openSlice(slice, opts) {
  const oldSide = await buildSide('old', slice, { reader: gitReader(opts.base ?? slice.base) })
  const newSide = await buildSide('new', slice, { reader: diskReader() })
  return { oldSide, newSide }
}

/**
 * Один случай на одной стороне.
 * @param {Slice} slice
 * @param {import('./world.mjs').World} side
 * @param {import('./world.mjs').World} oldSide
 * @param {string} label
 * @param {number} seed
 * @returns {Promise<Observation>}
 */
async function observe(slice, side, oldSide, label, seed) {
  const cur = side.cur
  cur.log = []
  /** @type {Env} */
  const env = { side: side.kind, world: side.sandbox, old: oldSide.sandbox, cur, log: cur.log }
  const made = /** @type {Slice['cases'][string]} */ (slice.cases[label])(makeRng(seed), env)
  cur.log.length = 0
  // Модули среза живут в основном контуре, а не в песочнице: то, что они читают
  // из глобалов (fetch, console), срез подменяет на время случая.
  const leave = slice.hostScope?.(side)
  let result
  let error
  let threw = false
  try {
    result = side.sandbox[made.fn ?? label](...made.args)
    if (slice.async) result = await result
  } catch (e) {
    threw = true
    error = e
  } finally {
    leave?.()
  }
  // Журнал снимается раньше остального: разбор значений может дёрнуть прокси.
  const observed = { after: made.after ? made.after() : null, log: [...cur.log], result }
  const projected = slice.project?.(label, observed, env) ?? observed
  const log = canon(projected.log)
  return {
    threw,
    error: threw ? canonErr(error) : null,
    result: threw ? null : canon(projected.result),
    args: made.watch === null ? null : canon(made.watch ?? made.args),
    after: made.after ? canon(projected.after) : null,
    log,
  }
}

/**
 * 'same' — одно и то же; 'message' — отличается только текст исключения (V8
 * вписывает в него имя вызванного выражения, а оно у вынесенной функции другое);
 * 'different' — расхождение.
 * @param {Observation} a
 * @param {Observation} b
 * @param {boolean} strict
 */
function compareObservations(a, b, strict) {
  if (JSON.stringify(a) === JSON.stringify(b)) return 'same'
  if (!strict && a.error?.[0] === 'err' && b.error?.[0] === 'err') {
    const bare = (/** @type {Observation} */ o) => JSON.stringify({ ...o, error: ['err', o.error?.[1]] })
    if (bare(a) === bare(b)) return 'message'
  }
  return 'different'
}

/**
 * @param {Observation} o
 * @param {keyof Observation} field
 */
function show(o, field) {
  const value = o[field]
  return value === null ? '—' : clip(decode(/** @type {any[]} */ (value)))
}

/**
 * @param {Slice} slice
 * @param {import('./world.mjs').World} oldSide
 * @param {string} label
 * @param {number} seed
 * @param {number} index
 * @param {Observation} a
 * @param {Observation} b
 * @param {CompareOptions} opts
 */
function describeMismatch(slice, oldSide, label, seed, index, a, b, opts) {
  // Входы строятся заново: после вызова аргументы уже изменены.
  const cur = oldSide.cur
  cur.log = []
  const made = /** @type {Slice['cases'][string]} */ (slice.cases[label])(makeRng(seed), {
    side: 'old',
    world: oldSide.sandbox,
    old: oldSide.sandbox,
    cur,
    log: cur.log,
  })
  const lines = [
    `  расхождение: срез ${slice.id}, ${label}`,
    `    сид прогона ${opts.seed}, случай ${index}, сид случая ${seed}`,
    `    повторить: ${repeatCommand(slice, label, index, opts)}`,
    `    вход: ${clip(decode(canon(made.input ?? made.args)))}`,
  ]
  for (const field of /** @type {(keyof Observation)[]} */ (['error', 'result', 'args', 'after', 'log'])) {
    if (JSON.stringify(a[field]) !== JSON.stringify(b[field])) {
      lines.push(`    ${field}: было ${show(a, field)}`, `    ${' '.repeat(field.length)}  стало ${show(b, field)}`)
      if (field === 'log') {
        const left = /** @type {any[]} */ (a.log[1])
        const right = /** @type {any[]} */ (b.log[1])
        const index = Array.from({ length: Math.max(left.length, right.length) })
          .findIndex((_, i) => JSON.stringify(left[i]) !== JSON.stringify(right[i]))
        if (index >= 0) lines.push(`    первый иной эффект [${index}]: было ${left[index] ? decode(left[index]) : '—'}; стало ${right[index] ? decode(right[index]) : '—'}`)
      }
    }
  }
  return lines.join('\n')
}

/**
 * @typedef {object} Row
 * @property {string} label
 * @property {number} cases
 * @property {number} bad
 * @property {number} message
 * @property {number} threw
 * @property {number} value
 * @property {Map<string, number>} tags
 * @property {string[]} examples
 */

/**
 * @typedef {object} CompareOptions
 * @property {number} runs
 * @property {number} seed
 * @property {string[] | null} fn
 * @property {number | undefined} case
 * @property {boolean} strictMessages
 * @property {string} [base]
 */

/**
 * Команда, которая повторяет одно расхождение. Флаги, от которых зависит
 * итог сравнения (другая база, строгое сравнение текста), идут в неё тоже,
 * иначе повтор сравнил бы не то и мог бы не найти расхождения.
 * @param {Slice} slice @param {string} label @param {number} index @param {CompareOptions} opts
 */
function repeatCommand(slice, label, index, opts) {
  return [
    `npm run compare:legacy -- --slice ${slice.id}`,
    opts.base ? `--base ${opts.base}` : '',
    `--seed ${opts.seed} --fn ${label.split('/')[0]} --case ${index}`,
    opts.strictMessages ? '--strict-messages' : '',
  ].filter(Boolean).join(' ')
}

/** @param {Slice} slice @param {string[] | null} fn */
function pickLabels(slice, fn) {
  const all = Object.keys(slice.cases)
  if (!fn) return all
  const picked = all.filter((label) => fn.includes(label) || fn.includes(label.split('/')[0] ?? ''))
  if (!picked.length) throw new Error(`В срезе ${slice.id} нет функции ${fn.join(', ')}. Есть: ${all.join(', ')}`)
  return picked
}

/**
 * Константы, которые обязаны остаться теми же.
 * @param {Slice} slice
 * @param {{ oldSide: import('./world.mjs').World, newSide: import('./world.mjs').World }} sides
 */
function constantRows(slice, { oldSide, newSide }) {
  return (slice.sameConsts ?? []).map((name) => {
    const a = JSON.stringify(canon(oldSide.sandbox[name]))
    const b = JSON.stringify(canon(newSide.sandbox[name]))
    /** @type {Row} */
    const row = { label: `const ${name}`, cases: 1, bad: a === b ? 0 : 1, message: 0, threw: 0, value: 1, tags: new Map(), examples: [] }
    if (a !== b) row.examples.push(`  расхождение: срез ${slice.id}, const ${name}\n    было ${a}\n    стало ${b}`)
    return row
  })
}

/**
 * Сравнить срез. firstOnly — остановиться на первом расхождении (для поломок:
 * им нужно «поймана или нет», а не полный счёт).
 * @param {Slice} slice
 * @param {{ oldSide: import('./world.mjs').World, newSide: import('./world.mjs').World }} sides
 * @param {CompareOptions} opts
 * @param {{ firstOnly?: boolean }} [mode]
 */
export async function compareSlice(slice, sides, opts, mode = {}) {
  const { oldSide, newSide } = sides
  const constants = constantRows(slice, sides)
  const rows = mode.firstOnly ? [] : [...constants]
  const from = opts.case ?? 0
  const to = opts.case === undefined ? opts.runs : opts.case + 1
  /** @type {Row[]} */
  const funcRows = pickLabels(slice, opts.fn).map((label) => ({
    label, cases: 0, bad: 0, message: 0, threw: 0, value: 0, tags: new Map(), examples: [],
  }))
  rows.push(...funcRows)

  /**
   * Один случай одной функции; при расхождении возвращает, где оно нашлось.
   * @param {Row} row
   * @param {number} index
   */
  const step = async (row, index) => {
    const seed = caseSeed(opts.seed, row.label, index)
    const a = await observe(slice, oldSide, oldSide, row.label, seed)
    const b = await observe(slice, newSide, oldSide, row.label, seed)
    row.cases++
    if (a.threw) row.threw++
    else if (isMeaningful(a.result)) row.value++
    for (const tag of slice.tags?.(row.label, a) ?? []) row.tags.set(tag, (row.tags.get(tag) ?? 0) + 1)
    const verdict = compareObservations(a, b, opts.strictMessages)
    if (verdict === 'message') row.message++
    if (verdict !== 'different') return null
    row.bad++
    if (!mode.firstOnly && row.examples.length < SHOWN_PER_FUNCTION) {
      row.examples.push(describeMismatch(slice, oldSide, row.label, seed, index, a, b, opts))
    }
    return { label: row.label, index, seed }
  }

  if (mode.firstOnly) {
    // Поломке нужен один промах: идём по номерам случаев вширь, по всем функциям сразу.
    for (let index = from; index < to; index++) {
      for (const row of funcRows) {
        const first = await step(row, index)
        if (first) return { rows, first }
      }
    }
  } else {
    for (const row of funcRows) for (let index = from; index < to; index++) await step(row, index)
  }
  // Константа, разошедшаяся с прежней, тоже расхождение; для поломок она — последний довод.
  const wrong = constants.find((row) => row.bad)
  if (mode.firstOnly && wrong) return { rows, first: { label: wrong.label, index: null, seed: null } }
  return { rows, first: null }
}

/**
 * Дополнительные проверки среза и копии логики, оставшиеся в legacy.js.
 * @param {Slice} slice
 * @param {{ oldSide: import('./world.mjs').World, newSide: import('./world.mjs').World }} sides
 */
export function sideProblems(slice, sides) {
  const problems = sides.newSide.copies.map((name) => `в новом legacy.js осталась копия ${name}`)
  return [...problems, ...(slice.check?.(sides) ?? [])]
}

/**
 * Пройти все намеренные поломки: каждая обязана дать расхождение.
 * @param {Slice} slice
 * @param {{ oldSide: import('./world.mjs').World }} sides
 * @param {CompareOptions} opts
 */
export async function runMutations(slice, { oldSide }, opts) {
  const out = []
  for (const mutation of slice.mutations) {
    /** @type {import('./world.mjs').World} */
    let newSide
    try {
      newSide = await buildSide('new', slice, { reader: withMutation(diskReader(), mutation) })
    } catch (e) {
      const message = e instanceof Error ? e.message : String(e)
      throw new Error(message.includes(`Поломка ${mutation.id}`) ? message : `Поломка ${mutation.id}: сломанный код не собрался: ${message}`)
    }
    const { first } = await compareSlice(slice, { oldSide, newSide }, opts, { firstOnly: true })
    out.push({ mutation, first })
  }
  return out
}

/** @param {number} n */
const num = (n) => String(n).padStart(7)

/**
 * @param {Row[]} rows
 */
export function printRows(rows) {
  const w = Math.max(10, ...rows.map((row) => row.label.length))
  console.log(
    `  ${'функция'.padEnd(w)} ${'случаев'.padStart(7)} ${'расхожд.'.padStart(8)} ${'текст ош.'.padStart(9)} ${'исключ.'.padStart(7)} ${'с результ.'.padStart(10)}`,
  )
  for (const row of rows) {
    console.log(
      `  ${row.label.padEnd(w)} ${num(row.cases)} ${String(row.bad).padStart(8)} ${String(row.message).padStart(9)} ${num(row.threw)} ${String(row.value).padStart(10)}` +
        (row.tags.size ? `   ветки: ${[...row.tags].map(([tag, n]) => `${tag} ${n}`).join(', ')}` : ''),
    )
  }
  for (const row of rows) for (const example of row.examples) console.log(example)
}
