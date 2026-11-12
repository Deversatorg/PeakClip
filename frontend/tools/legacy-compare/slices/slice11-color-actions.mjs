/* Color edits of a card and its pair, moved out of legacy.js. The color tab summary
   left legacy.js in 5.6.1 (features/clip-editor/tabSummary.ts): tabSummary.test.ts,
   colorGradeActions.test.ts and test_clip_tabs_browser.cjs check it now. */

const neutral = { brightness: 0, contrast: 1, saturation: 1, gamma: 1 }
const grades = [undefined, null, 0, '', {}, { ...neutral }, { ...neutral, brightness: 0.3 },
  { brightness: -0.2, saturation: 1.5 }, { ...neutral, gamma: '1.0005' }, { ...neutral, contrast: 1.0011 },
  { brightness: NaN, contrast: 'x' }]
const keys = ['chat-c1', 'ml-c1', 'clip-2', '', 0, null, undefined]
const names = ['brightness', 'contrast', 'saturation', 'gamma', 'junk', '', '__proto__']
const values = [0.2, '0.3', -1, 0, NaN, null, undefined, Infinity, 'x']

function gradeStore(log) {
  const entries = new Map()
  const write = (key, value) => {
    const stored = value && typeof value === 'object' ? Object.freeze({ ...value }) : value
    entries.set(key, stored)
    return stored
  }
  return {
    entries,
    get(key) { log.push(['get', key]); return entries.get(key) },
    set(key, value) { log.push(['set', key, value]); return write(key, value) },
    change(key, name, value) {
      log.push(['change', key, name, value])
      return write(key, { ...(entries.get(key) ?? {}), [name]: value })
    },
    reset(key, defaults) { log.push(['reset', key, defaults]); return write(key, defaults) },
  }
}

function metadata(r) {
  return r.pick([null, undefined, {}, { color_grade: null },
    { color_grade: { defaults: { ...neutral } } }, { color_grade: { defaults: { ...neutral, gamma: 1.2 } } }])
}

/** A twin can lack a key (no grade copy) or a dataset (the page throws on it). */
function twin(r) {
  const kind = r.pick(['keyed', 'keyed', 'keyless', 'bare'])
  if (kind === 'bare') return { key: 'bare' }
  const key = kind === 'keyed' ? r.pick(['ml-c1', 'chat-c1', 'clip-2']) : ''
  return { key, dataset: kind === 'keyed' ? { clipKey: key } : {} }
}

function card(r) {
  const roll = r.pick(['card', 'card', 'card', 'card', 'null', 'undefined', 'zero', 'noDataset'])
  if (roll === 'null') return null
  if (roll === 'undefined') return undefined
  if (roll === 'zero') return 0
  if (roll === 'noDataset') return { key: 'nodataset' }
  const key = r.pick(keys)
  const twins = []
  if (r.chance(0.6)) twins.push(twin(r))
  if (r.chance(0.3)) twins.push(twin(r))
  return { key, dataset: { clipKey: key }, twins }
}

function seed(r, env, target) {
  const store = env.world.colorGrades.entries
  store.clear()
  for (const key of ['chat-c1', 'ml-c1', 'clip-2']) if (r.chance(0.4)) store.set(key, r.pick(grades))
  const key = target?.dataset?.clipKey
  if (key !== undefined && r.chance(0.7)) store.set(key, r.pick(grades))
}

function state(env, target) {
  const cards = target && typeof target === 'object' ? [target, ...(target.twins ?? [])] : []
  return {
    grades: [...env.world.colorGrades.entries],
    cards: cards.map(item => item?.dataset ? { ...item.dataset } : null),
  }
}

