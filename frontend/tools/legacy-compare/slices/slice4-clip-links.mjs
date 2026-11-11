/* Срез 4: проверка и восстановление ссылок, хранилище клипа
   (shared/api/clipUrls, features/clips/clipStore).

   Что сверяется: четыре функции. isNonEmptyString и isValidClipUrl пришли из
   модуля как есть (и остались мостами window.*); storeClipData и
   recoverClipUrl остались в legacy.js обёртками: первая берёт хранилище,
   mediaUrl и прогон страницы, вторая разбирает карточку и спрашивает
   хранилище (storedClipUrl).

   Входы: ссылки годные и негодные ('', пробелы, 'undefined' и 'null' словами и
   в %-кодах, оборванный %-код), клипы без полей и с мусором в них, сам клип
   null, прогон клипа, переданный и страницы (CURRENT_RUN_ID бывает и вовсе
   не определён), карточки без dataset, querySelector, querySelectorAll, с
   парными карточками и без twinCards, хранилище с записями под всеми видами
   ключей — и с записью {}, null и undefined.

   Сравнивается результат, исключение, журнал обращений к хранилищу (has, get,
   set), mediaUrl и twinCards, а также чтения и записи полей клипа и dataset
   карточки (через прокси) и то, что осталось в хранилище и в карточке. */

import { logLines } from '../lib/observe.mjs'

/** @typedef {import('../lib/observe.mjs').Rng} Rng */

/** Видимое представление значения для журнала. */
const show = (/** @type {unknown} */ v) => {
  if (typeof v === 'string') return `s:${JSON.stringify(v)}`
  if (typeof v === 'number') return Object.is(v, -0) ? 'n:-0' : `n:${String(v)}`
  if (v === undefined) return 'undef'
  if (v === null) return 'null'
  if (typeof v === 'object') {
    try {
      return `o:${JSON.stringify(v, (_k, x) => (x === undefined ? '__undef__' : typeof x === 'number' && Number.isNaN(x) ? '__nan__' : x))}`
    } catch {
      return 'o:?'
    }
  }
  return `${typeof v}:${String(v)}`
}

/**
 * Прокси, который записывает чтения и записи полей.
 * @param {any} target
 * @param {string} name
 * @param {unknown[]} log
 */
function logged(target, name, log) {
  return new Proxy(target, {
    get(t, p) {
      log.push(`get ${name}.${String(p)}`)
      return Reflect.get(t, p)
    },
    set(t, p, v) {
      log.push(`set ${name}.${String(p)}=${show(v)}`)
      return Reflect.set(t, p, v)
    },
  })
}

/** Хранилище страницы: Map, которая записывает has, get и set. */
class LoggedMap extends Map {
  /** @param {unknown[]} log */
  constructor(log) {
    super()
    this.log = log
  }

  has(/** @type {unknown} */ k) {
    this.log.push(`store.has ${show(k)}`)
    return super.has(k)
  }

  get(/** @type {unknown} */ k) {
    this.log.push(`store.get ${show(k)}`)
    return super.get(k)
  }

  set(/** @type {unknown} */ k, /** @type {unknown} */ v) {
    this.log.push(`store.set ${show(k)}`)
    return super.set(k, v)
  }

  /** Положить без записи в журнал: так наполняется хранилище до вызова. */
  seed(/** @type {unknown} */ k, /** @type {unknown} */ v) {
    Map.prototype.set.call(this, k, v)
  }
}

const GOOD = [
  '/files/run/clip.mp4', '/files/run/clip%201.mp4', '/files/run_A/clip_common_name.mp4',
  'https://s3.local/users/1/video.mp4?X-Amz-Signature=abc', '/files/run/clip_vertical.mp4',
  'http://m.local/b/clip_1_vertical.mp4?token=xyz', '/файлы/клип 1.mp4', '/files/a%E0%A4%A.mp4',
]
const BAD = ['', ' ', '   ', 'undefined', 'null', ' undefined ', ' null ', '%75ndefined', '%6Eull', '%20', 'NULL', 'None']
const ODD = [null, undefined, NaN, 0, 1, true, false]
const TOKENS = ['undefined', 'null', '%75', '%20', '%', '/files/', 'http://', 'https://', ' ', '  ', 'a', '_vertical', '.mp4', '?t=1', 'Ё', '\t']

/** @param {Rng} r */
function fuzz(r) {
  let s = ''
  for (let k = Math.floor(r.f() * 5); k > 0; k--) s += r.pick(TOKENS)
  return s
}

