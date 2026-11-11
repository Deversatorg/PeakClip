/* Этап 5, порция 5.6.5а: границы ручки «Держится в кадре» панели заголовка
   (features/clip-editor/titlePanelBounds).

   Что сверяется: titleDurationBounds. Старая сторона — legacy.js на a1d9def
   (конец 5.6.4): функция читала метаданные стилей из переменной страницы
   titleStyleMeta через knobBounds. Новая — функция модуля, которой метаданные
   приходят аргументом (её зовёт панель заголовка карточки, legacy.js её не
   импортирует). Случай зовёт pageTitleDurationBounds: старой стороне
   метаданные ставятся в переменную страницы, новой — передаются.

   Входы: длина клипа числом, строкой, пустая, нечисловая, NaN и Infinity, ниже
   и выше пределов; метаданные без bounds, с пустыми, сломанными и заданными
   пределами duration. */

const lengths = [undefined, null, '', 'x', '0', '4.2', '12', 0, 0.2, 0.5, 0.75, 1, 2.3, 4.2, 7.9, 8, 8.1, 30,
  -3, NaN, Infinity, '2.25']
const bounds = [undefined, null, 0, 'x', {}, { min: 1 }, { max: 6 }, { min: 2, max: 12 }, { min: 0, max: 0 },
  { min: undefined, max: 10 }, { min: 3, max: 2 }]

function metadata(r) {
  return r.pick([null, undefined, 0, '', {}, { bounds: null }, { bounds: 'x' }, { bounds: {} },
    { bounds: { duration: r.pick(bounds) } }, { bounds: { size: { min: 1 }, duration: r.pick(bounds) } }])
}

export default {
  id: 17, title: 'границы «Держится в кадре» (features/clip-editor/titlePanelBounds)', base: 'a1d9def',
  // legacy.js сам titlePanelBounds не импортирует: границы считает панель заголовка карточки.
  modules: [],
  directModules: ['features/clip-editor/titlePanelBounds.ts'],
  functions: ['titleDurationBounds'],
  oldHelpers: ['knobBounds'],
  stubs(tools) {
    /** @type {Record<string, any>} */
    const box = { titleStyleMeta: null }
    box.pageTitleDurationBounds = (/** @type {unknown} */ meta, /** @type {unknown} */ seconds) => {
      if (tools.kind === 'new') return box.titleDurationBounds(meta, seconds)
      box.titleStyleMeta = meta
      return box.titleDurationBounds(seconds)
    }
    return box
  },
  cases: {
    titleDurationBounds(r) {
      return { fn: 'pageTitleDurationBounds', args: [metadata(r), r.pick(lengths)] }
    },
  },
  mutations: [
    { id: 'duration-floor', file: 'features/clip-editor/titlePanelBounds.ts',
      from: 'own.min !== undefined ? own.min : 0.5', to: 'own.min !== undefined ? own.min : 1' },
    { id: 'duration-own-ceiling', file: 'features/clip-editor/titlePanelBounds.ts',
      from: 'own.max !== undefined ? own.max : 8', to: '8' },
    { id: 'duration-step', file: 'features/clip-editor/titlePanelBounds.ts',
      from: 'Math.ceil(length * 2) / 2', to: 'Math.ceil(length)' },
    { id: 'duration-short-clip', file: 'features/clip-editor/titlePanelBounds.ts',
      from: 'length > min', to: 'length > 0' },
    { id: 'duration-unknown-length', file: 'features/clip-editor/titlePanelBounds.ts',
      from: ': Math.min(ceiling, 8)', to: ': ceiling' },
    { id: 'duration-other-knob', file: 'features/clip-editor/titlePanelBounds.ts',
      from: '(bounds as Record<string, unknown>).duration', to: '(bounds as Record<string, unknown>).size' },
  ],
}