export default {
  id: 11, title: 'правка цвета, пара карточек и сводка вкладки', base: 'a934aa0',
  // С 6.6г-г1 legacy.js не импортирует colorGrade.js.
  modules: [],
  // С 6.5б-2 legacy.js не импортирует colorGradeActions: NEUTRAL_GRADE и
  // ядра правки цвета берутся из него напрямую.
  // С 6.6г-а3 цвет карточки собирает editorPageCards, legacy.js его не импортирует.
  directModules: ['colorGrade.js', 'features/clip-editor/colorGradeActions.ts', 'features/clip-editor/colorPageActions.ts'],
  oldModules: ['colorGrade.js'],
  functions: ['changeColorGrade', 'resetColorGrade', 'syncTwinColor'],
  oldConsts: ['NEUTRAL_GRADE'],
  sameConsts: ['NEUTRAL_GRADE'],
  stubs({ kind, cur, exported }) {
    const note = name => item => { cur.log.push([name, item?.key]) }
    // The tab button follows the color store by itself since 5.6.1: the old page's
    // syncColorLabels/syncColorControls calls are not part of the contract any more.
    const quiet = () => {}
    const world = {
      colorGrades: gradeStore(cur.log), titleStyleMeta: null,
      twinCards(item) { cur.log.push(['twins', item?.key]); return item?.twins ?? [] },
      syncDownloadCta: note('cta'), syncColorLabels: quiet,
      syncColorControls: quiet, applyColorPreview: note('preview'),
      t(tr, key, fallback) { cur.log.push(['t', key]); return `${tr}:${fallback}` },
    }
    if (kind === 'new') Object.defineProperty(world, 'colorActions', { get() {
      return exported('createColorPageActions')({
        grades: world.colorGrades, metadata: () => world.titleStyleMeta,
        previewStore: { setCleanBase() {} }, twins: world.twinCards,
        preview: world.applyColorPreview, syncDownload: world.syncDownloadCta,
      })
    } })
    return world
  },
  cases: {
    changeColorGrade(r, env) {
      const target = card(r)
      seed(r, env, target)
      return { args: [target, r.pick(names), r.pick(values)], after: () => state(env, target) }
    },
    resetColorGrade(r, env) {
      const target = card(r)
      seed(r, env, target)
      // Reading the defaults is logged: they must still be read after the card's grade.
      const meta = metadata(r)
      env.world.titleStyleMeta = meta && typeof meta === 'object'
        ? new Proxy(meta, { get(target, name) { env.cur.log.push(['meta', String(name)]); return target[name] } })
        : meta
      return { args: [target], after: () => state(env, target) }
    },
    syncTwinColor(r, env) {
      const target = card(r)
      seed(r, env, target)
      return { args: [target, r.pick(grades)], after: () => state(env, target) }
    },
  },
  knownDifferences: [
    { id: 'tab-button-follows-store',
      reason: 'с 5.6.1 кнопка вкладки «Цвет» подписана на хранилище цвета, и страница больше не зовёт syncColorLabels/syncColorControls после правки',
      accepted: 'заглушки этих двух вызовов не пишут журнал ни на одной стороне; сводку проверяют tabSummary.test.ts и test_clip_tabs_browser.cjs' },
  ],
  mutations: [
    { id: 'color-change-skips-own-sync', file: 'features/clip-editor/colorGradeActions.ts',
      from: '  store.change(key, name, value)\n  const next = store.get(key)\n  effects.touch(card)\n  effects.syncCard(card)',
      to: '  store.change(key, name, value)\n  const next = store.get(key)\n  effects.touch(card)' },
    { id: 'color-twin-not-touched', file: 'features/clip-editor/colorGradeActions.ts',
      from: '    effects.touch(twin)\n', to: '' },
    { id: 'color-twin-copies-keyless', file: 'features/clip-editor/colorGradeActions.ts',
      from: 'if (key) store.set(key, values as ColorGrade)', to: 'store.set(String(key), values as ColorGrade)' },
    { id: 'color-reset-ignores-missing-defaults', file: 'features/clip-editor/colorGradeActions.ts',
      from: 'if (!card || !key || !values || !fresh) return', to: 'if (!card || !key || !values) return' },
    { id: 'color-reset-reads-defaults-first', file: 'features/clip-editor/colorGradeActions.ts',
      from: '  const key = card == null ? undefined : effects.keyOf(card)\n  const values = key && store.get(key)\n  const fresh = defaults()',
      to: '  const fresh = defaults()\n  const key = card == null ? undefined : effects.keyOf(card)\n  const values = key && store.get(key)' },
    { id: 'color-twin-sync-drops-export', file: 'features/clip-editor/colorPageActions.ts',
      from: '        ports.preview(twin)\n        ports.syncDownload(twin)', to: '        ports.preview(twin)' },
  ],
}