/** @param {Rng} r */
function anyUrl(r) {
  const x = r.f()
  if (x < 0.36) return r.pick(GOOD)
  if (x < 0.62) return r.pick(BAD)
  if (x < 0.74) return fuzz(r)
  return r.pick(ODD)
}

/** @param {Rng} r */
function genStore(r) {
  const runPool = ['r1', 'r2', '', null, undefined, 0]
  const idPool = ['c1', 'c2', 'cand_1', '', 'a b', 'ключ', null, undefined, NaN, 5]
  const namePool = ['clip_1.mp4', 'clip 2.mp4', '', null, undefined, 'k1']
  let c
  const x = r.f()
  if (x < 0.04) c = r.pick([null, undefined, '', 0, NaN, false])
  else if (x < 0.06) c = r.pick(['clip', 5, true])
  else {
    /** @type {Record<string, unknown>} */
    c = {}
    if (r.chance(0.5)) c.run_id = r.pick(runPool)
    if (r.chance(0.7)) c.url = anyUrl(r)
    if (r.chance(0.5)) c.vertical_url = anyUrl(r)
    if (r.chance(0.4)) c.subtitle_url = anyUrl(r)
    if (r.chance(0.6)) c.candidate_id = r.pick(idPool)
    if (r.chance(0.5)) c.clip = r.pick(namePool)
    if (r.chance(0.2)) c.uid = r.pick(namePool)
  }
  const hasRun = r.chance(0.75)
  return {
    c,
    i: r.pick([0, 1, 2, 7, 41, undefined, NaN, null, -1]),
    runId: r.pick(['r1', 'r2', '', null, undefined, undefined, 0]),
    hasRun,
    currentRun: r.pick([null, '', 'r1', 'r2', undefined, 0]),
  }
}

/** @param {Rng} r */
function genRecover(r) {
  const R = () => { const x = r.f(); return x < 0.35 ? 'r1' : x < 0.55 ? 'r2' : x < 0.65 ? '' : undefined }
  const C = () => { const x = r.f(); return x < 0.35 ? 'c1' : x < 0.55 ? 'c2' : x < 0.65 ? '' : undefined }
  const K = () => { const x = r.f(); return x < 0.35 ? 'k1' : x < 0.55 ? 'k2' : x < 0.65 ? '' : undefined }
  const put = (/** @type {Record<string, unknown>} */ o, /** @type {string} */ k, /** @type {unknown} */ v) => { if (v !== undefined) o[k] = v; return o }
  const urlOrAbsent = (/** @type {number} */ p) => (r.chance(p) ? anyUrl(r) : undefined)

  let card
  if (r.chance(0.03)) card = { kind: 'prim', value: r.pick([null, undefined, '', 0, false, NaN]) }
  else {
    const mkInput = () => {
      const ds = r.chance(0.95) ? /** @type {Record<string, unknown>} */ ({}) : undefined
      if (ds) {
        put(ds, 'url', urlOrAbsent(0.7))
        put(ds, 'origUrl', urlOrAbsent(0.35))
        if (r.chance(0.4)) put(ds, 'runId', R())
        if (r.chance(0.4)) put(ds, 'candidateId', C())
        if (r.chance(0.4)) put(ds, 'clipId', K())
      }
      return { ds }
    }
    const mkTwinInput = () => {
      const ds = r.chance(0.95) ? /** @type {Record<string, unknown>} */ ({}) : undefined
      if (ds) {
        put(ds, 'url', urlOrAbsent(0.5))
        put(ds, 'origUrl', urlOrAbsent(0.4))
      }
      return { ds }
    }
    card = {
      kind: 'obj',
      hasQS: r.chance(0.93),
      hasQSA: r.chance(0.8),
      ds: r.chance(0.85)
        ? put(put(put({}, 'runId', r.chance(0.55) ? R() : undefined), 'candidate', r.chance(0.55) ? C() : undefined), 'clipKey', r.chance(0.55) ? K() : undefined)
        : undefined,
      input: r.chance(0.85) ? mkInput() : null,
      twins: Array.from({ length: r.pick([0, 0, 0, 1, 1, 2]) }, () => ({ hasQS: r.chance(0.9), input: r.chance(0.85) ? mkTwinInput() : null })),
      links: Array.from({ length: r.pick([0, 0, 1, 2, 2, 3]) }, () => ({
        text: r.pick(['16:9 оригинал', '9:16 видео', '16:9', '', undefined, null, 'скачать 16:9']),
        attr: r.chance(0.7) ? anyUrl(r) : null,
        prop: anyUrl(r),
      })),
    }
  }

  /** @type {[string, unknown][]} */
  const store = []
  for (let k = r.pick([0, 1, 2, 3, 4, 6]); k > 0; k--) {
    const run = r.pick(['r1', 'r2'])
    const cand = r.pick(['c1', 'c2'])
    const key = r.pick(['k1', 'k2'])
    const kind = r.pick([
      `run:${run}:cand:${cand}`, `run:${run}:cand:${cand}`, `run:${run}:key:${key}`, `run:${run}:key:${key}`,
      `cand:${cand}`, `key:${key}`, `run:${run}:clip:x.mp4`, 'junk',
    ])
    const y = r.f()
    const item = y < 0.84 ? { url: anyUrl(r) } : y < 0.89 ? {} : y < 0.94 ? null : undefined
    store.push([kind, item])
  }
  return {
    card,
    store,
    hasRun: r.chance(0.8),
    currentRun: r.pick([null, '', 'r1', 'r2', undefined, 0]),
    hasTwinCards: r.chance(0.9),
  }
}

