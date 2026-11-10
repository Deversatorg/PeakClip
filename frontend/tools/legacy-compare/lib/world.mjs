/* Одна сторона сверки — «мир»: песочница vm, в которой лежат функции этой
   стороны под теми именами, под которыми их зовёт страница.

   Старая сторона: функции вырезаны из legacy.js на базовом коммите (читатель
   git). Новая: то, что legacy.js импортирует из модулей, берётся из самих
   модулей под теми же именами и алиасами, что в legacy.js (список импортов
   разобран из его текста, а не задан вручную), а обёртки, оставшиеся в
   legacy.js, вырезаны оттуда же, из рабочей копии. */

import path from 'node:path'
import vm from 'node:vm'
import { createLoader, cutConst, cutFunction, declares, parseImports } from './source.mjs'

/**
 * @typedef {object} World
 * @property {'old' | 'new'} kind
 * @property {string} label                  откуда взят код: коммит или рабочая копия
 * @property {Record<string, any>} sandbox   глобальные имена этой стороны
 * @property {{ log: unknown[], [key: string]: any }} cur   служебное состояние стороны: журнал случая и заглушки
 * @property {string[]} imports              что legacy.js импортирует из модулей среза
 * @property {string[]} moduleOnly           функции, которые legacy.js не использует сам и которые взяты из модуля напрямую
 * @property {string[]} copies               вынесенное, но оставшееся в legacy.js (должно быть пусто)
 */

/**
 * @param {'old' | 'new'} kind
 * @param {import('./engine.mjs').Slice} slice
 * @param {{ reader: import('./source.mjs').Reader }} source
 * @returns {Promise<World>}
 */
