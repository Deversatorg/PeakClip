/* Color state and version restoration moved out of legacy.js. */

const defaults = { brightness: 0, contrast: 1, saturation: 1, gamma: 1 }
const grades = [null, undefined, {}, { brightness: 0.3 }, { brightness: -0.2, saturation: 1.5 },
  '{"contrast":1.4}', 'broken', 0, false]

function metadata(r) {
  return r.pick([null, undefined, {}, { color_grade: null },
    { color_grade: { defaults } }, { color_grade: { defaults: { ...defaults, gamma: 1.2 } } }])
}

function gradeStore(log) {
  const entries = new Map()
  return {
    entries,
    has(key) { log.push(['has', key]); return entries.has(key) },
    get(key) { log.push(['get', key]); return entries.get(key) },
    set(key, value) { log.push(['set', key, value]); entries.set(key, value); return value },
  }
}

export default {
  id: 10, title: 'состояние цвета и восстановление версии', base: '65417e7',
  // С 6.6г-а3 цвет карточки собирает editorPageCards, с 6.6г-г1 legacy.js не
  // импортирует и colorGrade.js: функции модулей сверяются напрямую.
  modules: [],
  directModules: ['colorGrade.js', 'features/clip-editor/colorPageActions.ts'],
  oldModules: ['colorGrade.js'],
  functions: ['colorGradeState', 'restoreVersionColorGrade'],
  stubs({ kind, cur, exported }) {
    const colorGrades = gradeStore(cur.log)
    const world = {
      colorGrades, titleStyleMeta: null,
      // С 5.6.1 кнопка вкладки «Цвет» подписана на хранилище: вызов ушёл со страницы.
      syncColorControls() {},
    }
    if (kind === 'new') Object.defineProperty(world, 'colorActions', { get() {
      return exported('createColorPageActions')({
        grades: world.colorGrades, metadata: () => world.titleStyleMeta,
        previewStore: { setCleanBase() {} }, twins: () => [], preview() {}, syncDownload() {},
      })
    } })
    return world
  },
  cases: {
    colorGradeState(r, env) {
      env.world.colorGrades.entries.clear()
      const key = r.pick(['clip-1', 'chat-clip-1', '', null, 0])
      const initial = r.pick(grades)
      env.world.titleStyleMeta = metadata(r)
      if (r.chance(0.35)) env.world.colorGrades.entries.set(key, r.pick(grades))
      return { args: [key, initial], after: () => [...env.world.colorGrades.entries] }
    },
    restoreVersionColorGrade(r, env) {
      env.world.colorGrades.entries.clear()
      const key = r.pick(['clip-1', 'chat-clip-1', '', null])
      const input = { dataset: { clipId: key } }
      const card = r.chance(0.9) ? { key, dataset: { clipKey: key }, querySelector: () => input } : null
      const data = r.chance(0.2) ? {} : { color_grade: r.pick(grades) }
      env.world.titleStyleMeta = metadata(r)
      if (r.chance(0.8)) env.world.colorGrades.entries.set(key, r.pick(grades))
      return { args: [card, data], after: () => [...env.world.colorGrades.entries] }
    },
  },
  knownDifferences: [
    { id: 'tab-button-follows-store',
      reason: 'с 5.6.1 кнопка вкладки «Цвет» подписана на хранилище цвета, и restoreVersionColorGrade больше не зовёт syncColorControls',
      accepted: 'заглушка вызова не пишет журнал ни на одной стороне; сводку проверяют tabSummary.test.ts и test_clip_tabs_browser.cjs' },
  ],
  mutations: [
    { id: 'color-state-reinitializes-retained', file: 'features/clip-editor/colorGradeState.ts',
      from: 'if (!store.has(key))', to: 'if (store.has(key))' },
    { id: 'version-color-ignores-server', file: 'features/clip-editor/colorGradeState.ts',
      from: 'parseColorGrade(raw) || {}', to: 'parseColorGrade(null) || {}' },
  ],
}