/**
 * Карточка из описания: каждое чтение и запись полей уходит в журнал.
 * @param {any} spec
 * @param {unknown[]} log
 */
function buildCard(spec, log) {
  if (spec.kind === 'prim') return { card: spec.value, twins: [], snap: () => '-' }
  /** @type {Record<string, any>} */
  const parts = {}
  const mkInput = (/** @type {any} */ inSpec, /** @type {string} */ name) => {
    /** @type {Record<string, unknown>} */
    const o = {}
    if (inSpec.ds !== undefined) {
      parts[name] = inSpec.ds
      o.dataset = logged(inSpec.ds, `${name}.dataset`, log)
    }
    return logged(o, name, log)
  }
  const input = spec.input ? mkInput(spec.input, 'input') : null
  /** @type {Record<string, unknown>} */
  const card = {}
  if (spec.ds !== undefined) {
    parts.cardDs = spec.ds
    card.dataset = logged(spec.ds, 'card.dataset', log)
  }
  if (spec.hasQS) {
    card.querySelector = (/** @type {string} */ sel) => {
      log.push(`card.querySelector ${sel}`)
      return input
    }
  }
  if (spec.hasQSA) {
    card.querySelectorAll = (/** @type {string} */ sel) => {
      log.push(`card.querySelectorAll ${sel}`)
      return spec.links.map((/** @type {any} */ l, /** @type {number} */ k) =>
        logged({ textContent: l.text, getAttribute: (/** @type {string} */ a) => { log.push(`a.getAttribute ${a}`); return l.attr }, href: l.prop }, `a${k}`, log))
    }
  }
  const twins = spec.twins.map((/** @type {any} */ t, /** @type {number} */ k) => {
    /** @type {Record<string, unknown>} */
    const o = {}
    if (t.hasQS) {
      const ti = t.input ? mkInput(t.input, `twinInput${k}`) : null
      o.querySelector = (/** @type {string} */ sel) => {
        log.push(`twin${k}.querySelector ${sel}`)
        return ti
      }
    }
    return logged(o, `twin${k}`, log)
  })
  return {
    card: logged(card, 'card', log),
    twins,
    snap: () => ({ cardDs: parts.cardDs, input: parts.input, twinInputs: spec.twins.map((/** @type {unknown} */ _, /** @type {number} */ k) => parts[`twinInput${k}`]) }),
  }
}

/**
 * Прогон страницы: на старой стороне CURRENT_RUN_ID бывает не определён вовсе.
 * С 6.1б прогон страницы — runResults.runId: он есть всегда, «не определён» —
 * это undefined в нём.
 * @param {Record<string, any>} sb
 * @param {{ hasRun: boolean, currentRun: unknown }} spec
 * @param {'old' | 'new'} side
 */
function setRun(sb, spec, side) {
  if (side === 'new') sb.runResults = { runId: spec.hasRun ? spec.currentRun : undefined }
  else if (spec.hasRun) sb.CURRENT_RUN_ID = spec.currentRun
  else delete sb.CURRENT_RUN_ID
}