export async function buildSide(kind, slice, { reader }) {
  const legacy = (slice.sources ?? ['legacy.js']).map(file => reader.read(file)).join('\n')
  const cur = { log: /** @type {unknown[]} */ ([]) }
  /** @type {Map<string, any>} */
  const available = new Map()
  const tools = {
    kind,
    cur,
    /** Текст функции из legacy.js этой стороны. */
    cutFunction: (/** @type {string} */ name) => cutFunction(legacy, name),
    /** Функция из legacy.js этой стороны, выполненная отдельно от песочницы. */
    realFunction: (/** @type {string} */ name) => vm.runInNewContext(`(${cutFunction(legacy, name)})`),
    /**
     * Экспорт модулей среза этой стороны (с поломкой, если она есть) — для
     * заглушек, которым нужна функция модуля, не импортированная legacy.js.
     * Модули грузятся после заглушек, поэтому звать — только из случая.
     */
    exported: (/** @type {string} */ name) => {
      if (!available.has(name)) throw new Error(`${reader.label}: модули среза не экспортируют ${name}`)
      return available.get(name)
    },
  }
  const sandbox = slice.stubs ? slice.stubs(tools) : {}
  vm.createContext(sandbox)

  // Импорты legacy.js из модулей среза (на старой стороне — из модулей базового коммита).
  const loader = createLoader(reader)
  const wanted = kind === 'old' ? (slice.oldModules ?? []) : slice.modules
  /** @type {Map<string, string>} */
  const imported = new Map()
  const seen = new Set()
  for (const imp of parseImports(legacy)) {
    // Модуль среза обычно .ts; старой стороне бывает нужен и .js (jobRequests.js до выноса).
    const bare = path.posix.normalize(imp.from)
    const rel = wanted.includes(bare) ? bare : `${bare}.ts`
    if (!wanted.includes(rel)) continue
    seen.add(rel)
    const { exports } = await loader.load(rel)
    for (const [name, value] of Object.entries(exports)) available.set(name, value)
    for (const { name, alias } of imp.names) {
      if (!(name in exports)) throw new Error(`${rel} не экспортирует ${name}, а legacy.js его импортирует`)
      sandbox[alias] = exports[name]
      imported.set(alias, name)
    }
  }
  for (const rel of wanted) {
    if (!seen.has(rel)) throw new Error(`legacy.js (${reader.label}) не импортирует ${rel}, а срез его ждёт`)
  }
  // Модули, которые legacy.js сам больше не импортирует (их зовут другие модули),
  // а функции сверяются: на новой стороне — экспорт как есть, без проверки импорта.
  if (kind === 'new') {
    for (const rel of slice.directModules ?? []) {
      const { exports } = await loader.load(rel)
      for (const [name, value] of Object.entries(exports)) available.set(name, value)
    }
  }

  // Чистые константы может использовать только модуль, без прямого импорта
  // в legacy.js. Для сверки берём их из экспортов того же модуля.
  if (kind === 'new') {
    for (const name of slice.sameConsts ?? []) {
      if (!available.has(name)) throw new Error(`${reader.label}: модуль среза не экспортирует ${name}`)
      sandbox[name] = available.get(name)
    }
  }

  // С 6.1б задание и последний ответ сервера живут в снимке провайдера страницы
  // (features/run/editorRunSnapshot). Случаи срезов задают и читают их прежними
  // именами страницы; на новой стороне эти имена — свойства настоящего снимка.
  if (kind === 'new' && slice.runSnapshot) {
    const { exports } = await loader.load('features/run/editorRunSnapshot.ts')
    const snapshot = exports.createEditorRunSnapshot()
    sandbox.runSnapshot = snapshot
    Object.defineProperties(sandbox, {
      CURRENT_JOB: { configurable: true, enumerable: true,
        get: () => snapshot.jobId, set: (/** @type {any} */ value) => snapshot.setJob(value) },
      LAST_CLIPS: { configurable: true, enumerable: true,
        get: () => snapshot.clips, set: (/** @type {any} */ value) => snapshot.setClips(value, snapshot.partial) },
      LAST_PARTIAL: { configurable: true, enumerable: true,
        get: () => snapshot.partial, set: (/** @type {any} */ value) => snapshot.setClips(snapshot.clips, value) },
    })
  }

  // С 6.3 флаги прогона — у runFlags страницы (features/clips/runFlags). Срез 3
  // нарочно кладёт в них сырые значения (0, 'yes', NaN): правила обязаны
  // вести себя как раньше на любом входе. Поэтому здесь не настоящее
  // хранилище, а объект с теми же полями без приведения к boolean —
  // само хранилище проверяет runFlags.test.ts.
  if (kind === 'new' && slice.runFlags) {
    /** @type {Record<string, unknown>} */
    const flags = {}
    sandbox.runFlags = flags
    for (const [name, field] of [['RUN_SETTLED', 'settled'], ['RUN_COMPARISON', 'comparison'],
      ['RUN_SEQUENTIAL', 'sequential'], ['RUN_SINGLE', 'single'], ['RUN_UNION', 'union']]) {
      Object.defineProperty(sandbox, name, { configurable: true, enumerable: true,
        get: () => flags[field], set: (/** @type {unknown} */ value) => { flags[field] = value } })
    }
  }

  // С 6.2 порядок карточек и открытая на сцене — у editorSession. Случаи задают
  // их прежними STAGE_KEYS и STAGE_KEY; на новой стороне это свойства настоящей
  // сессии. Ключ, которого нет в порядке, страница открыть не может: случай,
  // который его ставит, сначала добавляет его в порядок.
  if (kind === 'new' && slice.editorSession) {
    const { exports } = await loader.load('features/clip-editor/editorSessionState.ts')
    const session = new exports.EditorSession()
    sandbox.editorSession = session
    Object.defineProperties(sandbox, {
      STAGE_KEYS: { configurable: true, enumerable: true,
        get: () => session.getSnapshot().clipKeys,
        set: (/** @type {string[]} */ keys) => session.replaceClips(keys || []) },
      STAGE_KEY: { configurable: true, enumerable: true,
        get: () => session.getSnapshot().selectedKey,
        set: (/** @type {string | null} */ key) => {
          if (key === null || key === undefined) { session.close(); return }
          const keys = session.getSnapshot().clipKeys
          if (!keys.includes(key)) session.replaceClips([...keys, key])
          session.open(key)
        } },
    })
  }

  if (kind === 'old') {
    for (const name of slice.oldConsts ?? []) {
      sandbox[name] = vm.runInContext(`(${cutConst(legacy, name)})`, sandbox)
    }
  }

  // Функции legacy.js. Новая сторона: пришедшее импортом под своим именем берётся из модуля,
  // объявленное в legacy.js — обёртка (вырезается); чего legacy.js не использует вовсе — из модуля напрямую.
  let names = [...slice.functions, ...(slice.oldHelpers ?? [])]
  const moduleOnly = []
  if (kind === 'new') {
    names = [...(slice.helpers ?? [])]
    for (const name of slice.functions) {
      if (imported.has(name)) continue
      if (declares(legacy, name)) names.push(name)
      else if (available.has(name)) {
        sandbox[name] = available.get(name)
        moduleOnly.push(name)
      } else throw new Error(`${reader.label}: функции ${name} нет ни в legacy.js, ни среди экспортов модулей`)
    }
  }
  for (const name of names) vm.runInContext(cutFunction(legacy, name), sandbox)
  for (const name of slice.functions) {
    if (typeof sandbox[name] !== 'function') throw new Error(`${reader.label}: в legacy.js нет функции ${name}`)
  }

  // Копий логики нет: то, что импортируется под своим именем, в legacy.js не объявлено.
  const copies = []
  if (kind === 'new') {
    for (const [alias, name] of imported) if (alias === name && declares(legacy, name)) copies.push(name)
  }

  return {
    kind,
    label: reader.label,
    sandbox,
    cur,
    imports: [...imported].map(([alias, name]) => (alias === name ? name : `${name} as ${alias}`)),
    moduleOnly,
    copies,
  }
}