/** @type {import('../lib/engine.mjs').Slice} */
export default {
  id: 4,
  title: 'проверка и восстановление ссылок, хранилище клипа (shared/api/clipUrls, features/clips/clipStore)',
  base: '4fc53a9',
  modules: ['shared/api/clipUrls.ts', 'features/clips/clipStore.ts', 'features/clip-editor/clipFileLinksStore.ts',
    'features/clip-editor/clipLinksPage.ts'],
  // Старому storeClipData нужен clipDomKey: на базовом коммите legacy.js уже импортирует его из clipRules.
  oldModules: ['features/clips/clipRules.ts'],
  functions: ['isNonEmptyString', 'isValidClipUrl', 'storeClipData', 'recoverClipUrl'],
  helpers: ['clipFileLinks', 'updateClipFileLinks'],
  knownDifferences: [{
    id: 'clip-file-links-store-reads',
    reason: 'Новый источник ссылок дополнительно читает ключ карточки и текущие атрибуты при заполнении хранилища.',
    accepted: 'Для recoverClipUrl сверяются результат, исключение, итог карточки, обращения к CLIP_STORE и записи в dataset; внутренние чтения DOM исключены из журнала.',
  }],
  project(label, observed) {
    if (label !== 'recoverClipUrl') return observed
    return { ...observed, log: observed.log.filter(line =>
      !String(line).startsWith('get ') && !String(line).includes('.querySelector .clip__title-input')) }
  },
  cases: {
    isNonEmptyString: (r) => ({ args: [anyUrl(r)] }),
    isValidClipUrl: (r) => ({ args: [anyUrl(r)] }),
    storeClipData: (r, env) => {
      const spec = genStore(r)
      const log = env.log
      const sb = env.world
      const store = new LoggedMap(log)
      sb.CLIP_STORE = store
      sb.mediaUrl = (/** @type {unknown} */ u) => { log.push(`mediaUrl ${show(u)}`); return `M(${String(u)})` }
      delete sb.twinCards
      setRun(sb, spec, env.side)
      const c = spec.c && typeof spec.c === 'object' ? logged(spec.c, 'c', log) : spec.c
      return { args: [c, spec.i, spec.runId], input: spec, watch: null, after: () => ({ store, clip: spec.c }) }
    },
    recoverClipUrl: (r, env) => {
      const spec = genRecover(r)
      const log = env.log
      const sb = env.world
      const store = new LoggedMap(log)
      for (const [k, v] of spec.store) store.seed(k, v)
      const built = buildCard(spec.card, log)
      sb.CLIP_STORE = store
      sb.mediaUrl = null
      if (spec.hasTwinCards) sb.twinCards = () => { log.push('twinCards'); return built.twins }
      else delete sb.twinCards
      setRun(sb, spec, env.side)
      return { args: [built.card], input: spec, watch: null, after: () => ({ card: built.snap(), store }) }
    },
  },
  tags(label, obs) {
    if (label !== 'recoverClipUrl') return []
    const lines = logLines(obs)
    const tags = []
    if (lines.some((l) => l.startsWith('store.get'))) tags.push('хранилище прочитано')
    if (lines.includes('card.querySelectorAll .clip__files a')) tags.push('ссылки в разметке')
    if (lines.includes('twinCards')) tags.push('парные карточки')
    return tags
  },
  mutations: [
    {
      id: 'clip-links-store-drops-recovered-url',
      file: 'features/clip-editor/clipFileLinksStore.ts',
      from: "wideUrl: change.wideUrl ?? previous?.wideUrl ?? '',",
      to: "wideUrl: previous?.wideUrl ?? '',",
    },
    {
      id: 'urls-valid-forgets-null',
      file: 'shared/api/clipUrls.ts',
      from: " || d === 'null') return false",
      to: ') return false',
    },
    {
      id: 'store-candidate-after-key',
      file: 'features/clips/clipStore.ts',
      from: '  if (candidateId) {\n    const found = validUrlAt(store, candidateKey(runId, candidateId))\n    if (found !== null) return found\n  }\n  if (clipKey) {\n    const found = validUrlAt(store, cardKey(runId, clipKey))\n    if (found !== null) return found\n  }',
      to: '  if (clipKey) {\n    const found = validUrlAt(store, cardKey(runId, clipKey))\n    if (found !== null) return found\n  }\n  if (candidateId) {\n    const found = validUrlAt(store, candidateKey(runId, candidateId))\n    if (found !== null) return found\n  }',
    },
    {
      id: 'store-passed-run-first',
      file: 'features/clips/clipStore.ts',
      from: 'c.run_id || runId || currentRun',
      to: 'runId || c.run_id || currentRun',
    },
    {
      id: 'legacy-recover-no-write-back',
      file: 'features/clip-editor/clipLinksPage.ts',
      from: '    if (input) ports.update(card, { wideUrl: stored })\n',
      to: '',
    },
    {
      id: 'legacy-store-no-page-run',
      file: 'legacy.js',
      from: "storeClipDataPage(c, i, runId, CLIP_STORE, runResults.runId || '', mediaUrl, storeClipDataOf);",
      to: "storeClipDataPage(c, i, runId, CLIP_STORE, '', mediaUrl, storeClipDataOf);",
    },
  ],
}
